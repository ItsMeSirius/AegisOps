"""
Central allowlisted Tool Registry and execution boundary.

Prevents arbitrary or unregistered tool calls, enforces strict Pydantic input
validation before execution, restricts diagnostic runs to read-only Category 1
tools, and persists ``DiagnosticResult``, ``ToolExecution``, and ``AuditLog``.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from app.core.security import canonical_action_hash, verify_action_hash
from app.db.models import ApprovalRequest, DiagnosticResult, RemediationProposal, ToolExecution, User
from app.services.audit_service import record_audit_event
from app.tools.adapters import DATA_SOURCE, SimulatedInfraAdapter
from app.tools.schemas import (
    ApplyConfigPatchInput,
    CheckPortInput,
    ClearTempLogsInput,
    HostInput,
    HostServiceInput,
    HttpHealthCheckInput,
    InspectLogsInput,
    OptionalHostServiceInput,
    QuarantineHostInput,
    RestartServiceInput,
    UsernameInput,
)

ToolDomain = Literal["network", "system", "account", "application", "remediation"]
ExecutionCategory = Literal["category_1_auto", "category_2_approval_required"]
RiskLevel = Literal["low", "medium", "high", "critical"]


class ToolRegistryError(RuntimeError):
    """Base error raised by the controlled Tool Registry."""


class ToolNotAllowedError(ToolRegistryError):
    """Raised when an unregistered or unauthorized tool execution is attempted."""


class ToolParameterError(ToolRegistryError, ValueError):
    """Raised when tool parameters fail strict schema or injection validation."""


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Declarative specification for a single allowlisted tool."""

    name: str
    domain: ToolDomain
    description: str
    input_schema: type[BaseModel]
    output_description: str
    required_permission: str
    execution_category: ExecutionCategory
    default_risk_level: RiskLevel
    is_simulated: bool
    handler: Callable[..., dict[str, Any]]
    is_diagnostic: bool = True

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize public metadata and JSON Schema without exposing internal callables."""
        return {
            "name": self.name,
            "domain": self.domain,
            "description": self.description,
            "input_schema": self.input_schema.model_json_schema(),
            "output_description": self.output_description,
            "required_permission": self.required_permission,
            "execution_category": self.execution_category,
            "default_risk_level": self.default_risk_level,
            "is_simulated": self.is_simulated,
            "is_diagnostic": self.is_diagnostic,
        }


def _build_tool_catalog() -> dict[str, ToolSpec]:
    specs: tuple[ToolSpec, ...] = (
        # Category 1: Network Diagnostics
        ToolSpec(
            name="network_ping",
            domain="network",
            description="Check ICMP reachability, latency, and packet loss for a simulated host.",
            input_schema=HostInput,
            output_description="Reachability boolean, latency_ms, packet_loss_pct, and host IP.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.network_ping,
        ),
        ToolSpec(
            name="dns_lookup",
            domain="network",
            description="Resolve DNS A record and health status for a simulated enterprise host.",
            input_schema=HostInput,
            output_description="DNS resolution boolean, IP address, and TTL.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.dns_lookup,
        ),
        ToolSpec(
            name="check_port",
            domain="network",
            description="Probe a TCP port on a simulated host to verify listener status.",
            input_schema=CheckPortInput,
            output_description="Port open/listening boolean and bound service status.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.check_port,
        ),
        ToolSpec(
            name="http_health_check",
            domain="network",
            description="Perform an HTTP health check against a simulated host endpoint.",
            input_schema=HttpHealthCheckInput,
            output_description="HTTP status code, healthy flag, and response latency.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.http_health_check,
        ),
        # Category 1: System Diagnostics
        ToolSpec(
            name="get_host_metrics",
            domain="system",
            description="Collect CPU, memory, disk, latency, SSL, and service summary metrics.",
            input_schema=HostInput,
            output_description="Host resource utilization percentages and service status summary.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.get_host_metrics,
        ),
        ToolSpec(
            name="check_service_status",
            domain="system",
            description="Inspect process status, PID, port, and error rate for a service on a host.",
            input_schema=HostServiceInput,
            output_description="Service status (running/degraded/stopped), error_rate_pct, and HTTP status.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.check_service_status,
        ),
        ToolSpec(
            name="inspect_logs",
            domain="system",
            description="Read recent simulated host or service logs with error/warning counts.",
            input_schema=InspectLogsInput,
            output_description="Recent log lines filtered by optional service and severity counts.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.inspect_logs,
        ),
        ToolSpec(
            name="check_disk_usage",
            domain="system",
            description="Inspect disk utilization percentage and temporary log footprint on a host.",
            input_schema=HostInput,
            output_description="disk_pct, temp_logs_gb, disk_pressure, and critical_disk flags.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.check_disk_usage,
        ),
        # Category 1: Account Diagnostics
        ToolSpec(
            name="get_account_status",
            domain="account",
            description="Inspect simulated directory account lock state, failed logins, and MFA flags.",
            input_schema=UsernameInput,
            output_description="Account lock boolean, status, failed_attempts, and directory host.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.get_account_status,
        ),
        ToolSpec(
            name="check_mfa_status",
            domain="account",
            description="Check MFA enrollment and token synchronization status for a directory user.",
            input_schema=UsernameInput,
            output_description="mfa_enrolled, mfa_sync_error, and healthy booleans.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.check_mfa_status,
        ),
        # Category 1: Application Diagnostics
        ToolSpec(
            name="get_app_diagnostics",
            domain="application",
            description="Gather application-level service health, resource usage, and error logs.",
            input_schema=OptionalHostServiceInput,
            output_description="Application service telemetry and recent warnings/errors.",
            required_permission="diagnostics:run",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=True,
            handler=SimulatedInfraAdapter.get_app_diagnostics,
        ),
        # Category 1: Low-risk Autonomous Remediation
        ToolSpec(
            name="clear_stale_cache",
            domain="remediation",
            description="Safely flush stale application/edge cache for a running service without outage.",
            input_schema=HostServiceInput,
            output_description="Cache flush confirmation and updated simulated latency.",
            required_permission="remediation:low_risk",
            execution_category="category_1_auto",
            default_risk_level="low",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.clear_stale_cache,
        ),
        # Category 2: Sensitive Remediations (Human Approval Required)
        ToolSpec(
            name="restart_service",
            domain="remediation",
            description="Restart a stopped or degraded service on a simulated enterprise host.",
            input_schema=RestartServiceInput,
            output_description="Pre/post service status, HTTP health status, and updated error rate.",
            required_permission="approvals:decide",
            execution_category="category_2_approval_required",
            default_risk_level="high",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.restart_service,
        ),
        ToolSpec(
            name="clear_temp_logs",
            domain="remediation",
            description="Purge temporary/rotated log files under /var/log to relieve disk pressure.",
            input_schema=ClearTempLogsInput,
            output_description="Previous vs new disk usage percentage and reclaimed GB.",
            required_permission="approvals:decide",
            execution_category="category_2_approval_required",
            default_risk_level="medium",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.clear_temp_logs,
        ),
        ToolSpec(
            name="unlock_user_account",
            domain="remediation",
            description="Unlock a locked directory user account and reset failed login counters.",
            input_schema=UsernameInput,
            output_description="Updated account active status, locked=False, failed_attempts=0.",
            required_permission="approvals:decide",
            execution_category="category_2_approval_required",
            default_risk_level="medium",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.unlock_user_account,
        ),
        ToolSpec(
            name="reset_mfa_session",
            domain="remediation",
            description="Reset and resynchronize a broken MFA session for a directory account.",
            input_schema=UsernameInput,
            output_description="Cleared mfa_sync_error flag and directory sync confirmation.",
            required_permission="approvals:decide",
            execution_category="category_2_approval_required",
            default_risk_level="high",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.reset_mfa_session,
        ),
        ToolSpec(
            name="failover_service_node",
            domain="remediation",
            description="Fail over service traffic to a healthy standby node and restore availability.",
            input_schema=HostServiceInput,
            output_description="Standby node assignment and restored service health.",
            required_permission="approvals:decide_all",
            execution_category="category_2_approval_required",
            default_risk_level="critical",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.failover_service_node,
        ),
        ToolSpec(
            name="quarantine_host",
            domain="remediation",
            description="Isolate a compromised or unstable host into security quarantine.",
            input_schema=QuarantineHostInput,
            output_description="Host quarantined status and recorded security reason.",
            required_permission="approvals:decide_all",
            execution_category="category_2_approval_required",
            default_risk_level="critical",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.quarantine_host,
        ),
        ToolSpec(
            name="rotate_service_secret",
            domain="remediation",
            description="Rotate simulated service credential metadata without exposing secret values.",
            input_schema=HostServiceInput,
            output_description="Incremented secret_version and rotation timestamp.",
            required_permission="approvals:decide_all",
            execution_category="category_2_approval_required",
            default_risk_level="critical",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.rotate_service_secret,
        ),
        ToolSpec(
            name="apply_config_patch",
            domain="remediation",
            description="Apply an allowlisted runtime config patch (max_connections, pool_size, timeout_ms).",
            input_schema=ApplyConfigPatchInput,
            output_description="Previous and updated configuration parameter values.",
            required_permission="approvals:decide_all",
            execution_category="category_2_approval_required",
            default_risk_level="high",
            is_simulated=True,
            is_diagnostic=False,
            handler=SimulatedInfraAdapter.apply_config_patch,
        ),
    )
    return {spec.name: spec for spec in specs}


class ToolRegistry:
    """Allowlisted registry and audited execution gateway for diagnostic/remediation tools."""

    _CATALOG: dict[str, ToolSpec] = _build_tool_catalog()

    @classmethod
    def list_tools(cls) -> list[ToolSpec]:
        """Return all registered allowlisted ``ToolSpec`` entries."""
        return list(cls._CATALOG.values())

    @classmethod
    def list_diagnostic_tools(cls) -> list[ToolSpec]:
        """Return only Category 1 read-only diagnostic tools."""
        return [
            spec
            for spec in cls._CATALOG.values()
            if spec.execution_category == "category_1_auto" and spec.is_diagnostic
        ]

    @classmethod
    def get_tool(cls, tool_name: str) -> ToolSpec:
        """Return a registered ``ToolSpec`` or raise ``ToolNotAllowedError``."""
        normalized = (tool_name or "").strip()
        spec = cls._CATALOG.get(normalized)
        if spec is None:
            raise ToolNotAllowedError(
                f"Tool '{tool_name}' is not registered in the allowlisted ToolRegistry."
            )
        return spec

    @classmethod
    def validate_parameters(
        cls, tool_name: str, parameters: dict[str, Any] | None
    ) -> dict[str, Any]:
        """Validate tool inputs against strict Pydantic schema and return normalized dict."""
        spec = cls.get_tool(tool_name)
        if parameters is None:
            raw_params: dict[str, Any] = {}
        elif isinstance(parameters, dict):
            raw_params = parameters
        else:
            raise ToolParameterError(
                f"Parameters for tool '{spec.name}' must be a JSON object/dictionary."
            )

        try:
            validated = spec.input_schema.model_validate(raw_params)
        except ValidationError as exc:
            raise ToolParameterError(
                f"Invalid parameters for tool '{spec.name}': {exc}"
            ) from exc
        return validated.model_dump()

    @classmethod
    def execute_diagnostic(
        cls,
        db: Session,
        *,
        ticket_id: str,
        session_id: str | None = None,
        tool_name: str,
        parameters: dict[str, Any] | None = None,
        phase: str = "initial",
        actor: User | None = None,
    ) -> DiagnosticResult:
        """
        Execute an allowlisted read-only Category 1 diagnostic tool and persist
        a ``DiagnosticResult`` row plus an ``AuditLog`` entry.
        """
        spec = cls.get_tool(tool_name)
        if spec.execution_category != "category_1_auto" or not spec.is_diagnostic:
            record_audit_event(
                db,
                event_type="tool.diagnostic_blocked",
                resource_type="diagnostic_result",
                ticket_id=ticket_id,
                action=spec.name,
                outcome="denied",
                actor=actor,
                details={
                    "reason": "Only read-only Category 1 diagnostic tools are allowed in diagnostic phase.",
                    "execution_category": spec.execution_category,
                    "domain": spec.domain,
                },
            )
            raise ToolNotAllowedError(
                f"Tool '{spec.name}' cannot run via execute_diagnostic (requires remediation/approval flow)."
            )

        validated_params = cls.validate_parameters(spec.name, parameters)
        started = time.perf_counter()
        raw_output = spec.handler(db, **validated_params)
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

        raw_output.setdefault("is_simulated", True)
        raw_output.setdefault("simulated", True)
        raw_output.setdefault("data_source", DATA_SOURCE)

        target_system = str(
            validated_params.get("host") or validated_params.get("username") or ""
        )
        diag_status = "success" if raw_output.get("success", True) else "failed"

        findings = {
            k: v
            for k, v in raw_output.items()
            if k not in ("logs",)
        }
        if "logs" in raw_output:
            findings["log_sample"] = list(raw_output["logs"][-5:])

        result = DiagnosticResult(
            ticket_id=ticket_id,
            investigation_session_id=session_id,
            tool_name=spec.name,
            target_system=target_system,
            phase=phase,
            parameters_json=validated_params,
            status=diag_status,
            findings_json=findings,
            raw_output_json=raw_output,
            is_simulated=spec.is_simulated,
            duration_ms=duration_ms,
        )
        db.add(result)
        db.flush()

        record_audit_event(
            db,
            event_type="tool.diagnostic_executed",
            resource_type="diagnostic_result",
            resource_id=result.id,
            ticket_id=ticket_id,
            action=spec.name,
            outcome=diag_status,
            actor=actor,
            details={
                "phase": phase,
                "target_system": target_system,
                "parameters": validated_params,
                "is_simulated": spec.is_simulated,
                "data_source": DATA_SOURCE,
                "duration_ms": duration_ms,
            },
        )
        return result

    @classmethod
    def execute_remediation_tool(
        cls,
        db: Session,
        *,
        ticket_id: str,
        proposal: RemediationProposal | None = None,
        approval_request: ApprovalRequest | None = None,
        tool_name: str,
        parameters: dict[str, Any] | None = None,
        executed_by: User | None = None,
    ) -> ToolExecution:
        """
        Execute an allowlisted remediation tool (Category 1 autonomous or validated
        Category 2 approved action), recording ``ToolExecution`` and ``AuditLog``.
        """
        spec = cls.get_tool(tool_name)
        if spec.is_diagnostic:
            raise ToolNotAllowedError(
                f"Diagnostic tool '{spec.name}' should run via execute_diagnostic, not remediation."
            )

        validated_params = cls.validate_parameters(spec.name, parameters)
        param_hash = canonical_action_hash(ticket_id, spec.name, validated_params)

        # Defense-in-depth: Category 2 tools may never execute without a valid approved/consumed ApprovalRequest.
        if spec.execution_category == "category_2_approval_required":
            valid_approval = (
                approval_request is not None
                and approval_request.status in ("approved", "consumed")
                and approval_request.action_name == spec.name
                and approval_request.ticket_id == ticket_id
                and verify_action_hash(
                    ticket_id, spec.name, validated_params, approval_request.parameters_hash
                )
            )
            if not valid_approval:
                record_audit_event(
                    db,
                    event_type="tool.remediation_blocked",
                    resource_type="tool_execution",
                    ticket_id=ticket_id,
                    action=spec.name,
                    outcome="denied",
                    actor=executed_by,
                    details={
                        "reason": "Category 2 remediation blocked without matching approved ApprovalRequest.",
                        "parameters_hash": param_hash,
                    },
                )
                raise ToolNotAllowedError(
                    f"Category 2 tool '{spec.name}' cannot execute without a verified ApprovalRequest."
                )

        started = time.perf_counter()
        try:
            output = spec.handler(db, **validated_params)
            output.setdefault("is_simulated", True)
            output.setdefault("simulated", True)
            output.setdefault("data_source", DATA_SOURCE)
            exec_status = "success" if output.get("success", True) else "failed"
            error_message = output.get("error") if exec_status == "failed" else None
        except Exception as exc:
            exec_status = "failed"
            error_message = str(exc)
            output = {
                "tool_name": spec.name,
                "success": False,
                "is_simulated": True,
                "simulated": True,
                "data_source": DATA_SOURCE,
                "error": error_message,
            }
        duration_ms = round((time.perf_counter() - started) * 1000.0, 2)

        execution = ToolExecution(
            ticket_id=ticket_id,
            proposal_id=proposal.id if proposal is not None else None,
            approval_request_id=approval_request.id if approval_request is not None else None,
            executed_by_id=executed_by.id if executed_by is not None else None,
            tool_name=spec.name,
            execution_category=spec.execution_category,
            parameters_json=validated_params,
            parameters_hash=param_hash,
            status=exec_status,
            output_json=output,
            error_message=error_message,
            is_simulated=spec.is_simulated,
            duration_ms=duration_ms,
        )
        db.add(execution)
        db.flush()

        record_audit_event(
            db,
            event_type="tool.remediation_executed",
            resource_type="tool_execution",
            resource_id=execution.id,
            ticket_id=ticket_id,
            action=spec.name,
            outcome=exec_status,
            actor=executed_by,
            details={
                "execution_category": spec.execution_category,
                "proposal_id": proposal.id if proposal is not None else None,
                "approval_request_id": approval_request.id if approval_request is not None else None,
                "parameters_hash": param_hash,
                "parameters": validated_params,
                "is_simulated": spec.is_simulated,
                "data_source": DATA_SOURCE,
                "duration_ms": duration_ms,
                "error_message": error_message,
            },
        )
        return execution


__all__ = [
    "ExecutionCategory",
    "RiskLevel",
    "ToolDomain",
    "ToolNotAllowedError",
    "ToolParameterError",
    "ToolRegistry",
    "ToolRegistryError",
    "ToolSpec",
]
