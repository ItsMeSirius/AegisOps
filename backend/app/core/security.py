"""
Security primitives for password hashing, JWT tokens, RBAC role names, and
cryptographic parameter-binding hashes for human-in-the-loop approvals.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from enum import StrEnum
from typing import Any

import bcrypt
import jwt

from app.core.config import get_settings


class RoleName(StrEnum):
    """Canonical enterprise RBAC role identifiers."""

    EMPLOYEE = "employee"
    ENGINEER = "it_support_engineer"
    ADMINISTRATOR = "administrator"


class TokenValidationError(jwt.InvalidTokenError, ValueError):
    """Raised when a JWT access token is malformed, expired, or missing required claims."""


def hash_password(plain: str) -> str:
    """
    Hash a plaintext password using ``bcrypt`` with an automatic per-password salt.

    Raises ``ValueError`` for empty passwords or passwords exceeding bcrypt's 72-byte limit.
    """
    if not plain:
        raise ValueError("Password must not be empty.")
    secret_bytes = plain.encode("utf-8")
    if len(secret_bytes) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes.")
    hashed = bcrypt.hashpw(secret_bytes, bcrypt.gensalt())
    return hashed.decode("utf-8")


def verify_password(plain: str, hashed: str) -> bool:
    """
    Verify a plaintext password against a stored ``bcrypt`` hash.

    Returns ``False`` cleanly on empty, over-length, or malformed inputs.
    """
    if not plain or not hashed:
        return False
    secret_bytes = plain.encode("utf-8")
    if len(secret_bytes) > 72:
        return False
    try:
        return bcrypt.checkpw(secret_bytes, hashed.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    subject: str,
    role: str,
    email: str,
    user_id: str,
    expires_minutes: int | None = None,
) -> str:
    """
    Create a signed JWT access token embedding identity and RBAC role claims.
    """
    settings = get_settings()
    ttl_minutes = (
        expires_minutes if expires_minutes is not None else settings.ACCESS_TOKEN_EXPIRE_MINUTES
    )
    now = datetime.now(timezone.utc)
    expires_at = now + timedelta(minutes=ttl_minutes)
    payload: dict[str, Any] = {
        "sub": str(subject),
        "role": str(role),
        "email": str(email),
        "user_id": str(user_id),
        "iat": int(now.timestamp()),
        "exp": int(expires_at.timestamp()),
        "jti": str(uuid.uuid4()),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_access_token(token: str) -> dict[str, Any]:
    """
    Verify and decode a JWT access token, returning its validated claims dictionary.

    Raises ``TokenValidationError`` if the signature, expiry, or required claims are invalid.
    """
    if not token or not token.strip():
        raise TokenValidationError("Access token is empty.")
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": ["sub", "role", "email", "user_id", "exp"]},
        )
    except jwt.PyJWTError as exc:
        raise TokenValidationError(f"Invalid or expired access token: {exc}") from exc

    if not isinstance(payload, dict) or not payload.get("sub") or not payload.get("user_id"):
        raise TokenValidationError("Access token is missing required identity claims.")
    return payload


def canonical_action_hash(
    ticket_id: str,
    tool_name: str,
    parameters: dict[str, Any],
) -> str:
    """
    Compute a deterministic SHA-256 hex digest binding an approval to the exact
    ticket ID, remediation tool name, and canonicalized JSON parameters.
    """
    canonical_payload = {
        "ticket_id": str(ticket_id),
        "tool_name": str(tool_name),
        "parameters": parameters if parameters is not None else {},
    }
    serialized = json.dumps(
        canonical_payload,
        sort_keys=True,
        separators=(",", ":"),
        default=str,
    )
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


def verify_action_hash(
    ticket_id: str,
    tool_name: str,
    parameters: dict[str, Any],
    expected_hash: str,
) -> bool:
    """Constant-time verification that an action+parameters hash matches ``expected_hash``."""
    if not expected_hash:
        return False
    actual_hash = canonical_action_hash(ticket_id, tool_name, parameters)
    return hmac.compare_digest(actual_hash, expected_hash)


def generate_approval_nonce() -> str:
    """Generate a cryptographically random single-use nonce for approval replay protection."""
    return secrets.token_hex(24)
