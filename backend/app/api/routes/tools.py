"""Allowlisted diagnostic tool catalog and manual diagnostic execution routes."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, rate_limit_dependency, require_roles
from app.api.serializers import serialize_diagnostic
from app.core.security import RoleName
from app.db.models import Ticket, User
from app.db.session import get_db
from app.schemas.api import DiagnosticResultOut, DiagnosticRunRequest, ToolSpecOut
from app.tools.registry import (
    ToolNotAllowedError,
    ToolParameterError,
    ToolRegistry,
)

router = APIRouter(
    prefix="/api/v1",
    tags=["tools"],
    dependencies=[Depends(rate_limit_dependency)],
)


@router.get("/tools", response_model=list[ToolSpecOut])
def list_tools(_current_user: CurrentUser) -> list[ToolSpecOut]:
    """List all registered diagnostic and remediation tools with strict JSON schemas."""
    items: list[ToolSpecOut] = []
    for spec in ToolRegistry.list_tools():
        items.append(
            ToolSpecOut(
                name=spec.name,
                domain=spec.domain,
                description=spec.description,
                execution_category=spec.execution_category,
                risk_level=spec.default_risk_level,
                is_read_only=spec.is_diagnostic,
                is_simulated=spec.is_simulated,
                parameters_schema=spec.input_schema.model_json_schema(),
            )
        )
    return items


@router.post(
    "/tickets/{ticket_id}/diagnostics/{tool_name}",
    response_model=DiagnosticResultOut,
)
def run_ticket_diagnostic(
    ticket_id: str,
    tool_name: str,
    payload: DiagnosticRunRequest,
    staff_user: User = Depends(require_roles(RoleName.ENGINEER, RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> DiagnosticResultOut:
    """
    Explicitly execute an allowlisted Category 1 read-only diagnostic tool against
    a ticket's target infrastructure. Restricted to IT Support Engineers and
    Administrators.
    """
    ticket = db.scalar(
        select(Ticket).where(
            or_(Ticket.id == ticket_id, Ticket.ticket_number == ticket_id)
        )
    )
    if ticket is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Ticket not found.",
        )

    try:
        result = ToolRegistry.execute_diagnostic(
            db,
            ticket_id=ticket.id,
            tool_name=tool_name,
            parameters=payload.parameters,
            phase="manual",
            actor=staff_user,
        )
    except ToolNotAllowedError as exc:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except ToolParameterError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc

    db.commit()
    db.refresh(result)
    return serialize_diagnostic(result)
