"""
tests/test_schemas.py — Unit tests for all Pydantic models in models/schemas.py

Coverage:
  - ITTask: creation, defaults, validator, all_targets property
  - TaskResult: creation, field constraints
  - SystemInfo / SystemMetrics / ServiceInfo: construction, nesting
  - Alert: defaults, resolved auto-timestamp validator
  - ChangeRequest: defaults, approved-requires-approver validator
  - RemediationPlan / RemediationStep: construction, properties
  - Enum exhaustiveness
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from models.schemas import (
    Alert,
    AlertSeverity,
    ChangeRequest,
    ChangeStatus,
    ITTask,
    RemediationPlan,
    RemediationStep,
    RiskLevel,
    ServiceInfo,
    ServiceStatus,
    SystemInfo,
    SystemMetrics,
    TaskOutcome,
    TaskPriority,
    TaskResult,
    TaskStatus,
    TaskType,
    TimestampedModel,
)


# ===========================================================================
# TimestampedModel
# ===========================================================================


class TestTimestampedModel:
    def test_created_at_auto_set(self):
        m = TimestampedModel()
        assert isinstance(m.created_at, datetime)
        # Should be timezone-aware
        assert m.created_at.tzinfo is not None

    def test_created_at_explicit(self):
        t = datetime(2024, 1, 1, 12, 0, 0, tzinfo=timezone.utc)
        m = TimestampedModel(created_at=t)
        assert m.created_at == t


# ===========================================================================
# ITTask
# ===========================================================================


class TestITTask:
    def _make(self, **kwargs):
        defaults = dict(
            title="Investigate CPU spike",
            description="CPU has been above 95% for 20 minutes on host.",
            target_system="web01.prod",
        )
        defaults.update(kwargs)
        return ITTask(**defaults)

    def test_basic_creation(self):
        task = self._make()
        assert task.title == "Investigate CPU spike"
        assert task.target_system == "web01.prod"
        assert task.priority == TaskPriority.MEDIUM
        assert task.type == TaskType.GENERAL
        assert task.status == TaskStatus.PENDING

    def test_id_is_uuid(self):
        task = self._make()
        assert uuid.UUID(task.id)

    def test_unique_ids(self):
        t1 = self._make()
        t2 = self._make()
        assert t1.id != t2.id

    def test_created_at_set(self):
        task = self._make()
        assert isinstance(task.created_at, datetime)

    def test_title_min_length(self):
        with pytest.raises(ValidationError):
            self._make(title="Hi")  # < 3 chars

    def test_title_max_length(self):
        with pytest.raises(ValidationError):
            self._make(title="X" * 201)

    def test_description_min_length(self):
        with pytest.raises(ValidationError):
            self._make(description="Short")  # < 10 chars

    def test_target_system_stripped(self):
        task = self._make(target_system="  web01.prod  ")
        assert task.target_system == "web01.prod"

    def test_target_systems_default_empty(self):
        task = self._make()
        assert task.target_systems == []

    def test_all_targets_property(self):
        task = self._make(
            target_system="web01",
            target_systems=["web02", "web03"],
        )
        assert task.all_targets == ["web01", "web02", "web03"]

    def test_all_targets_single(self):
        task = self._make()
        assert task.all_targets == ["web01.prod"]

    def test_tags_default_empty(self):
        task = self._make()
        assert task.tags == []

    def test_metadata_default_empty(self):
        task = self._make()
        assert task.metadata == {}

    def test_priority_enum(self):
        task = self._make(priority=TaskPriority.CRITICAL)
        assert task.priority == TaskPriority.CRITICAL

    def test_type_enum(self):
        task = self._make(type=TaskType.PATCH_MANAGEMENT)
        assert task.type == TaskType.PATCH_MANAGEMENT

    def test_serialization_round_trip(self):
        task = self._make()
        data = task.model_dump(mode="json")
        restored = ITTask(**data)
        assert restored.id == task.id
        assert restored.title == task.title

    def test_due_at_optional(self):
        task = self._make()
        assert task.due_at is None


# ===========================================================================
# TaskResult
# ===========================================================================


class TestTaskResult:
    def _make(self, **kwargs):
        defaults = dict(
            task_id=str(uuid.uuid4()),
            outcome=TaskOutcome.SUCCESS,
            summary="All checks passed.",
        )
        defaults.update(kwargs)
        return TaskResult(**defaults)

    def test_basic_creation(self):
        r = self._make()
        assert r.outcome == TaskOutcome.SUCCESS
        assert r.logs == []
        assert r.artifacts == {}
        assert r.remediation_applied is False

    def test_missing_summary_raises(self):
        with pytest.raises(ValidationError):
            TaskResult(task_id="x", outcome=TaskOutcome.SUCCESS)

    def test_duration_non_negative(self):
        with pytest.raises(ValidationError):
            self._make(duration_seconds=-1)

    def test_duration_zero_allowed(self):
        r = self._make(duration_seconds=0)
        assert r.duration_seconds == 0.0

    def test_logs_stored(self):
        r = self._make(logs=["step1", "step2"])
        assert r.logs == ["step1", "step2"]

    def test_artifacts_stored(self):
        r = self._make(artifacts={"report": "/tmp/report.json"})
        assert r.artifacts["report"] == "/tmp/report.json"

    def test_all_outcomes(self):
        for outcome in TaskOutcome:
            r = self._make(outcome=outcome)
            assert r.outcome == outcome


# ===========================================================================
# SystemMetrics / ServiceInfo / SystemInfo
# ===========================================================================


class TestSystemMetrics:
    def _make(self, **kwargs):
        defaults = dict(
            cpu_percent=50.0,
            memory_total_mb=8192.0,
            memory_used_mb=4096.0,
            memory_percent=50.0,
            disk_total_gb=100.0,
            disk_used_gb=40.0,
            disk_percent=40.0,
            network_bytes_sent=1_000_000,
            network_bytes_recv=5_000_000,
        )
        defaults.update(kwargs)
        return SystemMetrics(**defaults)

    def test_valid_metrics(self):
        m = self._make()
        assert m.cpu_percent == 50.0

    def test_cpu_out_of_range_high(self):
        with pytest.raises(ValidationError):
            self._make(cpu_percent=101.0)

    def test_cpu_out_of_range_low(self):
        with pytest.raises(ValidationError):
            self._make(cpu_percent=-1.0)

    def test_memory_percent_out_of_range(self):
        with pytest.raises(ValidationError):
            self._make(memory_percent=101.0)

    def test_disk_percent_out_of_range(self):
        with pytest.raises(ValidationError):
            self._make(disk_percent=101.0)

    def test_negative_bytes_rejected(self):
        with pytest.raises(ValidationError):
            self._make(network_bytes_sent=-1)

    def test_load_averages_optional(self):
        m = self._make()
        assert m.load_average_1m is None
        m2 = self._make(load_average_1m=1.5, load_average_5m=1.2, load_average_15m=0.9)
        assert m2.load_average_1m == 1.5


class TestServiceInfo:
    def test_defaults(self):
        s = ServiceInfo(name="nginx")
        assert s.status == ServiceStatus.UNKNOWN
        assert s.pid is None
        assert s.port is None

    def test_running_service(self):
        s = ServiceInfo(name="postgresql", status=ServiceStatus.RUNNING, pid=1234, port=5432)
        assert s.status == ServiceStatus.RUNNING
        assert s.pid == 1234
        assert s.port == 5432

    def test_all_statuses(self):
        for st in ServiceStatus:
            s = ServiceInfo(name="svc", status=st)
            assert s.status == st


class TestSystemInfo:
    def test_basic_creation(self):
        info = SystemInfo(hostname="web01", os_name="Ubuntu 22.04 LTS")
        assert info.hostname == "web01"
        assert info.is_reachable is True
        assert info.services == []
        assert info.metrics is None

    def test_with_metrics(self, sample_system_info):
        assert sample_system_info.metrics is not None
        assert sample_system_info.metrics.cpu_percent == 42.5

    def test_with_services(self, sample_system_info):
        assert len(sample_system_info.services) == 3
        names = [s.name for s in sample_system_info.services]
        assert "nginx" in names
        assert "redis" in names

    def test_serialization(self, sample_system_info):
        data = sample_system_info.model_dump(mode="json")
        restored = SystemInfo(**data)
        assert restored.hostname == sample_system_info.hostname


# ===========================================================================
# Alert
# ===========================================================================


class TestAlert:
    def _make(self, **kwargs):
        defaults = dict(
            severity=AlertSeverity.WARNING,
            source="monitor.prod",
            message="Disk usage above 90% on /dev/sda1",
        )
        defaults.update(kwargs)
        return Alert(**defaults)

    def test_basic_creation(self):
        a = self._make()
        assert a.severity == AlertSeverity.WARNING
        assert a.resolved is False
        assert a.resolved_at is None

    def test_id_auto_generated(self):
        a = self._make()
        assert uuid.UUID(a.id)

    def test_unique_ids(self):
        a1 = self._make()
        a2 = self._make()
        assert a1.id != a2.id

    def test_message_min_length(self):
        with pytest.raises(ValidationError):
            self._make(message="Hi")  # < 5 chars

    def test_resolved_auto_sets_timestamp(self):
        a = self._make(resolved=True)
        assert a.resolved_at is not None
        assert isinstance(a.resolved_at, datetime)

    def test_resolved_with_explicit_timestamp(self):
        t = datetime(2024, 6, 1, tzinfo=timezone.utc)
        a = self._make(resolved=True, resolved_at=t)
        assert a.resolved_at == t

    def test_unresolved_no_timestamp(self):
        a = self._make(resolved=False)
        assert a.resolved_at is None

    def test_all_severities(self):
        for sev in AlertSeverity:
            a = self._make(severity=sev)
            assert a.severity == sev

    def test_details_default_empty(self):
        a = self._make()
        assert a.details == {}

    def test_acknowledged_by_optional(self):
        a = self._make(acknowledged_by="ops@example.com")
        assert a.acknowledged_by == "ops@example.com"

    def test_serialization(self, sample_alert):
        data = sample_alert.model_dump(mode="json")
        restored = Alert(**data)
        assert restored.id == sample_alert.id
        assert restored.severity == sample_alert.severity


# ===========================================================================
# ChangeRequest
# ===========================================================================


class TestChangeRequest:
    def _make(self, **kwargs):
        defaults = dict(
            title="Deploy nginx 1.26 patch",
            description=(
                "Security upgrade for nginx to address CVE-2024-9999. "
                "Rolling deployment across web tier."
            ),
            target_systems=["web01.prod"],
        )
        defaults.update(kwargs)
        return ChangeRequest(**defaults)

    def test_basic_creation(self):
        cr = self._make()
        assert cr.status == ChangeStatus.DRAFT
        assert cr.risk_level == RiskLevel.MEDIUM

    def test_id_format(self):
        cr = self._make()
        assert cr.id.startswith("CR-")
        assert len(cr.id) == 11  # "CR-" + 8 hex chars

    def test_title_min_length(self):
        with pytest.raises(ValidationError):
            self._make(title="Upd")  # < 5 chars

    def test_description_min_length(self):
        with pytest.raises(ValidationError):
            self._make(description="Too short")  # < 20 chars

    def test_target_systems_required_non_empty(self):
        with pytest.raises(ValidationError):
            self._make(target_systems=[])

    def test_approved_requires_approver(self):
        with pytest.raises(ValidationError):
            self._make(status=ChangeStatus.APPROVED, approver="")

    def test_approved_with_approver_ok(self):
        cr = self._make(status=ChangeStatus.APPROVED, approver="jane.doe@example.com")
        assert cr.status == ChangeStatus.APPROVED

    def test_risk_levels(self):
        for rl in RiskLevel:
            cr = self._make(risk_level=rl)
            assert cr.risk_level == rl

    def test_all_statuses_except_approved(self):
        for st in ChangeStatus:
            if st == ChangeStatus.APPROVED:
                continue
            cr = self._make(status=st)
            assert cr.status == st

    def test_scheduled_at_optional(self):
        cr = self._make()
        assert cr.scheduled_at is None

    def test_serialization_round_trip(self, sample_change_request):
        data = sample_change_request.model_dump(mode="json")
        restored = ChangeRequest(**data)
        assert restored.id == sample_change_request.id


# ===========================================================================
# RemediationPlan / RemediationStep
# ===========================================================================


class TestRemediationStep:
    def _make(self, **kwargs):
        defaults = dict(order=1, action="Restart nginx service")
        defaults.update(kwargs)
        return RemediationStep(**defaults)

    def test_basic_creation(self):
        step = self._make()
        assert step.order == 1
        assert step.requires_approval is False
        assert step.is_destructive is False

    def test_order_must_be_positive(self):
        with pytest.raises(ValidationError):
            self._make(order=0)

    def test_timeout_default(self):
        step = self._make()
        assert step.timeout_seconds == 60

    def test_timeout_min(self):
        with pytest.raises(ValidationError):
            self._make(timeout_seconds=0)

    def test_command_optional(self):
        step = self._make()
        assert step.command is None
        step2 = self._make(command="systemctl restart nginx")
        assert step2.command == "systemctl restart nginx"


class TestRemediationPlan:
    def _step(self, order=1):
        return RemediationStep(order=order, action=f"Step {order}")

    def _make(self, **kwargs):
        defaults = dict(
            summary="Restart database connection pool to clear exhausted connections.",
            steps=[self._step(1)],
            estimated_duration_seconds=120,
        )
        defaults.update(kwargs)
        return RemediationPlan(**defaults)

    def test_basic_creation(self):
        plan = self._make()
        assert plan.approved is False
        assert plan.executed is False
        assert plan.risk_level == RiskLevel.LOW

    def test_steps_required_non_empty(self):
        with pytest.raises(ValidationError):
            self._make(steps=[])

    def test_step_count_property(self):
        plan = self._make(steps=[self._step(1), self._step(2), self._step(3)])
        assert plan.step_count == 3

    def test_has_rollback_false_when_empty(self):
        plan = self._make()
        assert plan.has_rollback is False

    def test_has_rollback_true_when_populated(self):
        plan = self._make(rollback_steps=[self._step(1)])
        assert plan.has_rollback is True

    def test_estimated_duration_non_negative(self):
        with pytest.raises(ValidationError):
            self._make(estimated_duration_seconds=-1)

    def test_id_auto_generated(self):
        plan = self._make()
        assert uuid.UUID(plan.id)

    def test_execution_result_optional(self):
        plan = self._make()
        assert plan.execution_result is None


# ===========================================================================
# Enum completeness checks
# ===========================================================================


class TestEnums:
    def test_task_priority_values(self):
        values = {p.value for p in TaskPriority}
        assert values == {"low", "medium", "high", "critical"}

    def test_task_type_values(self):
        expected = {
            "incident_response", "change_management", "compliance_check",
            "infrastructure_monitoring", "patch_management",
            "capacity_planning", "security_scan", "backup_verification", "general",
        }
        assert {t.value for t in TaskType} == expected

    def test_task_status_values(self):
        values = {s.value for s in TaskStatus}
        assert "pending" in values
        assert "awaiting_approval" in values

    def test_alert_severity_values(self):
        values = {s.value for s in AlertSeverity}
        assert values == {"info", "warning", "error", "critical"}

    def test_risk_level_values(self):
        values = {r.value for r in RiskLevel}
        assert values == {"low", "medium", "high", "very_high"}

    def test_change_status_values(self):
        values = {s.value for s in ChangeStatus}
        assert "draft" in values
        assert "rolled_back" in values

    def test_service_status_values(self):
        values = {s.value for s in ServiceStatus}
        assert values == {"running", "stopped", "degraded", "unknown"}
