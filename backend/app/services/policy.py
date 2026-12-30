"""
Deterministic Risk Policy Engine governing autonomous vs human-approved tools.

Never trusts LLM-supplied risk classifications or tool names. Every tool must
be explicitly allowlisted in ``ToolRegistry``, and all Category 2 sensitive
operations always require human approval (defaulting to ``administrator``).
"""

from __future__ import annotations

import copy
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.security import RoleName
from app.db.models import SystemConfiguration, User
from app.db.seed import default_risk_policy
from app.services.audit_service import record_audit_event
from app.tools.registry import ExecutionCategory, RiskLevel, ToolParameterError, ToolRegistry

RISK_POLICY_CONFIG_KEY = "risk_policy"

CATEGORY_1_DIAGNOSTIC_TOOLS: frozenset[str] = frozenset(
    {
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
    }
)

CATEGORY_1_REMEDIATION_TOOLS: frozenset[str] = frozenset({"clear_stale_cache"})

CATEGORY_2_TOOLS: frozenset[str] = frozenset(
    {
        "restart_service",
        "clear_temp_logs",
        "unlock_user_account",
        "reset_mfa_session",
        "failover_service_node",
        "quarantine_host",
        "rotate_service_secret",
        "apply_config_patch",
    }
)

CRITICAL_CATEGORY_2_TOOLS: frozenset[str] = frozenset(
    {
        "failover_service_node",
        "quarantine_host",
        "rotate_service_secret",
    }
)

_DISALLOWED_APPROVER_ROLES: frozenset[str] = frozenset({RoleName.EMPLOYEE.value, "ai_agent", ""})
_VALID_APPROVER_ROLES: frozenset[str] = frozenset(
    {RoleName.ENGINEER.value, RoleName.ADMINISTRATOR.value}
)


class PolicyDecision(BaseModel):
    """Deterministic policy evaluation output for a candidate tool execution."""

    tool_name: str
    allowed: bool
    execution_category: ExecutionCategory
    risk_level: RiskLevel
    requires_approval: bool
    required_approver_roles: list[str] = Field(default_factory=list)
    reason: str


class PolicyViolationError(RuntimeError):
    """Raised when an unknown tool, unsafe parameter, or unauthorized policy change is requested."""

    def __init__(self, message: str, *, decision: PolicyDecision | None = None) -> None:
        super().__init__(message)
        self.decision = decision


class PolicyEngine:
    """Loads, validates, updates, and enforces deterministic tool execution policy."""

    @staticmethod
    def default_policy() -> dict[str, Any]:
        """
        Return baseline risk policy merged with strict Category 2 defaults.

        Note: Production-sensitive Category 2 operations default to requiring
        ``administrator`` approval unless explicitly overridden via policy config
        for low/medium risk operations.
        """
        base = default_risk_policy()
        base.setdefault("category_2_roles_required", [RoleName.ADMINISTRATOR.value])
        base.setdefault("allow_engineer_low_medium_approval", False)
        base.setdefault(
            "category_2_approver_note",
            "Production-sensitive and Category 2 actions default to administrator approval "
            "unless explicitly configured for low/medium it_support_engineer approval.",
        )
        return base

    @classmethod
    def _load_or_init_config(cls, db: Session) -> SystemConfiguration:
        row = db.scalar(
            select(SystemConfiguration).where(SystemConfiguration.key == RISK_POLICY_CONFIG_KEY)
        )
        if row is None:
            row = SystemConfiguration(
                key=RISK_POLICY_CONFIG_KEY,
                value_json=cls.default_policy(),
                description="Tool execution risk policy, approval TTL, retry limits, and RBAC rules.",
            )
            db.add(row)
            db.flush()
        return row

    @classmethod
    def get_policy(cls, db: Session) -> dict[str, Any]:
        """Load the current ``risk_policy`` from DB, falling back cleanly to defaults."""
        row = cls._load_or_init_config(db)
        stored = row.value_json if isinstance(row.value_json, dict) else {}
        merged = cls.default_policy()
        for key, value in stored.items():
            merged[key] = copy.deepcopy(value)
        return merged

    @classmethod
    def _sanitize_role_list(
        cls, roles: Any, *, allow_engineer: bool = True
    ) -> list[str]:
        """Normalize an approver role list, stripping employees/AI and preserving admin."""
        result: list[str] = []
        if isinstance(roles, (list, tuple, set)):
            for role in roles:
                role_name = str(role).strip()
                if role_name in _DISALLOWED_APPROVER_ROLES:
                    continue
                if role_name not in _VALID_APPROVER_ROLES:
                    continue
                if role_name == RoleName.ENGINEER.value and not allow_engineer:
                    continue
                if role_name not in result:
                    result.append(role_name)
        if RoleName.ADMINISTRATOR.value not in result:
            result.append(RoleName.ADMINISTRATOR.value)
        return result

    @classmethod
    def evaluate(
        cls,
        db: Session,
        tool_name: str,
        parameters: dict[str, Any] | None = None,
        *,
        ticket_priority: str | None = None,
        ticket_severity: str | None = None,
        is_critical_incident: bool = False,
    ) -> PolicyDecision:
        """
        Deterministically classify tool execution risk, approval requirement, and
        authorized approver roles. Raises ``PolicyViolationError`` for unknown tools
        or invalid parameters.
        """
        normalized_name = (tool_name or "").strip()
        try:
            spec = ToolRegistry.get_tool(normalized_name)
        except Exception as exc:
            denied = PolicyDecision(
                tool_name=normalized_name,
                allowed=False,
                execution_category="category_2_approval_required",
                risk_level="critical",
                requires_approval=True,
                required_approver_roles=[RoleName.ADMINISTRATOR.value],
                reason=f"Tool '{normalized_name}' is not allowlisted in ToolRegistry.",
            )
            raise PolicyViolationError(denied.reason, decision=denied) from exc

        if parameters is not None and len(parameters) > 0:
            try:
                ToolRegistry.validate_parameters(spec.name, parameters)
            except ToolParameterError as exc:
                denied = PolicyDecision(
                    tool_name=spec.name,
                    allowed=False,
                    execution_category=spec.execution_category,
                    risk_level="high",
                    requires_approval=True,
                    required_approver_roles=[RoleName.ADMINISTRATOR.value],
                    reason=f"Parameter validation failed for '{spec.name}': {exc}",
                )
                raise PolicyViolationError(denied.reason, decision=denied) from exc

        policy = cls.get_policy(db)
        priority_upper = str(ticket_priority or "").strip().upper()
        severity_lower = str(ticket_severity or "").strip().lower()
        critical_context = (
            is_critical_incident or priority_upper == "P1" or severity_lower == "critical"
        )

        # 1. Category 1 Read-Only Diagnostics
        if spec.name in CATEGORY_1_DIAGNOSTIC_TOOLS and spec.is_diagnostic:
            return PolicyDecision(
                tool_name=spec.name,
                allowed=True,
                execution_category="category_1_auto",
                risk_level="low",
                requires_approval=False,
                required_approver_roles=[],
                reason="Category 1 read-only diagnostic tool permitted for autonomous execution.",
            )

        # 2. Category 1 Low-Risk Remediation (clear_stale_cache)
        if spec.name in CATEGORY_1_REMEDIATION_TOOLS:
            auto_low_risk = bool(policy.get("auto_remediate_low_risk", True))
            if auto_low_risk and not critical_context:
                return PolicyDecision(
                    tool_name=spec.name,
                    allowed=True,
                    execution_category="category_1_auto",
                    risk_level="low",
                    requires_approval=False,
                    required_approver_roles=[],
                    reason=(
                        "Category 1 low-risk remediation permitted autonomously because "
                        "auto_remediate_low_risk=True and ticket is not a critical P1 incident."
                    ),
                )
            approver_roles = (
                [RoleName.ADMINISTRATOR.value]
                if critical_context
                else [RoleName.ENGINEER.value, RoleName.ADMINISTRATOR.value]
            )
            return PolicyDecision(
                tool_name=spec.name,
                allowed=True,
                execution_category="category_2_approval_required",
                risk_level="medium" if not critical_context else "high",
                requires_approval=True,
                required_approver_roles=approver_roles,
                reason=(
                    "Human approval required for low-risk cache remediation due to "
                    + (
                        "critical P1 incident escalation."
                        if critical_context
                        else "auto_remediate_low_risk=False policy setting."
                    )
                ),
            )

        # 3. Category 2 Sensitive Remediation (ALWAYS requires human approval)
        risk_level: RiskLevel = spec.default_risk_level
        if spec.name in CRITICAL_CATEGORY_2_TOOLS or (critical_context and risk_level == "high"):
            risk_level = "critical"

        # Default strictly to administrator for Category 2 production-sensitive tools
        required_roles: list[str] = [RoleName.ADMINISTRATOR.value]

        explicit_cat2_roles = policy.get("category_2_roles_required")
        allow_eng_low_med = bool(policy.get("allow_engineer_low_medium_approval", False))
        stored_med_roles = policy.get("medium_risk_roles_required")

        if risk_level != "critical":
            if (
                risk_level in ("low", "medium")
                and (allow_eng_low_med or isinstance(stored_med_roles, list))
            ):
                candidate = (
                    stored_med_roles
                    if isinstance(stored_med_roles, list)
                    else [RoleName.ENGINEER.value, RoleName.ADMINISTRATOR.value]
                )
                if allow_eng_low_med or RoleName.ENGINEER.value in candidate:
                    required_roles = cls._sanitize_role_list(candidate, allow_engineer=True)
            elif (
                isinstance(explicit_cat2_roles, list)
                and RoleName.ENGINEER.value in explicit_cat2_roles
            ):
                required_roles = cls._sanitize_role_list(explicit_cat2_roles, allow_engineer=True)

        return PolicyDecision(
            tool_name=spec.name,
            allowed=True,
            execution_category="category_2_approval_required",
            risk_level=risk_level,
            requires_approval=True,
            required_approver_roles=required_roles,
            reason=(
                f"Category 2 sensitive remediation '{spec.name}' (risk={risk_level}) always "
                f"requires human approval from {', '.join(required_roles)}."
            ),
        )

    @classmethod
    def update_policy(
        cls,
        db: Session,
        updates: dict[str, Any],
        actor: User | None = None,
        *,
        ip_address: str | None = None,
    ) -> dict[str, Any]:
        """
        Validate and persist policy updates (``administrator`` role required when ``actor``
        is supplied). Refuses to downgrade Category 2 tools or authorize employees/AI.
        """
        if actor is not None:
            actor_role = getattr(actor, "role_name", None)
            if not getattr(actor, "is_active", False) or actor_role != RoleName.ADMINISTRATOR.value:
                record_audit_event(
                    db,
                    event_type="policy.update_denied",
                    resource_type="system_configuration",
                    resource_id=RISK_POLICY_CONFIG_KEY,
                    action="update_policy",
                    outcome="denied",
                    actor=actor,
                    ip_address=ip_address,
                    details={"reason": "Only active administrators may update risk_policy."},
                )
                raise PolicyViolationError(
                    "Only active administrators may modify the risk policy."
                )

        if not isinstance(updates, dict):
            raise PolicyViolationError("Policy updates must be a dictionary.")

        current = cls.get_policy(db)
        candidate = copy.deepcopy(current)

        for key, value in updates.items():
            if key == "approval_expiry_minutes":
                if isinstance(value, bool) or not isinstance(value, int) or value < 1 or value > 1440:
                    raise PolicyViolationError(
                        "approval_expiry_minutes must be an integer between 1 and 1440."
                    )
                candidate[key] = value
            elif key == "max_retries":
                if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 10:
                    raise PolicyViolationError("max_retries must be an integer between 0 and 10.")
                candidate[key] = value
            elif key == "confidence_threshold":
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not (0.0 <= float(value) <= 1.0):
                    raise PolicyViolationError(
                        "confidence_threshold must be a float between 0.0 and 1.0."
                    )
                candidate[key] = float(value)
            elif key in ("auto_remediate_low_risk", "require_post_remediation_verification", "allow_engineer_low_medium_approval"):
                if not isinstance(value, bool):
                    raise PolicyViolationError(f"{key} must be a boolean.")
                candidate[key] = value
            elif key == "category_1_auto_tools":
                if not isinstance(value, list):
                    raise PolicyViolationError("category_1_auto_tools must be a list of tool names.")
                for name in value:
                    ToolRegistry.get_tool(str(name))
                    if name in CATEGORY_2_TOOLS:
                        raise PolicyViolationError(
                            f"Category 2 tool '{name}' cannot be moved into category_1_auto_tools."
                        )
                candidate[key] = list(dict.fromkeys(str(n) for n in value))
            elif key == "category_2_approval_tools":
                if not isinstance(value, list):
                    raise PolicyViolationError(
                        "category_2_approval_tools must be a list of tool names."
                    )
                for name in value:
                    ToolRegistry.get_tool(str(name))
                missing_cat2 = sorted(CATEGORY_2_TOOLS - set(value))
                if missing_cat2:
                    raise PolicyViolationError(
                        f"Mandatory Category 2 tools cannot be removed: {', '.join(missing_cat2)}."
                    )
                candidate[key] = list(dict.fromkeys(str(n) for n in value))
            elif key in (
                "category_2_roles_required",
                "medium_risk_roles_required",
                "high_risk_roles_required",
                "critical_risk_roles_required",
            ):
                if not isinstance(value, list):
                    raise PolicyViolationError(f"{key} must be a list of role names.")
                for role in value:
                    role_str = str(role).strip()
                    if role_str in _DISALLOWED_APPROVER_ROLES or role_str not in _VALID_APPROVER_ROLES:
                        raise PolicyViolationError(
                            f"Role '{role_str}' is not valid in {key}."
                        )
                allow_eng = key != "critical_risk_roles_required"
                candidate[key] = cls._sanitize_role_list(value, allow_engineer=allow_eng)
            else:
                candidate[key] = copy.deepcopy(value)

        row = cls._load_or_init_config(db)
        row.value_json = candidate
        if actor is not None:
            row.updated_by_id = actor.id
        flag_modified(row, "value_json")
        db.add(row)
        db.flush()

        record_audit_event(
            db,
            event_type="policy.updated",
            resource_type="system_configuration",
            resource_id=RISK_POLICY_CONFIG_KEY,
            action="update_policy",
            outcome="success",
            actor=actor,
            ip_address=ip_address,
            details={"updated_keys": sorted(updates.keys()), "policy": candidate},
        )
        return copy.deepcopy(candidate)


__all__ = [
    "CATEGORY_1_DIAGNOSTIC_TOOLS",
    "CATEGORY_1_REMEDIATION_TOOLS",
    "CATEGORY_2_TOOLS",
    "CRITICAL_CATEGORY_2_TOOLS",
    "RISK_POLICY_CONFIG_KEY",
    "PolicyDecision",
    "PolicyEngine",
    "PolicyViolationError",
]
