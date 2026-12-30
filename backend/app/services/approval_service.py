"""
Parameter-bound, expiring, single-use human approval validation engine.

Provides cryptographic binding (SHA-256 over ``ticket_id + tool_name +
canonical JSON parameters``), single-use nonce + atomic consumption checks,
TTL expiration enforcement, tamper detection, and independent RBAC validation.
"""

from __future__ import annotations

import hmac
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    RoleName,
    canonical_action_hash,
    generate_approval_nonce,
    verify_action_hash,
)
from app.db.base import utc_now
from app.db.models import (
    ApprovalDecision,
    ApprovalRequest,
    RemediationProposal,
    Role,
    Ticket,
    ToolExecution,
    User,
)
from app.services.audit_service import record_audit_event
from app.services.policy import PolicyEngine, PolicyViolationError
from app.tools.registry import ToolParameterError, ToolRegistry

_FORBIDDEN_APPROVER_ROLES = frozenset({RoleName.EMPLOYEE.value, "ai_agent", ""})


class ApprovalError(RuntimeError):
    """Base domain exception for approval workflow failures."""


class ApprovalNotFoundError(ApprovalError):
    """Raised when an ``ApprovalRequest`` record cannot be located."""


class UnauthorizedApproverError(ApprovalError):
    """Raised when an inactive, employee, AI, or non-authorized user attempts to approve."""


class ApprovalExpiredError(ApprovalError):
    """Raised when an approval request has exceeded its expiration TTL."""


class ApprovalReplayError(ApprovalError):
    """Raised when an already-consumed approval is submitted for replay execution."""


class ApprovalTamperedError(ApprovalError):
    """Raised when action/parameter hashes mismatch across request, proposal, or decision."""


class ApprovalNotPendingError(ApprovalError):
    """Raised when an approval request is not in the expected pending/approved state."""


def _ensure_utc(dt: datetime) -> datetime:
    """Normalize SQLite naive datetimes and PostgreSQL aware datetimes to UTC."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _resolve_user_role(db: Session, user: User | None) -> str | None:
    if user is None:
        return None
    role_name = getattr(user, "role_name", None)
    if role_name is None and getattr(user, "role_id", None):
        role_name = db.scalar(select(Role.name).where(Role.id == user.role_id))
    return role_name


class ApprovalService:
    """Manages parameter-bound approval requests, human decisions, and gated execution."""

    @classmethod
    def create_approval_request(
        cls,
        db: Session,
        *,
        ticket: Ticket,
        proposal: RemediationProposal,
        requested_by: User | None = None,
    ) -> ApprovalRequest:
        """
        Create an expiring, nonce-protected, parameter-bound ``ApprovalRequest``
        linked to ``proposal`` and ``ticket``.
        """
        if proposal.ticket_id != ticket.id:
            raise ApprovalError(
                f"Proposal '{proposal.id}' belongs to ticket '{proposal.ticket_id}', not '{ticket.id}'."
            )

        existing = db.scalar(
            select(ApprovalRequest).where(ApprovalRequest.proposal_id == proposal.id)
        )
        if existing is not None:
            raise ApprovalError(
                f"ApprovalRequest already exists for proposal '{proposal.id}' (id={existing.id})."
            )

        try:
            validated_params = ToolRegistry.validate_parameters(
                proposal.tool_name, proposal.parameters_json
            )
            policy_decision = PolicyEngine.evaluate(
                db,
                proposal.tool_name,
                validated_params,
                ticket_priority=ticket.priority,
                ticket_severity=ticket.severity,
            )
        except (ToolParameterError, PolicyViolationError, Exception) as exc:
            raise ApprovalError(f"Cannot create approval request: {exc}") from exc

        action_hash = canonical_action_hash(ticket.id, proposal.tool_name, validated_params)
        if proposal.parameters_hash and not hmac.compare_digest(
            proposal.parameters_hash, action_hash
        ):
            raise ApprovalTamperedError(
                "Proposal parameters_hash does not match canonical hash of tool parameters."
            )

        proposal.parameters_json = validated_params
        proposal.parameters_hash = action_hash
        proposal.execution_category = policy_decision.execution_category
        proposal.risk_level = policy_decision.risk_level
        proposal.requires_approval = True
        proposal.policy_reason = policy_decision.reason
        proposal.status = "pending_approval"

        policy = PolicyEngine.get_policy(db)
        settings = get_settings()
        expiry_minutes = int(
            policy.get("approval_expiry_minutes", settings.APPROVAL_EXPIRY_MINUTES)
        )
        now = utc_now()
        target_system = (
            proposal.target_system
            or str(validated_params.get("host") or validated_params.get("username") or "")
        )

        approval = ApprovalRequest(
            ticket_id=ticket.id,
            proposal_id=proposal.id,
            requested_by_id=requested_by.id if requested_by is not None else None,
            action_name=proposal.tool_name,
            target_system=target_system,
            parameters_json=validated_params,
            parameters_hash=action_hash,
            nonce=generate_approval_nonce(),
            risk_level=policy_decision.risk_level,
            policy_reason=policy_decision.reason,
            status="pending",
            expires_at=now + timedelta(minutes=expiry_minutes),
        )
        db.add(approval)
        db.flush()

        record_audit_event(
            db,
            event_type="approval.requested",
            resource_type="approval_request",
            resource_id=approval.id,
            ticket_id=ticket.id,
            action="request_approval",
            outcome="success",
            actor=requested_by,
            details={
                "proposal_id": proposal.id,
                "action_name": approval.action_name,
                "target_system": approval.target_system,
                "parameters_hash": action_hash,
                "risk_level": approval.risk_level,
                "required_approver_roles": policy_decision.required_approver_roles,
                "expires_at": approval.expires_at.isoformat(),
            },
        )
        return approval

    @classmethod
    def _verify_parameter_integrity(
        cls,
        approval: ApprovalRequest,
        proposal: RemediationProposal | None,
        *,
        latest_decision: ApprovalDecision | None = None,
    ) -> str:
        """
        Recompute canonical parameter hash and verify constant-time equality across
        ``ApprovalRequest``, ``RemediationProposal``, and optional ``ApprovalDecision``.
        """
        if proposal is None:
            raise ApprovalTamperedError(
                f"ApprovalRequest '{approval.id}' is missing its linked RemediationProposal."
            )
        if proposal.ticket_id != approval.ticket_id or proposal.tool_name != approval.action_name:
            raise ApprovalTamperedError(
                "ApprovalRequest ticket/action mismatch against linked RemediationProposal."
            )

        recomputed_approval_hash = canonical_action_hash(
            approval.ticket_id,
            approval.action_name,
            approval.parameters_json,
        )
        if not hmac.compare_digest(recomputed_approval_hash, approval.parameters_hash or ""):
            raise ApprovalTamperedError(
                "ApprovalRequest parameters were tampered with after creation."
            )
        if not verify_action_hash(
            proposal.ticket_id,
            proposal.tool_name,
            proposal.parameters_json,
            recomputed_approval_hash,
        ):
            raise ApprovalTamperedError(
                "RemediationProposal parameters do not match ApprovalRequest parameters."
            )
        if not hmac.compare_digest(proposal.parameters_hash or "", recomputed_approval_hash):
            raise ApprovalTamperedError(
                "RemediationProposal parameters_hash does not match ApprovalRequest."
            )
        if latest_decision is not None and not hmac.compare_digest(
            latest_decision.verified_parameters_hash or "", recomputed_approval_hash
        ):
            raise ApprovalTamperedError(
                "ApprovalDecision verified_parameters_hash does not match ApprovalRequest."
            )
        return recomputed_approval_hash

    @classmethod
    def decide_approval(
        cls,
        db: Session,
        *,
        approval_id: str,
        approver: User | None,
        decision: Literal["approved", "rejected", "modification_requested"],
        comment: str = "",
        modified_parameters: dict[str, Any] | None = None,
        ip_address: str | None = None,
    ) -> ApprovalRequest:
        """
        Record an authorized human approver's decision after enforcing RBAC,
        single-use/replay, TTL expiry, and parameter integrity protections.
        """
        approval = db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))
        if approval is None:
            raise ApprovalNotFoundError(f"ApprovalRequest '{approval_id}' not found.")

        proposal = approval.proposal
        ticket = approval.ticket

        # 1. Policy & RBAC check: never permit employees, inactive users, or AI agents.
        try:
            policy_decision = PolicyEngine.evaluate(
                db,
                approval.action_name,
                approval.parameters_json,
                ticket_priority=ticket.priority if ticket is not None else None,
                ticket_severity=ticket.severity if ticket is not None else None,
            )
        except PolicyViolationError as exc:
            record_audit_event(
                db,
                event_type="approval.policy_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={"reason": str(exc), "action_name": approval.action_name},
            )
            raise ApprovalTamperedError(f"Policy violation during approval decision: {exc}") from exc

        approver_role = _resolve_user_role(db, approver)
        is_active = bool(getattr(approver, "is_active", False)) if approver is not None else False
        is_authorized = (
            approver is not None
            and is_active
            and approver_role not in _FORBIDDEN_APPROVER_ROLES
            and approver_role in policy_decision.required_approver_roles
        )
        if not is_authorized:
            record_audit_event(
                db,
                event_type="approval.decision_denied",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={
                    "reason": "Approver lacks required role or is inactive.",
                    "approver_role": approver_role,
                    "approver_active": is_active,
                    "required_roles": policy_decision.required_approver_roles,
                    "action_name": approval.action_name,
                },
            )
            raise UnauthorizedApproverError(
                f"Role '{approver_role}' is not authorized to decide approval for "
                f"'{approval.action_name}' (required: {policy_decision.required_approver_roles})."
            )

        assert approver is not None

        # 2. Replay protection
        if approval.consumed_at is not None or approval.status == "consumed":
            record_audit_event(
                db,
                event_type="approval.replay_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={"reason": "Approval request already consumed."},
            )
            raise ApprovalReplayError(
                f"ApprovalRequest '{approval.id}' has already been consumed."
            )

        # 3. Pending state check
        if approval.status != "pending":
            record_audit_event(
                db,
                event_type="approval.invalid_state",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={"current_status": approval.status},
            )
            if approval.status == "expired":
                raise ApprovalExpiredError(f"ApprovalRequest '{approval.id}' has expired.")
            raise ApprovalNotPendingError(
                f"ApprovalRequest '{approval.id}' is not pending (status='{approval.status}')."
            )

        # 4. TTL expiration check
        if _ensure_utc(approval.expires_at) <= utc_now():
            approval.status = "expired"
            if proposal is not None:
                proposal.status = "expired"
            db.flush()
            record_audit_event(
                db,
                event_type="approval.expired",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={"expires_at": approval.expires_at.isoformat()},
            )
            raise ApprovalExpiredError(f"ApprovalRequest '{approval.id}' has expired.")

        # 5. Parameter-binding integrity verification
        try:
            verified_hash = cls._verify_parameter_integrity(approval, proposal)
        except ApprovalTamperedError as exc:
            record_audit_event(
                db,
                event_type="approval.tamper_detected",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=f"decide:{decision}",
                outcome="denied",
                actor=approver,
                ip_address=ip_address,
                details={"reason": str(exc)},
            )
            raise

        if decision not in ("approved", "rejected", "modification_requested"):
            raise ApprovalError(f"Unsupported approval decision '{decision}'.")

        # 6. Modification handling: never execute modified parameters without re-review
        has_param_change = (
            modified_parameters is not None and modified_parameters != approval.parameters_json
        )
        if decision == "modification_requested" or (
            has_param_change and decision != "rejected"
        ):
            target_params = (
                modified_parameters
                if modified_parameters is not None
                else dict(approval.parameters_json)
            )
            try:
                validated_mod = ToolRegistry.validate_parameters(
                    approval.action_name, target_params
                )
            except ToolParameterError as exc:
                raise ApprovalError(f"Invalid modified_parameters: {exc}") from exc

            new_hash = canonical_action_hash(
                approval.ticket_id, approval.action_name, validated_mod
            )
            if proposal is not None:
                proposal.parameters_json = validated_mod
                proposal.parameters_hash = new_hash
                proposal.status = "modification_requested"
            approval.status = "modification_requested"

            decision_row = ApprovalDecision(
                approval_request_id=approval.id,
                decided_by_id=approver.id,
                decision="modification_requested",
                comment=(comment or f"Modification requested: {validated_mod}").strip(),
                verified_parameters_hash=new_hash,
            )
            db.add(decision_row)
            db.flush()

            record_audit_event(
                db,
                event_type="approval.modification_requested",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action="decide:modification_requested",
                outcome="success",
                actor=approver,
                ip_address=ip_address,
                details={
                    "action_name": approval.action_name,
                    "previous_parameters_hash": verified_hash,
                    "modified_parameters": validated_mod,
                    "new_parameters_hash": new_hash,
                    "comment": decision_row.comment,
                },
            )
            return approval

        # 7. Approved or Rejected
        decision_row = ApprovalDecision(
            approval_request_id=approval.id,
            decided_by_id=approver.id,
            decision=decision,
            comment=(comment or "").strip(),
            verified_parameters_hash=verified_hash,
        )
        db.add(decision_row)
        approval.status = decision
        if proposal is not None:
            proposal.status = decision
        db.flush()

        record_audit_event(
            db,
            event_type=f"approval.{decision}",
            resource_type="approval_request",
            resource_id=approval.id,
            ticket_id=approval.ticket_id,
            action=f"decide:{decision}",
            outcome="success",
            actor=approver,
            ip_address=ip_address,
            details={
                "action_name": approval.action_name,
                "parameters_hash": verified_hash,
                "decision": decision,
                "comment": decision_row.comment,
            },
        )
        return approval

    @classmethod
    def validate_and_execute_approval(
        cls,
        db: Session,
        *,
        approval_id: str,
        executor: User | None = None,
    ) -> ToolExecution:
        """
        Independent backend pre-execution gate verifying human approval decision,
        approver RBAC, single-use replay status, TTL expiry, parameter hash binding,
        policy compliance, and strict parameter validation before atomic execution.
        """
        approval = db.scalar(select(ApprovalRequest).where(ApprovalRequest.id == approval_id))
        if approval is None:
            raise ApprovalNotFoundError(f"ApprovalRequest '{approval_id}' not found.")

        proposal = approval.proposal
        ticket = approval.ticket

        # 1. Single-use / replay guard
        if approval.consumed_at is not None or approval.status == "consumed":
            record_audit_event(
                db,
                event_type="approval.replay_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": "Attempted execution replay of already-consumed approval."},
            )
            raise ApprovalReplayError(
                f"ApprovalRequest '{approval.id}' has already been consumed."
            )

        # 2. Approval status guard
        if approval.status == "expired":
            record_audit_event(
                db,
                event_type="approval.expired_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": "ApprovalRequest already marked expired."},
            )
            raise ApprovalExpiredError(f"ApprovalRequest '{approval.id}' has expired.")

        if approval.status != "approved":
            record_audit_event(
                db,
                event_type="approval.not_approved_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"current_status": approval.status},
            )
            raise ApprovalNotPendingError(
                f"ApprovalRequest '{approval.id}' is not approved (status='{approval.status}')."
            )

        # 3. TTL expiry guard
        if _ensure_utc(approval.expires_at) <= utc_now():
            approval.status = "expired"
            if proposal is not None:
                proposal.status = "expired"
            db.flush()
            record_audit_event(
                db,
                event_type="approval.expired_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"expires_at": approval.expires_at.isoformat()},
            )
            raise ApprovalExpiredError(
                f"ApprovalRequest '{approval.id}' expired prior to execution."
            )

        # 4. Policy + parameter schema validation
        try:
            policy_decision = PolicyEngine.evaluate(
                db,
                approval.action_name,
                approval.parameters_json,
                ticket_priority=ticket.priority if ticket is not None else None,
                ticket_severity=ticket.severity if ticket is not None else None,
            )
            validated_params = ToolRegistry.validate_parameters(
                approval.action_name, approval.parameters_json
            )
        except (PolicyViolationError, ToolParameterError) as exc:
            record_audit_event(
                db,
                event_type="approval.tamper_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": f"Policy or schema validation failed: {exc}"},
            )
            raise ApprovalTamperedError(
                f"Approval parameters failed policy or schema validation: {exc}"
            ) from exc

        # 5. Latest human decision & approver RBAC verification
        latest_decision = db.scalar(
            select(ApprovalDecision)
            .where(ApprovalDecision.approval_request_id == approval.id)
            .order_by(ApprovalDecision.decided_at.desc())
            .limit(1)
        )
        if latest_decision is None or latest_decision.decision != "approved":
            record_audit_event(
                db,
                event_type="approval.missing_decision_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": "No valid approved ApprovalDecision row found."},
            )
            raise ApprovalNotPendingError(
                f"ApprovalRequest '{approval.id}' lacks a confirmed 'approved' ApprovalDecision."
            )

        decider = db.scalar(select(User).where(User.id == latest_decision.decided_by_id))
        decider_role = _resolve_user_role(db, decider)
        decider_active = bool(getattr(decider, "is_active", False)) if decider is not None else False
        if (
            decider is None
            or not decider_active
            or decider_role in _FORBIDDEN_APPROVER_ROLES
            or decider_role not in policy_decision.required_approver_roles
        ):
            record_audit_event(
                db,
                event_type="approval.unauthorized_decider_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={
                    "decided_by_id": latest_decision.decided_by_id,
                    "decider_role": decider_role,
                    "decider_active": decider_active,
                    "required_roles": policy_decision.required_approver_roles,
                },
            )
            raise UnauthorizedApproverError(
                f"Recorded approver role '{decider_role}' is not authorized to authorize "
                f"'{approval.action_name}'."
            )

        # 6. Parameter hash integrity verification across request, proposal, and decision
        try:
            verified_hash = cls._verify_parameter_integrity(
                approval, proposal, latest_decision=latest_decision
            )
        except ApprovalTamperedError as exc:
            record_audit_event(
                db,
                event_type="approval.tamper_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": str(exc)},
            )
            raise

        # 7. Atomic single-use consumption update (prevents concurrent replay races)
        consumed_time = utc_now()
        consume_stmt = (
            update(ApprovalRequest)
            .where(
                ApprovalRequest.id == approval.id,
                ApprovalRequest.status == "approved",
                ApprovalRequest.consumed_at.is_(None),
            )
            .values(status="consumed", consumed_at=consumed_time)
        )
        update_result = db.execute(consume_stmt)
        if update_result.rowcount != 1:
            record_audit_event(
                db,
                event_type="approval.replay_blocked",
                resource_type="approval_request",
                resource_id=approval.id,
                ticket_id=approval.ticket_id,
                action=approval.action_name,
                outcome="denied",
                actor=executor,
                details={"reason": "Concurrent or duplicate approval consumption blocked."},
            )
            raise ApprovalReplayError(
                f"ApprovalRequest '{approval.id}' was already consumed."
            )
        db.refresh(approval)

        # 8. Execute tool via ToolRegistry
        execution = ToolRegistry.execute_remediation_tool(
            db,
            ticket_id=approval.ticket_id,
            proposal=proposal,
            approval_request=approval,
            tool_name=approval.action_name,
            parameters=validated_params,
            executed_by=executor or decider,
        )

        if proposal is not None:
            proposal.status = "executed" if execution.status == "success" else "failed"
        db.flush()

        record_audit_event(
            db,
            event_type="approval.executed",
            resource_type="approval_request",
            resource_id=approval.id,
            ticket_id=approval.ticket_id,
            action=approval.action_name,
            outcome=execution.status,
            actor=executor or decider,
            details={
                "tool_execution_id": execution.id,
                "proposal_id": proposal.id if proposal is not None else None,
                "approved_by_id": decider.id,
                "approved_by_role": decider_role,
                "parameters_hash": verified_hash,
                "execution_status": execution.status,
            },
        )
        return execution


__all__ = [
    "ApprovalError",
    "ApprovalExpiredError",
    "ApprovalNotFoundError",
    "ApprovalNotPendingError",
    "ApprovalReplayError",
    "ApprovalService",
    "ApprovalTamperedError",
    "UnauthorizedApproverError",
]
