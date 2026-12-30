"""
Strict Pydantic v2 input schemas for all allowlisted diagnostic and remediation tools.

Every input schema sets ``extra="forbid"`` and explicitly rejects shell
metacharacters, SQL injection sequences, and path traversal tokens (``..``).
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

HOSTNAME_RE = re.compile(r"^[a-zA-Z0-9._-]{1,64}$")
SERVICE_NAME_RE = re.compile(r"^[a-zA-Z0-9_-]{1,64}$")
ACCOUNT_ID_RE = re.compile(r"^[a-zA-Z0-9._@-]{1,128}$")
HTTP_PATH_RE = re.compile(r"^/[a-zA-Z0-9._/?=&%-]{0,127}$")
LOG_PATH_RE = re.compile(r"^/var/log(?:/[a-zA-Z0-9._-]+){0,4}$")

SHELL_METACHAR_RE = re.compile(r"[;|&$`><\n\r\x00]")
SQL_PATTERN_RE = re.compile(
    r"(?:;\s*(?:drop|delete|truncate|alter|insert|update|select|union)\b"
    r"|\b(?:drop|truncate)\s+(?:table|database)\b"
    r"|\bunion\s+(?:all\s+)?select\b"
    r"|--\s*sql\b|/\*|\*/|'\s*(?:or|and)\s+)",
    re.IGNORECASE,
)
IDENTIFIER_SQL_COMMENT_RE = re.compile(r"--")

ALLOWLISTED_CONFIG_PARAMETERS = frozenset({"max_connections", "pool_size", "timeout_ms"})


def _reject_unsafe_tokens(value: str, field_name: str, *, strict_identifier: bool = True) -> str:
    """Reject shell metacharacters, path traversal, and SQL injection patterns."""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be a string.")
    if SHELL_METACHAR_RE.search(value):
        raise ValueError(f"{field_name} contains disallowed shell metacharacters.")
    if ".." in value:
        raise ValueError(f"{field_name} must not contain path traversal ('..').")
    if SQL_PATTERN_RE.search(value):
        raise ValueError(f"{field_name} contains disallowed SQL syntax.")
    if strict_identifier and IDENTIFIER_SQL_COMMENT_RE.search(value):
        raise ValueError(f"{field_name} contains disallowed SQL comment sequence ('--').")
    return value


def _validate_hostname(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("host must be a string.")
    cleaned = _reject_unsafe_tokens(value.strip(), "host", strict_identifier=True)
    if cleaned.startswith("-") or not HOSTNAME_RE.match(cleaned):
        raise ValueError("host must match ^[a-zA-Z0-9._-]{1,64}$ without leading '-'.")
    return cleaned


def _validate_service(value: Any, *, allow_empty: bool = False) -> str:
    if value is None and allow_empty:
        return ""
    if not isinstance(value, str):
        raise ValueError("service must be a string.")
    cleaned = value.strip()
    if cleaned == "" and allow_empty:
        return ""
    _reject_unsafe_tokens(cleaned, "service", strict_identifier=True)
    if cleaned.startswith("-") or not SERVICE_NAME_RE.match(cleaned):
        raise ValueError("service must match ^[a-zA-Z0-9_-]{1,64}$ without leading '-'.")
    return cleaned


def _validate_username(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("username must be a string.")
    cleaned = _reject_unsafe_tokens(value.strip(), "username", strict_identifier=True)
    if cleaned.startswith("-") or not ACCOUNT_ID_RE.match(cleaned):
        raise ValueError("username must match ^[a-zA-Z0-9._@-]{1,128}$ without leading '-'.")
    return cleaned


def _validate_strict_int(value: Any, field_name: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be an integer, not boolean.")
    if isinstance(value, str):
        _reject_unsafe_tokens(value, field_name, strict_identifier=True)
        if not value.strip().lstrip("+-").isdigit():
            raise ValueError(f"{field_name} must be an integer.")
        parsed = int(value.strip())
    elif isinstance(value, int):
        parsed = value
    else:
        raise ValueError(f"{field_name} must be an integer.")
    if parsed < minimum or parsed > maximum:
        raise ValueError(f"{field_name} must be between {minimum} and {maximum}.")
    return parsed


class StrictToolInput(BaseModel):
    """Base schema enforcing strict field allowlisting and zero extra keys."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class HostInput(StrictToolInput):
    """Input schema for host-scoped diagnostic tools."""

    host: str

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)


class CheckPortInput(StrictToolInput):
    """Input schema for ``check_port``."""

    host: str
    port: int

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("port", mode="before")
    @classmethod
    def _check_port(cls, value: Any) -> int:
        return _validate_strict_int(value, "port", 1, 65535)


class HttpHealthCheckInput(StrictToolInput):
    """Input schema for ``http_health_check``."""

    host: str
    path: str = "/health"

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("path", mode="before")
    @classmethod
    def _check_path(cls, value: Any) -> str:
        if value is None:
            return "/health"
        if not isinstance(value, str):
            raise ValueError("path must be a string.")
        cleaned = _reject_unsafe_tokens(value.strip(), "path", strict_identifier=True)
        if not HTTP_PATH_RE.match(cleaned):
            raise ValueError("path must be a valid HTTP path starting with '/'.")
        return cleaned


class HostServiceInput(StrictToolInput):
    """Input schema for tools targeting a specific host and service."""

    host: str
    service: str

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("service", mode="before")
    @classmethod
    def _check_service(cls, value: Any) -> str:
        return _validate_service(value, allow_empty=False)


class OptionalHostServiceInput(StrictToolInput):
    """Input schema for tools targeting a host with an optional service filter."""

    host: str
    service: str = ""

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("service", mode="before")
    @classmethod
    def _check_service(cls, value: Any) -> str:
        return _validate_service(value, allow_empty=True)


class InspectLogsInput(StrictToolInput):
    """Input schema for ``inspect_logs``."""

    host: str
    service: str = ""
    lines: int = 20

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("service", mode="before")
    @classmethod
    def _check_service(cls, value: Any) -> str:
        return _validate_service(value, allow_empty=True)

    @field_validator("lines", mode="before")
    @classmethod
    def _check_lines(cls, value: Any) -> int:
        if value is None:
            return 20
        return _validate_strict_int(value, "lines", 1, 200)


class UsernameInput(StrictToolInput):
    """Input schema for directory account diagnostic and remediation tools."""

    username: str

    @field_validator("username", mode="before")
    @classmethod
    def _check_username(cls, value: Any) -> str:
        return _validate_username(value)


class RestartServiceInput(StrictToolInput):
    """Input schema for ``restart_service``."""

    host: str
    service: str
    graceful: bool = True

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("service", mode="before")
    @classmethod
    def _check_service(cls, value: Any) -> str:
        return _validate_service(value, allow_empty=False)

    @field_validator("graceful", mode="before")
    @classmethod
    def _check_graceful(cls, value: Any) -> bool:
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            lowered = value.strip().lower()
            if lowered in ("true", "1", "yes"):
                return True
            if lowered in ("false", "0", "no"):
                return False
        raise ValueError("graceful must be a boolean.")


class ClearTempLogsInput(StrictToolInput):
    """Input schema for ``clear_temp_logs``."""

    host: str
    path: str = "/var/log"

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("path", mode="before")
    @classmethod
    def _check_path(cls, value: Any) -> str:
        if value is None:
            return "/var/log"
        if not isinstance(value, str):
            raise ValueError("path must be a string.")
        cleaned = _reject_unsafe_tokens(value.strip(), "path", strict_identifier=True)
        if not LOG_PATH_RE.match(cleaned):
            raise ValueError("path must be an allowlisted log directory under '/var/log'.")
        return cleaned


class QuarantineHostInput(StrictToolInput):
    """Input schema for ``quarantine_host``."""

    host: str
    reason: str = Field(..., min_length=3, max_length=256)

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("reason", mode="before")
    @classmethod
    def _check_reason(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("reason must be a string.")
        cleaned = _reject_unsafe_tokens(value.strip(), "reason", strict_identifier=False)
        if len(cleaned) < 3 or len(cleaned) > 256:
            raise ValueError("reason must be between 3 and 256 characters.")
        return cleaned


class ApplyConfigPatchInput(StrictToolInput):
    """Input schema for ``apply_config_patch`` allowing only safe config keys."""

    host: str
    parameter: Literal["max_connections", "pool_size", "timeout_ms"]
    value: int

    @field_validator("host", mode="before")
    @classmethod
    def _check_host(cls, value: Any) -> str:
        return _validate_hostname(value)

    @field_validator("parameter", mode="before")
    @classmethod
    def _check_parameter(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("parameter must be a string.")
        cleaned = _reject_unsafe_tokens(value.strip(), "parameter", strict_identifier=True)
        if cleaned not in ALLOWLISTED_CONFIG_PARAMETERS:
            allowed = ", ".join(sorted(ALLOWLISTED_CONFIG_PARAMETERS))
            raise ValueError(f"parameter '{cleaned}' is not allowlisted. Allowed: {allowed}.")
        return cleaned

    @field_validator("value", mode="before")
    @classmethod
    def _check_value(cls, value: Any) -> int:
        return _validate_strict_int(value, "value", 1, 300_000)


__all__ = [
    "ACCOUNT_ID_RE",
    "ALLOWLISTED_CONFIG_PARAMETERS",
    "ApplyConfigPatchInput",
    "CheckPortInput",
    "ClearTempLogsInput",
    "HOSTNAME_RE",
    "HostInput",
    "HostServiceInput",
    "HttpHealthCheckInput",
    "InspectLogsInput",
    "OptionalHostServiceInput",
    "QuarantineHostInput",
    "RestartServiceInput",
    "SERVICE_NAME_RE",
    "StrictToolInput",
    "UsernameInput",
]
