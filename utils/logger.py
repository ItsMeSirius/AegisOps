"""
utils/logger.py
Structured logging setup using structlog.

Usage::

    from utils.logger import get_logger
    logger = get_logger(__name__)
    logger.info("task_started", task_id="abc123", priority="high")
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from structlog.types import EventDict, WrappedLogger


# ---------------------------------------------------------------------------
# Custom processors
# ---------------------------------------------------------------------------

def _add_app_context(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Inject static application context into every log record."""
    event_dict.setdefault("app", "enterprise-it-agent")
    return event_dict


def _drop_color_message_key(
    logger: WrappedLogger,
    method_name: str,
    event_dict: EventDict,
) -> EventDict:
    """Remove the 'color_message' key added by uvicorn / rich handlers."""
    event_dict.pop("color_message", None)
    return event_dict


# ---------------------------------------------------------------------------
# Initialiser
# ---------------------------------------------------------------------------

def configure_logging(
    level: str = "INFO",
    fmt: str = "console",
    *,
    force: bool = False,
) -> None:
    """
    Configure structlog and stdlib logging globally.

    Parameters
    ----------
    level:
        Logging level string, e.g. ``"DEBUG"``, ``"INFO"``.
    fmt:
        Output format: ``"json"`` for production, ``"console"`` for development.
    force:
        Re-configure even if already initialised.
    """
    if structlog.is_configured() and not force:
        return

    log_level = getattr(logging, level.upper(), logging.INFO)

    # Shared processors applied to every log record
    shared_processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        _add_app_context,
        _drop_color_message_key,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
    ]

    if fmt == "json":
        # Production: machine-readable JSON
        renderer: Any = structlog.processors.JSONRenderer()
    else:
        # Development: coloured, human-readable console output
        renderer = structlog.dev.ConsoleRenderer(colors=True, exception_formatter=structlog.dev.plain_traceback)

    structlog.configure(
        processors=[
            *shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        cache_logger_on_first_use=True,
    )

    # Wire structlog into stdlib so third-party libraries also go through it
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

    # Quiet noisy libraries
    for noisy in ("urllib3", "httpcore", "httpx", "paramiko"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Public factory
# ---------------------------------------------------------------------------

def get_logger(name: str = __name__) -> structlog.BoundLogger:
    """
    Return a structlog bound logger for *name*.

    Call ``configure_logging()`` once at application startup before using
    this factory.  If it has not been called, structlog falls back to its
    default (console) configuration.
    """
    return structlog.get_logger(name)


# ---------------------------------------------------------------------------
# Context helpers
# ---------------------------------------------------------------------------

def bind_context(**kwargs: Any) -> None:
    """
    Bind key-value pairs to the current async/thread context.
    All subsequent log calls in this context will include these values.

    Example::

        bind_context(task_id="abc", agent="incident-responder")
    """
    structlog.contextvars.bind_contextvars(**kwargs)


def clear_context() -> None:
    """Clear all context variables bound via :func:`bind_context`."""
    structlog.contextvars.clear_contextvars()
