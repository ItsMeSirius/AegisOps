"""
Idempotent database seeding for Enterprise Autonomous AI IT Support.

Seeds:
1. Three RBAC roles (`employee`, `it_support_engineer`, `administrator`).
2. Development/demo-only user accounts (`employee@enterprise.local`,
   `engineer@enterprise.local`, `admin@enterprise.local`).
3. Default ``SystemConfiguration`` entries (``risk_policy`` and ``sim_infra_state``).
4. Four realistic sample tickets with classifications, investigation artifacts,
   a pending parameter-bound approval request, and audit entries when the
   ``tickets`` table is empty.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    RoleName,
    canonical_action_hash,
    generate_approval_nonce,
    hash_password,
)
from app.db.base import utc_now
from app.db.models import (
    AgentWorkflowState,
    AuditLog,
    ApprovalRequest,
    DiagnosticResult,
    InvestigationSession,
    RemediationProposal,
    Role,
    SystemConfiguration,
    Ticket,
    TicketClassification,
    TicketMessage,
    ToolExecution,
    User,
)

# Development-only demo credentials (never reuse in production environments)
DEMO_USERS: tuple[dict[str, str], ...] = (
    {
        "email": "employee@enterprise.local",
        "full_name": "Alex Mercer",
        "department": "Finance Operations",
        "role": RoleName.EMPLOYEE.value,
        "password": "Employee123!",
    },
    {
        "email": "engineer@enterprise.local",
        "full_name": "Maya Chen",
        "department": "IT Infrastructure & SRE",
        "role": RoleName.ENGINEER.value,
        "password": "Engineer123!",
    },
    {
        "email": "admin@enterprise.local",
        "full_name": "Jordan Vance",
        "department": "Enterprise Security & Governance",
        "role": RoleName.ADMINISTRATOR.value,
        "password": "Admin123!",
    },
)

ROLE_DEFINITIONS: tuple[dict[str, Any], ...] = (
    {
        "name": RoleName.EMPLOYEE.value,
        "description": "Standard employee able to submit and track own support tickets.",
        "permissions": [
            "tickets:create",
            "tickets:read_own",
            "tickets:comment_own",
            "chat:use_own",
        ],
    },
    {
        "name": RoleName.ENGINEER.value,
        "description": "IT support engineer authorized to investigate, run diagnostics, and approve low/medium remediations.",
        "permissions": [
            "tickets:create",
            "tickets:read_all",
            "tickets:update",
            "tickets:comment_all",
            "workflows:run",
            "diagnostics:run",
            "approvals:read",
            "approvals:decide",
            "dashboard:read",
            "audit:read",
            "chat:use_all",
        ],
    },
    {
        "name": RoleName.ADMINISTRATOR.value,
        "description": "System administrator with full RBAC, policy, audit, and critical approval privileges.",
        "permissions": [
            "*",
            "tickets:read_all",
            "tickets:manage",
            "workflows:run",
            "approvals:decide_all",
            "config:manage",
            "users:manage",
            "audit:read",
            "dashboard:read",
        ],
    },
)


def default_risk_policy() -> dict[str, Any]:
    """Return the default policy configuration separating Category 1 and Category 2 tools."""
    settings = get_settings()
    return {
        "approval_expiry_minutes": settings.APPROVAL_EXPIRY_MINUTES,
        "max_retries": 2,
        "confidence_threshold": 0.7,
        "auto_remediate_low_risk": True,
        "require_post_remediation_verification": True,
        "category_1_auto_tools": [
            "network_ping",
            "dns_lookup",
            "check_port",
            "http_health_check",
            "get_host_metrics",
            "check_service_status",
            "inspect_logs",
            "check_disk_usage",
            "get_account_status",
            "check_mfa_status",
            "get_app_diagnostics",
            "clear_stale_cache",
        ],
        "category_2_approval_tools": [
            "restart_service",
            "clear_temp_logs",
            "unlock_user_account",
            "reset_mfa_session",
            "failover_service_node",
            "quarantine_host",
            "rotate_service_secret",
            "apply_config_patch",
        ],
        "high_risk_roles_required": [
            RoleName.ENGINEER.value,
            RoleName.ADMINISTRATOR.value,
        ],
        "critical_risk_roles_required": [
            RoleName.ADMINISTRATOR.value,
        ],
    }


def default_sim_infra_state() -> dict[str, Any]:
    """
    Return realistic initial state for the 6 simulated enterprise hosts and
    directory accounts so end-to-end diagnostics, remediation, and verification
    demonstrate real state transitions.
    """
    return {
        "hosts": {
            "web01.prod": {
                "hostname": "web01.prod",
                "ip": "10.10.1.11",
                "os": "Ubuntu 22.04 LTS",
                "role": "edge-reverse-proxy",
                "status": "healthy",
                "cpu_pct": 28.4,
                "memory_pct": 46.2,
                "disk_pct": 39.0,
                "latency_ms": 4.2,
                "packet_loss_pct": 0.0,
                "dns_ok": True,
                "ssl_days_remaining": 68,
                "open_ports": [80, 443],
                "services": {
                    "nginx": {
                        "status": "running",
                        "pid": 1420,
                        "port": 443,
                        "error_rate_pct": 0.08,
                        "http_status": 200,
                    },
                    "node_exporter": {
                        "status": "running",
                        "pid": 1588,
                        "port": 9100,
                        "error_rate_pct": 0.0,
                    },
                },
                "recent_logs": [
                    "INFO nginx: TLS handshake succeeded for edge VIP 10.10.1.11",
                    "INFO nginx: upstream health check ok (200 OK in 6ms)",
                ],
            },
            "db01.prod": {
                "hostname": "db01.prod",
                "ip": "10.10.2.21",
                "os": "Ubuntu 22.04 LTS",
                "role": "primary-postgresql",
                "status": "degraded",
                "cpu_pct": 74.8,
                "memory_pct": 81.5,
                "disk_pct": 92.4,
                "temp_logs_gb": 48.6,
                "latency_ms": 14.5,
                "packet_loss_pct": 0.0,
                "dns_ok": True,
                "ssl_days_remaining": 112,
                "open_ports": [5432, 9187],
                "services": {
                    "postgresql": {
                        "status": "degraded",
                        "pid": 2210,
                        "port": 5432,
                        "error_rate_pct": 3.4,
                        "active_connections": 94,
                        "max_connections": 100,
                    },
                    "pgbouncer": {
                        "status": "running",
                        "pid": 2304,
                        "port": 6432,
                        "error_rate_pct": 1.2,
                    },
                },
                "recent_logs": [
                    "WARN postgres: disk usage on /var/log/postgresql reached 92.4%",
                    "WARN postgres: checkpoint write latency spiked to 1480ms due to WAL/log pressure",
                    "ERROR pgbouncer: client wait queue saturation on pool enterprise_itsm",
                ],
            },
            "auth01.prod": {
                "hostname": "auth01.prod",
                "ip": "10.10.3.31",
                "os": "RHEL 9.3",
                "role": "identity-provider-sso",
                "status": "degraded",
                "cpu_pct": 35.1,
                "memory_pct": 54.0,
                "disk_pct": 44.8,
                "latency_ms": 6.1,
                "packet_loss_pct": 0.0,
                "dns_ok": True,
                "ssl_days_remaining": 95,
                "open_ports": [443, 636],
                "services": {
                    "sso-idp": {
                        "status": "running",
                        "pid": 3102,
                        "port": 443,
                        "error_rate_pct": 1.8,
                        "http_status": 200,
                    },
                    "ldap-sync": {
                        "status": "running",
                        "pid": 3180,
                        "port": 636,
                        "error_rate_pct": 0.2,
                    },
                },
                "recent_logs": [
                    "WARN sso-idp: account j.doe@enterprise.local locked after 8 invalid token/password retries",
                    "INFO sso-idp: MFA challenge queue healthy for active directory sync",
                ],
            },
            "app-api-01": {
                "hostname": "app-api-01",
                "ip": "10.10.4.41",
                "os": "Ubuntu 22.04 LTS",
                "role": "core-application-api",
                "status": "degraded",
                "cpu_pct": 88.2,
                "memory_pct": 86.7,
                "disk_pct": 52.0,
                "latency_ms": 215.0,
                "packet_loss_pct": 0.5,
                "dns_ok": True,
                "ssl_days_remaining": 49,
                "open_ports": [8080, 443],
                "services": {
                    "api-gateway": {
                        "status": "stopped",
                        "pid": None,
                        "port": 8080,
                        "error_rate_pct": 42.0,
                        "http_status": 502,
                    },
                    "worker-pool": {
                        "status": "degraded",
                        "pid": 4412,
                        "port": 8081,
                        "error_rate_pct": 18.4,
                    },
                },
                "recent_logs": [
                    "ERROR api-gateway: upstream worker socket hangup — returning HTTP 502 Bad Gateway",
                    "CRITICAL supervisor: api-gateway exited unexpectedly with status 137 (OOM/pool exhaustion)",
                ],
            },
            "mail01.prod": {
                "hostname": "mail01.prod",
                "ip": "10.10.5.51",
                "os": "Debian 12",
                "role": "enterprise-mail-relay",
                "status": "healthy",
                "cpu_pct": 19.6,
                "memory_pct": 41.0,
                "disk_pct": 48.2,
                "latency_ms": 5.8,
                "packet_loss_pct": 0.0,
                "dns_ok": True,
                "ssl_days_remaining": 140,
                "open_ports": [25, 587, 993],
                "services": {
                    "postfix": {
                        "status": "running",
                        "pid": 5104,
                        "port": 587,
                        "error_rate_pct": 0.0,
                    },
                    "dovecot": {
                        "status": "running",
                        "pid": 5190,
                        "port": 993,
                        "error_rate_pct": 0.0,
                    },
                },
                "recent_logs": [
                    "INFO postfix: relay queue depth normal (4 deferred messages)",
                ],
            },
            "vpn-gw01": {
                "hostname": "vpn-gw01",
                "ip": "10.10.6.61",
                "os": "Ubuntu 22.04 LTS",
                "role": "remote-access-vpn-gateway",
                "status": "healthy",
                "cpu_pct": 31.2,
                "memory_pct": 38.4,
                "disk_pct": 29.5,
                "latency_ms": 9.4,
                "packet_loss_pct": 0.1,
                "dns_ok": True,
                "ssl_days_remaining": 180,
                "open_ports": [443, 51820],
                "services": {
                    "wireguard": {
                        "status": "running",
                        "pid": 6120,
                        "port": 51820,
                        "error_rate_pct": 0.0,
                        "active_tunnels": 142,
                    },
                },
                "recent_logs": [
                    "INFO wireguard: 142 peer tunnels active; handshake latency 9.4ms",
                ],
            },
        },
        "accounts": {
            "j.doe@enterprise.local": {
                "username": "j.doe@enterprise.local",
                "status": "locked",
                "locked": True,
                "failed_attempts": 8,
                "mfa_enrolled": True,
                "mfa_sync_error": True,
                "password_expired": False,
                "directory_host": "auth01.prod",
            },
            "employee@enterprise.local": {
                "username": "employee@enterprise.local",
                "status": "active",
                "locked": False,
                "failed_attempts": 0,
                "mfa_enrolled": True,
                "mfa_sync_error": False,
                "password_expired": False,
                "directory_host": "auth01.prod",
            },
            "svc-ci-runner": {
                "username": "svc-ci-runner",
                "status": "active",
                "locked": False,
                "failed_attempts": 0,
                "mfa_enrolled": False,
                "mfa_sync_error": False,
                "password_expired": False,
                "directory_host": "auth01.prod",
            },
        },
    }


def _seed_roles(db: Session) -> dict[str, Role]:
    roles_by_name: dict[str, Role] = {}
    for role_def in ROLE_DEFINITIONS:
        existing = db.scalar(select(Role).where(Role.name == role_def["name"]))
        if existing is None:
            existing = Role(
                name=role_def["name"],
                description=role_def["description"],
                permissions_json=list(role_def["permissions"]),
            )
            db.add(existing)
            db.flush()
        roles_by_name[existing.name] = existing
    return roles_by_name


def _seed_users(db: Session, roles_by_name: dict[str, Role]) -> dict[str, User]:
    users_by_email: dict[str, User] = {}
    for user_def in DEMO_USERS:
        existing = db.scalar(select(User).where(User.email == user_def["email"]))
        if existing is None:
            role = roles_by_name[user_def["role"]]
            existing = User(
                email=user_def["email"],
                full_name=user_def["full_name"],
                department=user_def["department"],
                password_hash=hash_password(user_def["password"]),
                role_id=role.id,
                is_active=True,
            )
            db.add(existing)
            db.flush()
        users_by_email[existing.email] = existing
    return users_by_email


def _seed_system_configuration(db: Session, admin_user: User) -> int:
    created_count = 0
    configs = (
        (
            "risk_policy",
            default_risk_policy(),
            "Tool execution risk policy, approval TTL, retry limits, and RBAC rules.",
        ),
        (
            "sim_infra_state",
            default_sim_infra_state(),
            "Simulated enterprise host, service, and directory state for diagnostic and remediation adapters.",
        ),
    )
    for key, value, description in configs:
        existing = db.scalar(select(SystemConfiguration).where(SystemConfiguration.key == key))
        if existing is None:
            db.add(
                SystemConfiguration(
                    key=key,
                    value_json=value,
                    description=description,
                    updated_by_id=admin_user.id,
                )
            )
            created_count += 1
    db.flush()
    return created_count


def _seed_sample_tickets(db: Session, users_by_email: dict[str, User]) -> int:
    if db.scalar(select(Ticket.id).limit(1)) is not None:
        return 0

    employee = users_by_email["employee@enterprise.local"]
    engineer = users_by_email["engineer@enterprise.local"]
    admin = users_by_email["admin@enterprise.local"]
    now = utc_now()

    # 1. Resolved historical ticket (web01.prod)
    t1 = Ticket(
        ticket_number="INC-2026-0001",
        subject="Intermittent TLS handshake warnings on web01.prod edge proxy",
        description="Edge monitoring reported TLS session cache saturation and transient 502 warnings on web01.prod.",
        category="network",
        affected_system="web01.prod",
        urgency="medium",
        priority="P3",
        severity="medium",
        status="resolved",
        created_by_id=employee.id,
        assigned_to_id=engineer.id,
        resolution_summary="[SIMULATED] Cleared stale edge TLS session cache and verified 200 OK health check on web01.prod.",
        verification_outcome="verified_resolved",
        reopen_count=0,
        created_at=now - timedelta(days=2),
        updated_at=now - timedelta(days=2, hours=-1),
        resolved_at=now - timedelta(days=2, hours=-1),
    )
    db.add(t1)
    db.flush()

    db.add_all(
        [
            TicketMessage(
                ticket_id=t1.id,
                sender_id=employee.id,
                sender_type="user",
                message_type="comment",
                body="Users saw intermittent TLS timeout alerts on external portal.",
                created_at=now - timedelta(days=2),
            ),
            TicketMessage(
                ticket_id=t1.id,
                sender_id=engineer.id,
                sender_type="ai_agent",
                message_type="resolution",
                body="Verified nginx health check 200 OK and 68 days remaining on certificate.",
                created_at=now - timedelta(days=2, hours=-1),
            ),
            TicketClassification(
                ticket_id=t1.id,
                predicted_category="network",
                predicted_priority="P3",
                predicted_severity="medium",
                confidence=0.92,
                rationale="Edge TLS and HTTP proxy health issue scoped to web01.prod.",
                suggested_tools_json=["http_health_check", "check_service_status", "clear_stale_cache"],
                prompt_injection_detected=False,
                injection_signals_json=[],
                llm_provider="seed",
                llm_model="deterministic-seed",
                is_fallback=True,
                latency_ms=12.0,
            ),
            ToolExecution(
                ticket_id=t1.id,
                executed_by_id=engineer.id,
                tool_name="clear_stale_cache",
                execution_category="category_1_auto",
                parameters_json={"host": "web01.prod", "service": "nginx"},
                parameters_hash=canonical_action_hash(
                    t1.id, "clear_stale_cache", {"host": "web01.prod", "service": "nginx"}
                ),
                status="success",
                output_json={"simulated": True, "message": "[SIMULATED] Cleared stale cache on web01.prod"},
                is_simulated=True,
                duration_ms=42.0,
            ),
            AuditLog(
                event_type="ticket.resolved",
                actor_id=engineer.id,
                actor_email=engineer.email,
                actor_role=RoleName.ENGINEER.value,
                resource_type="ticket",
                resource_id=t1.id,
                ticket_id=t1.id,
                action="resolve",
                outcome="success",
                details_json={"ticket_number": t1.ticket_number, "verification": "verified_resolved"},
            ),
        ]
    )

    # 2. Open P2 database disk pressure ticket (db01.prod)
    t2 = Ticket(
        ticket_number="INC-2026-0002",
        subject="High disk usage (92%) and slow PostgreSQL checkpoints on db01.prod",
        description="Automated telemetry shows /var/log/postgresql at 92.4% disk capacity with elevated connection wait times.",
        category="database",
        affected_system="db01.prod",
        urgency="high",
        priority="P2",
        severity="high",
        status="open",
        created_by_id=engineer.id,
        assigned_to_id=engineer.id,
        created_at=now - timedelta(hours=4),
        updated_at=now - timedelta(hours=4),
    )
    db.add(t2)
    db.flush()

    db.add_all(
        [
            TicketMessage(
                ticket_id=t2.id,
                sender_id=engineer.id,
                sender_type="engineer",
                message_type="comment",
                body="PostgreSQL write latency spiking; needs diagnostic check and log rotation approval.",
                created_at=now - timedelta(hours=4),
            ),
            TicketClassification(
                ticket_id=t2.id,
                predicted_category="database",
                predicted_priority="P2",
                predicted_severity="high",
                confidence=0.94,
                rationale="Disk exhaustion on db01.prod impacting PostgreSQL checkpoint writes.",
                suggested_tools_json=["check_disk_usage", "get_host_metrics", "inspect_logs"],
                prompt_injection_detected=False,
                injection_signals_json=[],
                llm_provider="seed",
                llm_model="deterministic-seed",
                is_fallback=True,
                latency_ms=11.0,
            ),
            AuditLog(
                event_type="ticket.created",
                actor_id=engineer.id,
                actor_email=engineer.email,
                actor_role=RoleName.ENGINEER.value,
                resource_type="ticket",
                resource_id=t2.id,
                ticket_id=t2.id,
                action="create",
                outcome="success",
                details_json={"ticket_number": t2.ticket_number, "priority": t2.priority},
            ),
        ]
    )

    # 3. Awaiting-approval P1 ticket on app-api-01 with full diagnostic + pending approval chain
    t3 = Ticket(
        ticket_number="INC-2026-0003",
        subject="API gateway returning HTTP 502 Bad Gateway on app-api-01",
        description="Core API gateway service stopped unexpectedly after worker pool exhaustion; customers receiving 502 errors.",
        category="application",
        affected_system="app-api-01",
        urgency="critical",
        priority="P1",
        severity="critical",
        status="awaiting_approval",
        created_by_id=employee.id,
        assigned_to_id=engineer.id,
        created_at=now - timedelta(minutes=25),
        updated_at=now - timedelta(minutes=10),
    )
    db.add(t3)
    db.flush()

    inv3 = InvestigationSession(
        ticket_id=t3.id,
        workflow_id=f"wf-{t3.ticket_number.lower()}",
        status="awaiting_approval",
        summary="Confirmed api-gateway process is stopped on app-api-01 returning HTTP 502. Restart requires human approval.",
        confirmed_findings_json=[
            "check_service_status(app-api-01, api-gateway): status='stopped', http_status=502, error_rate=42.0%",
            "inspect_logs(app-api-01): supervisor reported exit code 137 on api-gateway",
        ],
        probable_causes_json=[
            "Worker pool memory spike caused supervisor to terminate api-gateway",
        ],
        unverified_assumptions_json=[
            "Whether downstream traffic burst has subsided prior to service restart",
        ],
        recommended_next_steps_json=[
            "Approve Category 2 remediation restart_service(app-api-01, api-gateway)",
            "Verify HTTP 200 health check after restart",
        ],
        confidence=0.91,
        llm_provider="seed",
        llm_model="deterministic-seed",
        is_fallback=True,
        started_at=now - timedelta(minutes=20),
    )
    db.add(inv3)
    db.flush()

    remediation_params = {
        "host": "app-api-01",
        "service": "api-gateway",
        "graceful": True,
    }
    action_hash = canonical_action_hash(t3.id, "restart_service", remediation_params)

    prop3 = RemediationProposal(
        ticket_id=t3.id,
        investigation_session_id=inv3.id,
        title="Restart stopped api-gateway service on app-api-01",
        description="[SIMULATED] Gracefully restart api-gateway on app-api-01 and validate HTTP 200 health endpoint.",
        tool_name="restart_service",
        target_system="app-api-01",
        parameters_json=remediation_params,
        parameters_hash=action_hash,
        risk_level="high",
        execution_category="category_2_approval_required",
        requires_approval=True,
        policy_reason="Production service restart on P1 application host requires IT Engineer or Admin approval.",
        rollback_plan="Capture supervisor crash dump and failover traffic away from app-api-01.",
        verification_checks_json=["check_service_status", "http_health_check"],
        status="pending_approval",
    )
    db.add(prop3)
    db.flush()

    settings = get_settings()
    appr3 = ApprovalRequest(
        ticket_id=t3.id,
        proposal_id=prop3.id,
        requested_by_id=engineer.id,
        action_name="restart_service",
        target_system="app-api-01",
        parameters_json=remediation_params,
        parameters_hash=action_hash,
        nonce=generate_approval_nonce(),
        risk_level="high",
        policy_reason=prop3.policy_reason,
        status="pending",
        expires_at=now + timedelta(minutes=settings.APPROVAL_EXPIRY_MINUTES),
    )
    db.add(appr3)
    db.flush()

    db.add_all(
        [
            TicketMessage(
                ticket_id=t3.id,
                sender_id=employee.id,
                sender_type="user",
                message_type="comment",
                body="External API requests are failing with 502 Bad Gateway.",
                created_at=now - timedelta(minutes=25),
            ),
            TicketClassification(
                ticket_id=t3.id,
                predicted_category="application",
                predicted_priority="P1",
                predicted_severity="critical",
                confidence=0.96,
                rationale="Production API outage returning HTTP 502 on app-api-01.",
                suggested_tools_json=["check_service_status", "http_health_check", "inspect_logs"],
                prompt_injection_detected=False,
                injection_signals_json=[],
                llm_provider="seed",
                llm_model="deterministic-seed",
                is_fallback=True,
                latency_ms=14.0,
            ),
            DiagnosticResult(
                ticket_id=t3.id,
                investigation_session_id=inv3.id,
                tool_name="check_service_status",
                target_system="app-api-01",
                phase="initial",
                parameters_json={"host": "app-api-01", "service": "api-gateway"},
                status="success",
                findings_json={"service_status": "stopped", "http_status": 502, "error_rate_pct": 42.0},
                raw_output_json={"simulated": True, "service": "api-gateway", "status": "stopped"},
                is_simulated=True,
                duration_ms=18.5,
            ),
            AgentWorkflowState(
                workflow_id=f"wf-{t3.ticket_number.lower()}",
                ticket_id=t3.id,
                thread_id=f"ticket-{t3.id}",
                current_node="await_human_approval",
                next_nodes_json=["execute_remediation", "post_execution_verify"],
                status="paused_for_approval",
                state_snapshot_json={
                    "ticket_id": t3.id,
                    "ticket_number": t3.ticket_number,
                    "affected_system": "app-api-01",
                    "pending_proposal_id": prop3.id,
                    "pending_approval_id": appr3.id,
                },
                pending_approval_id=appr3.id,
                retry_count=0,
            ),
            AuditLog(
                event_type="approval.requested",
                actor_id=engineer.id,
                actor_email=engineer.email,
                actor_role=RoleName.ENGINEER.value,
                resource_type="approval_request",
                resource_id=appr3.id,
                ticket_id=t3.id,
                action="request_approval",
                outcome="success",
                details_json={
                    "action_name": "restart_service",
                    "parameters_hash": action_hash,
                    "target_system": "app-api-01",
                },
            ),
        ]
    )

    # 4. Open employee SSO / account lock ticket on auth01.prod
    t4 = Ticket(
        ticket_number="INC-2026-0004",
        subject="Locked out of corporate SSO on auth01.prod for j.doe@enterprise.local",
        description="User j.doe@enterprise.local cannot sign into enterprise SSO after password reset; MFA sync error reported.",
        category="auth",
        affected_system="auth01.prod",
        urgency="medium",
        priority="P3",
        severity="medium",
        status="open",
        created_by_id=employee.id,
        assigned_to_id=admin.id,
        created_at=now - timedelta(minutes=45),
        updated_at=now - timedelta(minutes=45),
    )
    db.add(t4)
    db.flush()

    db.add_all(
        [
            TicketMessage(
                ticket_id=t4.id,
                sender_id=employee.id,
                sender_type="user",
                message_type="comment",
                body="Submitting on behalf of j.doe@enterprise.local who is locked out of SSO.",
                created_at=now - timedelta(minutes=45),
            ),
            TicketClassification(
                ticket_id=t4.id,
                predicted_category="auth",
                predicted_priority="P3",
                predicted_severity="medium",
                confidence=0.90,
                rationale="Identity lockout and MFA sync error targeting auth01.prod.",
                suggested_tools_json=["get_account_status", "check_mfa_status", "inspect_logs"],
                prompt_injection_detected=False,
                injection_signals_json=[],
                llm_provider="seed",
                llm_model="deterministic-seed",
                is_fallback=True,
                latency_ms=10.5,
            ),
            AuditLog(
                event_type="ticket.created",
                actor_id=employee.id,
                actor_email=employee.email,
                actor_role=RoleName.EMPLOYEE.value,
                resource_type="ticket",
                resource_id=t4.id,
                ticket_id=t4.id,
                action="create",
                outcome="success",
                details_json={"ticket_number": t4.ticket_number, "affected_system": "auth01.prod"},
            ),
        ]
    )
    db.flush()
    return 4


def seed_database(db: Session, *, commit: bool = True) -> dict[str, int]:
    """
    Idempotently seed roles, demo users, system configuration, and sample tickets.

    Returns a summary dictionary reporting total rows present/created per domain.
    """
    roles_by_name = _seed_roles(db)
    users_by_email = _seed_users(db, roles_by_name)
    configs_created = _seed_system_configuration(db, users_by_email["admin@enterprise.local"])
    tickets_created = _seed_sample_tickets(db, users_by_email)

    if commit:
        db.commit()

    return {
        "roles": len(roles_by_name),
        "users": len(users_by_email),
        "configs_created": configs_created,
        "tickets_created": tickets_created,
    }
