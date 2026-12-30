"""
Deterministic Risk Policy Engine and Parameter-Bound Approval Security tests.

Covers Category 1 vs Category 2 classification, Admin-only policy updates,
approval TTL expiration, unauthorized approver blocks + AuditLog persistence,
duplicate execution / replay protection (409), SHA-256 parameter tampering
detection (409), rejection, and modification_requested workflows.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.security import RoleName
from app.db.base import utc_now
from app.db.models import (
    ApprovalRequest,
    AuditLog,
    RemediationProposal,
    Ticket,
    ToolExecution,
    User,
)
from app.services.approval_service import (
    ApprovalExpiredError,
    ApprovalReplayError,
    ApprovalService,
    ApprovalTamperedError,
    UnauthorizedApproverError,
)
from app.services.policy import (
    CATEGORY_2_TOOLS,
    PolicyEngine,
    PolicyViolationError,
)


def _first_pending_approval(db_session: Session) -> ApprovalRequest:
    approval = db_session.scalar(
        select(ApprovalRequest)
        .where(ApprovalRequest.status == "pending")
        .order_by(ApprovalRequest.created_at.desc())
    )
    assert approval is not None
    return approval


def test_policy_engine_deterministic_category_1_vs_category_2(
    db_session: Session,
) -> None:
    """
    Category 1 tools run autonomously when enabled on non-P1 tickets;
    Category 2 tools ALWAYS require human approval; unknown tools are rejected.
    """
    diag_decision = PolicyEngine.evaluate(
        db_session, "check_service_status", {"host": "app-api-01", "service": "api-gateway"}
    )
    assert diag_decision.allowed is True
    assert diag_decision.execution_category == "category_1_auto"
    assert diag_decision.requires_approval is False

    cache_decision = PolicyEngine.evaluate(
        db_session,
        "clear_stale_cache",
        {"host": "web01.prod", "service": "nginx"},
        ticket_priority="P3",
        ticket_severity="medium",
    )
    assert cache_decision.allowed is True
    assert cache_decision.execution_category == "category_1_auto"
    assert cache_decision.requires_approval is False

    # Critical P1 escalation forces approval even on low-risk remediation
    cache_p1_decision = PolicyEngine.evaluate(
        db_session,
        "clear_stale_cache",
        {"host": "web01.prod", "service": "nginx"},
        ticket_priority="P1",
        ticket_severity="critical",
    )
    assert cache_p1_decision.requires_approval is True
    assert cache_p1_decision.execution_category == "category_2_approval_required"
    assert RoleName.ADMINISTRATOR.value in cache_p1_decision.required_approver_roles

    # Every Category 2 tool requires human approval
    sample_params = {
        "restart_service": {"host": "app-api-01", "service": "api-gateway", "graceful": True},
        "clear_temp_logs": {"host": "db01.prod", "path": "/var/log"},
        "unlock_user_account": {"username": "j.doe@enterprise.local"},
        "reset_mfa_session": {"username": "j.doe@enterprise.local"},
        "failover_service_node": {"host": "app-api-01", "service": "api-gateway"},
        "quarantine_host": {"host": "app-api-01", "reason": "Suspected intrusion"},
        "rotate_service_secret": {"host": "app-api-01", "service": "api-gateway"},
        "apply_config_patch": {"host": "db01.prod", "parameter": "max_connections", "value": 200},
    }
    for tool_name in CATEGORY_2_TOOLS:
        decision = PolicyEngine.evaluate(db_session, tool_name, sample_params[tool_name])
        assert decision.allowed is True
        assert decision.execution_category == "category_2_approval_required"
        assert decision.requires_approval is True
        assert RoleName.EMPLOYEE.value not in decision.required_approver_roles
        assert RoleName.ADMINISTRATOR.value in decision.required_approver_roles

    with pytest.raises(PolicyViolationError):
        PolicyEngine.evaluate(db_session, "unregistered_dangerous_tool", {})


def test_configurable_policy_update_admin_only_and_guards(
    client: TestClient,
    db_session: Session,
    engineer_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    """
    Administrator can update configurable risk policy; Engineer gets 403;
    PolicyEngine prevents downgrading Category 2 tools to Category 1.
    """
    eng_resp = client.put(
        "/api/v1/admin/policy",
        headers=engineer_headers,
        json={"approval_expiry_minutes": 45},
    )
    assert eng_resp.status_code == 403

    admin_resp = client.put(
        "/api/v1/admin/policy",
        headers=admin_headers,
        json={
            "approval_expiry_minutes": 45,
            "max_retries": 4,
            "confidence_threshold": 0.85,
            "auto_remediate_low_risk": False,
        },
    )
    assert admin_resp.status_code == 200
    updated = admin_resp.json()
    assert updated["approval_expiry_minutes"] == 45
    assert updated["max_retries"] == 4
    assert updated["confidence_threshold"] == 0.85
    assert updated["auto_remediate_low_risk"] is False

    # Turning off auto_remediate_low_risk forces clear_stale_cache to require approval
    decision = PolicyEngine.evaluate(
        db_session,
        "clear_stale_cache",
        {"host": "web01.prod", "service": "nginx"},
        ticket_priority="P3",
        ticket_severity="medium",
    )
    assert decision.requires_approval is True

    # Attempting to move Category 2 tool into category_1_auto_tools is rejected (400)
    downgrade_resp = client.put(
        "/api/v1/admin/policy",
        headers=admin_headers,
        json={"category_1_auto_tools": ["network_ping", "restart_service"]},
    )
    assert downgrade_resp.status_code == 400


def test_approval_ttl_expiry_returns_409_marks_expired_and_blocks_execution(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """Expired approvals return 409 Conflict, transition to 'expired', and never execute."""
    approval = _first_pending_approval(db_session)
    approval.expires_at = utc_now() - timedelta(minutes=5)
    db_session.commit()

    resp = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Late approval attempt"},
    )
    assert resp.status_code == 409

    db_session.expire_all()
    refreshed = db_session.get(ApprovalRequest, approval.id)
    assert refreshed is not None
    assert refreshed.status == "expired"
    assert refreshed.consumed_at is None

    exec_count = db_session.scalar(
        select(func.count(ToolExecution.id)).where(
            ToolExecution.approval_request_id == approval.id
        )
    )
    assert exec_count == 0

    expired_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_id == approval.id,
            AuditLog.event_type == "approval.expired",
            AuditLog.outcome == "denied",
        )
    )
    assert expired_audit is not None

    # Direct pre-execution gate check if an approved request expired before execution
    refreshed.status = "approved"
    db_session.commit()
    with pytest.raises(ApprovalExpiredError):
        ApprovalService.validate_and_execute_approval(db_session, approval_id=approval.id)


def test_unauthorized_approval_denied_and_audit_logged(
    client: TestClient,
    db_session: Session,
    employee_headers: dict[str, str],
    engineer_headers: dict[str, str],
) -> None:
    """
    Employees and AI (actor=None) are always denied approval; Engineers are denied
    for critical Category 2 actions when policy requires Administrator, with AuditLog persisted.
    """
    approval = _first_pending_approval(db_session)

    # 1. HTTP route blocks Employee with 403
    emp_http = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=employee_headers,
        json={"decision": "approved", "comment": "Unauthorized employee"},
    )
    assert emp_http.status_code == 403

    # 2. HTTP route blocks Engineer on critical P1 restart_service (requires administrator) -> 403 + AuditLog
    eng_http = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=engineer_headers,
        json={"decision": "approved", "comment": "Engineer on P1 critical action"},
    )
    assert eng_http.status_code == 403
    eng_denied = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_id == approval.id,
            AuditLog.event_type == "approval.decision_denied",
            AuditLog.actor_email == "engineer@enterprise.local",
            AuditLog.outcome == "denied",
        )
    )
    assert eng_denied is not None

    # 3. Service layer blocks Employee and AI self-approval (approver=None) + writes AuditLog
    employee_user = db_session.scalar(
        select(User).where(User.email == "employee@enterprise.local")
    )
    assert employee_user is not None

    with pytest.raises(UnauthorizedApproverError):
        ApprovalService.decide_approval(
            db_session,
            approval_id=approval.id,
            approver=employee_user,
            decision="approved",
            comment="Employee direct call",
        )
    db_session.commit()

    emp_denied = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_id == approval.id,
            AuditLog.event_type == "approval.decision_denied",
            AuditLog.actor_email == "employee@enterprise.local",
            AuditLog.outcome == "denied",
        )
    )
    assert emp_denied is not None

    with pytest.raises(UnauthorizedApproverError):
        ApprovalService.decide_approval(
            db_session,
            approval_id=approval.id,
            approver=None,
            decision="approved",
            comment="AI self-approve attempt",
        )
    db_session.commit()

    exec_count = db_session.scalar(
        select(func.count(ToolExecution.id)).where(
            ToolExecution.approval_request_id == approval.id
        )
    )
    assert exec_count == 0


def test_duplicate_execution_and_approval_replay_returns_409_and_executes_once(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """
    Approving or executing the same ApprovalRequest twice returns 409 Conflict
    and guarantees ToolExecution count remains exactly 1.
    """
    approval = _first_pending_approval(db_session)

    first = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "First valid approval"},
    )
    assert first.status_code == 200
    assert first.json()["approval"]["status"] == "consumed"
    assert first.json()["execution"]["status"] == "success"

    # Replay decision via API -> 409 Conflict
    replay = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Replay attack"},
    )
    assert replay.status_code == 409

    # Direct replay via ApprovalService.validate_and_execute_approval -> ApprovalReplayError
    db_session.expire_all()
    with pytest.raises(ApprovalReplayError):
        ApprovalService.validate_and_execute_approval(db_session, approval_id=approval.id)
    db_session.commit()

    exec_count = db_session.scalar(
        select(func.count(ToolExecution.id)).where(
            ToolExecution.approval_request_id == approval.id
        )
    )
    assert exec_count == 1

    replay_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_id == approval.id,
            AuditLog.event_type == "approval.replay_blocked",
            AuditLog.outcome == "denied",
        )
    )
    assert replay_audit is not None


def test_parameter_tampering_mismatch_raises_409_and_blocks_execution(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """
    Mutating ``proposal.parameters_json`` after ``ApprovalRequest`` hash binding
    is detected by SHA-256 verification, returns 409, and blocks tool execution.
    """
    approval = _first_pending_approval(db_session)
    proposal = db_session.get(RemediationProposal, approval.proposal_id)
    assert proposal is not None

    # Tamper proposal parameters without updating approval.parameters_hash
    tampered_params = dict(proposal.parameters_json)
    tampered_params["host"] = "db01.prod"
    proposal.parameters_json = tampered_params
    flag_modified(proposal, "parameters_json")
    db_session.commit()

    resp = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Approve after DB tampering"},
    )
    assert resp.status_code == 409

    exec_count = db_session.scalar(
        select(func.count(ToolExecution.id)).where(
            ToolExecution.approval_request_id == approval.id
        )
    )
    assert exec_count == 0

    tamper_audit = db_session.scalar(
        select(AuditLog).where(
            AuditLog.resource_id == approval.id,
            AuditLog.event_type == "approval.tamper_detected",
            AuditLog.outcome == "denied",
        )
    )
    assert tamper_audit is not None

    # Also test post-decision parameter tampering caught by validate_and_execute_approval
    proposal.parameters_json = dict(approval.parameters_json)
    flag_modified(proposal, "parameters_json")
    db_session.commit()
    admin_user = db_session.scalar(select(User).where(User.email == "admin@enterprise.local"))
    ApprovalService.decide_approval(
        db_session,
        approval_id=approval.id,
        approver=admin_user,
        decision="approved",
        comment="Legitimate approval before execution tampering",
    )
    proposal.parameters_json = {**approval.parameters_json, "graceful": False}
    flag_modified(proposal, "parameters_json")
    db_session.commit()

    with pytest.raises(ApprovalTamperedError):
        ApprovalService.validate_and_execute_approval(
            db_session, approval_id=approval.id, executor=admin_user
        )


def test_approval_rejection_and_modification_requested_flows(
    client: TestClient,
    db_session: Session,
    admin_headers: dict[str, str],
) -> None:
    """
    Rejection marks proposal/approval rejected and keeps ticket open;
    modification_requested updates proposal parameters for re-review without executing.
    """
    approval = _first_pending_approval(db_session)
    ticket_id = approval.ticket_id

    # 1. Modification requested does NOT execute
    mod_resp = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={
            "decision": "modification_requested",
            "comment": "Use non-graceful restart if process hung",
            "modified_parameters": {
                "host": "app-api-01",
                "service": "api-gateway",
                "graceful": False,
            },
        },
    )
    assert mod_resp.status_code == 200
    mod_body = mod_resp.json()
    assert mod_body["approval"]["status"] == "modification_requested"
    assert mod_body["execution"] is None
    assert mod_body["workflow_status"] == "awaiting_modification"

    db_session.expire_all()
    proposal = db_session.get(RemediationProposal, approval.proposal_id)
    assert proposal is not None
    assert proposal.status == "modification_requested"
    assert proposal.parameters_json["graceful"] is False

    # Cannot execute an approval in modification_requested state
    replay_or_pending = client.post(
        f"/api/v1/approvals/{approval.id}/decision",
        headers=admin_headers,
        json={"decision": "approved", "comment": "Should fail without re-review"},
    )
    assert replay_or_pending.status_code == 409

    # 2. Fresh proposal + approval -> Rejected flow
    new_prop = RemediationProposal(
        ticket_id=ticket_id,
        title="Restart worker-pool on app-api-01",
        description="Secondary service restart proposal",
        tool_name="restart_service",
        target_system="app-api-01",
        parameters_json={"host": "app-api-01", "service": "worker-pool", "graceful": True},
        parameters_hash="",
        risk_level="high",
        execution_category="category_2_approval_required",
        requires_approval=True,
        policy_reason="Requires approval",
        rollback_plan="Fallback",
        verification_checks_json=["check_service_status"],
        status="proposed",
    )
    db_session.add(new_prop)
    db_session.flush()
    ticket = db_session.get(Ticket, ticket_id)
    assert ticket is not None
    admin_user = db_session.scalar(select(User).where(User.email == "admin@enterprise.local"))
    new_appr = ApprovalService.create_approval_request(
        db_session, ticket=ticket, proposal=new_prop, requested_by=admin_user
    )
    db_session.commit()

    rej_resp = client.post(
        f"/api/v1/approvals/{new_appr.id}/decision",
        headers=admin_headers,
        json={"decision": "rejected", "comment": "Maintenance window not active"},
    )
    assert rej_resp.status_code == 200
    rej_body = rej_resp.json()
    assert rej_body["approval"]["status"] == "rejected"
    assert rej_body["execution"] is None
    assert rej_body["verification_outcome"] == "rejected_by_approver"

    db_session.expire_all()
    updated_ticket = db_session.get(Ticket, ticket_id)
    assert updated_ticket is not None
    assert updated_ticket.status == "open"
    assert updated_ticket.resolved_at is None
    assert (
        db_session.scalar(
            select(func.count(ToolExecution.id)).where(
                ToolExecution.ticket_id == ticket_id
            )
        )
        == 0
    )


def test_approval_timestamps_include_utc_timezone(
    client: TestClient,
    admin_headers: dict[str, str],
) -> None:
    """
    Serialized approval timestamps must include explicit UTC offsets (`Z` or `+00:00`)
    so non-UTC browsers do not misinterpret naive SQLite datetimes as already expired.
    """
    resp = client.get("/api/v1/approvals?status=pending", headers=admin_headers)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) >= 1
    for item in items:
        assert item["created_at"].endswith(("Z", "+00:00"))
        assert item["expires_at"].endswith(("Z", "+00:00"))
