"""Administrator governance policy, RBAC user role management, and simulated infra routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import get_client_ip, rate_limit_dependency, require_roles
from app.api.serializers import serialize_user
from app.core.security import RoleName
from app.db.models import Role, User
from app.db.session import get_db
from app.schemas.api import (
    PolicyConfigOut,
    PolicyUpdateRequest,
    UserOut,
    UserRoleUpdateRequest,
)
from app.services.audit_service import record_audit_event
from app.services.policy import PolicyEngine, PolicyViolationError
from app.tools.adapters import SimulatedInfraAdapter

router = APIRouter(
    prefix="/api/v1/admin",
    tags=["admin"],
    dependencies=[Depends(rate_limit_dependency)],
)


@router.get("/policy", response_model=PolicyConfigOut)
def get_policy(
    _admin: User = Depends(require_roles(RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> PolicyConfigOut:
    """Retrieve the active risk governance policy (Administrator only)."""
    policy = PolicyEngine.get_policy(db)
    return PolicyConfigOut.model_validate(policy)


@router.put("/policy", response_model=PolicyConfigOut)
def update_policy(
    payload: PolicyUpdateRequest,
    request: Request,
    admin_user: User = Depends(require_roles(RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> PolicyConfigOut:
    """Update risk governance policy settings safely (Administrator only)."""
    updates = payload.model_dump(exclude_none=True)
    if not updates:
        return PolicyConfigOut.model_validate(PolicyEngine.get_policy(db))

    try:
        updated = PolicyEngine.update_policy(
            db,
            updates,
            actor=admin_user,
            ip_address=get_client_ip(request),
        )
    except PolicyViolationError as exc:
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

    db.commit()
    return PolicyConfigOut.model_validate(updated)


@router.get("/users", response_model=list[UserOut])
def list_users(
    _admin: User = Depends(require_roles(RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> list[UserOut]:
    """List all enterprise portal user accounts and assigned roles (Administrator only)."""
    users = list(
        db.scalars(
            select(User)
            .options(joinedload(User.role))
            .order_by(User.created_at.asc())
        ).all()
    )
    return [serialize_user(user) for user in users]


@router.patch("/users/{user_id}/role", response_model=UserOut)
def update_user_role(
    user_id: str,
    payload: UserRoleUpdateRequest,
    request: Request,
    admin_user: User = Depends(require_roles(RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> UserOut:
    """Assign a different RBAC role to an existing user account (Administrator only)."""
    target_user = db.scalar(
        select(User).options(joinedload(User.role)).where(User.id == user_id)
    )
    if target_user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="User not found.",
        )

    if (
        target_user.id == admin_user.id
        and payload.role != RoleName.ADMINISTRATOR.value
    ):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Administrators cannot demote their own administrator role.",
        )

    target_role = db.scalar(select(Role).where(Role.name == payload.role))
    if target_role is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Role '{payload.role}' does not exist.",
        )

    previous_role = target_user.role_name
    target_user.role_id = target_role.id
    target_user.role = target_role

    record_audit_event(
        db,
        event_type="admin.user_role_updated",
        resource_type="user",
        resource_id=target_user.id,
        action="update_role",
        outcome="success",
        actor=admin_user,
        ip_address=get_client_ip(request),
        details={
            "target_email": target_user.email,
            "previous_role": previous_role,
            "new_role": target_role.name,
        },
    )
    db.commit()
    db.refresh(target_user)
    return serialize_user(target_user)


@router.get("/infra")
def get_simulated_infra_state(
    _staff: User = Depends(require_roles(RoleName.ENGINEER, RoleName.ADMINISTRATOR)),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """
    Return the current ``[SIMULATED]`` host, service, and directory account states
    (IT Support Engineer or Administrator only).
    """
    state = SimulatedInfraAdapter.get_state(db)
    return {
        "is_simulated": True,
        "data_source": "simulated_infrastructure_adapter",
        "hosts": state.get("hosts", {}),
        "accounts": state.get("accounts", {}),
    }
