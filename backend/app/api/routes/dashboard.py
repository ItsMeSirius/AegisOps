"""Operational dashboard metrics route computed directly from database records."""

from __future__ import annotations

from datetime import timezone

from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import CurrentUser, rate_limit_dependency
from app.api.serializers import serialize_ticket_summary
from app.core.security import RoleName
from app.db.base import utc_now
from app.db.models import (
    ApprovalRequest,
    InvestigationSession,
    Ticket,
    TicketClassification,
    ToolExecution,
)
from app.db.session import get_db
from app.schemas.api import DashboardSummaryOut

router = APIRouter(
    prefix="/api/v1/dashboard",
    tags=["dashboard"],
    dependencies=[Depends(rate_limit_dependency)],
)

_CLOSED_STATUSES = frozenset({"resolved", "closed"})


def _ensure_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@router.get("/summary", response_model=DashboardSummaryOut)
def get_dashboard_summary(
    current_user: CurrentUser,
    db: Session = Depends(get_db),
) -> DashboardSummaryOut:
    """
    Compute live ITSM operational metrics and recent incidents from the database.

    Employees see metrics scoped strictly to their own submitted tickets;
    IT Support Engineers and Administrators see organization-wide metrics.
    """
    is_employee = current_user.role_name == RoleName.EMPLOYEE.value

    ticket_stmt = (
        select(Ticket)
        .options(
            selectinload(Ticket.created_by),
            selectinload(Ticket.assigned_to),
            selectinload(Ticket.investigations),
            selectinload(Ticket.workflow_states),
        )
        .order_by(Ticket.created_at.desc())
    )
    if is_employee:
        ticket_stmt = ticket_stmt.where(Ticket.created_by_id == current_user.id)

    tickets = list(db.scalars(ticket_stmt).all())

    total_tickets = len(tickets)
    open_tickets = sum(1 for t in tickets if t.status not in _CLOSED_STATUSES)
    resolved_tickets_list = [t for t in tickets if t.status in _CLOSED_STATUSES]
    resolved_tickets = len(resolved_tickets_list)
    critical_incidents = sum(
        1
        for t in tickets
        if t.priority == "P1" and t.status not in _CLOSED_STATUSES
    )

    if is_employee:
        pending_approvals = 0
    else:
        now = utc_now()
        pending_approvals = int(
            db.scalar(
                select(func.count(ApprovalRequest.id)).where(
                    ApprovalRequest.status == "pending",
                    ApprovalRequest.expires_at > now,
                )
            )
            or 0
        )

    resolution_durations: list[float] = []
    for ticket in resolved_tickets_list:
        created_at = _ensure_utc(ticket.created_at)
        resolved_at = _ensure_utc(ticket.resolved_at)
        if created_at is not None and resolved_at is not None:
            minutes = max(0.0, (resolved_at - created_at).total_seconds() / 60.0)
            resolution_durations.append(minutes)

    avg_resolution_minutes = (
        round(sum(resolution_durations) / len(resolution_durations), 1)
        if resolution_durations
        else None
    )

    ai_assisted_resolution_rate = 0.0
    if resolved_tickets > 0:
        resolved_ids = [t.id for t in resolved_tickets_list]
        inv_ticket_ids = set(
            db.scalars(
                select(InvestigationSession.ticket_id).where(
                    InvestigationSession.ticket_id.in_(resolved_ids)
                )
            ).all()
        )
        cls_ticket_ids = set(
            db.scalars(
                select(TicketClassification.ticket_id).where(
                    TicketClassification.ticket_id.in_(resolved_ids)
                )
            ).all()
        )
        exec_ticket_ids = set(
            db.scalars(
                select(ToolExecution.ticket_id).where(
                    ToolExecution.ticket_id.in_(resolved_ids)
                )
            ).all()
        )
        ai_assisted_ids = inv_ticket_ids | cls_ticket_ids | exec_ticket_ids
        ai_assisted_resolution_rate = round(
            (len(ai_assisted_ids) / resolved_tickets) * 100.0, 1
        )

    priority_distribution: dict[str, int] = {"P1": 0, "P2": 0, "P3": 0, "P4": 0}
    category_distribution: dict[str, int] = {}
    status_distribution: dict[str, int] = {}

    for ticket in tickets:
        priority_key = ticket.priority or "P3"
        priority_distribution[priority_key] = priority_distribution.get(priority_key, 0) + 1

        category_key = ticket.category or "other"
        category_distribution[category_key] = category_distribution.get(category_key, 0) + 1

        status_key = ticket.status or "open"
        status_distribution[status_key] = status_distribution.get(status_key, 0) + 1

    recent_incidents = [serialize_ticket_summary(t) for t in tickets[:10]]

    return DashboardSummaryOut(
        total_tickets=total_tickets,
        open_tickets=open_tickets,
        resolved_tickets=resolved_tickets,
        pending_approvals=pending_approvals,
        critical_incidents=critical_incidents,
        avg_resolution_minutes=avg_resolution_minutes,
        ai_assisted_resolution_rate=ai_assisted_resolution_rate,
        priority_distribution=priority_distribution,
        category_distribution=category_distribution,
        status_distribution=status_distribution,
        recent_incidents=recent_incidents,
    )
