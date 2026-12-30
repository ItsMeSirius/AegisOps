"""
Structured Pydantic v2 schemas for Gemini JSON inference and agent outputs.

Every LLM classification, diagnostic plan, diagnosis, and chat response is
validated strictly through these models before entering workflow state or
persistence layers.
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

CanonicalCategory = Literal[
    "network",
    "software",
    "hardware",
    "account_access",
    "password",
    "email",
    "server_infrastructure",
    "database",
    "application",
    "other",
]

SeverityLevel = Literal["low", "medium", "high", "critical"]
PriorityLevel = Literal["P1", "P2", "P3", "P4"]

# Fallback allowlist of read-only diagnostic tools used if ToolRegistry is not
# yet imported; dynamically augmented/validated against ToolRegistry at runtime.
_DEFAULT_ALLOWED_DIAGNOSTIC_TOOLS: frozenset[str] = frozenset(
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


def get_allowed_diagnostic_tool_names() -> frozenset[str]:
    """Return the set of allowlisted diagnostic tool names from ``ToolRegistry``."""
    try:
        from app.tools.registry import ToolRegistry

        registry = ToolRegistry()
        specs = registry.list_tools()
        diagnostic_names = frozenset(
            spec.name
            for spec in specs
            if getattr(spec, "execution_category", "") == "category_1_auto"
            and getattr(spec, "domain", "") != "remediation"
        )
        if diagnostic_names:
            return diagnostic_names
    except Exception:
        pass
    return _DEFAULT_ALLOWED_DIAGNOSTIC_TOOLS


def get_allowed_tool_names() -> frozenset[str]:
    """Return all registered tool names (diagnostic + remediation) from ``ToolRegistry``."""
    try:
        from app.tools.registry import ToolRegistry

        registry = ToolRegistry()
        names = frozenset(spec.name for spec in registry.list_tools())
        if names:
            return names
    except Exception:
        pass
    return _DEFAULT_ALLOWED_DIAGNOSTIC_TOOLS | frozenset(
        {
            "clear_stale_cache",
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


class TicketClassificationAI(BaseModel):
    """Structured Gemini output for ticket categorization, prioritization, and triage."""

    category: CanonicalCategory
    severity: SeverityLevel
    priority: PriorityLevel
    affected_component: str = Field(default="")
    problem_summary: str = Field(..., min_length=1)
    potential_root_cause: str = Field(default="")
    confidence: float = Field(..., ge=0.0, le=1.0)
    missing_information_questions: list[str] = Field(default_factory=list)
    recommended_next_steps: list[str] = Field(default_factory=list)
    suggested_diagnostic_tools: list[str] = Field(default_factory=list)

    @field_validator("suggested_diagnostic_tools", mode="before")
    @classmethod
    def _filter_suggested_diagnostic_tools(cls, value: Any) -> list[str]:
        """Drop hallucinated or non-diagnostic tools not on the ToolRegistry allowlist."""
        if not value:
            return []
        if not isinstance(value, (list, tuple, set)):
            return []
        allowed = get_allowed_diagnostic_tool_names()
        filtered: list[str] = []
        for item in value:
            name = str(item).strip()
            if name in allowed and name not in filtered:
                filtered.append(name)
        return filtered

    @field_validator("missing_information_questions", "recommended_next_steps", mode="before")
    @classmethod
    def _clean_string_lists(cls, value: Any) -> list[str]:
        if not value or not isinstance(value, (list, tuple)):
            return []
        return [str(item).strip() for item in value if str(item).strip()]


class DiagnosticPlanAI(BaseModel):
    """Structured Gemini output specifying read-only diagnostic tools to execute."""

    tools_to_run: list[dict[str, Any]] = Field(default_factory=list)

    @field_validator("tools_to_run", mode="before")
    @classmethod
    def _filter_diagnostic_plan_tools(cls, value: Any) -> list[dict[str, Any]]:
        """Keep only well-formed plan entries referencing allowlisted diagnostic tools."""
        if not value or not isinstance(value, (list, tuple)):
            return []
        allowed = get_allowed_diagnostic_tool_names()
        cleaned: list[dict[str, Any]] = []
        for entry in value:
            if not isinstance(entry, dict):
                continue
            tool_name = str(entry.get("tool_name", "")).strip()
            if tool_name not in allowed:
                continue
            raw_params = entry.get("parameters")
            params = dict(raw_params) if isinstance(raw_params, dict) else {}
            reason = str(entry.get("reason", "")).strip()
            cleaned.append(
                {
                    "tool_name": tool_name,
                    "parameters": params,
                    "reason": reason or f"Run {tool_name} diagnostic check",
                }
            )
        return cleaned


class DiagnosisAI(BaseModel):
    """
    Structured Gemini output separating observed facts from hypotheses and
    proposing at most one policy-governed remediation action.
    """

    summary: str = Field(..., min_length=1)
    confirmed_findings: list[str] = Field(default_factory=list)
    probable_causes: list[str] = Field(default_factory=list)
    unverified_assumptions: list[str] = Field(default_factory=list)
    solution_reasoning: str = Field(default="")
    estimated_impact: str = Field(default="")
    confidence: float = Field(..., ge=0.0, le=1.0)
    recommended_next_steps: list[str] = Field(default_factory=list)
    proposed_action: dict[str, Any] = Field(default_factory=dict)

    @field_validator(
        "confirmed_findings",
        "probable_causes",
        "unverified_assumptions",
        "recommended_next_steps",
        mode="before",
    )
    @classmethod
    def _clean_text_lists(cls, value: Any) -> list[str]:
        if not value or not isinstance(value, (list, tuple)):
            return []
        return [str(item).strip() for item in value if str(item).strip()]

    @field_validator("proposed_action", mode="before")
    @classmethod
    def _normalize_proposed_action(cls, value: Any) -> dict[str, Any]:
        if not value or not isinstance(value, dict):
            return {}
        tool_name = str(value.get("tool_name", "")).strip()
        if not tool_name:
            return {}
        allowed = get_allowed_tool_names()
        if tool_name not in allowed:
            return {}
        params = value.get("parameters")
        checks = value.get("verification_checks")
        return {
            "tool_name": tool_name,
            "title": str(value.get("title", "")).strip() or f"Execute {tool_name}",
            "description": str(value.get("description", "")).strip(),
            "parameters": dict(params) if isinstance(params, dict) else {},
            "rollback_plan": str(value.get("rollback_plan", "")).strip(),
            "verification_checks": (
                [str(c).strip() for c in checks if str(c).strip()]
                if isinstance(checks, (list, tuple))
                else []
            ),
        }


class ChatResponseAI(BaseModel):
    """Structured Gemini output for RBAC-scoped IT support chat."""

    reply: str = Field(..., min_length=1)
    referenced_ticket_numbers: list[str] = Field(default_factory=list)
    suggested_followups: list[str] = Field(default_factory=list)

    @field_validator("referenced_ticket_numbers", "suggested_followups", mode="before")
    @classmethod
    def _clean_chat_lists(cls, value: Any) -> list[str]:
        if not value or not isinstance(value, (list, tuple)):
            return []
        return [str(item).strip() for item in value if str(item).strip()]
