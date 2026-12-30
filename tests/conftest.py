"""
tests/conftest.py — Shared pytest fixtures for the Enterprise IT-Automation AI Agent.
"""

from __future__ import annotations

from datetime import datetime, timezone
from unittest.mock import AsyncMock, MagicMock

import pytest

from config.settings import (
    AgentSettings,
    AppSettings,
    LLMSettings,
    Settings,
    SnmpSettings,
    SshSettings,
    WatsonxSettings,
)


# ---------------------------------------------------------------------------
# Settings mock
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_settings() -> Settings:
    """Return a Settings object with safe test defaults (no real credentials)."""
    settings = Settings.__new__(Settings)
    settings.watsonx = WatsonxSettings(
        api_key="test-api-key",
        project_id="test-project-id",
        url="https://us-south.ml.cloud.ibm.com",
        model_id="ibm/granite-3-8b-instruct",
    )
    settings.llm = LLMSettings()
    settings.app = AppSettings()
    settings.agent = AgentSettings()
    settings.ssh = SshSettings()
    settings.snmp = SnmpSettings()
    return settings


# ---------------------------------------------------------------------------
# LLM mock
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_llm():
    """
    Return a mock WatsonxLLM / LangChain LLM that returns deterministic responses.

    Supports synchronous ``.invoke()``, async ``.ainvoke()``, ``.bind_tools()``,
    and ``.with_structured_output()`` chaining.
    """
    llm = MagicMock(name="WatsonxLLM")
    llm.model_id = "ibm/granite-3-8b-instruct"
    llm.invoke.return_value = "Mocked WatsonxLLM response"
    llm.ainvoke = AsyncMock(return_value="Mocked async WatsonxLLM response")
    llm.bind_tools.return_value = llm
    llm.with_structured_output.return_value = llm
    return llm


# ---------------------------------------------------------------------------
# SSH client mock
# ---------------------------------------------------------------------------


@pytest.fixture
def mock_ssh_client():
    """
    Return a MagicMock mimicking a connected ``paramiko.SSHClient``.

    - ``exec_command(cmd)`` returns ``(stdin, stdout, stderr)`` mocks
    - ``stdout.read()`` -> ``b"mock command output\\n"``
    - ``stderr.read()`` -> ``b""``
    - ``stdout.channel.recv_exit_status()`` -> ``0``
    - ``open_sftp()`` returns an SFTP mock with ``put``, ``get``, ``close``
    """
    client = MagicMock(name="SSHClient")

    stdin_mock = MagicMock()
    stdout_mock = MagicMock()
    stderr_mock = MagicMock()

    stdout_mock.read.return_value = b"mock command output\n"
    stderr_mock.read.return_value = b""
    stdout_mock.channel.recv_exit_status.return_value = 0

    sftp_mock = MagicMock(name="SFTPClient")
    sftp_mock.put.return_value = None
    sftp_mock.get.return_value = None
    sftp_mock.close.return_value = None

    client.exec_command.return_value = (stdin_mock, stdout_mock, stderr_mock)
    client.open_sftp.return_value = sftp_mock
    client.connect.return_value = None
    client.close.return_value = None

    return client


# ---------------------------------------------------------------------------
# Pydantic domain fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def sample_alert():
    """A realistic Alert model instance with CRITICAL severity."""
    from models.schemas import Alert, AlertSeverity

    return Alert(
        severity=AlertSeverity.CRITICAL,
        source="db01.prod.internal",
        message="Database connection pool exhausted — 500 errors/s",
        details={
            "metric": "db.connection_pool.active",
            "threshold": 100,
            "current": 100,
            "host": "db01.prod.internal",
        },
        resolved=False,
    )


@pytest.fixture
def sample_change_request():
    """A realistic ChangeRequest model instance (medium risk, submitted state)."""
    from models.schemas import ChangeRequest, ChangeStatus, RiskLevel

    return ChangeRequest(
        title="Upgrade nginx to 1.26.1 on web servers",
        description=(
            "Security patch for CVE-2024-12345. Apply rolling upgrade on web01 and web02 "
            "during the Saturday maintenance window (02:00-04:00 UTC)."
        ),
        risk_level=RiskLevel.MEDIUM,
        status=ChangeStatus.SUBMITTED,
        target_systems=["web01.prod", "web02.prod"],
        requester="ops-team@example.com",
        rollback_plan="Run: nginx_rollback.sh; verify 200 OK on /healthz",
        test_plan="curl -sI https://web01/healthz | grep HTTP/2 200",
    )


@pytest.fixture
def sample_system_info():
    """A realistic SystemInfo model instance with metrics and services."""
    from models.schemas import ServiceInfo, ServiceStatus, SystemInfo, SystemMetrics

    metrics = SystemMetrics(
        cpu_percent=42.5,
        memory_total_mb=16384.0,
        memory_used_mb=8192.0,
        memory_percent=50.0,
        disk_total_gb=500.0,
        disk_used_gb=120.0,
        disk_percent=24.0,
        network_bytes_sent=10_000_000,
        network_bytes_recv=50_000_000,
        load_average_1m=1.2,
        load_average_5m=1.0,
        load_average_15m=0.9,
    )

    services = [
        ServiceInfo(name="nginx", status=ServiceStatus.RUNNING, pid=1234, port=80),
        ServiceInfo(name="postgresql", status=ServiceStatus.RUNNING, pid=5678, port=5432),
        ServiceInfo(name="redis", status=ServiceStatus.STOPPED),
    ]

    return SystemInfo(
        hostname="web01.prod.internal",
        ip_address="10.0.1.10",
        os_name="Ubuntu 22.04 LTS",
        os_version="22.04",
        kernel_version="5.15.0-91-generic",
        architecture="x86_64",
        uptime_seconds=864000,
        services=services,
        metrics=metrics,
        tags=["production", "web"],
        is_reachable=True,
    )


@pytest.fixture
def sample_it_task():
    """A sample ITTask for general workflow testing."""
    from models.schemas import ITTask, TaskPriority, TaskType

    return ITTask(
        title="Investigate high CPU on web01",
        description="CPU utilisation has been above 90% for 15+ minutes on web01.prod.internal",
        priority=TaskPriority.HIGH,
        type=TaskType.INCIDENT_RESPONSE,
        target_system="web01.prod.internal",
    )


@pytest.fixture
def sample_task_result(sample_it_task):
    """A successful TaskResult linked to sample_it_task."""
    from models.schemas import TaskOutcome, TaskResult

    return TaskResult(
        task_id=sample_it_task.id,
        outcome=TaskOutcome.SUCCESS,
        summary="Root cause identified and remediated: runaway cron job killed.",
        logs=["Connecting to web01...", "Process 9823 killed.", "CPU back to 15%."],
        artifacts={"report": "/tmp/incident-report-web01.json"},
        duration_seconds=47.3,
        remediation_applied=True,
        agent_name="IncidentResponderAgent",
    )


# ---------------------------------------------------------------------------
# LangGraph state fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def base_incident_state(sample_alert):
    """A minimal IncidentState dict suitable for LangGraph node tests."""
    return {
        "messages": [{"role": "user", "content": sample_alert.message}],
        "task": {
            "incident_id": f"INC-{sample_alert.id[:8].upper()}",
            "severity": "P1",
            "source": sample_alert.source,
            "affected_systems": [sample_alert.source],
            "message": sample_alert.message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
        "context": {},
        "current_agent": "",
        "results": [],
        "error": None,
        "metadata": {"run_id": "test-run-001"},
        "incident_id": f"INC-{sample_alert.id[:8].upper()}",
        "severity": "P1",
        "affected_systems": [sample_alert.source],
        "root_cause": None,
        "remediation_steps": [],
        "retry_count": 0,
        "approval_status": None,
        "resolved": False,
    }


@pytest.fixture
def base_change_state(sample_change_request):
    """A minimal ChangeState dict suitable for LangGraph node tests."""
    cr_dict = sample_change_request.model_dump(mode="json")
    cr_dict["change_id"] = sample_change_request.id
    cr_dict["affected_systems"] = sample_change_request.target_systems
    return {
        "messages": [],
        "task": cr_dict,
        "context": {},
        "current_agent": "",
        "results": [],
        "error": None,
        "metadata": {"run_id": "test-cr-001"},
        "change_id": sample_change_request.id,
        "risk_level": sample_change_request.risk_level.value,
        "approval_status": None,
        "rollback_plan": None,
        "validation_results": [],
        "maintenance_window": None,
        "change_steps": [],
        "rollback_triggered": False,
    }


@pytest.fixture
def base_monitoring_state():
    """A minimal MonitoringState dict suitable for LangGraph node tests."""
    return {
        "messages": [],
        "task": {"targets": ["web01.prod", "db01.prod"]},
        "context": {},
        "current_agent": "",
        "results": [],
        "error": None,
        "metadata": {"run_id": "test-mon-001"},
        "alerts": [],
        "metrics_snapshot": {},
        "anomalies": [],
        "health_score": 100.0,
        "poll_cycle": 0,
        "last_report_time": None,
        "incidents_created": [],
    }
