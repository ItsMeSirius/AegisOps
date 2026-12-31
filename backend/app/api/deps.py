"""
FastAPI dependencies for JWT authentication, RBAC role enforcement, client IP
extraction, and rate limiting.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.core.config import get_settings
from app.core.rate_limit import get_rate_limiter
from app.core.security import RoleName, TokenValidationError, decode_access_token
from app.db.models import User
from app.db.session import get_db

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login", auto_error=False)


def get_client_ip(request: Request) -> str:
    """
    Extract the client's IP address cleanly from proxy headers or socket info.
    """
    forwarded_for = request.headers.get("x-forwarded-for")
    if forwarded_for:
        first_hop = forwarded_for.split(",")[0].strip()
        if first_hop:
            return first_hop
    real_ip = request.headers.get("x-real-ip")
    if real_ip and real_ip.strip():
        return real_ip.strip()
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def rate_limit_dependency(request: Request) -> None:
    """
    Enforce configurable per-client fixed-window rate limiting via Redis with
    automatic in-memory fallback.
    """
    settings = get_settings()
    client_ip = get_client_ip(request)
    rate_key = f"api:{client_ip}"
    allowed, _remaining, reset_seconds = get_rate_limiter().check(
        rate_key,
        limit=settings.RATE_LIMIT_REQUESTS_PER_MINUTE,
        window_seconds=60,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please try again shortly.",
            headers={"Retry-After": str(reset_seconds)},
        )


def auth_rate_limit_dependency(request: Request) -> None:
    """
    Enforce a stricter per-client rate limit on credential endpoints
    (``/login`` and ``/register``) to slow down brute-force and bot spam.
    """
    settings = get_settings()
    client_ip = get_client_ip(request)
    rate_key = f"auth:{request.url.path}:{client_ip}"
    allowed, _remaining, reset_seconds = get_rate_limiter().check(
        rate_key,
        limit=settings.AUTH_RATE_LIMIT_REQUESTS_PER_MINUTE,
        window_seconds=60,
    )
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many authentication attempts. Please wait a moment and try again.",
            headers={"Retry-After": str(reset_seconds)},
        )


def get_current_user(
    token: Annotated[str | None, Depends(oauth2_scheme)],
    db: Session = Depends(get_db),
) -> User:
    """
    Validate the Bearer JWT and return the active ``User`` record from the DB.

    Always loads ``User.role`` eagerly and verifies ``is_active`` against the
    authoritative database record rather than trusting token claims alone.
    """
    auth_error = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid or expired authentication credentials.",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if not token:
        raise auth_error

    try:
        payload = decode_access_token(token)
    except TokenValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired authentication credentials.",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id = str(payload.get("user_id") or "")
    if not user_id:
        raise auth_error

    user = db.scalar(
        select(User).options(joinedload(User.role)).where(User.id == user_id)
    )
    if user is None or not user.is_active or user.role is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or no longer exists.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*allowed_roles: str | RoleName) -> Callable[[User], User]:
    """
    Dependency factory verifying that ``current_user`` holds one of
    ``allowed_roles``, raising HTTP ``403 Forbidden`` otherwise.
    """
    normalized_allowed = {
        role.value if isinstance(role, RoleName) else str(role)
        for role in allowed_roles
    }

    def _role_guard(current_user: CurrentUser) -> User:
        user_role = current_user.role_name
        if not user_role or user_role not in normalized_allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You do not have permission to perform this action.",
            )
        return current_user

    return _role_guard
