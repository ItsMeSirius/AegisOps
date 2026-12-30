"""Human-in-the-loop approval review and decision endpoints (Engineer/Admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status as http_status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload, selectinload

from app.api.deps import get_client_ip, rate_limit_dependency, require_roles
from app.api.serializers import serialize_approval, serialize_tool_execution
from app.agent.workflow import TicketSupportWorkflow
from app.core.security import RoleName
from app.db.base import utc_now
from app.db.models import (
    AgentWorkflowState,
    ApprovalDecision,
    ApprovalRequest,
    RemediationProposal,
    Ticket,
    ToolExecution,
    User,
)
from app.db.session import get_db
from app.schemas.api import (
    ApprovalDecisionRequest,
    ApprovalDecisionResponse,
    ApprovalListResponse,
)
from app.services.approval_service import (
    ApprovalError,
    ApprovalExpiredError,
    ApprovalNotFoundError,
    ApprovalNotPendingError,
    ApprovalReplayError,
    ApprovalService,
    ApprovalTamperedError,
    UnauthorizedApproverError,
)

router = APIRouter(
    prefix="/api/v1/approvals",
    tags=["approvals"],
    dependencies=[Depends(rate_limit_dependency)],
)


def _load_approval_full(db: Session, approval_id: str) -> ApprovalRequest | None:
    return db.scalar(
        select(ApprovalRequest)
        .options(
            joinedload(ApprovalRequest.ticket),
            joinedload(ApprovalRequest.proposal),
            selectinload(ApprovalRequest.decisions).joinedload(
                ApprovalDecision.decided_by
            ),
        )
        .where(ApprovalRequest.id == approval_id)
    )


def _expire_stale_pending_approvals(db: Session) -> None:
    """Transition any past-TTL pending approvals to 'expired' for consistent listing & KPIs."""
    now = utc_now()
    stale = list(
        db.scalars(
            select(ApprovalRequest).where(
                ApprovalRequest.status == "pending",
                ApprovalRequest.expires_at <= now,
            )
        ).all()
    )
    if stale:
        for row in stale:
            row.status = "expired"
            proposal = db.get(RemediationProposal, row.proposal_id)
            if proposal is not None and proposal.status == "pending_approval":
                proposal.status = "expired"
        db.commit()


@router.get("", response_model=ApprovalListResponse)
def list_approvals(
    _staff: User = Depends(require_roles(RoleName.ENGINEER, RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
    status: str | None = Query(default=None, description="Filter by approval status"),
) -> ApprovalListResponse:
    """
    List pending or historical Category 2 approval requests.
    Restricted to IT Support Engineers and Administrators; Employees receive 403.
    """
    _expire_stale_pending_approvals(db)
    stmt = (
        select(ApprovalRequest)
        .options(
            joinedload(ApprovalRequest.ticket),
            joinedload(ApprovalRequest.proposal),
            selectinload(ApprovalRequest.decisions).joinedload(
                ApprovalDecision.decided_by
            ),
        )
        .order_by(ApprovalRequest.created_at.desc())
    )
    if status and status.strip() and status.strip().lower() != "all":
        stmt = stmt.where(ApprovalRequest.status == status.strip().lower())

    rows = list(db.scalars(stmt).unique().all())
    return ApprovalListResponse(
        items=[serialize_approval(row) for row in rows],
        total=len(rows),
    )


@router.post("/{approval_id}/decision", response_model=ApprovalDecisionResponse)
def decide_approval(
    approval_id: str,
    payload: ApprovalDecisionRequest,
    request: Request,
    staff_user: User = Depends(require_roles(RoleName.ENGINEER, RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> ApprovalDecisionResponse:
    """
    Record an authorized human decision on a parameter-bound approval challenge.

    When ``approved``, triggers ``TicketSupportWorkflow.resume_after_approval``
    which validates the approval, executes the remediation once, runs
    post-execution verification checks, and updates ticket status.
    """
    client_ip = get_client_ip(request)
    try:
        approval = ApprovalService.decide_approval(
            db,
            approval_id=approval_id,
            approver=staff_user,
            decision=payload.decision,
            comment=payload.comment,
            modified_parameters=payload.modified_parameters,
            ip_address=client_ip,
        )
    except ApprovalNotFoundError as exc:
        raise HTTPException(
            status_code=http_status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except UnauthorizedApproverError as exc:
        db.commit()
        raise HTTPException(
            status_code=http_status.HTTP_403_FORBIDDEN,
            detail=str(exc),
        ) from exc
    except (
        ApprovalExpiredError,
        ApprovalReplayError,
        ApprovalTamperedError,
        ApprovalNotPendingError,
    ) as exc:
        db.commit()
        raise HTTPException(
            status_code=http_status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except ApprovalError as exc:
        db.commit()
        raise HTTPException(
            status_code=http_status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    db.commit()

    # Resume the LangGraph workflow cleanly for approved/rejected/modification decisions
    workflow_result = TicketSupportWorkflow.resume_after_approval(
        db,
        approval.ticket_id,
        approval.id,
        executor=staff_user,
        commit=True,
    )

    refreshed_approval = _load_approval_full(db, approval.id) or approval
    latest_exec = db.scalar(
        select(ToolExecution)
        .where(ToolExecution.approval_request_id == approval.id)
        .order_by(ToolExecution.executed_at.desc())
    )
    latest_wf = db.scalar(
        select(AgentWorkflowState)
        .where(AgentWorkflowState.ticket_id == approval.ticket_id)
        .order_by(AgentWorkflowState.updated_at.desc())
    )
    ticket = db.get(Ticket, approval.ticket_id)

    verification_outcome = (
        ticket.verification_outcome
        if ticket is not None and ticket.verification_outcome
        else workflow_result.get("resolution_outcome")
    )
    wf_status = (
        latest_wf.status
        if latest_wf is not None
        else workflow_result.get("resolution_outcome")
    )

    if refreshed_approval.status in ("approved", "consumed"):
        exec_status = latest_exec.status if latest_exec is not None else "processed"
        msg = (
            f"Approval granted and executed ({exec_status}); "
            f"post-execution verification outcome: {verification_outcome or 'completed'}."
        )
    elif refreshed_approval.status == "modification_requested":
        msg = "Modification requested; proposal updated for re-review without executing."
    else:
        msg = f"Approval decision '{refreshed_approval.status}' recorded; remediation skipped."

    return ApprovalDecisionResponse(
        approval=serialize_approval(refreshed_approval),
        execution=serialize_tool_execution(latest_exec) if latest_exec is not None else None,
        workflow_status=wf_status,
        verification_outcome=verification_outcome,
        message=msg,
    )
