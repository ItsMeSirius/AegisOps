"""
Pydantic v2 request and response schemas for all REST API endpoints.
"""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator, model_validator


def _ensure_utc(value: Any) -> Any:
    """Attach UTC tzinfo to naive datetimes (e.g. from SQLite) so JSON includes Z/+00:00."""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc)
    return value


UtcDatetime = Annotated[datetime, BeforeValidator(_ensure_utc)]

_EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def _validate_email_str(value: str) -> str:
    cleaned = value.strip().lower()
    if not _EMAIL_RE.match(cleaned):
        raise ValueError("Invalid email address format.")
    return cleaned


# ==============================================================================
# Auth & User Schemas
# ==============================================================================


class LoginRequest(BaseModel):
    """Credentials payload for ``POST /api/v1/auth/login``."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=1, max_length=72)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        return _validate_email_str(value)


class RegisterRequest(BaseModel):
    """Registration payload for ``POST /api/v1/auth/register`` (always creates ``employee``)."""

    email: str = Field(..., min_length=3, max_length=255)
    password: str = Field(..., min_length=8, max_length=72)
    full_name: str = Field(..., min_length=2, max_length=255)
    department: str = Field(default="General", min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _clean_email(cls, value: str) -> str:
        return _validate_email_str(value)

    @field_validator("full_name", "department")
    @classmethod
    def _strip_text(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Field must not be blank.")
        return cleaned


class UserOut(BaseModel):
    """Public representation of an enterprise portal user."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    full_name: str
    department: str
    role: str
    is_active: bool
    last_login_at: UtcDatetime | None = None
    created_at: UtcDatetime


class TokenResponse(BaseModel):
    """JWT access token response returned on login or registration."""

    access_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserOut


# ==============================================================================
# Ticket & Workflow Artifact Schemas
# ==============================================================================


class TicketAttachmentOut(BaseModel):
    """Metadata for a file attached to a support ticket."""

    filename: str
    stored_filename: str | None = None
    content_type: str | None = None
    size_bytes: int | None = None
    uploaded_by: str | None = None
    uploaded_at: str | None = None


class TicketCreate(BaseModel):
    """Request body for ``POST /api/v1/tickets``."""

    subject: str = Field(..., min_length=3, max_length=255)
    description: str = Field(..., min_length=5, max_length=10000)
    category: str = Field(default="other", min_length=1, max_length=64)
    affected_system: str = Field(default="", max_length=255)
    urgency: Literal["low", "medium", "high", "critical"] = "medium"
    auto_investigate: bool = True

    @field_validator("subject", "description", "affected_system")
    @classmethod
    def _strip_whitespace(cls, value: str) -> str:
        return value.strip()

    @field_validator("category")
    @classmethod
    def _normalize_category(cls, value: str) -> str:
        cleaned = value.strip().lower().replace(" ", "_")
        return cleaned or "other"

    @field_validator("urgency", mode="before")
    @classmethod
    def _normalize_urgency(cls, value: Any) -> str:
        return str(value or "medium").strip().lower()


class TicketReopenRequest(BaseModel):
    """Request body for ``POST /api/v1/tickets/{ticket_id}/reopen``."""

    reason: str = Field(..., min_length=3, max_length=2000)

    @field_validator("reason")
    @classmethod
    def _strip_reason(cls, value: str) -> str:
        cleaned = value.strip()
        if len(cleaned) < 3:
            raise ValueError("Reopen reason must be at least 3 characters.")
        return cleaned


class TicketConfirmRequest(BaseModel):
    """Request body for ``POST /api/v1/tickets/{ticket_id}/confirm-resolution``."""

    resolved: bool
    comment: str = Field(default="", max_length=2000)


class TicketMessageCreate(BaseModel):
    """Request body for ``POST /api/v1/tickets/{ticket_id}/messages``."""

    body: str = Field(..., min_length=1, max_length=10000)
    is_internal: bool = False

    @field_validator("body")
    @classmethod
    def _strip_body(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Message body must not be empty.")
        return cleaned


class TicketMessageOut(BaseModel):
    """Serialized conversation entry on a ticket."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    sender_id: str | None = None
    sender_email: str | None = None
    sender_name: str | None = None
    sender_type: str
    message_type: str
    body: str
    is_internal: bool
    metadata_json: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime


class TicketClassificationOut(BaseModel):
    """Serialized AI/heuristic classification and prompt-injection screening output."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    predicted_category: str
    predicted_priority: str
    predicted_severity: str
    confidence: float
    rationale: str
    suggested_tools_json: list[str] = Field(default_factory=list)
    prompt_injection_detected: bool
    injection_signals_json: list[str] = Field(default_factory=list)
    llm_provider: str
    llm_model: str
    is_fallback: bool
    latency_ms: float | None = None
    created_at: UtcDatetime


class InvestigationSessionOut(BaseModel):
    """Serialized structured AI investigation separating confirmed facts from assumptions."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    workflow_id: str | None = None
    status: str
    summary: str
    confirmed_findings_json: list[str] = Field(default_factory=list)
    probable_causes_json: list[str] = Field(default_factory=list)
    unverified_assumptions_json: list[str] = Field(default_factory=list)
    recommended_next_steps_json: list[str] = Field(default_factory=list)
    confidence: float
    llm_provider: str
    llm_model: str
    is_fallback: bool
    started_at: UtcDatetime
    completed_at: UtcDatetime | None = None


class DiagnosticResultOut(BaseModel):
    """Serialized output from an allowlisted Category 1 diagnostic tool."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    investigation_session_id: str | None = None
    tool_name: str
    target_system: str
    phase: str
    parameters_json: dict[str, Any] = Field(default_factory=dict)
    status: str
    findings_json: dict[str, Any] = Field(default_factory=dict)
    raw_output_json: dict[str, Any] = Field(default_factory=dict)
    is_simulated: bool
    duration_ms: float | None = None
    executed_at: UtcDatetime


class RemediationProposalOut(BaseModel):
    """Serialized remediation proposal bound to a deterministic SHA-256 parameter hash."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    investigation_session_id: str | None = None
    title: str
    description: str
    tool_name: str
    target_system: str
    parameters_json: dict[str, Any] = Field(default_factory=dict)
    parameters_hash: str
    risk_level: str
    execution_category: str
    requires_approval: bool
    policy_reason: str
    rollback_plan: str
    verification_checks_json: list[str] = Field(default_factory=list)
    status: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ToolExecutionOut(BaseModel):
    """Serialized execution record for remediation actions."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    proposal_id: str | None = None
    approval_request_id: str | None = None
    executed_by_id: str | None = None
    tool_name: str
    execution_category: str
    parameters_json: dict[str, Any] = Field(default_factory=dict)
    parameters_hash: str
    status: str
    output_json: dict[str, Any] = Field(default_factory=dict)
    error_message: str | None = None
    is_simulated: bool
    duration_ms: float | None = None
    executed_at: UtcDatetime


class AgentWorkflowStateOut(BaseModel):
    """Serialized persisted LangGraph workflow checkpoint."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    workflow_id: str
    ticket_id: str
    thread_id: str
    current_node: str
    next_nodes_json: list[str] = Field(default_factory=list)
    status: str
    state_snapshot_json: dict[str, Any] = Field(default_factory=dict)
    pending_approval_id: str | None = None
    retry_count: int
    last_error: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime


class TicketSummaryOut(BaseModel):
    """Summary representation of a ticket for list, dashboard, and header views."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_number: str
    subject: str
    description: str
    category: str
    affected_system: str
    urgency: str
    priority: str
    severity: str
    status: str
    created_by_id: str
    created_by_email: str | None = None
    created_by_name: str | None = None
    assigned_to_id: str | None = None
    assigned_to_email: str | None = None
    assigned_to_name: str | None = None
    attachments_json: list[TicketAttachmentOut] = Field(default_factory=list)
    resolution_summary: str | None = None
    verification_outcome: str | None = None
    reopen_count: int = 0
    ai_investigation_status: str | None = None
    latest_workflow_status: str | None = None
    created_at: UtcDatetime
    updated_at: UtcDatetime
    resolved_at: UtcDatetime | None = None


class TicketListResponse(BaseModel):
    """Paginated/filtered ticket list payload."""

    items: list[TicketSummaryOut]
    total: int


class AttachmentUploadResponse(BaseModel):
    """Response returned after uploading a sanitized file attachment to a ticket."""

    filename: str
    stored_filename: str
    content_type: str
    size_bytes: int
    attachments: list[TicketAttachmentOut]


# ==============================================================================
# Approval Schemas
# ==============================================================================


class ApprovalDecisionRequest(BaseModel):
    """Human decision payload for ``POST /api/v1/approvals/{approval_id}/decision``."""

    decision: Literal["approved", "rejected", "modification_requested"]
    comment: str = Field(default="", max_length=2000)
    modified_parameters: dict[str, Any] | None = None


class ApprovalDecisionOut(BaseModel):
    """Immutable audit record of an approval decision."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    approval_request_id: str
    decided_by_id: str
    decided_by_email: str | None = None
    decided_by_name: str | None = None
    decision: str
    comment: str
    verified_parameters_hash: str
    decided_at: UtcDatetime


class ApprovalItemOut(BaseModel):
    """Serialized parameter-bound human approval challenge."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    ticket_id: str
    ticket_number: str | None = None
    ticket_subject: str | None = None
    proposal_id: str
    requested_by_id: str | None = None
    action_name: str
    target_system: str
    parameters_json: dict[str, Any] = Field(default_factory=dict)
    parameters_hash: str
    risk_level: str
    policy_reason: str
    ai_reasoning: str | None = None
    status: str
    expires_at: UtcDatetime
    consumed_at: UtcDatetime | None = None
    created_at: UtcDatetime
    decisions: list[ApprovalDecisionOut] = Field(default_factory=list)


class ApprovalListResponse(BaseModel):
    """List of approval challenges returned by ``GET /api/v1/approvals``."""

    items: list[ApprovalItemOut]
    total: int


class ApprovalDecisionResponse(BaseModel):
    """Result of an approval decision (and synchronous workflow resume when approved)."""

    approval: ApprovalItemOut
    execution: ToolExecutionOut | None = None
    workflow_status: str | None = None
    verification_outcome: str | None = None
    message: str = ""


# ==============================================================================
# Audit Log Schemas
# ==============================================================================


class AuditLogOut(BaseModel):
    """Immutable operational and security audit log entry."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    event_type: str
    actor_id: str | None = None
    actor_email: str | None = None
    actor_role: str | None = None
    resource_type: str
    resource_id: str | None = None
    ticket_id: str | None = None
    action: str
    outcome: str
    ip_address: str | None = None
    details_json: dict[str, Any] = Field(default_factory=dict)
    created_at: UtcDatetime


class AuditLogListResponse(BaseModel):
    """List of audit entries returned by ``GET /api/v1/audit``."""

    items: list[AuditLogOut]
    total: int


class TicketDetailResponse(BaseModel):
    """Full investigation bundle for a single ticket."""

    ticket: TicketSummaryOut
    classification: TicketClassificationOut | None = None
    classifications: list[TicketClassificationOut] = Field(default_factory=list)
    investigations: list[InvestigationSessionOut] = Field(default_factory=list)
    diagnostics: list[DiagnosticResultOut] = Field(default_factory=list)
    remediation_proposals: list[RemediationProposalOut] = Field(default_factory=list)
    approval_requests: list[ApprovalItemOut] = Field(default_factory=list)
    tool_executions: list[ToolExecutionOut] = Field(default_factory=list)
    messages: list[TicketMessageOut] = Field(default_factory=list)
    workflow_states: list[AgentWorkflowStateOut] = Field(default_factory=list)
    audit_logs: list[AuditLogOut] = Field(default_factory=list)


# ==============================================================================
# Tool & Diagnostic Schemas
# ==============================================================================


class ToolSpecOut(BaseModel):
    """Registered diagnostic or remediation tool specification."""

    name: str
    domain: str
    description: str
    execution_category: str
    risk_level: str
    is_read_only: bool = False
    is_simulated: bool = True
    parameters_schema: dict[str, Any] = Field(default_factory=dict)


class DiagnosticRunRequest(BaseModel):
    """Request body for ``POST /api/v1/tickets/{ticket_id}/diagnostics/{tool_name}``."""

    parameters: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _accept_flat_or_nested_parameters(cls, data: Any) -> Any:
        if isinstance(data, dict) and "parameters" not in data:
            return {"parameters": data}
        return data


# ==============================================================================
# Dashboard Schemas
# ==============================================================================


class DashboardSummaryOut(BaseModel):
    """Operational metrics and incident distributions computed from the database."""

    total_tickets: int
    open_tickets: int
    resolved_tickets: int
    pending_approvals: int
    critical_incidents: int
    avg_resolution_minutes: float | None = None
    ai_assisted_resolution_rate: float
    priority_distribution: dict[str, int]
    category_distribution: dict[str, int]
    status_distribution: dict[str, int]
    recent_incidents: list[TicketSummaryOut]


# ==============================================================================
# Chat Schemas
# ==============================================================================


class ChatRequest(BaseModel):
    """Authorized AI Support Chat query payload."""

    message: str = Field(..., min_length=1, max_length=4000)
    ticket_id: str | None = None

    @field_validator("message")
    @classmethod
    def _strip_message(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Chat message must not be empty.")
        return cleaned


class ChatResponse(BaseModel):
    """RBAC-scoped AI Support Chat response."""

    reply: str
    referenced_ticket_numbers: list[str] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)
    is_fallback: bool = False
    provider: str = ""
    model: str = ""


# ==============================================================================
# Admin & Health Schemas
# ==============================================================================


class PolicyConfigOut(BaseModel):
    """Risk governance policy persisted in ``system_configuration``."""

    approval_expiry_minutes: int
    max_retries: int
    confidence_threshold: float
    auto_remediate_low_risk: bool
    require_post_remediation_verification: bool = True
    allow_engineer_low_medium_approval: bool = False
    category_1_auto_tools: list[str]
    category_2_approval_tools: list[str]
    category_2_roles_required: list[str] = Field(default_factory=list)
    high_risk_roles_required: list[str] = Field(default_factory=list)
    critical_risk_roles_required: list[str] = Field(default_factory=list)


class PolicyUpdateRequest(BaseModel):
    """Partial update payload for ``PUT /api/v1/admin/policy``."""

    approval_expiry_minutes: int | None = Field(default=None, ge=1, le=1440)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    confidence_threshold: float | None = Field(default=None, ge=0.0, le=1.0)
    auto_remediate_low_risk: bool | None = None
    require_post_remediation_verification: bool | None = None
    allow_engineer_low_medium_approval: bool | None = None
    category_1_auto_tools: list[str] | None = None
    category_2_approval_tools: list[str] | None = None
    category_2_roles_required: list[str] | None = None
    high_risk_roles_required: list[str] | None = None
    critical_risk_roles_required: list[str] | None = None


class UserRoleUpdateRequest(BaseModel):
    """Role assignment payload for ``PATCH /api/v1/admin/users/{user_id}/role``."""

    role: Literal["employee", "it_support_engineer", "administrator"]


class HealthOut(BaseModel):
    """Public service health status without exposing secrets."""

    status: str
    database: str
    redis: str
    gemini_configured: bool
    environment: str
