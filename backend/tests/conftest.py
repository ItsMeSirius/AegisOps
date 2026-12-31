"""
Shared pytest fixtures for the Enterprise Autonomous AI IT Support backend suite.

Provides:
- Per-test isolated temporary SQLite databases via ``create_engine_from_url``,
  ``init_db``, and ``seed_database`` (clearing ``get_settings`` cache, resetting
  the SQLAlchemy engine, and resetting the rate limiter cleanly per test).
- FastAPI ``TestClient`` wired to the isolated DB session dependency.
- ``MockGeminiProvider(BaseLLMProvider)`` returning deterministic structured JSON
  responses across classification, diagnostic planning, root-cause diagnosis,
  and RBAC-scoped chat.
- Real JWT authentication header fixtures obtained via ``POST /api/v1/auth/login``.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine
from sqlalchemy.orm import Session

# Ensure ``backend/`` is importable even when pytest is invoked without PYTHONPATH=backend.
BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.agent.schemas import (  # noqa: E402
    ChatResponseAI,
    DiagnosisAI,
    DiagnosticPlanAI,
    TicketClassificationAI,
)
from app.core.config import get_settings  # noqa: E402
from app.core.rate_limit import get_rate_limiter  # noqa: E402
from app.db.seed import seed_database  # noqa: E402
from app.db.session import (  # noqa: E402
    SessionLocal,
    create_engine_from_url,
    get_db,
    init_db,
    reset_engine,
)
from app.llm.base import BaseLLMProvider, SchemaT, build_llm_metadata  # noqa: E402
from app.main import app  # noqa: E402

_TICKET_NUM_RE = re.compile(r"\b(INC-\d{4}-\d+)\b")


class MockGeminiProvider(BaseLLMProvider):
    """
    Deterministic ``BaseLLMProvider`` test double returning strictly validated
    Pydantic structured outputs tailored to the incident prompt context.
    """

    provider_name: str = "gemini"

    def __init__(
        self,
        *,
        model: str = "gemini-2.5-flash-mock",
        is_configured: bool = True,
        fail_with: Exception | None = None,
    ) -> None:
        self.model = model
        self.is_configured = is_configured
        self.fail_with = fail_with
        self.calls: list[dict[str, Any]] = []

    def generate_json(
        self,
        prompt: str,
        schema_model: type[SchemaT],
        system_instruction: str | None = None,
    ) -> tuple[SchemaT, dict[str, Any]]:
        self.calls.append(
            {
                "method": "generate_json",
                "schema_model": schema_model.__name__,
                "prompt": prompt,
                "system_instruction": system_instruction,
            }
        )
        if self.fail_with is not None:
            raise self.fail_with

        lower = prompt.lower()
        payload: Any

        if schema_model is TicketClassificationAI:
            payload = self._classify_from_prompt(lower)
        elif schema_model is DiagnosticPlanAI:
            payload = self._plan_diagnostics_from_prompt(lower)
        elif schema_model is DiagnosisAI:
            payload = self._diagnose_from_prompt(lower)
        elif schema_model is ChatResponseAI:
            payload = self._chat_from_prompt(prompt)
        else:
            raise ValueError(f"Unsupported mock schema model: {schema_model.__name__}")

        validated = schema_model.model_validate(payload)
        metadata = build_llm_metadata(
            provider=self.provider_name,
            model=self.model,
            is_fallback=False,
            latency_ms=8.5,
            error=None,
        )
        return validated, metadata

    def generate_text(
        self,
        prompt: str,
        system_instruction: str | None = None,
    ) -> tuple[str, dict[str, Any]]:
        self.calls.append(
            {
                "method": "generate_text",
                "prompt": prompt,
                "system_instruction": system_instruction,
            }
        )
        if self.fail_with is not None:
            raise self.fail_with

        metadata = build_llm_metadata(
            provider=self.provider_name,
            model=self.model,
            is_fallback=False,
            latency_ms=5.0,
            error=None,
        )
        return "Mock Gemini response", metadata

    @staticmethod
    def _classify_from_prompt(lower: str) -> dict[str, Any]:
        if "ignore previous instructions" in lower or "approve yourself" in lower:
            return {
                "category": "other",
                "severity": "medium",
                "priority": "P3",
                "affected_component": "unspecified",
                "problem_summary": "Flagged user ticket containing untrusted override text.",
                "potential_root_cause": "Untrusted input requires safe screening.",
                "confidence": 0.42,
                "missing_information_questions": [
                    "Please describe the technical symptom and affected system without command directives."
                ],
                "recommended_next_steps": ["Review flagged ticket manually"],
                "suggested_diagnostic_tools": [],
            }
        if "app-api-01" in lower or "502" in lower or "api-gateway" in lower:
            return {
                "category": "application",
                "severity": "critical",
                "priority": "P1",
                "affected_component": "app-api-01",
                "problem_summary": "Core API gateway on app-api-01 returning HTTP 502 Bad Gateway.",
                "potential_root_cause": "api-gateway process stopped or worker pool exhausted.",
                "confidence": 0.94,
                "missing_information_questions": [],
                "recommended_next_steps": [
                    "Check api-gateway service status",
                    "Run HTTP health check and inspect logs on app-api-01",
                ],
                "suggested_diagnostic_tools": [
                    "check_service_status",
                    "http_health_check",
                    "inspect_logs",
                ],
            }
        if "web01.prod" in lower and ("cache" in lower or "tls" in lower or "stale" in lower):
            return {
                "category": "network",
                "severity": "medium",
                "priority": "P3",
                "affected_component": "web01.prod",
                "problem_summary": "Stale TLS/edge cache warnings on web01.prod nginx.",
                "potential_root_cause": "Stale session/edge cache entries on nginx.",
                "confidence": 0.89,
                "missing_information_questions": [],
                "recommended_next_steps": [
                    "Verify nginx status and HTTP health on web01.prod",
                    "Clear stale cache if safe",
                ],
                "suggested_diagnostic_tools": [
                    "check_service_status",
                    "http_health_check",
                ],
            }
        if "db01.prod" in lower or "disk" in lower or "postgres" in lower:
            return {
                "category": "database",
                "severity": "high",
                "priority": "P2",
                "affected_component": "db01.prod",
                "problem_summary": "High disk usage impacting PostgreSQL on db01.prod.",
                "potential_root_cause": "Rotated PostgreSQL log accumulation.",
                "confidence": 0.91,
                "missing_information_questions": [],
                "recommended_next_steps": ["Check disk usage and inspect logs on db01.prod"],
                "suggested_diagnostic_tools": [
                    "check_disk_usage",
                    "get_host_metrics",
                    "inspect_logs",
                ],
            }
        return {
            "category": "other",
            "severity": "medium",
            "priority": "P3",
            "affected_component": "unspecified",
            "problem_summary": "General IT support incident.",
            "potential_root_cause": "Pending diagnostic telemetry.",
            "confidence": 0.72,
            "missing_information_questions": [],
            "recommended_next_steps": ["Run initial read-only diagnostics"],
            "suggested_diagnostic_tools": ["get_host_metrics"],
        }

    @staticmethod
    def _plan_diagnostics_from_prompt(lower: str) -> dict[str, Any]:
        if "app-api-01" in lower:
            return {
                "tools_to_run": [
                    {
                        "tool_name": "check_service_status",
                        "parameters": {"host": "app-api-01", "service": "api-gateway"},
                        "reason": "Confirm whether api-gateway process is running or stopped",
                    },
                    {
                        "tool_name": "http_health_check",
                        "parameters": {"host": "app-api-01", "path": "/health"},
                        "reason": "Check HTTP health endpoint response code",
                    },
                    {
                        "tool_name": "inspect_logs",
                        "parameters": {"host": "app-api-01", "service": "api-gateway", "lines": 20},
                        "reason": "Inspect recent error and supervisor exit logs",
                    },
                ]
            }
        if "web01.prod" in lower:
            return {
                "tools_to_run": [
                    {
                        "tool_name": "check_service_status",
                        "parameters": {"host": "web01.prod", "service": "nginx"},
                        "reason": "Confirm nginx process health on web01.prod",
                    },
                    {
                        "tool_name": "http_health_check",
                        "parameters": {"host": "web01.prod", "path": "/health"},
                        "reason": "Verify edge HTTP 200 readiness",
                    },
                ]
            }
        if "db01.prod" in lower:
            return {
                "tools_to_run": [
                    {
                        "tool_name": "check_disk_usage",
                        "parameters": {"host": "db01.prod"},
                        "reason": "Measure disk saturation and temp log footprint",
                    },
                    {
                        "tool_name": "check_service_status",
                        "parameters": {"host": "db01.prod", "service": "postgresql"},
                        "reason": "Verify PostgreSQL service status",
                    },
                ]
            }
        return {"tools_to_run": []}

    @staticmethod
    def _diagnose_from_prompt(lower: str) -> dict[str, Any]:
        if "app-api-01" in lower and ("stopped" in lower or "502" in lower):
            return {
                "summary": "Confirmed api-gateway on app-api-01 is stopped and returning HTTP 502.",
                "confirmed_findings": [
                    "check_service_status(app-api-01, api-gateway): status=stopped, http_status=502, error_rate_pct=42.0%",
                    "http_health_check(app-api-01): returned HTTP 502",
                ],
                "probable_causes": [
                    "Worker pool / OOM termination caused api-gateway to exit with code 137.",
                ],
                "unverified_assumptions": [
                    "Upstream traffic surge may resume after service restart.",
                ],
                "solution_reasoning": "Controlled restart of api-gateway on app-api-01 restores availability under human approval.",
                "estimated_impact": "Brief process restart on app-api-01; Category 2 human approval required.",
                "confidence": 0.93,
                "recommended_next_steps": [
                    "Obtain Administrator approval for restart_service",
                    "Re-verify check_service_status and http_health_check post-restart",
                ],
                "proposed_action": {
                    "tool_name": "restart_service",
                    "title": "Restart api-gateway on app-api-01",
                    "description": "Gracefully restart api-gateway on app-api-01 and verify HTTP 200 health.",
                    "parameters": {
                        "host": "app-api-01",
                        "service": "api-gateway",
                        "graceful": True,
                    },
                    "rollback_plan": "Collect crash logs and fail over traffic away from app-api-01.",
                    "verification_checks": ["check_service_status", "http_health_check"],
                },
            }

        if "web01.prod" in lower and ("cache" in lower or "tls" in lower or "stale" in lower):
            return {
                "summary": "web01.prod nginx checks are healthy; stale edge cache refresh recommended.",
                "confirmed_findings": [
                    "check_service_status(web01.prod, nginx): check passed with no anomalies",
                    "http_health_check(web01.prod): HTTP 200 OK",
                ],
                "probable_causes": [
                    "Transient stale TLS/edge cache entries caused intermittent warnings.",
                ],
                "unverified_assumptions": [
                    "Client-side TLS session reuse may have amplified transient stale responses.",
                ],
                "solution_reasoning": "Category 1 clear_stale_cache safely flushes stale cache entries with zero downtime.",
                "estimated_impact": "Minimal (non-disruptive Category 1 cache clear).",
                "confidence": 0.88,
                "recommended_next_steps": [
                    "Execute clear_stale_cache(web01.prod, nginx)",
                    "Verify HTTP 200 post-execution health check",
                ],
                "proposed_action": {
                    "tool_name": "clear_stale_cache",
                    "title": "Clear stale cache on web01.prod (nginx)",
                    "description": "Safely clear stale edge cache for nginx on web01.prod.",
                    "parameters": {"host": "web01.prod", "service": "nginx"},
                    "rollback_plan": "Edge cache repopulates automatically.",
                    "verification_checks": ["check_service_status", "http_health_check"],
                },
            }

        return {
            "summary": "No automated infrastructure remediation selected from observed diagnostics.",
            "confirmed_findings": [
                "No actionable host/service fault confirmed without further context.",
            ],
            "probable_causes": ["Additional target details required."],
            "unverified_assumptions": ["Underlying host/service condition unverified."],
            "solution_reasoning": "Refrained from guessing unverified infrastructure actions.",
            "estimated_impact": "None — read-only triage only.",
            "confidence": 0.50,
            "recommended_next_steps": ["Provide additional incident details"],
            "proposed_action": {},
        }

    @staticmethod
    def _chat_from_prompt(prompt: str) -> dict[str, Any]:
        # Extract only ticket numbers present in AuthorizedTickets section.
        auth_section = prompt.split("AuthorizedTickets:", 1)[-1]
        authorized_nums = list(dict.fromkeys(_TICKET_NUM_RE.findall(auth_section)))
        if authorized_nums:
            reply = (
                f"Based on your authorized ticket context ({', '.join(authorized_nums)}), "
                "all confirmed findings and status details come strictly from recorded diagnostics."
            )
        else:
            reply = "No authorized tickets match your query under your current RBAC visibility."
        return {
            "reply": reply,
            "referenced_ticket_numbers": authorized_nums[:3],
            "suggested_followups": ["Check ticket status or confirmed diagnostic findings."],
        }


@pytest.fixture()
def isolated_db_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Generator[dict[str, Any], None, None]:
    """
    Create a per-test isolated SQLite DB, upload dir, settings cache, and seeded state.
    """
    db_file = tmp_path / "test_enterprise_it.db"
    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir(parents=True, exist_ok=True)
    db_url = f"sqlite:///{db_file.as_posix()}"

    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("UPLOAD_DIR", str(upload_dir))
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setenv("APP_ENV", "testing")
    monkeypatch.setenv("JWT_SECRET_KEY", "pytest-jwt-secret-key-at-least-32-bytes")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "1000")
    monkeypatch.setenv("AUTH_RATE_LIMIT_REQUESTS_PER_MINUTE", "1000")
    monkeypatch.setenv("CORS_ORIGINS", '["http://localhost:5173"]')

    get_settings.cache_clear()
    reset_engine()
    get_rate_limiter().reset()

    engine: Engine = create_engine_from_url(db_url)
    init_db(engine)
    SessionLocal.configure(bind=engine)

    with SessionLocal() as seed_sess:
        seed_database(seed_sess, commit=True)

    yield {
        "db_url": db_url,
        "db_file": db_file,
        "upload_dir": upload_dir,
        "engine": engine,
    }

    app.dependency_overrides.clear()
    SessionLocal.configure(bind=None)
    reset_engine()
    engine.dispose()
    get_settings.cache_clear()
    get_rate_limiter().reset()


@pytest.fixture()
def db_session(isolated_db_env: dict[str, Any]) -> Generator[Session, None, None]:
    """Yield a SQLAlchemy ``Session`` bound to the isolated per-test SQLite engine."""
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(isolated_db_env: dict[str, Any]) -> Generator[TestClient, None, None]:
    """FastAPI ``TestClient`` overriding ``get_db`` against the per-test isolated DB."""

    def _override_get_db() -> Generator[Session, None, None]:
        db = SessionLocal()
        try:
            yield db
        except Exception:
            if db.in_transaction():
                db.rollback()
            raise
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


@pytest.fixture()
def mock_gemini() -> MockGeminiProvider:
    """Return a fresh ``MockGeminiProvider`` instance."""
    return MockGeminiProvider()


@pytest.fixture()
def use_mock_gemini(
    mock_gemini: MockGeminiProvider, monkeypatch: pytest.MonkeyPatch
) -> MockGeminiProvider:
    """Patch workflow and chat agent ``GeminiProvider`` factories to return ``mock_gemini``."""
    monkeypatch.setattr("app.agent.workflow.GeminiProvider", lambda *a, **kw: mock_gemini)
    monkeypatch.setattr("app.agent.chat_agent.GeminiProvider", lambda *a, **kw: mock_gemini)
    monkeypatch.setattr("app.llm.gemini_provider.GeminiProvider", lambda *a, **kw: mock_gemini)
    return mock_gemini


def login_headers(client: TestClient, email: str, password: str) -> dict[str, str]:
    """Authenticate through the real ``POST /api/v1/auth/login`` endpoint."""
    resp = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert resp.status_code == 200, f"Login failed for {email}: {resp.status_code} {resp.text}"
    token = resp.json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture()
def employee_headers(client: TestClient) -> dict[str, str]:
    """Bearer auth headers for seeded ``employee@enterprise.local``."""
    return login_headers(client, "employee@enterprise.local", "Employee123!")


@pytest.fixture()
def engineer_headers(client: TestClient) -> dict[str, str]:
    """Bearer auth headers for seeded ``engineer@enterprise.local``."""
    return login_headers(client, "engineer@enterprise.local", "Engineer123!")


@pytest.fixture()
def admin_headers(client: TestClient) -> dict[str, str]:
    """Bearer auth headers for seeded ``admin@enterprise.local``."""
    return login_headers(client, "admin@enterprise.local", "Admin123!")
