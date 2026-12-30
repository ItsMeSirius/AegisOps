"""
Authentication, JWT validation, health probe, and RBAC enforcement tests.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import RoleName, create_access_token, verify_password
from app.db.models import AuditLog, Ticket, User


def test_health_endpoints_return_200_without_leaking_secrets(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """``GET /health`` and ``GET /api/v1/health`` report readiness without secret exposure."""
    dummy_gemini_key = "AIzaTestSecretKeyDoNotLeak9999999999"
    dummy_jwt_secret = "super-secret-jwt-key-that-must-not-leak-32b"
    monkeypatch.setenv("GEMINI_API_KEY", dummy_gemini_key)
    monkeypatch.setenv("JWT_SECRET_KEY", dummy_jwt_secret)
    get_settings.cache_clear()

    for path in ("/health", "/api/v1/health"):
        resp = client.get(path)
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "ok"
        assert body["database"] == "ok"
        assert body["redis"] in ("ok", "unavailable")
        assert body["gemini_configured"] is True
        assert body["environment"] == "testing"
        raw = resp.text
        assert dummy_gemini_key not in raw
        assert dummy_jwt_secret not in raw
        assert "password" not in raw.lower()


def test_register_always_forces_employee_role_and_rejects_duplicates(
    client: TestClient, db_session: Session
) -> None:
    """
    ``POST /api/v1/auth/register`` ignores any injected privilege fields,
    creates an ``employee`` user, hashes password with bcrypt, and rejects duplicates.
    """
    payload = {
        "email": "New.Hire@Enterprise.Local",
        "password": "StrongPassword123!",
        "full_name": "Taylor Newhire",
        "department": "Engineering",
        "role": "administrator",
        "is_admin": True,
    }
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201
    data = resp.json()
    assert data["token_type"] == "bearer"
    assert data["user"]["email"] == "new.hire@enterprise.local"
    assert data["user"]["role"] == RoleName.EMPLOYEE.value

    # Token obtained on register must identify the user as employee on /me and fail admin calls
    headers = {"Authorization": f"Bearer {data['access_token']}"}
    me_resp = client.get("/api/v1/auth/me", headers=headers)
    assert me_resp.status_code == 200
    assert me_resp.json()["role"] == RoleName.EMPLOYEE.value

    admin_resp = client.get("/api/v1/admin/policy", headers=headers)
    assert admin_resp.status_code == 403

    # Verify bcrypt password hash persisted (never plaintext)
    user_row = db_session.scalar(
        select(User).where(User.email == "new.hire@enterprise.local")
    )
    assert user_row is not None
    assert user_row.password_hash != "StrongPassword123!"
    assert verify_password("StrongPassword123!", user_row.password_hash)

    # Duplicate email returns 409 Conflict
    dup_resp = client.post("/api/v1/auth/register", json=payload)
    assert dup_resp.status_code == 409


def test_login_validates_password_hash_and_rejects_invalid_tokens(
    client: TestClient, db_session: Session
) -> None:
    """
    ``POST /api/v1/auth/login`` checks bcrypt password hash and issues JWT;
    invalid passwords, missing tokens, tampered JWTs, and expired JWTs return 401.
    """
    bad_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "employee@enterprise.local", "password": "WrongPassword!"},
    )
    assert bad_pw.status_code == 401

    good_login = client.post(
        "/api/v1/auth/login",
        json={"email": "employee@enterprise.local", "password": "Employee123!"},
    )
    assert good_login.status_code == 200
    login_data = good_login.json()
    assert login_data["user"]["role"] == RoleName.EMPLOYEE.value
    assert login_data["access_token"]

    # Missing Bearer header -> 401
    assert client.get("/api/v1/auth/me").status_code == 401

    # Malformed / invalid signature token -> 401
    assert (
        client.get(
            "/api/v1/auth/me",
            headers={"Authorization": "Bearer not.a.valid.jwt"},
        ).status_code
        == 401
    )

    # Expired token -> 401
    settings = get_settings()
    user_id = login_data["user"]["id"]
    expired_payload = {
        "sub": user_id,
        "role": RoleName.EMPLOYEE.value,
        "email": "employee@enterprise.local",
        "user_id": user_id,
        "iat": int((datetime.now(timezone.utc) - timedelta(hours=2)).timestamp()),
        "exp": int((datetime.now(timezone.utc) - timedelta(minutes=5)).timestamp()),
    }
    expired_token = jwt.encode(
        expired_payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM
    )
    expired_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {expired_token}"},
    )
    assert expired_resp.status_code == 401

    # Deactivated user with previously valid token -> 401
    user_row = db_session.scalar(select(User).where(User.id == user_id))
    assert user_row is not None
    user_row.is_active = False
    db_session.commit()
    inactive_resp = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {login_data['access_token']}"},
    )
    assert inactive_resp.status_code == 401


def test_employee_allowed_actions_and_strict_403_rbac_boundaries(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    engineer_headers: dict[str, str],
    use_mock_gemini: object,
) -> None:
    """
    Employees can create/view own tickets, post public comments, confirm resolution,
    and use scoped chat, while receiving 403 on privileged routes, other users'
    tickets, diagnostics, approvals, audit logs, admin routes, and internal notes.
    """
    # 1. Create own ticket
    create_resp = client.post(
        "/api/v1/tickets",
        headers=employee_headers,
        json={
            "subject": "Intermittent stale TLS cache warnings on web01.prod",
            "description": "Web portal shows stale TLS cache alert on web01.prod nginx.",
            "category": "network",
            "affected_system": "web01.prod",
            "urgency": "medium",
            "auto_investigate": False,
        },
    )
    assert create_resp.status_code == 201
    own_ticket = create_resp.json()["ticket"]
    own_id = own_ticket["id"]
    own_number = own_ticket["ticket_number"]

    # 2. View own ticket & list only own tickets (seeded INC-2026-0002 belongs to engineer)
    detail_resp = client.get(f"/api/v1/tickets/{own_id}", headers=employee_headers)
    assert detail_resp.status_code == 200
    assert detail_resp.json()["ticket"]["id"] == own_id

    list_resp = client.get("/api/v1/tickets", headers=employee_headers)
    assert list_resp.status_code == 200
    listed_numbers = {item["ticket_number"] for item in list_resp.json()["items"]}
    assert own_number in listed_numbers
    assert "INC-2026-0002" not in listed_numbers

    # 3. Post public comment succeeds; posting is_internal=True returns 403
    pub_msg = client.post(
        f"/api/v1/tickets/{own_id}/messages",
        headers=employee_headers,
        json={"body": "Following up with additional timestamp details.", "is_internal": False},
    )
    assert pub_msg.status_code == 201
    assert pub_msg.json()["is_internal"] is False

    internal_msg_denied = client.post(
        f"/api/v1/tickets/{own_id}/messages",
        headers=employee_headers,
        json={"body": "Attempting internal note as employee.", "is_internal": True},
    )
    assert internal_msg_denied.status_code == 403

    # Engineer posts an internal note on the employee's ticket -> hidden from employee detail view
    eng_internal = client.post(
        f"/api/v1/tickets/{own_id}/messages",
        headers=engineer_headers,
        json={"body": "Internal SRE note: checking upstream VIP.", "is_internal": True},
    )
    assert eng_internal.status_code == 201
    emp_detail_after = client.get(f"/api/v1/tickets/{own_id}", headers=employee_headers)
    assert emp_detail_after.status_code == 200
    assert all(not m["is_internal"] for m in emp_detail_after.json()["messages"])

    # 4. Confirm resolution & scoped chat succeed for own ticket
    confirm_resp = client.post(
        f"/api/v1/tickets/{own_id}/confirm-resolution",
        headers=employee_headers,
        json={"resolved": True, "comment": "Issue no longer reproduces."},
    )
    assert confirm_resp.status_code == 200
    assert confirm_resp.json()["ticket"]["status"] == "resolved"
    assert confirm_resp.json()["ticket"]["verification_outcome"] == "user_confirmed_resolved"

    chat_resp = client.post(
        "/api/v1/chat",
        headers=employee_headers,
        json={"message": f"What is the status of {own_number}?", "ticket_id": own_id},
    )
    assert chat_resp.status_code == 200
    assert own_number in chat_resp.json()["referenced_ticket_numbers"]

    # 5. Accessing another user's ticket (INC-2026-0002 created by engineer) -> 403 + AuditLog
    other_ticket = db_session.scalar(
        select(Ticket).where(Ticket.ticket_number == "INC-2026-0002")
    )
    assert other_ticket is not None
    assert client.get(
        f"/api/v1/tickets/{other_ticket.id}", headers=employee_headers
    ).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{other_ticket.id}/messages",
        headers=employee_headers,
        json={"body": "Unauthorized comment", "is_internal": False},
    ).status_code == 403
    assert client.post(
        f"/api/v1/tickets/{other_ticket.id}/confirm-resolution",
        headers=employee_headers,
        json={"resolved": True},
    ).status_code == 403

    denied_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.ticket_id == other_ticket.id,
            AuditLog.event_type == "ticket.access_denied",
            AuditLog.outcome == "denied",
        )
    )
    assert denied_audit is not None

    # 6. Privileged endpoints all return 403 for Employee
    seeded_appr = client.get("/api/v1/approvals", headers=engineer_headers).json()["items"][0]
    assert client.get("/api/v1/approvals", headers=employee_headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/approvals/{seeded_appr['id']}/decision",
            headers=employee_headers,
            json={"decision": "approved", "comment": "Self approve attempt"},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/audit", headers=employee_headers).status_code == 403
    assert client.get("/api/v1/admin/policy", headers=employee_headers).status_code == 403
    assert (
        client.put(
            "/api/v1/admin/policy",
            headers=employee_headers,
            json={"approval_expiry_minutes": 10},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/admin/users", headers=employee_headers).status_code == 403
    assert client.get("/api/v1/admin/infra", headers=employee_headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/tickets/{own_id}/diagnostics/network_ping",
            headers=employee_headers,
            json={"parameters": {"host": "web01.prod"}},
        ).status_code
        == 403
    )


def test_engineer_cannot_access_admin_policy_or_user_management(
    client: TestClient, engineer_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    """IT Support Engineers get 403 on Admin-only policy and user RBAC endpoints."""
    assert client.get("/api/v1/admin/policy", headers=engineer_headers).status_code == 403
    assert (
        client.put(
            "/api/v1/admin/policy",
            headers=engineer_headers,
            json={"max_retries": 5},
        ).status_code
        == 403
    )
    assert client.get("/api/v1/admin/users", headers=engineer_headers).status_code == 403

    # Verify Administrator succeeds on all of them
    assert client.get("/api/v1/admin/policy", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/admin/users", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/audit", headers=admin_headers).status_code == 200
    assert client.get("/api/v1/approvals", headers=admin_headers).status_code == 200
