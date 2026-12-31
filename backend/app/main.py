"""
FastAPI application entrypoint for the Enterprise Autonomous AI IT Support &
Incident Management System.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError, OperationalError

from app.api.deps import get_client_ip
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
from app.core.config import get_settings
from app.core.logging import (
    bind_log_context,
    clear_log_context,
    configure_app_logging,
    get_logger,
)
from app.db.seed import seed_database
from app.db.session import SessionLocal, init_db

logger = get_logger(__name__)


def _bootstrap_database_and_seed() -> None:
    """
    Initialize ORM tables (when absent) and idempotently seed roles, demo
    accounts, default policy, simulated infra state, and sample tickets.

    Designed to tolerate concurrent worker startup cleanly.
    """
    try:
        init_db()
    except OperationalError as exc:
        logger.warning("startup_init_db_race_ignored", error=str(exc))

    for attempt in range(2):
        db = SessionLocal()
        try:
            summary = seed_database(db, commit=True)
            logger.info("startup_seed_ready", **summary)
            return
        except IntegrityError as exc:
            db.rollback()
            logger.warning(
                "startup_seed_concurrent_conflict",
                attempt=attempt + 1,
                error=str(exc),
            )
        finally:
            db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Configure logging, validate prod safety, upload directory, DB schema, and defaults."""
    configure_app_logging()
    settings = get_settings()
    settings.validate_production_security()
    Path(settings.UPLOAD_DIR).mkdir(parents=True, exist_ok=True)
    _bootstrap_database_and_seed()
    yield


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application instance."""
    settings = get_settings()
    application = FastAPI(
        title=settings.APP_NAME,
        version="1.0.0",
        description=(
            "Enterprise Autonomous AI IT Support & Incident Management System "
            "powered by LangGraph, Google Gemini, Policy Governance, and RBAC."
        ),
        debug=False if settings.is_production else settings.DEBUG,
        docs_url=None if settings.is_production else "/docs",
        redoc_url=None if settings.is_production else "/redoc",
        openapi_url=None if settings.is_production else "/openapi.json",
        lifespan=lifespan,
    )

    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.CORS_ORIGINS,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Request-ID"],
    )

    @application.middleware("http")
    async def structured_request_logging(request: Request, call_next):
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        client_ip = get_client_ip(request)
        bind_log_context(
            request_id=request_id,
            method=request.method,
            path=request.url.path,
            client_ip=client_ip,
        )
        started = time.perf_counter()
        try:
            response = await call_next(request)
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            response.headers["X-Request-ID"] = request_id
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = (
                "camera=(), microphone=(), geolocation=()"
            )
            if settings.is_production:
                response.headers["Strict-Transport-Security"] = (
                    "max-age=31536000; includeSubDomains"
                )
            logger.info(
                "http_request_completed",
                status_code=response.status_code,
                duration_ms=duration_ms,
            )
            return response
        except Exception as exc:
            duration_ms = round((time.perf_counter() - started) * 1000.0, 2)
            logger.error(
                "http_request_unhandled_exception",
                duration_ms=duration_ms,
                error_type=type(exc).__name__,
            )
            raise
        finally:
            clear_log_context()

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        _request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        sanitized_errors = []
        for err in exc.errors():
            sanitized_errors.append(
                {
                    "loc": [str(part) for part in err.get("loc", ())],
                    "msg": str(err.get("msg", "Invalid input")),
                    "type": str(err.get("type", "value_error")),
                }
            )
        return JSONResponse(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            content={"detail": sanitized_errors},
        )

    @application.exception_handler(Exception)
    async def global_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        logger.error(
            "unhandled_application_error",
            path=request.url.path,
            method=request.method,
            error_type=type(exc).__name__,
        )
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "An internal server error occurred. Please try again later."
            },
        )

    # Register health + v1 API routers
    application.include_router(health.root_router)
    application.include_router(health.api_router)
    application.include_router(auth.router)
    application.include_router(tickets.router)
    application.include_router(approvals.router)
    application.include_router(dashboard.router)
    application.include_router(audit.router)
    application.include_router(tools.router)
    application.include_router(chat.router)
    application.include_router(admin.router)

    return application


app = create_app()
