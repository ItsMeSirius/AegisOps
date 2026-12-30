"""Immutable security and operations audit log endpoints (Engineer/Admin only)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.api.deps import rate_limit_dependency, require_roles
from app.api.serializers import serialize_audit_log
from app.core.security import RoleName
from app.db.models import AuditLog, Ticket, User
from app.db.session import get_db
from app.schemas.api import AuditLogListResponse

router = APIRouter(
    prefix="/api/v1/audit",
    tags=["audit"],
    dependencies=[Depends(rate_limit_dependency)],
)


@router.get("", response_model=AuditLogListResponse)
def list_audit_logs(
    _staff: User = Depends(require_roles(RoleName.ENGINEER, RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
    ticket_id: str | None = Query(default=None, description="Filter by ticket UUID or ticket number"),
    event_type: str | None = Query(default=None, description="Filter by event type (exact or prefix)"),
    outcome: str | None = Query(default=None, description="Filter by outcome (success, denied, failed)"),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> AuditLogListResponse:
    """
    List chronological audit log records. Restricted to IT Support Engineers and
    Administrators; Employees receive HTTP ``403 Forbidden``.
    """
    filters = []

    if ticket_id and ticket_id.strip():
        needle = ticket_id.strip()
        resolved_ticket_id = db.scalar(
            select(Ticket.id).where(
                or_(Ticket.id == needle, Ticket.ticket_number == needle.upper())
            )
        )
        if resolved_ticket_id:
            filters.append(
                or_(AuditLog.ticket_id == resolved_ticket_id, AuditLog.ticket_id == needle)
            )
        else:
            filters.append(AuditLog.ticket_id == needle)

    if event_type and event_type.strip():
        ev = event_type.strip()
        filters.append(AuditLog.event_type.ilike(f"%{ev}%"))

    if outcome and outcome.strip():
        filters.append(AuditLog.outcome == outcome.strip().lower())

    count_stmt = select(func.count(AuditLog.id))
    query_stmt = select(AuditLog).order_by(AuditLog.created_at.desc())

    if filters:
        count_stmt = count_stmt.where(*filters)
        query_stmt = query_stmt.where(*filters)

    total = int(db.scalar(count_stmt) or 0)
    rows = list(db.scalars(query_stmt.offset(offset).limit(limit)).all())

    return AuditLogListResponse(
        items=[serialize_audit_log(row) for row in rows],
        total=total,
    )
