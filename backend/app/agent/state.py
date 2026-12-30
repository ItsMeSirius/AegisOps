"""
LangGraph workflow state definition for the 15-node ticket orchestration graph.

All fields MUST remain strictly JSON-serializable so LangGraph checkpointers and
``AgentWorkflowState.state_snapshot_json`` can persist and resume cleanly across
server restarts.
"""

from __future__ import annotations

from typing import Any, TypedDict


class TicketWorkflowState(TypedDict, total=False):
    """JSON-serializable state carried across the 15 LangGraph workflow nodes."""

    workflow_id: str
    thread_id: str
    ticket_id: str
    ticket_number: str
    actor_id: str | None
    actor_email: str | None
    actor_role: str | None
    subject: str
    description: str
    category: str
    affected_system: str
    urgency: str
    priority: str
    severity: str
    attachment_summary: str
    attachments: list[dict[str, Any]]
    messages_context: list[dict[str, Any]]
    prompt_injection_detected: bool
    injection_signals: list[str]
    wrapped_untrusted: dict[str, str]
    classification: dict[str, Any]
    missing_info_questions: list[str]
    diagnostic_plan: list[dict[str, Any]]
    diagnostic_results: list[dict[str, Any]]
    analysis_summary: dict[str, Any]
    investigation_session_id: str | None
    diagnosis: dict[str, Any]
    remediation_proposal_id: str | None
    remediation_plan: dict[str, Any]
    risk_assessment: dict[str, Any]
    requires_approval: bool
    approval_request_id: str | None
    approval_status: str | None
    execution_result: dict[str, Any]
    verification_result: dict[str, Any]
    resolution_outcome: str
    resolution_summary: str
    notifications_sent: list[dict[str, Any]]
    stage_history: list[dict[str, Any]]
    retry_count: int
    error: str | None
    is_fallback: bool
    provider_used: str
