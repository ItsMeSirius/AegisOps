"""
Database-backed operational and security audit logging service.

All sensitive credential fields (passwords, tokens, API keys, secrets,
authorization headers) are recursively scrubbed before persisting to
``audit_logs.details_json``.
"""

from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditLog, Role, User

REDACTED_VALUE = "[REDACTED]"

_EXACT_SENSITIVE_KEYS = frozenset(
    {
        "api_key",
        "apikey",
        "gemini_api_key",
        "password",
        "hashed_password",
        "password_hash",
        "passwd",
        "token",
        "access_token",
        "refresh_token",
        "id_token",
        "auth_token",
        "session_token",
        "csrf_token",
        "jwt",
        "jwt_token",
        "secret",
        "secret_key",
        "jwt_secret",
        "jwt_secret_key",
        "client_secret",
        "private_key",
        "authorization",
        "x-api-key",
        "x_api_key",
        "cookie",
        "set-cookie",
        "credentials",
        "bearer",
    }
)

_SENSITIVE_KEY_SUFFIXES = (
    "_api_key",
    "_apikey",
    "_password",
    "_passwd",
    "_secret",
    "_secret_key",
    "_token",
    "_jwt",
)

_SENSITIVE_KEY_PREFIXES = (
    "password_",
    "secret_",
    "token_",
    "api_key_",
    "apikey_",
)

_API_KEY_VALUE_PATTERN = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b")
_BEARER_VALUE_PATTERN = re.compile(r"^\s*bearer\s+\S+", re.IGNORECASE)
_JWT_VALUE_PATTERN = re.compile(r"^[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}$")


def _is_sensitive_key(key: str) -> bool:
    """Return True when a dictionary key represents a credential, token, or secret."""
    normalized = key.strip().lower()
    if normalized in _EXACT_SENSITIVE_KEYS:
        return True
    if normalized.endswith(_SENSITIVE_KEY_SUFFIXES) or normalized.startswith(
        _SENSITIVE_KEY_PREFIXES
    ):
        return True
    return (
        "password" in normalized
        or "passwd" in normalized
        or "authorization" in normalized
        or "api_key" in normalized
        or "apikey" in normalized
        or "secret" in normalized
    )


def _sanitize_string(value: str) -> str:
    """Redact bearer headers, raw JWT strings, and Google API keys in text values."""
    if _BEARER_VALUE_PATTERN.match(value) or _JWT_VALUE_PATTERN.match(value.strip()):
        return REDACTED_VALUE
    if _API_KEY_VALUE_PATTERN.search(value):
        return _API_KEY_VALUE_PATTERN.sub(REDACTED_VALUE, value)
    return value


def sanitize_audit_details(value: Any) -> Any:
    """
    Recursively sanitize audit details so secrets are never written to ``audit_logs``
    and values remain strictly JSON-serializable.
    """
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, str):
        return _sanitize_string(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, BaseModel):
        return sanitize_audit_details(value.model_dump())
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for k, v in value.items():
            key_str = str(k)
            if _is_sensitive_key(key_str):
                sanitized[key_str] = REDACTED_VALUE
            else:
                sanitized[key_str] = sanitize_audit_details(v)
        return sanitized
    if isinstance(value, (list, tuple, set)):
        return [sanitize_audit_details(item) for item in value]
    return _sanitize_string(str(value))


def _resolve_actor_metadata(
    db: Session, actor: User | None
) -> tuple[str | None, str | None, str | None]:
    """Safely extract ``(actor_id, actor_email, actor_role)`` from an optional ``User``."""
    if actor is None:
        return None, None, None
    actor_id = getattr(actor, "id", None)
    actor_email = getattr(actor, "email", None)
    actor_role = getattr(actor, "role_name", None)
    if actor_role is None and getattr(actor, "role_id", None):
        actor_role = db.scalar(select(Role.name).where(Role.id == actor.role_id))
    return (
        str(actor_id) if actor_id is not None else None,
        str(actor_email) if actor_email is not None else None,
        str(actor_role) if actor_role is not None else None,
    )


def record_audit_event(
    db: Session,
    *,
    event_type: str,
    resource_type: str,
    action: str,
    outcome: str = "success",
    actor: User | None = None,
    resource_id: str | None = None,
    ticket_id: str | None = None,
    ip_address: str | None = None,
    details: dict[str, Any] | None = None,
) -> AuditLog:
    """
    Append an immutable audit log record to the database session and flush it.

    Automatically redacts passwords, tokens, API keys, and secrets from ``details``.
    Uses ``db.flush()`` so the caller controls the enclosing transaction boundary.
    """
    actor_id, actor_email, actor_role = _resolve_actor_metadata(db, actor)
    sanitized_details = sanitize_audit_details(details or {})
    if not isinstance(sanitized_details, dict):
        sanitized_details = {"value": sanitized_details}

    entry = AuditLog(
        event_type=str(event_type)[:128],
        actor_id=actor_id,
        actor_email=actor_email,
        actor_role=actor_role,
        resource_type=str(resource_type)[:64],
        resource_id=str(resource_id)[:64] if resource_id is not None else None,
        ticket_id=str(ticket_id)[:36] if ticket_id is not None else None,
        action=str(action)[:64],
        outcome=str(outcome)[:32],
        ip_address=str(ip_address)[:64] if ip_address is not None else None,
        details_json=sanitized_details,
    )
    db.add(entry)
    db.flush()
    return entry


__all__ = ["REDACTED_VALUE", "record_audit_event", "sanitize_audit_details"]
