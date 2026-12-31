"""
Security hardening regression tests: strict auth rate limiting, security headers,
production config safety guards, and disabled OpenAPI docs in production.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.core.config import INSECURE_DEFAULT_JWT_SECRET, Settings, get_settings
from app.core.rate_limit import get_rate_limiter
from app.main import create_app


def test_login_and_register_strict_rate_limiting(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Credential endpoints enforce a tighter per-IP rate limit independent of general API traffic."""
    monkeypatch.setenv("AUTH_RATE_LIMIT_REQUESTS_PER_MINUTE", "3")
    monkeypatch.setenv("RATE_LIMIT_REQUESTS_PER_MINUTE", "1000")
    get_settings.cache_clear()
    get_rate_limiter().reset()

    for _ in range(3):
        resp = client.post(
            "/api/v1/auth/login",
            json={"email": "employee@enterprise.local", "password": "wrong-password"},
        )
        assert resp.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "employee@enterprise.local", "password": "wrong-password"},
    )
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    # Separate bucket allows register up to its own limit, then blocks with 429
    for i in range(3):
        resp = client.post(
            "/api/v1/auth/register",
            json={
                "email": f"bot{i}@example.com",
                "password": "StrongPassword123!",
                "full_name": "Test User",
                "department": "QA",
            },
        )
        assert resp.status_code == 201

    reg_blocked = client.post(
        "/api/v1/auth/register",
        json={
            "email": "bot-extra@example.com",
            "password": "StrongPassword123!",
            "full_name": "Test User",
            "department": "QA",
        },
    )
    assert reg_blocked.status_code == 429
    assert "Retry-After" in reg_blocked.headers

    # General health endpoint remains reachable
    health_resp = client.get("/health")
    assert health_resp.status_code == 200


def test_security_headers_present_on_responses(client: TestClient) -> None:
    """Baseline HTTP security headers are attached to API responses."""
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.headers.get("X-Content-Type-Options") == "nosniff"
    assert resp.headers.get("X-Frame-Options") == "DENY"
    assert resp.headers.get("Referrer-Policy") == "strict-origin-when-cross-origin"
    assert resp.headers.get("Permissions-Policy") == (
        "camera=(), microphone=(), geolocation=()"
    )


def test_production_guards_and_disabled_docs(
    isolated_db_env: dict,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Production mode rejects DEBUG/default secrets and hides /docs, /redoc, /openapi.json."""
    with pytest.raises(RuntimeError, match="DEBUG must be false"):
        Settings(
            APP_ENV="production",
            DEBUG=True,
            JWT_SECRET_KEY="a" * 40,
        ).validate_production_security()

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY=INSECURE_DEFAULT_JWT_SECRET,
        ).validate_production_security()

    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        Settings(
            APP_ENV="production",
            DEBUG=False,
            JWT_SECRET_KEY="too-short-secret",
        ).validate_production_security()

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEBUG", "false")
    monkeypatch.setenv("JWT_SECRET_KEY", "prod-test-strong-secret-value-at-least-32-chars")
    get_settings.cache_clear()
    try:
        prod_app = create_app()
        with TestClient(prod_app) as prod_client:
            assert prod_client.get("/docs").status_code == 404
            assert prod_client.get("/redoc").status_code == 404
            assert prod_client.get("/openapi.json").status_code == 404
            health = prod_client.get("/health")
            assert health.status_code == 200
            assert "max-age=31536000" in (
                health.headers.get("Strict-Transport-Security") or ""
            )
    finally:
        get_settings.cache_clear()
