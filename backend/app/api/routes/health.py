"""Health check routes at ``GET /health`` and ``GET /api/v1/health``."""

from __future__ import annotations

import redis
from fastapi import APIRouter, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import get_logger
from app.db.session import get_db
from app.schemas.api import HealthOut

logger = get_logger(__name__)

root_router = APIRouter(tags=["health"])
api_router = APIRouter(prefix="/api/v1", tags=["health"])


def _check_database(db: Session) -> str:
    try:
        db.execute(text("SELECT 1"))
        return "ok"
    except Exception as exc:
        logger.warning("health_check_db_failed", error=str(exc))
        return "error"


def _check_redis(redis_url: str) -> str:
    try:
        client = redis.Redis.from_url(
            redis_url,
            socket_connect_timeout=0.5,
            socket_timeout=0.5,
        )
        if client.ping():
            return "ok"
        return "unavailable"
    except Exception:
        return "unavailable"


def _build_health_response(db: Session) -> HealthOut | JSONResponse:
    settings = get_settings()
    db_status = _check_database(db)
    redis_status = _check_redis(settings.REDIS_URL)
    overall_status = "ok" if db_status == "ok" else "degraded"

    payload = HealthOut(
        status=overall_status,
        database=db_status,
        redis=redis_status,
        gemini_configured=bool(settings.GEMINI_API_KEY and settings.GEMINI_API_KEY.strip()),
        environment=settings.APP_ENV,
    )
    if db_status != "ok":
        return JSONResponse(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            content=payload.model_dump(),
        )
    return payload


@root_router.get("/health", response_model=HealthOut, summary="Service health probe")
def health_root(db: Session = Depends(get_db)) -> HealthOut | JSONResponse:
    """Return DB, optional Redis, and Gemini configuration readiness without exposing secrets."""
    return _build_health_response(db)


@api_router.get("/health", response_model=HealthOut, summary="Versioned service health probe")
def health_v1(db: Session = Depends(get_db)) -> HealthOut | JSONResponse:
    """Return DB, optional Redis, and Gemini configuration readiness without exposing secrets."""
    return _build_health_response(db)
