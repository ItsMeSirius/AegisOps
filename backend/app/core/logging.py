"""
Structured application logging powered by ``structlog``.

Includes a recursive sensitive-field redaction processor so secrets, passwords,
API keys, and bearer tokens are never emitted to application logs. Operational
and security audit records belong separately in the database ``audit_logs`` table.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from structlog.types import EventDict, WrappedLogger

from app.core.config import get_settings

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
        "secret",
        "secret_key",
        "jwt_secret",
        "jwt_secret_key",
        "authorization",
        "x-api-key",
        "cookie",
        "set-cookie",
        "private_key",
        "credentials",
    }
)

_SENSITIVE_KEY_SUFFIXES = (
    "_api_key",
    "_apikey",
    "_password",
    "_secret",
    "_secret_key",
    "_token",
)


def _is_sensitive_key(key: str) -> bool:
    """Return True when a log field key is sensitive and must be redacted."""
    normalized = key.strip().lower()
    if normalized in _EXACT_SENSITIVE_KEYS:
        return True
    if normalized.endswith(_SENSITIVE_KEY_SUFFIXES):
        return True
    return "password" in normalized or "authorization" in normalized or "api_key" in normalized


def _redact_value(value: Any) -> Any:
    """Recursively redact sensitive keys in nested dicts and lists."""
    if isinstance(value, dict):
        return {
            k: REDACTED_VALUE if isinstance(k, str) and _is_sensitive_key(k) else _redact_value(v)
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [_redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(_redact_value(item) for item in value)
    if isinstance(value, str) and value.lower().startswith("bearer "):
        return REDACTED_VALUE
    return value


def redact_sensitive_fields(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Structlog processor that redacts sensitive fields prior to rendering."""
    for key in list(event_dict.keys()):
        if _is_sensitive_key(key):
            event_dict[key] = REDACTED_VALUE
        else:
            event_dict[key] = _redact_value(event_dict[key])
    return event_dict


def _add_app_context(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Attach service name to structured log entries."""
    event_dict.setdefault("service", "enterprise-it-support-backend")
    return event_dict


def _drop_color_message_key(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Drop uvicorn's duplicate ``color_message`` key."""
    event_dict.pop("color_message", None)
    return event_dict


def configure_app_logging(
    level: str | None = None,
    fmt: str | None = None,
    *,
    force: bool = False,
) -> None:
    """
    Configure ``structlog`` and standard-library logging for the backend service.

    Parameters
    ----------
    level:
        Optional log level override (defaults to ``Settings.LOG_LEVEL``).
    fmt:
        ``"json"`` or ``"console"`` (defaults to ``"console"`` in development,
        ``"json"`` otherwise).
    force:
        Reconfigure even if ``structlog`` has already been initialized.
    """
    if structlog.is_configured() and not force:
        return

    settings = get_settings()
    resolved_level_name = (level or settings.LOG_LEVEL or "INFO").upper()
    log_level = getattr(logging, resolved_level_name, logging.INFO)
    resolved_fmt = (
        fmt.lower()
        if fmt is not None
        else ("console" if settings.APP_ENV == "development" else "json")
    )

    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        _add_app_context,
        _drop_color_message_key,
        redact_sensitive_fields,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]

    if resolved_fmt == "json":
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(
            colors=False,
            exception_formatter=structlog.dev.plain_traceback,
        )

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root_logger = logging.getLogger()
    root_logger.handlers.clear()
    root_logger.addHandler(handler)
    root_logger.setLevel(log_level)

    for noisy in ("urllib3", "httpcore", "httpx", "sqlalchemy.engine"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def get_logger(name: str = __name__) -> structlog.stdlib.BoundLogger:
    """Return a structured logger bound to ``name``."""
    return structlog.get_logger(name)


def bind_log_context(**kwargs: Any) -> None:
    """Bind request/workflow context fields to the current execution context."""
    structlog.contextvars.bind_contextvars(**kwargs)


def clear_log_context() -> None:
    """Clear all context fields bound via ``bind_log_context``."""
    structlog.contextvars.clear_contextvars()
