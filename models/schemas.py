"""
models/schemas.py
Pydantic data models for the Enterprise IT-Automation AI Agent.
All models use Pydantic v2 semantics.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


# ---------------------------------------------------------------------------
# Shared enums
# ---------------------------------------------------------------------------

class TaskPriority(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class TaskType(str, Enum):
    INCIDENT_RESPONSE = "incident_response"
    CHANGE_MANAGEMENT = "change_management"
    COMPLIANCE_CHECK = "compliance_check"
    INFRASTRUCTURE_MONITORING = "infrastructure_monitoring"
    PATCH_MANAGEMENT = "patch_management"
    CAPACITY_PLANNING = "capacity_planning"
    SECURITY_SCAN = "security_scan"
    BACKUP_VERIFICATION = "backup_verification"
    GENERAL = "general"


class TaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    AWAITING_APPROVAL = "awaiting_approval"


class TaskOutcome(str, Enum):
    SUCCESS = "success"
    FAILURE = "failure"
    PARTIAL = "partial"
    SKIPPED = "skipped"


class AlertSeverity(str, Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"
    CRITICAL = "critical"


class RiskLevel(str, Enum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    VERY_HIGH = "very_high"


class ChangeStatus(str, Enum):
    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    REJECTED = "rejected"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    ROLLED_BACK = "rolled_back"


class ServiceStatus(str, Enum):
    RUNNING = "running"
    STOPPED = "stopped"
    DEGRADED = "degraded"
    UNKNOWN = "unknown"


# ---------------------------------------------------------------------------
# Helper base
# ---------------------------------------------------------------------------

class TimestampedModel(BaseModel):
    """Base model that auto-sets created_at."""

    model_config = ConfigDict()

    created_at: datetime = Field(
        default_factory=lambda: datetime.now(timezone.utc),
        description="UTC timestamp when the record was created",
    )


# ---------------------------------------------------------------------------
# IT Task
# ---------------------------------------------------------------------------

class ITTask(TimestampedModel):
    """
    Represents a single IT automation task submitted to the agent system.
    """

    id: str = Field(
        default_factory=lambda: str(uuid.uuid4()),
        description="Unique task identifier (UUID)",
    )
    title: str = Field(..., min_length=3, max_length=200, description="Short human-readable title")
    description: str = Field(..., min_length=10, description="Full task description / intent")
    priority: TaskPriority = Field(default=TaskPriority.MEDIUM)
    type: TaskType = Field(default=TaskType.GENERAL)
    target_system: str = Field(..., description="Hostname, IP, or logical system name")
    target_systems: list[str] = Field(
        default_factory=list,
        description="Additional target systems (for multi-host tasks)",
    )
    status: TaskStatus = Field(default=TaskStatus.PENDING)
    tags: list[str] = Field(default_factory=list, description="Freeform tags for filtering")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Arbitrary extra context")
    requester: str = Field(default="system", description="User or system that submitted the task")
    due_at: datetime | None = Field(default=None, description="Optional deadline")

    @field_validator("target_system")
    @classmethod
    def _strip_target(cls, v: str) -> str:
        return v.strip()

    @property
    def all_targets(self) -> list[str]:
        return [self.target_system] + self.target_systems


# ---------------------------------------------------------------------------
# Task Result
# ---------------------------------------------------------------------------

class TaskResult(TimestampedModel):
    """Outcome of an executed ITTask."""

    task_id: str = Field(..., description="ID of the parent ITTask")
    outcome: TaskOutcome
    summary: str = Field(..., description="Human-readable summary of what happened")
    logs: list[str] = Field(default_factory=list, description="Ordered log lines")
    artifacts: dict[str, str] = Field(
        default_factory=dict,
        description="Named artifacts (e.g. {'report': '/path/to/report.json'})",
    )
    duration_seconds: float | None = Field(default=None, ge=0)
    error: str | None = Field(default=None, description="Error message if outcome is FAILURE")
    remediation_applied: bool = Field(default=False)
    agent_name: str = Field(default="", description="CrewAI agent that executed the task")


# ---------------------------------------------------------------------------
# System Info
# ---------------------------------------------------------------------------

class ServiceInfo(BaseModel):
    """State of a single OS-level service."""

    name: str
    status: ServiceStatus = ServiceStatus.UNKNOWN
    pid: int | None = None
    uptime_seconds: int | None = None
    port: int | None = None


class SystemMetrics(BaseModel):
    """Point-in-time resource utilisation snapshot."""

    cpu_percent: float = Field(ge=0, le=100)
    memory_total_mb: float = Field(ge=0)
    memory_used_mb: float = Field(ge=0)
    memory_percent: float = Field(ge=0, le=100)
    disk_total_gb: float = Field(ge=0)
    disk_used_gb: float = Field(ge=0)
    disk_percent: float = Field(ge=0, le=100)
    network_bytes_sent: int = Field(ge=0)
    network_bytes_recv: int = Field(ge=0)
    load_average_1m: float | None = None
    load_average_5m: float | None = None
    load_average_15m: float | None = None


class SystemInfo(TimestampedModel):
    """Full snapshot of a monitored system."""

    hostname: str
    ip_address: str = ""
    os_name: str = Field(..., description="e.g. 'Ubuntu 22.04 LTS'")
    os_version: str = ""
    kernel_version: str = ""
    architecture: str = ""
    uptime_seconds: int | None = None
    services: list[ServiceInfo] = Field(default_factory=list)
    metrics: SystemMetrics | None = None
    tags: list[str] = Field(default_factory=list)
    is_reachable: bool = True


# ---------------------------------------------------------------------------
# Alert
# ---------------------------------------------------------------------------

class Alert(TimestampedModel):
    """An alert raised by monitoring infrastructure or an agent."""

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    severity: AlertSeverity
    source: str = Field(..., description="System or service that raised the alert")
    message: str = Field(..., min_length=5)
    details: dict[str, Any] = Field(default_factory=dict)
    resolved: bool = False
    resolved_at: datetime | None = None
    linked_task_id: str | None = Field(default=None, description="IT task created in response")
    acknowledged_by: str | None = None

    @model_validator(mode="after")
    def _resolved_requires_timestamp(self) -> "Alert":
        if self.resolved and self.resolved_at is None:
            self.resolved_at = datetime.now(timezone.utc)
        return self


# ---------------------------------------------------------------------------
# Change Request
# ---------------------------------------------------------------------------

class ChangeRequest(TimestampedModel):
    """
    IT Change Request (CR) used in change-management workflows.
    Loosely follows ITIL change management concepts.
    """

    id: str = Field(
        default_factory=lambda: f"CR-{uuid.uuid4().hex[:8].upper()}",
        description="Human-readable CR identifier",
    )
    title: str = Field(..., min_length=5, max_length=200)
    description: str = Field(..., min_length=20)
    risk_level: RiskLevel = Field(default=RiskLevel.MEDIUM)
    status: ChangeStatus = Field(default=ChangeStatus.DRAFT)
    target_systems: list[str] = Field(..., min_length=1)
    scheduled_at: datetime | None = None
    approver: str = Field(default="", description="Name / email of the change approver")
    approved_at: datetime | None = None
    requester: str = Field(default="system")
    impact_description: str = Field(default="", description="Expected user / service impact")
    rollback_plan: str = Field(default="", description="Steps to undo the change if it fails")
    test_plan: str = Field(default="", description="Validation steps post-change")
    linked_task_id: str | None = None
    tags: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _approved_requires_approver(self) -> "ChangeRequest":
        if self.status == ChangeStatus.APPROVED and not self.approver:
            raise ValueError("An approved ChangeRequest must have an approver.")
        return self


# ---------------------------------------------------------------------------
# Remediation Plan
# ---------------------------------------------------------------------------

class RemediationStep(BaseModel):
    """A single step in a remediation plan."""

    order: int = Field(ge=1)
    action: str = Field(..., description="Human-readable description of the action")
    command: str | None = Field(default=None, description="Shell command or API call")
    target_system: str = ""
    expected_outcome: str = ""
    timeout_seconds: int = Field(default=60, ge=1)
    requires_approval: bool = False
    is_destructive: bool = False


class RemediationPlan(TimestampedModel):
    """
    A structured plan for remediating an incident or alert,
    including rollback capability and estimated duration.
    """

    id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    linked_alert_id: str | None = None
    linked_task_id: str | None = None
    summary: str = Field(..., description="What this plan fixes and how")
    steps: list[RemediationStep] = Field(..., min_length=1)
    rollback_steps: list[RemediationStep] = Field(
        default_factory=list,
        description="Ordered steps to undo all changes if remediation fails",
    )
    estimated_duration_seconds: int = Field(ge=0, description="Best-effort time estimate")
    risk_level: RiskLevel = Field(default=RiskLevel.LOW)
    approved: bool = False
    executed: bool = False
    execution_result: TaskResult | None = None

    @property
    def step_count(self) -> int:
        return len(self.steps)

    @property
    def has_rollback(self) -> bool:
        return len(self.rollback_steps) > 0
