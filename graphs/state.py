"""
LangGraph TypedDict state definitions for the Enterprise IT-Automation AI Agent.

All graph states inherit from ITAgentState and extend it with domain-specific
fields. Using ``TypedDict(..., total=False)`` allows LangGraph nodes to return
partial state updates cleanly while keeping every field JSON-serializable for
checkpointing.
"""

from __future__ import annotations

from typing import Any, Optional
from typing_extensions import TypedDict


class ITAgentState(TypedDict, total=False):
    """Base state shared across all IT-automation workflows."""

    messages: list[dict[str, Any]]
    task: dict[str, Any]
    context: dict[str, Any]
    current_agent: str
    results: list[dict[str, Any]]
    error: Optional[str]
    metadata: dict[str, Any]


class IncidentState(ITAgentState, total=False):
    """State for IncidentResponseGraph."""

    incident_id: str
    severity: str
    category: str
    affected_systems: list[str]
    root_cause: Optional[str]
    remediation_steps: list[dict[str, Any]]
    remediation_plan: Optional[dict[str, Any]]
    retry_count: int
    approval_status: Optional[str]
    resolved: bool


class ChangeState(ITAgentState, total=False):
    """State for ChangeManagementGraph."""

    change_id: str
    risk_level: str
    approval_status: Optional[str]
    rollback_plan: Optional[dict[str, Any]]
    validation_results: list[dict[str, Any]]
    maintenance_window: Optional[dict[str, Any]]
    change_steps: list[dict[str, Any]]
    backups: list[dict[str, Any]]
    rollback_triggered: bool
    lessons_learned: Optional[str]


class MonitoringState(ITAgentState, total=False):
    """State for ContinuousMonitoringGraph."""

    alerts: list[dict[str, Any]]
    metrics_snapshot: dict[str, Any]
    anomalies: list[dict[str, Any]]
    health_score: float
    poll_cycle: int
    last_report_time: Optional[str]
    incidents_created: list[str]
    health_report: Optional[dict[str, Any]]
