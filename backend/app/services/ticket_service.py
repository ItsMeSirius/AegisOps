"""
Ticket orchestration service encapsulating RBAC-enforced ticket CRUD,
conversations, reopen/resolution confirmation, and workflow invocation.
"""

from __future__ import annotations

import functools
import uuid
from typing import Any, Callable

from sqlalchemy import asc, desc, or_, select
from sqlalchemy.orm import Session, selectinload

from app.agent.workflow import TicketSupportWorkflow
from app.core.logging import get_logger
from app.core.security import RoleName
from app.db.base import utc_now
from app.db.models import (
    AgentWorkflowState,
    ApprovalRequest,
    AuditLog,
    DiagnosticResult,
    InvestigationSession,
    RemediationProposal,
    Role,
    Ticket,
    TicketClassification,
    TicketMessage,
    ToolExecution,
    User,
)
from app.llm.base import BaseLLMProvider

logger = get_logger(__name__)

_URGENCY_TO_PRIORITY = {
    "critical": "P1",
    "high": "P2",
    "medium": "P3",
    "low": "P4",
}


class TicketNotFoundError(LookupError):
    """Raised when a requested ticket does not exist."""


class TicketAccessDeniedError(PermissionError):
    """Raised when a user lacks RBAC permissions to access or mutate a ticket."""


class _ClassOrInstanceMethod:
    """Allow TicketService methods to be invoked cleanly on class or instance."""

    def __init__(self, func: Callable[..., Any]) -> None:
        self._func = func

    def __get__(self, instance: Any, owner: type[Any]) -> Callable[..., Any]:
        target = instance if instance is not None else owner()
        return functools.partial(self._func, target)


def _resolve_role_name(db: Session, user: User) -> str:
    if user.role is not None and user.role.name:
        return user.role.name
    if user.role_id:
        role = db.get(Role, user.role_id)
        if role is not None:
            return role.name
    return RoleName.EMPLOYEE.value


def _is_privileged(db: Session, user: User) -> bool:
    return _resolve_role_name(db, user) in {
        RoleName.ENGINEER.value,
        RoleName.ADMINISTRATOR.value,
    }


def _find_ticket(db: Session, ticket_id: str) -> Ticket:
    ticket = db.scalar(
        select(Ticket)
        .options(
            selectinload(Ticket.created_by),
            selectinload(Ticket.assigned_to),
            selectinload(Ticket.investigations),
            selectinload(Ticket.workflow_states),
        )
        .where((Ticket.id == ticket_id) | (Ticket.ticket_number == ticket_id))
    )
    if ticket is None:
        raise TicketNotFoundError(f"Ticket '{ticket_id}' not found.")
    return ticket


def _enforce_ticket_access(
    db: Session,
    ticket: Ticket,
    user: User,
    *,
    action: str = "read",
) -> None:
    if _is_privileged(db, user) or ticket.created_by_id == user.id:
        return
    from app.services.audit_service import record_audit_event

    record_audit_event(
        db,
        event_type="ticket.access_denied",
        resource_type="ticket",
        action=action,
        outcome="denied",
        actor=user,
        resource_id=ticket.id,
        ticket_id=ticket.id,
        details={"ticket_number": ticket.ticket_number},
    )
    db.commit()
    raise TicketAccessDeniedError(
        f"User '{user.email}' is not authorized to {action} ticket '{ticket.ticket_number}'."
    )


def _generate_ticket_number(db: Session) -> str:
    year = utc_now().year
    prefix = f"INC-{year}-"
    existing_numbers = list(
        db.scalars(
            select(Ticket.ticket_number).where(Ticket.ticket_number.like(f"{prefix}%"))
        ).all()
    )
    max_seq = 0
    for tnum in existing_numbers:
        suffix = tnum[len(prefix) :]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    candidate = f"{prefix}{max_seq + 1:04d}"
    if db.scalar(select(Ticket.id).where(Ticket.ticket_number == candidate)) is not None:
        return f"{prefix}{uuid.uuid4().hex[:6].upper()}"
    return candidate


def _serialize_ticket_summary_dict(db: Session, ticket: Ticket) -> dict[str, Any]:
    latest_wf = db.scalar(
        select(AgentWorkflowState)
        .where(AgentWorkflowState.ticket_id == ticket.id)
        .order_by(AgentWorkflowState.updated_at.desc())
    )
    latest_cls = db.scalar(
        select(TicketClassification)
        .where(TicketClassification.ticket_id == ticket.id)
        .order_by(TicketClassification.created_at.desc())
    )
    latest_inv = db.scalar(
        select(InvestigationSession)
        .where(InvestigationSession.ticket_id == ticket.id)
        .order_by(InvestigationSession.started_at.desc())
    )
    pending_appr = db.scalar(
        select(ApprovalRequest)
        .where(
            ApprovalRequest.ticket_id == ticket.id,
            ApprovalRequest.status == "pending",
            ApprovalRequest.expires_at > utc_now(),
        )
        .order_by(ApprovalRequest.created_at.desc())
    )

    creator = ticket.created_by or (db.get(User, ticket.created_by_id) if ticket.created_by_id else None)
    assignee = ticket.assigned_to or (db.get(User, ticket.assigned_to_id) if ticket.assigned_to_id else None)

    ai_status = "not_started"
    if ticket.status in ("resolved", "closed"):
        ai_status = "completed"
    elif pending_appr is not None or (latest_wf and latest_wf.status == "paused_for_approval"):
        ai_status = "paused_for_approval"
    elif latest_wf is not None:
        ai_status = latest_wf.status
    elif latest_inv is not None:
        ai_status = latest_inv.status
    elif latest_cls is not None:
        ai_status = "classified"

    return {
        "id": ticket.id,
        "ticket_number": ticket.ticket_number,
        "subject": ticket.subject,
        "description": ticket.description,
        "category": ticket.category,
        "affected_system": ticket.affected_system,
        "urgency": ticket.urgency,
        "priority": ticket.priority,
        "severity": ticket.severity,
        "status": ticket.status,
        "created_by_id": ticket.created_by_id,
        "created_by_email": creator.email if creator else None,
        "created_by_name": creator.full_name if creator else None,
        "assigned_to_id": ticket.assigned_to_id,
        "assigned_to_email": assignee.email if assignee else None,
        "assigned_to_name": assignee.full_name if assignee else None,
        "attachments_json": list(ticket.attachments_json or []),
        "resolution_summary": ticket.resolution_summary,
        "verification_outcome": ticket.verification_outcome,
        "reopen_count": ticket.reopen_count,
        "ai_investigation_status": ai_status,
        "latest_workflow_status": latest_wf.status if latest_wf else None,
        "current_node": latest_wf.current_node if latest_wf else None,
        "pending_approval_id": pending_appr.id if pending_appr else None,
        "created_at": ticket.created_at,
        "updated_at": ticket.updated_at,
        "resolved_at": ticket.resolved_at,
    }


class TicketService:
    """Service coordinating ticket persistence, RBAC enforcement, and LangGraph execution."""

    def __init__(self, *, llm_provider: BaseLLMProvider | None = None) -> None:
        self.llm_provider = llm_provider

    def _create_ticket_impl(
        self,
        db: Session,
        *,
        user: User,
        subject: str,
        description: str,
        category: str = "other",
        affected_system: str = "",
        urgency: str = "medium",
        attachments: list[dict[str, Any]] | None = None,
        auto_investigate: bool = True,
        llm_provider: BaseLLMProvider | None = None,
    ) -> Ticket:
        from app.services.audit_service import record_audit_event

        role_name = _resolve_role_name(db, user)
        norm_urgency = (urgency or "medium").strip().lower()
        if norm_urgency not in _URGENCY_TO_PRIORITY:
            norm_urgency = "medium"

        ticket = Ticket(
            ticket_number=_generate_ticket_number(db),
            subject=subject.strip(),
            description=description.strip(),
            category=(category or "other").strip().lower(),
            affected_system=(affected_system or "").strip(),
            urgency=norm_urgency,
            priority=_URGENCY_TO_PRIORITY[norm_urgency],
            severity=norm_urgency,
            status="open",
            created_by_id=user.id,
            attachments_json=list(attachments or []),
        )
        db.add(ticket)
        db.flush()

        sender_type = (
            "engineer"
            if role_name in {RoleName.ENGINEER.value, RoleName.ADMINISTRATOR.value}
            else "user"
        )
        db.add(
            TicketMessage(
                ticket_id=ticket.id,
                sender_id=user.id,
                sender_type=sender_type,
                message_type="comment",
                is_internal=False,
                body=description.strip(),
            )
        )
        record_audit_event(
            db,
            event_type="ticket.created",
            resource_type="ticket",
            action="create",
            outcome="success",
            actor=user,
            resource_id=ticket.id,
            ticket_id=ticket.id,
            details={
                "ticket_number": ticket.ticket_number,
                "category": ticket.category,
                "urgency": ticket.urgency,
                "affected_system": ticket.affected_system,
            },
        )
        db.commit()

        if auto_investigate:
            workflow = TicketSupportWorkflow(
                llm_provider=llm_provider or self.llm_provider
            )
            workflow.start_ticket_workflow(
                db,
                ticket.id,
                actor=user,
                commit=True,
            )

        return _find_ticket(db, ticket.id)

    def _list_tickets_impl(
        self,
        db: Session,
        *,
        user: User,
        search: str | None = None,
        category: str | None = None,
        priority: str | None = None,
        status: str | None = None,
        sort_by: str = "created_at",
        sort_dir: str = "desc",
    ) -> list[dict[str, Any]]:
        stmt = select(Ticket).options(
            selectinload(Ticket.created_by),
            selectinload(Ticket.assigned_to),
        )
        if not _is_privileged(db, user):
            stmt = stmt.where(Ticket.created_by_id == user.id)

        if search and search.strip():
            term = f"%{search.strip()}%"
            stmt = stmt.where(
                or_(
                    Ticket.ticket_number.ilike(term),
                    Ticket.subject.ilike(term),
                    Ticket.description.ilike(term),
                    Ticket.affected_system.ilike(term),
                )
            )
        if category and category.strip():
            stmt = stmt.where(Ticket.category == category.strip().lower())
        if priority and priority.strip():
            stmt = stmt.where(Ticket.priority == priority.strip().upper())
        if status and status.strip():
            stmt = stmt.where(Ticket.status == status.strip().lower())

        sort_map = {
            "created_at": Ticket.created_at,
            "updated_at": Ticket.updated_at,
            "priority": Ticket.priority,
            "status": Ticket.status,
            "ticket_number": Ticket.ticket_number,
        }
        sort_col = sort_map.get(sort_by, Ticket.created_at)
        order_fn = asc if str(sort_dir).lower() == "asc" else desc
        stmt = stmt.order_by(order_fn(sort_col))

        tickets = list(db.scalars(stmt).all())
        return [_serialize_ticket_summary_dict(db, t) for t in tickets]

    def _get_ticket_detail_impl(
        self,
        db: Session,
        *,
        ticket_id: str,
        user: User,
    ) -> dict[str, Any]:
        ticket = _find_ticket(db, ticket_id)
        _enforce_ticket_access(db, ticket, user, action="read")
        include_internal = _is_privileged(db, user)

        classifications = list(
            db.scalars(
                select(TicketClassification)
                .where(TicketClassification.ticket_id == ticket.id)
                .order_by(TicketClassification.created_at.desc())
            ).all()
        )
        investigations = list(
            db.scalars(
                select(InvestigationSession)
                .where(InvestigationSession.ticket_id == ticket.id)
                .order_by(InvestigationSession.started_at.desc())
            ).all()
        )
        diagnostics = list(
            db.scalars(
                select(DiagnosticResult)
                .where(DiagnosticResult.ticket_id == ticket.id)
                .order_by(DiagnosticResult.executed_at.asc())
            ).all()
        )
        proposals = list(
            db.scalars(
                select(RemediationProposal)
                .where(RemediationProposal.ticket_id == ticket.id)
                .order_by(RemediationProposal.created_at.desc())
            ).all()
        )
        approvals = list(
            db.scalars(
                select(ApprovalRequest)
                .options(
                    selectinload(ApprovalRequest.decisions),
                    selectinload(ApprovalRequest.proposal),
                    selectinload(ApprovalRequest.ticket),
                )
                .where(ApprovalRequest.ticket_id == ticket.id)
                .order_by(ApprovalRequest.created_at.desc())
            ).all()
        )
        executions = list(
            db.scalars(
                select(ToolExecution)
                .where(ToolExecution.ticket_id == ticket.id)
                .order_by(ToolExecution.executed_at.asc())
            ).all()
        )
        msg_stmt = (
            select(TicketMessage)
            .options(selectinload(TicketMessage.sender))
            .where(TicketMessage.ticket_id == ticket.id)
        )
        if not include_internal:
            msg_stmt = msg_stmt.where(TicketMessage.is_internal.is_(False))
        messages = list(db.scalars(msg_stmt.order_by(TicketMessage.created_at.asc())).all())

        workflow_states = list(
            db.scalars(
                select(AgentWorkflowState)
                .where(AgentWorkflowState.ticket_id == ticket.id)
                .order_by(AgentWorkflowState.created_at.desc())
            ).all()
        )
        audit_logs = list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.ticket_id == ticket.id)
                .order_by(AuditLog.created_at.desc())
            ).all()
        )
        if not include_internal:
            audit_logs = [
                log
                for log in audit_logs
                if not str(log.event_type).startswith("security.internal")
            ]

        return {
            "ticket": ticket,
            "classification": classifications[0] if classifications else None,
            "classifications": classifications,
            "investigations": investigations,
            "diagnostics": diagnostics,
            "remediation_proposals": proposals,
            "approval_requests": approvals,
            "tool_executions": executions,
            "messages": messages,
            "workflow_states": workflow_states,
            "audit_logs": audit_logs,
        }

    def _add_message_impl(
        self,
        db: Session,
        *,
        ticket_id: str,
        user: User,
        body: str,
        is_internal: bool = False,
    ) -> TicketMessage:
        from app.services.audit_service import record_audit_event
        from app.services.prompt_guard import PromptGuard

        ticket = _find_ticket(db, ticket_id)
        _enforce_ticket_access(db, ticket, user, action="comment")

        privileged = _is_privileged(db, user)
        if is_internal and not privileged:
            raise TicketAccessDeniedError("Employees cannot create internal engineering notes.")

        cleaned_body = body.strip()
        if not cleaned_body:
            raise ValueError("Message body must not be empty.")

        scan = PromptGuard().scan_text(cleaned_body)
        if scan.detected:
            record_audit_event(
                db,
                event_type="security.prompt_injection_detected",
                resource_type="ticket_message",
                action="comment",
                outcome="flagged",
                actor=user,
                resource_id=ticket.id,
                ticket_id=ticket.id,
                details={"signals": scan.signals},
            )

        msg = TicketMessage(
            ticket_id=ticket.id,
            sender_id=user.id,
            sender_type="engineer" if privileged else "user",
            message_type="internal_note" if is_internal else "comment",
            is_internal=bool(is_internal),
            body=cleaned_body,
        )
        db.add(msg)
        db.flush()

        record_audit_event(
            db,
            event_type="ticket.message_added",
            resource_type="ticket_message",
            action="comment",
            outcome="success",
            actor=user,
            resource_id=msg.id,
            ticket_id=ticket.id,
            details={"is_internal": bool(is_internal)},
        )
        db.commit()
        loaded = db.scalar(
            select(TicketMessage)
            .options(selectinload(TicketMessage.sender))
            .where(TicketMessage.id == msg.id)
        )
        return loaded or msg

    def _reopen_ticket_impl(
        self,
        db: Session,
        *,
        ticket_id: str,
        user: User,
        reason: str,
    ) -> Ticket:
        from app.services.audit_service import record_audit_event

        ticket = _find_ticket(db, ticket_id)
        _enforce_ticket_access(db, ticket, user, action="reopen")

        cleaned_reason = (reason or "Issue recurred.").strip()
        ticket.status = "reopened"
        ticket.reopen_count = int(ticket.reopen_count or 0) + 1
        ticket.resolved_at = None
        ticket.verification_outcome = "reopened"
        db.flush()

        db.add(
            TicketMessage(
                ticket_id=ticket.id,
                sender_id=user.id,
                sender_type="engineer" if _is_privileged(db, user) else "user",
                message_type="reopen",
                is_internal=False,
                body=f"Ticket reopened: {cleaned_reason}",
            )
        )
        record_audit_event(
            db,
            event_type="ticket.reopened",
            resource_type="ticket",
            action="reopen",
            outcome="success",
            actor=user,
            resource_id=ticket.id,
            ticket_id=ticket.id,
            details={"reason": cleaned_reason, "reopen_count": ticket.reopen_count},
        )
        db.commit()
        return _find_ticket(db, ticket.id)

    def _confirm_ticket_resolution_impl(
        self,
        db: Session,
        *,
        ticket_id: str,
        user: User,
        resolved: bool,
        comment: str = "",
    ) -> Ticket:
        from app.services.audit_service import record_audit_event

        ticket = _find_ticket(db, ticket_id)
        _enforce_ticket_access(db, ticket, user, action="confirm_resolution")

        cleaned_comment = (comment or "").strip()
        sender_type = "engineer" if _is_privileged(db, user) else "user"

        if resolved:
            ticket.status = "resolved"
            ticket.verification_outcome = "user_confirmed_resolved"
            if ticket.resolved_at is None:
                ticket.resolved_at = utc_now()
            body = cleaned_comment or "User confirmed the issue is resolved."
            msg_type = "confirmation"
            event_type = "ticket.resolution_confirmed"
        else:
            ticket.status = "reopened"
            ticket.reopen_count = int(ticket.reopen_count or 0) + 1
            ticket.resolved_at = None
            ticket.verification_outcome = "user_reported_unresolved"
            body = cleaned_comment or "User reported the issue persists after remediation."
            msg_type = "reopen"
            event_type = "ticket.resolution_rejected"

        db.add(
            TicketMessage(
                ticket_id=ticket.id,
                sender_id=user.id,
                sender_type=sender_type,
                message_type=msg_type,
                is_internal=False,
                body=body,
            )
        )
        record_audit_event(
            db,
            event_type=event_type,
            resource_type="ticket",
            action="confirm_resolution",
            outcome="success",
            actor=user,
            resource_id=ticket.id,
            ticket_id=ticket.id,
            details={"resolved": resolved, "comment": cleaned_comment},
        )
        db.commit()
        return _find_ticket(db, ticket.id)

    def _run_investigation_impl(
        self,
        db: Session,
        *,
        ticket_id: str,
        user: User,
        llm_provider: BaseLLMProvider | None = None,
    ) -> dict[str, Any]:
        from app.services.audit_service import record_audit_event

        ticket = _find_ticket(db, ticket_id)
        _enforce_ticket_access(db, ticket, user, action="investigate")

        record_audit_event(
            db,
            event_type="ticket.investigation_triggered",
            resource_type="ticket",
            action="investigate",
            outcome="success",
            actor=user,
            resource_id=ticket.id,
            ticket_id=ticket.id,
            details={"ticket_number": ticket.ticket_number},
        )
        db.commit()

        workflow = TicketSupportWorkflow(
            llm_provider=llm_provider or self.llm_provider
        )
        return workflow.start_ticket_workflow(
            db,
            ticket.id,
            actor=user,
            commit=True,
        )

    create_ticket = _ClassOrInstanceMethod(_create_ticket_impl)
    list_tickets = _ClassOrInstanceMethod(_list_tickets_impl)
    get_ticket_detail = _ClassOrInstanceMethod(_get_ticket_detail_impl)
    add_message = _ClassOrInstanceMethod(_add_message_impl)
    reopen_ticket = _ClassOrInstanceMethod(_reopen_ticket_impl)
    confirm_ticket_resolution = _ClassOrInstanceMethod(_confirm_ticket_resolution_impl)
    run_investigation = _ClassOrInstanceMethod(_run_investigation_impl)


def create_ticket(
    db: Session,
    *,
    user: User,
    subject: str,
    description: str,
    category: str = "other",
    affected_system: str = "",
    urgency: str = "medium",
    attachments: list[dict[str, Any]] | None = None,
    auto_investigate: bool = True,
    llm_provider: BaseLLMProvider | None = None,
) -> Ticket:
    return TicketService(llm_provider=llm_provider).create_ticket(
        db,
        user=user,
        subject=subject,
        description=description,
        category=category,
        affected_system=affected_system,
        urgency=urgency,
        attachments=attachments,
        auto_investigate=auto_investigate,
    )


def list_tickets(
    db: Session,
    *,
    user: User,
    search: str | None = None,
    category: str | None = None,
    priority: str | None = None,
    status: str | None = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
) -> list[dict[str, Any]]:
    return TicketService().list_tickets(
        db,
        user=user,
        search=search,
        category=category,
        priority=priority,
        status=status,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


def get_ticket_detail(
    db: Session,
    *,
    ticket_id: str,
    user: User,
) -> dict[str, Any]:
    return TicketService().get_ticket_detail(db, ticket_id=ticket_id, user=user)


def add_message(
    db: Session,
    *,
    ticket_id: str,
    user: User,
    body: str,
    is_internal: bool = False,
) -> TicketMessage:
    return TicketService().add_message(
        db,
        ticket_id=ticket_id,
        user=user,
        body=body,
        is_internal=is_internal,
    )


def reopen_ticket(
    db: Session,
    *,
    ticket_id: str,
    user: User,
    reason: str,
) -> Ticket:
    return TicketService().reopen_ticket(
        db,
        ticket_id=ticket_id,
        user=user,
        reason=reason,
    )


def confirm_ticket_resolution(
    db: Session,
    *,
    ticket_id: str,
    user: User,
    resolved: bool,
    comment: str = "",
) -> Ticket:
    return TicketService().confirm_ticket_resolution(
        db,
        ticket_id=ticket_id,
        user=user,
        resolved=resolved,
        comment=comment,
    )


def run_investigation(
    db: Session,
    *,
    ticket_id: str,
    user: User,
    llm_provider: BaseLLMProvider | None = None,
) -> dict[str, Any]:
    return TicketService(llm_provider=llm_provider).run_investigation(
        db,
        ticket_id=ticket_id,
        user=user,
    )


__all__ = [
    "TicketAccessDeniedError",
    "TicketNotFoundError",
    "TicketService",
    "add_message",
    "confirm_ticket_resolution",
    "create_ticket",
    "get_ticket_detail",
    "list_tickets",
    "reopen_ticket",
    "run_investigation",
]
