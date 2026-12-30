"""Versioned FastAPI route modules."""

from app.api.routes import (
    admin,
    approvals,
    audit,
    auth,
    chat,
    dashboard,
    health,
    tickets,
    tools,
)

__all__ = [
    "admin",
    "approvals",
    "audit",
    "auth",
    "chat",
    "dashboard",
    "health",
    "tickets",
    "tools",
]
