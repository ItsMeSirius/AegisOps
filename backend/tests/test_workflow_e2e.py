"""
End-to-end Alembic migration, Gemini provider, LangGraph workflow orchestration,
Mandatory Section 12 9-Step E2E scenario, failure verification, ticket reopen,
and RBAC-scoped chat tests.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, inspect, select
from sqlalchemy.orm import Session

from app.agent.schemas import TicketClassificationAI
from app.core.config import get_settings
from app.db.models import (
    AgentWorkflowState,
    ApprovalRequest,
    AuditLog,
    DiagnosticResult,
    InvestigationSession,
    SystemConfiguration,
    Ticket,
    TicketClassification,
    ToolExecution,
)
from app.db.seed import seed_database
from app.db.session import SessionLocal, create_engine_from_url, reset_engine
from app.llm.base import LLMProviderError
from app.llm.gemini_provider import GeminiProvider
from app.tools.adapters import SimulatedInfraAdapter

BACKEND_DIR = Path(__file__).resolve().parents[1]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"

EXPECTED_14_TABLES = {
    "roles",
    "users",
    "tickets",
    "ticket_messages",
    "ticket_classifications",
    "investigation_sessions",
    "diagnostic_results",
    "remediation_proposals",
    "approval_requests",
    "approval_decisions",
    "tool_executions",
    "audit_logs",
    "agent_workflow_states",
    "system_configuration",
}


def test_alembic_upgrade_head_creates_all_14_tables_and_supports_seed(
    tmp_path: Path,
) -> None:
    """Running ``alembic -c backend/alembic.ini upgrade head`` creates all 14 tables cleanly."""
    alembic_db = tmp_path / "alembic_fresh.db"
    db_url = f"sqlite:///{alembic_db.as_posix()}"

    env = os.environ.copy()
    env["DATABASE_URL"] = db_url
    env["PYTHONPATH"] = str(BACKEND_DIR)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            str(ALEMBIC_INI),
            "upgrade",
            "head",
        ],
        cwd=str(BACKEND_DIR.parent),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Alembic failed:\nSTDOUT:{proc.stdout}\nSTDERR:{proc.stderr}"

    engine = create_engine_from_url(db_url)
    try:
        tables = set(inspect(engine).get_table_names())
        assert EXPECTED_14_TABLES.issubset(tables)
        assert "alembic_version" in tables

        SessionLocal.configure(bind=engine)
        with SessionLocal() as sess:
            summary = seed_database(sess, commit=True)
            assert summary["roles"] == 3
            assert summary["users"] == 3
            assert summary["tickets_created"] == 4
    finally:
        SessionLocal.configure(bind=None)
        reset_engine()
        engine.dispose()


def test_gemini_provider_structured_json_fenced_repair_retry_and_missing_key() -> None:
    """
    Verify ``GeminiProvider`` handles fenced JSON repair, retries transient failures,
    and raises ``LLMProviderError`` when ``GEMINI_API_KEY`` is missing.
    """
    # 1. Missing API key raises LLMProviderError cleanly
    unconfigured = GeminiProvider(api_key="", client=None)
    assert unconfigured.is_configured is False
    with pytest.raises(LLMProviderError, match="GEMINI_API_KEY"):
        unconfigured.generate_json("Classify ticket", TicketClassificationAI)

    # 2. Markdown-fenced JSON repair + retry on transient timeout
    fenced_json = (
        "Here is the classification:\n"
        "```json\n"
        "{\n"
        '  "category": "application",\n'
        '  "severity": "critical",\n'
        '  "priority": "P1",\n'
        '  "affected_component": "app-api-01",\n'
        '  "problem_summary": "API gateway returning 502",\n'
        '  "potential_root_cause": "api-gateway stopped",\n'
        '  "confidence": 0.92,\n'
        '  "missing_information_questions": [],\n'
        '  "recommended_next_steps": ["Check service status"],\n'
        '  "suggested_diagnostic_tools": ["check_service_status", "invented_bad_tool"]\n'
        "}\n"
        "```"
    )
    attempts = {"count": 0}

    class _FakeModels:
        def generate_content(self, **_kwargs: Any) -> Any:
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise httpx.ReadTimeout("Transient Gemini timeout")
            return SimpleNamespace(parsed=None, text=fenced_json)

    fake_client = SimpleNamespace(models=_FakeModels())
    provider = GeminiProvider(
        api_key="dummy-key-for-unit-test",
        max_retries=2,
        retry_base_delay=0.0,
        client=fake_client,
    )
    parsed, meta = provider.generate_json("Classify outage", TicketClassificationAI)
    assert attempts["count"] == 2
    assert isinstance(parsed, TicketClassificationAI)
    assert parsed.category == "application"
    assert parsed.priority == "P1"
    # Hallucinated tool stripped by Pydantic validator
    assert parsed.suggested_diagnostic_tools == ["check_service_status"]
    assert meta["provider"] == "gemini"
    assert meta["is_fallback"] is False


def test_workflow_graceful_fallback_when_gemini_api_key_missing(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Missing ``GEMINI_API_KEY`` degrades transparently to deterministic fallback."""
    monkeypatch.setenv("GEMINI_API_KEY", "")
    get_settings.cache_clear()

    resp = client.post(
        "/api/v1/tickets",
        headers=employee_headers,
        json={
            "subject": "Fallback classification check on web01.prod",
            "description": "Experiencing intermittent stale TLS cache delays on web01.prod nginx.",
            "category": "network",
            "affected_system": "web01.prod",
            "urgency": "medium",
            "auto_investigate": True,
        },
    )
    assert resp.status_code == 201
    bundle = resp.json()
    assert bundle["classification"]["is_fallback"] is True
    assert bundle["classification"]["llm_provider"] == "deterministic-fallback"
    assert bundle["investigations"][0]["is_fallback"] is True
    assert any(
        msg.get("metadata_json", {}).get("is_fallback") is True
        for msg in bundle["messages"]
    )


def test_category_1_autonomous_low_risk_workflow_clear_stale_cache(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    use_mock_gemini: object,
) -> None:
    """
    Category 1 ``clear_stale_cache`` executes autonomously without human approval
    and verifies recovery before marking the ticket resolved.
    """
    resp = client.post(
        "/api/v1/tickets",
        headers=employee_headers,
        json={
            "subject": "Stale TLS edge cache warnings on web01.prod",
            "description": "Intermittent stale cache hit latency observed on web01.prod nginx.",
            "category": "network",
            "affected_system": "web01.prod",
            "urgency": "medium",
            "auto_investigate": True,
        },
    )
    assert resp.status_code == 201
    bundle = resp.json()

    assert bundle["approval_requests"] == []
    assert len(bundle["tool_executions"]) == 1
    exec_item = bundle["tool_executions"][0]
    assert exec_item["tool_name"] == "clear_stale_cache"
    assert exec_item["execution_category"] == "category_1_auto"
    assert exec_item["status"] == "success"
    assert exec_item["is_simulated"] is True

    verif_diags = [d for d in bundle["diagnostics"] if d["phase"] == "verification"]
    assert len(verif_diags) >= 1
    assert bundle["ticket"]["status"] == "resolved"
    assert bundle["ticket"]["resolved_at"] is not None
    assert bundle["workflow_states"][0]["status"] == "completed"


def test_mandatory_section_12_nine_step_e2e_scenario(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    admin_headers: dict[str, str],
    use_mock_gemini: object,
) -> None:
    """
    Mandatory Section 12 9-Step E2E Scenario:
    Create outage ticket -> controlled diagnostics -> propose restart_service ->
    pause for approval -> Employee 403 / Admin approves -> single execution ->
    post-execution verification -> ticket resolved + dashboard & audit updated.
    """
    # Step 1 & 2 & 3 & 4: Employee submits app-api-01 HTTP 502 outage ticket
    create_resp = client.post(
        "/api/v1/tickets",
        headers=employee_headers,
        json={
            "subject": "app-api-01 outage returning HTTP 502 Bad Gateway",
            "description": (
                "Production requests to app-api-01 are failing with HTTP 502 Bad Gateway "
                "and api-gateway appears unresponsive."
            ),
            "category": "application",
            "affected_system": "app-api-01",
            "urgency": "critical",
            "auto_investigate": True,
        },
    )
    assert create_resp.status_code == 201
    bundle = create_resp.json()
    ticket = bundle["ticket"]
    ticket_id = ticket["id"]

    # Step 2: Controlled diagnostic tools confirmed api-gateway stopped
    initial_diags = [d for d in bundle["diagnostics"] if d["phase"] == "initial"]
    diag_names = {d["tool_name"] for d in initial_diags}
    assert {"check_service_status", "http_health_check", "inspect_logs"}.issubset(diag_names)
    svc_diag = next(d for d in initial_diags if d["tool_name"] == "check_service_status")
    assert svc_diag["findings_json"]["service_status"] == "stopped"
    assert svc_diag["is_simulated"] is True

    # Step 3: AI proposed restart_service
    assert len(bundle["remediation_proposals"]) == 1
    proposal = bundle["remediation_proposals"][0]
    assert proposal["tool_name"] == "restart_service"
    assert proposal["execution_category"] == "category_2_approval_required"
    assert proposal["requires_approval"] is True

    # Step 4: Ticket & workflow paused awaiting approval with SHA-256 hash
    assert ticket["status"] == "awaiting_approval"
    assert bundle["workflow_states"][0]["status"] == "paused_for_approval"
    assert len(bundle["approval_requests"]) == 1
    approval = bundle["approval_requests"][0]
    assert approval["status"] == "pending"
    assert len(approval["parameters_hash"]) == 64
    assert bundle["tool_executions"] == []

    # Step 5: Employee cannot approve (403); Administrator approves
    emp_deny = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        headers=employee_headers,
        json={"decision": "approved", "comment": "Employee attempting approval"},
    )
    assert emp_deny.status_code == 403

    admin_approve = client.post(
        f"/api/v1/approvals/{approval['id']}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Approved api-gateway restart on app-api-01"},
    )
    assert admin_approve.status_code == 200
    decision_body = admin_approve.json()

    # Step 6: Backend independently validated approval and executed restart_service once
    assert decision_body["approval"]["status"] == "consumed"
    assert decision_body["approval"]["consumed_at"] is not None
    assert decision_body["execution"] is not None
    assert decision_body["execution"]["tool_name"] == "restart_service"
    assert decision_body["execution"]["status"] == "success"
    assert (
        db_session.scalar(
            select(func.count(ToolExecution.id)).where(ToolExecution.ticket_id == ticket_id)
        )
        == 1
    )

    # Step 7: Post-execution verification re-ran diagnostic checks (phase='verification')
    detail_after = client.get(f"/api/v1/tickets/{ticket_id}", headers=admin_headers)
    assert detail_after.status_code == 200
    final_bundle = detail_after.json()
    verif_diags = [d for d in final_bundle["diagnostics"] if d["phase"] == "verification"]
    assert len(verif_diags) >= 2
    verif_svc = next(d for d in verif_diags if d["tool_name"] == "check_service_status")
    verif_http = next(d for d in verif_diags if d["tool_name"] == "http_health_check")
    assert verif_svc["findings_json"]["service_status"] == "running"
    assert verif_http["findings_json"]["http_status"] == 200

    # Step 8: Ticket resolves, dashboard metrics & chronological audit log reflect updates
    final_ticket = final_bundle["ticket"]
    assert final_ticket["status"] == "resolved"
    assert final_ticket["verification_outcome"] == "resolved"
    assert final_ticket["resolved_at"] is not None
    assert final_bundle["workflow_states"][0]["status"] == "completed"

    dash_resp = client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert dash_resp.status_code == 200
    dash = dash_resp.json()
    # Seeded tickets (4: 1 resolved, 3 open/awaiting) + 1 newly resolved ticket = 5 total, 2 resolved
    assert dash["total_tickets"] == 5
    assert dash["resolved_tickets"] == 2
    assert dash["pending_approvals"] == 1  # only seeded INC-2026-0003 remains pending

    audit_resp = client.get(
        f"/api/v1/audit?ticket_id={ticket_id}", headers=admin_headers
    )
    assert audit_resp.status_code == 200
    audit_events = [item["event_type"] for item in audit_resp.json()["items"]]
    for expected_event in (
        "ticket.created",
        "workflow.intake",
        "tool.diagnostic_executed",
        "policy.evaluated",
        "approval.requested",
        "approval.approved",
        "approval.executed",
        "tool.remediation_executed",
        "workflow.completed",
    ):
        assert expected_event in audit_events


def test_failed_remediation_and_unsuccessful_verification_never_marks_resolved(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """
    When ``simulate_restart_failure=True`` on ``app-api-01``, approving
    ``restart_service`` records execution failure, leaves service broken, and
    NEVER marks the ticket resolved.
    """
    state = SimulatedInfraAdapter.get_state(db_session)
    state["hosts"]["app-api-01"]["simulate_restart_failure"] = True
    SimulatedInfraAdapter.save_state(db_session, state)
    db_session.commit()

    seeded_appr = db_session.scalar(
        select(ApprovalRequest).where(ApprovalRequest.status == "pending")
    )
    assert seeded_appr is not None
    ticket_id = seeded_appr.ticket_id

    resp = client.post(
        f"/api/v1/approvals/{seeded_appr.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Testing failure recovery handling"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["execution"]["status"] == "failed"
    assert body["verification_outcome"] == "failed"

    db_session.expire_all()
    ticket = db_session.get(Ticket, ticket_id)
    assert ticket is not None
    assert ticket.status != "resolved"
    assert ticket.status == "open"
    assert ticket.verification_outcome == "failed"
    assert ticket.resolved_at is None

    infra_after = SimulatedInfraAdapter.get_state(db_session)
    assert infra_after["hosts"]["app-api-01"]["services"]["api-gateway"]["status"] == "stopped"


def test_reopen_ticket_and_authorized_chat_rbac_visibility(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    engineer_headers: dict[str, str],
    use_mock_gemini: object,
) -> None:
    """
    Employee can reopen a resolved ticket (``status='reopened'``, ``reopen_count == 1``),
    and ``SupportChatAgent`` strictly enforces per-user ticket visibility.
    """
    # Seeded INC-2026-0001 belongs to employee@enterprise.local and is 'resolved'
    own_resolved = db_session.scalar(
        select(Ticket).where(Ticket.ticket_number == "INC-2026-0001")
    )
    assert own_resolved is not None

    reopen_resp = client.post(
        f"/api/v1/tickets/{own_resolved.id}/reopen",
        headers=employee_headers,
        json={"reason": "TLS handshake errors reappeared after overnight deploy."},
    )
    assert reopen_resp.status_code == 200
    reopened_ticket = reopen_resp.json()["ticket"]
    assert reopened_ticket["status"] == "reopened"
    assert reopened_ticket["reopen_count"] == 1
    assert reopened_ticket["resolved_at"] is None
    assert reopened_ticket["verification_outcome"] == "reopened"

    # Employee chat on own ticket succeeds
    own_chat = client.post(
        "/api/v1/chat",
        headers=employee_headers,
        json={"message": "Summarize my ticket", "ticket_id": own_resolved.id},
    )
    assert own_chat.status_code == 200
    assert "INC-2026-0001" in own_chat.json()["referenced_ticket_numbers"]

    # Seeded INC-2026-0002 belongs to engineer@enterprise.local -> Employee receives 403
    eng_ticket = db_session.scalar(
        select(Ticket).where(Ticket.ticket_number == "INC-2026-0002")
    )
    assert eng_ticket is not None
    denied_chat = client.post(
        "/api/v1/chat",
        headers=employee_headers,
        json={"message": "Tell me about INC-2026-0002", "ticket_id": eng_ticket.id},
    )
    assert denied_chat.status_code == 403

    # General unscoped chat mentioning INC-2026-0002 must never cite or expose it to Employee
    unscoped_emp_chat = client.post(
        "/api/v1/chat",
        headers=employee_headers,
        json={"message": "What is the status of INC-2026-0002?"},
    )
    assert unscoped_emp_chat.status_code == 200
    assert "INC-2026-0002" not in unscoped_emp_chat.json()["referenced_ticket_numbers"]

    # Engineer CAN query INC-2026-0002 in chat
    eng_chat = client.post(
        "/api/v1/chat",
        headers=engineer_headers,
        json={"message": "Status of INC-2026-0002", "ticket_id": eng_ticket.id},
    )
    assert eng_chat.status_code == 200
    assert "INC-2026-0002" in eng_chat.json()["referenced_ticket_numbers"]
