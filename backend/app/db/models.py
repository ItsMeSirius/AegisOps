"""
Normalized 14-table SQLAlchemy 2.0 ORM schema for the Enterprise Autonomous AI
IT Support & Incident Management System.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, utc_now


def _uuid_str() -> str:
    return str(uuid.uuid4())


class Role(Base):
    """RBAC role definitions (`employee`, `it_support_engineer`, `administrator`)."""

    __tablename__ = "roles"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    name: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    description: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    permissions_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    users: Mapped[list[User]] = relationship(back_populates="role")


class User(Base):
    """Authenticated enterprise portal users bound to an RBAC role."""

    __tablename__ = "users"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False, index=True)
    full_name: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[str] = mapped_column(String(128), nullable=False, default="General")
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("roles.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_login_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    role: Mapped[Role] = relationship(back_populates="users")
    created_tickets: Mapped[list[Ticket]] = relationship(
        back_populates="created_by",
        foreign_keys="Ticket.created_by_id",
    )
    assigned_tickets: Mapped[list[Ticket]] = relationship(
        back_populates="assigned_to",
        foreign_keys="Ticket.assigned_to_id",
    )
    messages: Mapped[list[TicketMessage]] = relationship(back_populates="sender")
    approval_decisions: Mapped[list[ApprovalDecision]] = relationship(
        back_populates="decided_by"
    )
    audit_logs: Mapped[list[AuditLog]] = relationship(back_populates="actor")

    @property
    def role_name(self) -> str | None:
        """Convenience accessor for the user's canonical role name."""
        return self.role.name if self.role is not None else None


class Ticket(Base):
    """Primary IT support / incident ticket entity."""

    __tablename__ = "tickets"
    __table_args__ = (
        CheckConstraint("reopen_count >= 0", name="reopen_count_non_negative"),
        Index("ix_tickets_status_priority", "status", "priority"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_number: Mapped[str] = mapped_column(
        String(32), unique=True, nullable=False, index=True
    )
    subject: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="general", index=True
    )
    affected_system: Mapped[str] = mapped_column(
        String(255), nullable=False, default="", index=True
    )
    urgency: Mapped[str] = mapped_column(String(32), nullable=False, default="medium")
    priority: Mapped[str] = mapped_column(String(32), nullable=False, default="P3", index=True)
    severity: Mapped[str] = mapped_column(String(32), nullable=False, default="medium")
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="open", index=True)
    created_by_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    assigned_to_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    attachments_json: Mapped[list[dict[str, Any]]] = mapped_column(
        JSON, nullable=False, default=list
    )
    resolution_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    reopen_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    created_by: Mapped[User] = relationship(
        back_populates="created_tickets",
        foreign_keys=[created_by_id],
    )
    assigned_to: Mapped[User | None] = relationship(
        back_populates="assigned_tickets",
        foreign_keys=[assigned_to_id],
    )
    messages: Mapped[list[TicketMessage]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketMessage.created_at",
    )
    classifications: Mapped[list[TicketClassification]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="TicketClassification.created_at",
    )
    investigations: Mapped[list[InvestigationSession]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="InvestigationSession.started_at",
    )
    diagnostics: Mapped[list[DiagnosticResult]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="DiagnosticResult.executed_at",
    )
    remediation_proposals: Mapped[list[RemediationProposal]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="RemediationProposal.created_at",
    )
    approval_requests: Mapped[list[ApprovalRequest]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="ApprovalRequest.created_at",
    )
    tool_executions: Mapped[list[ToolExecution]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="ToolExecution.executed_at",
    )
    workflow_states: Mapped[list[AgentWorkflowState]] = relationship(
        back_populates="ticket",
        cascade="all, delete-orphan",
        order_by="AgentWorkflowState.created_at",
    )


class TicketMessage(Base):
    """Chronological conversation entries and internal engineering notes on a ticket."""

    __tablename__ = "ticket_messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    sender_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    sender_type: Mapped[str] = mapped_column(String(32), nullable=False, default="user")
    message_type: Mapped[str] = mapped_column(String(32), nullable=False, default="comment")
    body: Mapped[str] = mapped_column(Text, nullable=False)
    is_internal: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    ticket: Mapped[Ticket] = relationship(back_populates="messages")
    sender: Mapped[User | None] = relationship(back_populates="messages")


class TicketClassification(Base):
    """AI/heuristic classification, confidence score, and prompt-injection screening output."""

    __tablename__ = "ticket_classifications"
    __table_args__ = (
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="classification_confidence_range",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    predicted_category: Mapped[str] = mapped_column(String(64), nullable=False)
    predicted_priority: Mapped[str] = mapped_column(String(32), nullable=False)
    predicted_severity: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    suggested_tools_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    prompt_injection_detected: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    injection_signals_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    llm_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    is_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    latency_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    ticket: Mapped[Ticket] = relationship(back_populates="classifications")


class InvestigationSession(Base):
    """Structured AI investigation separating confirmed evidence from assumptions."""

    __tablename__ = "investigation_sessions"
    __table_args__ = (
        CheckConstraint(
            "confidence >= 0.0 AND confidence <= 1.0",
            name="investigation_confidence_range",
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    workflow_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="running", index=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    confirmed_findings_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    probable_causes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    unverified_assumptions_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    recommended_next_steps_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    llm_provider: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    llm_model: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    is_fallback: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    ticket: Mapped[Ticket] = relationship(back_populates="investigations")
    diagnostic_results: Mapped[list[DiagnosticResult]] = relationship(
        back_populates="investigation_session"
    )
    remediation_proposals: Mapped[list[RemediationProposal]] = relationship(
        back_populates="investigation_session"
    )


class DiagnosticResult(Base):
    """Persisted output from allowlisted read-only diagnostic tools."""

    __tablename__ = "diagnostic_results"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    investigation_session_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("investigation_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_system: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    phase: Mapped[str] = mapped_column(String(32), nullable=False, default="initial")
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    findings_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    raw_output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    ticket: Mapped[Ticket] = relationship(back_populates="diagnostics")
    investigation_session: Mapped[InvestigationSession | None] = relationship(
        back_populates="diagnostic_results"
    )


class RemediationProposal(Base):
    """Policy-evaluated remediation plan item bound to a deterministic parameter hash."""

    __tablename__ = "remediation_proposals"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    investigation_session_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("investigation_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_system: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    parameters_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, default="medium")
    execution_category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="category_2_approval_required"
    )
    requires_approval: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    policy_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    rollback_plan: Mapped[str] = mapped_column(Text, nullable=False, default="")
    verification_checks_json: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=list
    )
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="proposed", index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    ticket: Mapped[Ticket] = relationship(back_populates="remediation_proposals")
    investigation_session: Mapped[InvestigationSession | None] = relationship(
        back_populates="remediation_proposals"
    )
    approval_request: Mapped[ApprovalRequest | None] = relationship(
        back_populates="proposal",
        uselist=False,
        cascade="all, delete-orphan",
    )
    tool_executions: Mapped[list[ToolExecution]] = relationship(back_populates="proposal")


class ApprovalRequest(Base):
    """Parameter-bound, expiring, single-use human approval challenge for Category 2 actions."""

    __tablename__ = "approval_requests"
    __table_args__ = (Index("ix_approval_requests_status_expires", "status", "expires_at"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    proposal_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("remediation_proposals.id", ondelete="CASCADE"),
        unique=True,
        nullable=False,
    )
    requested_by_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    action_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    target_system: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    parameters_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    nonce: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    risk_level: Mapped[str] = mapped_column(String(32), nullable=False, default="high")
    policy_reason: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    ticket: Mapped[Ticket] = relationship(back_populates="approval_requests")
    proposal: Mapped[RemediationProposal] = relationship(back_populates="approval_request")
    requested_by: Mapped[User | None] = relationship(foreign_keys=[requested_by_id])
    decisions: Mapped[list[ApprovalDecision]] = relationship(
        back_populates="approval_request",
        cascade="all, delete-orphan",
        order_by="ApprovalDecision.decided_at",
    )
    tool_executions: Mapped[list[ToolExecution]] = relationship(
        back_populates="approval_request"
    )


class ApprovalDecision(Base):
    """Immutable record of an authorized approver's decision and verified parameter hash."""

    __tablename__ = "approval_decisions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    approval_request_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("approval_requests.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    decided_by_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="RESTRICT"),
        nullable=False,
        index=True,
    )
    decision: Mapped[str] = mapped_column(String(32), nullable=False)
    comment: Mapped[str] = mapped_column(Text, nullable=False, default="")
    verified_parameters_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )

    approval_request: Mapped[ApprovalRequest] = relationship(back_populates="decisions")
    decided_by: Mapped[User] = relationship(back_populates="approval_decisions")


class ToolExecution(Base):
    """Execution log for remediation actions (with policy/approval verification metadata)."""

    __tablename__ = "tool_executions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    proposal_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("remediation_proposals.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    approval_request_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("approval_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    executed_by_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    tool_name: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    execution_category: Mapped[str] = mapped_column(
        String(64), nullable=False, default="category_1_auto"
    )
    parameters_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    parameters_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    output_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_simulated: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    executed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    ticket: Mapped[Ticket] = relationship(back_populates="tool_executions")
    proposal: Mapped[RemediationProposal | None] = relationship(back_populates="tool_executions")
    approval_request: Mapped[ApprovalRequest | None] = relationship(
        back_populates="tool_executions"
    )
    executed_by: Mapped[User | None] = relationship(foreign_keys=[executed_by_id])


class AuditLog(Base):
    """Append-only operational and security audit trail."""

    __tablename__ = "audit_logs"
    __table_args__ = (
        Index("ix_audit_logs_resource", "resource_type", "resource_id"),
        Index("ix_audit_logs_event_created", "event_type", "created_at"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    actor_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor_role: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resource_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    resource_id: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    ticket_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    outcome: Mapped[str] = mapped_column(String(32), nullable=False, default="success")
    ip_address: Mapped[str | None] = mapped_column(String(64), nullable=True)
    details_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, index=True
    )

    actor: Mapped[User | None] = relationship(back_populates="audit_logs")


class AgentWorkflowState(Base):
    """Persisted LangGraph state checkpoints for resumable human-in-the-loop workflows."""

    __tablename__ = "agent_workflow_states"
    __table_args__ = (
        CheckConstraint("retry_count >= 0", name="workflow_retry_count_non_negative"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    workflow_id: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    ticket_id: Mapped[str] = mapped_column(
        String(36),
        ForeignKey("tickets.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    thread_id: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    current_node: Mapped[str] = mapped_column(
        String(128), nullable=False, default="receive_ticket"
    )
    next_nodes_json: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    status: Mapped[str] = mapped_column(String(48), nullable=False, default="running", index=True)
    state_snapshot_json: Mapped[dict[str, Any]] = mapped_column(
        JSON, nullable=False, default=dict
    )
    pending_approval_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("approval_requests.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    retry_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    ticket: Mapped[Ticket] = relationship(back_populates="workflow_states")
    pending_approval: Mapped[ApprovalRequest | None] = relationship(
        foreign_keys=[pending_approval_id]
    )


class SystemConfiguration(Base):
    """JSON key/value store for dynamic risk policy, approval TTL, and simulated infra state."""

    __tablename__ = "system_configuration"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=_uuid_str)
    key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    value_json: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    updated_by_id: Mapped[str | None] = mapped_column(
        String(36),
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utc_now, onupdate=utc_now
    )

    updated_by: Mapped[User | None] = relationship(foreign_keys=[updated_by_id])


__all__ = [
    "AgentWorkflowState",
    "ApprovalDecision",
    "ApprovalRequest",
    "AuditLog",
    "DiagnosticResult",
    "InvestigationSession",
    "RemediationProposal",
    "Role",
    "SystemConfiguration",
    "Ticket",
    "TicketClassification",
    "TicketMessage",
    "ToolExecution",
    "User",
]
