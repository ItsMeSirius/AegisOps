"""Authentication endpoints: login, employee self-registration, and current-user profile."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import (
    CurrentUser,
    auth_rate_limit_dependency,
    get_client_ip,
    rate_limit_dependency,
)
from app.api.serializers import serialize_user
from app.core.config import get_settings
from app.core.security import (
    RoleName,
    create_access_token,
    hash_password,
    verify_password,
)
from app.db.base import utc_now
from app.db.models import Role, User
from app.db.session import get_db
from app.schemas.api import LoginRequest, RegisterRequest, TokenResponse, UserOut
from app.services.audit_service import record_audit_event

router = APIRouter(
    prefix="/api/v1/auth",
    tags=["auth"],
    dependencies=[Depends(rate_limit_dependency)],
)


@router.post(
    "/login",
    response_model=TokenResponse,
    dependencies=[Depends(auth_rate_limit_dependency)],
)
def login(
    payload: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """Authenticate with email and password and return a signed JWT access token."""
    client_ip = get_client_ip(request)
    user = db.scalar(
        select(User)
        .options(joinedload(User.role))
        .where(func.lower(User.email) == payload.email)
    )

    if user is None or not verify_password(payload.password, user.password_hash):
        record_audit_event(
            db,
            event_type="auth.login_failed",
            resource_type="user",
            action="login",
            outcome="denied",
            actor=user,
            resource_id=user.id if user is not None else None,
            ip_address=client_ip,
            details={"email": payload.email, "reason": "invalid_credentials"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active or user.role is None:
        record_audit_event(
            db,
            event_type="auth.login_failed",
            resource_type="user",
            action="login",
            outcome="denied",
            actor=user,
            resource_id=user.id,
            ip_address=client_ip,
            details={"email": payload.email, "reason": "account_inactive"},
        )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled.",
        )

    user.last_login_at = utc_now()
    settings = get_settings()
    token = create_access_token(
        subject=user.id,
        role=user.role.name,
        email=user.email,
        user_id=user.id,
    )
    record_audit_event(
        db,
        event_type="auth.login",
        resource_type="user",
        action="login",
        outcome="success",
        actor=user,
        resource_id=user.id,
        ip_address=client_ip,
        details={"role": user.role.name},
    )
    db.commit()
    db.refresh(user)

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=serialize_user(user),
    )


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(auth_rate_limit_dependency)],
)
def register(
    payload: RegisterRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> TokenResponse:
    """
    Register a new user account. Self-registration ALWAYS assigns the least-privileged
    ``employee`` role and rejects duplicate emails.
    """
    client_ip = get_client_ip(request)
    existing = db.scalar(
        select(User.id).where(func.lower(User.email) == payload.email)
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email address already exists.",
        )

    employee_role = db.scalar(
        select(Role).where(Role.name == RoleName.EMPLOYEE.value)
    )
    if employee_role is None:
        employee_role = Role(
            name=RoleName.EMPLOYEE.value,
            description="Standard employee able to submit and track own support tickets.",
            permissions_json=[
                "tickets:create",
                "tickets:read_own",
                "tickets:comment_own",
                "chat:use_own",
            ],
        )
        db.add(employee_role)
        db.flush()

    user = User(
        email=payload.email,
        full_name=payload.full_name,
        department=payload.department,
        password_hash=hash_password(payload.password),
        role_id=employee_role.id,
        is_active=True,
        last_login_at=utc_now(),
    )
    db.add(user)
    db.flush()

    # Load relationship cleanly for serialization and audit metadata
    user.role = employee_role

    settings = get_settings()
    token = create_access_token(
        subject=user.id,
        role=RoleName.EMPLOYEE.value,
        email=user.email,
        user_id=user.id,
    )
    record_audit_event(
        db,
        event_type="auth.register",
        resource_type="user",
        action="register",
        outcome="success",
        actor=user,
        resource_id=user.id,
        ip_address=client_ip,
        details={"role": RoleName.EMPLOYEE.value, "department": user.department},
    )
    db.commit()

    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=serialize_user(user),
    )


@router.get("/me", response_model=UserOut)
def get_me(current_user: CurrentUser) -> UserOut:
    """Return the authenticated user's profile and active RBAC role."""
    return serialize_user(current_user)
