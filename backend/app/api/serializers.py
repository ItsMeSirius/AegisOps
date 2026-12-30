"""
Shared ORM-to-Pydantic serialization helpers for REST API responses.
"""

from __future__ import annotations

from typing import Any

from app.core.security import RoleName
from app.db.models import (
    AgentWorkflowState,
    ApprovalDecision,
    ApprovalRequest,
    AuditLog,
    DiagnosticResult,
    InvestigationSession,
    RemediationProposal,
    Ticket,
    TicketClassification,
    TicketMessage,
    ToolExecution,
    User,
)
from app.schemas.api import (
    AgentWorkflowStateOut,
    ApprovalDecisionOut,
    ApprovalItemOut,
    AuditLogOut,
    DiagnosticResultOut,
    InvestigationSessionOut,
    RemediationProposalOut,
    TicketAttachmentOut,
    TicketClassificationOut,
    TicketMessageOut,
    TicketSummaryOut,
    ToolExecutionOut,
    UserOut,
)


def serialize_user(user: User) -> UserOut:
    """Serialize a ``User`` ORM instance into ``UserOut``."""
    role_name = user.role_name or RoleName.EMPLOYEE.value
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        department=user.department,
        role=role_name,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
        created_at=user.created_at,
    )


def serialize_attachments(raw_attachments: Any) -> list[TicketAttachmentOut]:
    """Safely normalize ``Ticket.attachments_json`` into ``TicketAttachmentOut`` items."""
    if not isinstance(raw_attachments, list):
        return []
    result: list[TicketAttachmentOut] = []
    for item in raw_attachments:
        if isinstance(item, dict) and item.get("filename"):
            result.append(
                TicketAttachmentOut(
                    filename=str(item.get("filename", "")),
                    stored_filename=(
                        str(item["stored_filename"])
                        if item.get("stored_filename") is not None
                        else None
                    ),
                    content_type=(
                        str(item["content_type"])
                        if item.get("content_type") is not None
                        else None
                    ),
                    size_bytes=(
                        int(item["size_bytes"])
                        if item.get("size_bytes") is not None
                        else None
                    ),
                    uploaded_by=(
                        str(item["uploaded_by"])
                        if item.get("uploaded_by") is not None
                        else None
                    ),
                    uploaded_at=(
                        str(item["uploaded_at"])
                        if item.get("uploaded_at") is not None
                        else None
                    ),
                )
            )
    return result


def serialize_ticket_summary(
    ticket: Ticket,
    *,
    ai_investigation_status: str | None = None,
    latest_workflow_status: str | None = None,
) -> TicketSummaryOut:
    """Serialize a ``Ticket`` ORM row (including creator/assignee/workflow metadata)."""
    created_by = getattr(ticket, "created_by", None)
    assigned_to = getattr(ticket, "assigned_to", None)

    resolved_inv_status = ai_investigation_status
    if resolved_inv_status is None:
        if ticket.status in ("resolved", "closed"):
            resolved_inv_status = "completed"
        else:
            investigations = getattr(ticket, "investigations", None) or []
            if investigations:
                latest_inv = max(investigations, key=lambda i: i.started_at)
                resolved_inv_status = latest_inv.status
            else:
                resolved_inv_status = "not_started"

    resolved_wf_status = latest_workflow_status
    if resolved_wf_status is None:
        workflow_states = getattr(ticket, "workflow_states", None) or []
        if workflow_states:
            latest_wf = max(workflow_states, key=lambda w: w.created_at)
            resolved_wf_status = latest_wf.status

    return TicketSummaryOut(
        id=ticket.id,
        ticket_number=ticket.ticket_number,
        subject=ticket.subject,
        description=ticket.description,
        category=ticket.category,
        affected_system=ticket.affected_system,
        urgency=ticket.urgency,
        priority=ticket.priority,
        severity=ticket.severity,
        status=ticket.status,
        created_by_id=ticket.created_by_id,
        created_by_email=created_by.email if created_by is not None else None,
        created_by_name=created_by.full_name if created_by is not None else None,
        assigned_to_id=ticket.assigned_to_id,
        assigned_to_email=assigned_to.email if assigned_to is not None else None,
        assigned_to_name=assigned_to.full_name if assigned_to is not None else None,
        attachments_json=serialize_attachments(ticket.attachments_json),
        resolution_summary=ticket.resolution_summary,
        verification_outcome=ticket.verification_outcome,
        reopen_count=ticket.reopen_count,
        ai_investigation_status=resolved_inv_status,
        latest_workflow_status=resolved_wf_status,
        created_at=ticket.created_at,
        updated_at=ticket.updated_at,
        resolved_at=ticket.resolved_at,
    )


def serialize_ticket_message(msg: TicketMessage) -> TicketMessageOut:
    """Serialize a ``TicketMessage`` ORM row."""
    sender = getattr(msg, "sender", None)
    if msg.sender_type == "ai_agent":
        sender_name = "Kestrel Softwares AI Agent"
        sender_email = None
    elif msg.sender_type == "system":
        sender_name = "System"
        sender_email = None
    else:
        sender_name = sender.full_name if sender is not None else None
        sender_email = sender.email if sender is not None else None
    return TicketMessageOut(
        id=msg.id,
        ticket_id=msg.ticket_id,
        sender_id=msg.sender_id,
        sender_email=sender_email,
        sender_name=sender_name,
        sender_type=msg.sender_type,
        message_type=msg.message_type,
        body=msg.body,
        is_internal=msg.is_internal,
        metadata_json=dict(msg.metadata_json or {}),
        created_at=msg.created_at,
    )


def serialize_classification(item: TicketClassification) -> TicketClassificationOut:
    """Serialize a ``TicketClassification`` ORM row."""
    return TicketClassificationOut.model_validate(item)


def serialize_investigation(item: InvestigationSession) -> InvestigationSessionOut:
    """Serialize an ``InvestigationSession`` ORM row."""
    return InvestigationSessionOut.model_validate(item)


def serialize_diagnostic(item: DiagnosticResult) -> DiagnosticResultOut:
    """Serialize a ``DiagnosticResult`` ORM row."""
    return DiagnosticResultOut.model_validate(item)


def serialize_proposal(item: RemediationProposal) -> RemediationProposalOut:
    """Serialize a ``RemediationProposal`` ORM row."""
    return RemediationProposalOut.model_validate(item)


def serialize_tool_execution(item: ToolExecution) -> ToolExecutionOut:
    """Serialize a ``ToolExecution`` ORM row."""
    return ToolExecutionOut.model_validate(item)


def serialize_workflow_state(item: AgentWorkflowState) -> AgentWorkflowStateOut:
    """Serialize an ``AgentWorkflowState`` ORM row."""
    return AgentWorkflowStateOut.model_validate(item)


def serialize_approval_decision(decision: ApprovalDecision) -> ApprovalDecisionOut:
    """Serialize an ``ApprovalDecision`` ORM row."""
    decider = getattr(decision, "decided_by", None)
    return ApprovalDecisionOut(
        id=decision.id,
        approval_request_id=decision.approval_request_id,
        decided_by_id=decision.decided_by_id,
        decided_by_email=decider.email if decider is not None else None,
        decided_by_name=decider.full_name if decider is not None else None,
        decision=decision.decision,
        comment=decision.comment,
        verified_parameters_hash=decision.verified_parameters_hash,
        decided_at=decision.decided_at,
    )


def serialize_approval(approval: ApprovalRequest) -> ApprovalItemOut:
    """Serialize an ``ApprovalRequest`` ORM row with ticket & proposal context."""
    ticket = getattr(approval, "ticket", None)
    proposal = getattr(approval, "proposal", None)
    decisions = getattr(approval, "decisions", None) or []

    ai_reasoning = proposal.description if proposal is not None else None
    return ApprovalItemOut(
        id=approval.id,
        ticket_id=approval.ticket_id,
        ticket_number=ticket.ticket_number if ticket is not None else None,
        ticket_subject=ticket.subject if ticket is not None else None,
        proposal_id=approval.proposal_id,
        requested_by_id=approval.requested_by_id,
        action_name=approval.action_name,
        target_system=approval.target_system,
        parameters_json=dict(approval.parameters_json or {}),
        parameters_hash=approval.parameters_hash,
        risk_level=approval.risk_level,
        policy_reason=approval.policy_reason,
        ai_reasoning=ai_reasoning,
        status=approval.status,
        expires_at=approval.expires_at,
        consumed_at=approval.consumed_at,
        created_at=approval.created_at,
        decisions=[serialize_approval_decision(d) for d in decisions],
    )


def serialize_audit_log(entry: AuditLog) -> AuditLogOut:
    """Serialize an ``AuditLog`` ORM row."""
    return AuditLogOut.model_validate(entry)
