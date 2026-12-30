"""
ITWorkflowOrchestrator — async entry point that routes IT operations tasks
to the appropriate LangGraph state machine or CrewAI agent workflow.

Routing
-------
- ``handle_incident(alert)``           → ``IncidentResponseGraph``
- ``handle_change_request(cr)``        → ``ChangeManagementGraph``
- ``run_compliance_audit(targets)``    → ``ComplianceTool`` + ``ComplianceAuditorAgent``
- ``run_monitoring_cycle()``           → ``ContinuousMonitoringGraph``
- ``dispatch_task(task)``              → Routes ``ITTask`` by ``TaskType``

All public methods are ``async`` and return a ``models.schemas.TaskResult``
instance while recording execution history in a concurrency-safe store.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

from graphs._agent_runner import model_to_dict, resolve_llm, run_agent_task
from graphs.change_graph import ChangeManagementGraph
from graphs.incident_graph import IncidentResponseGraph
from graphs.monitoring_graph import ContinuousMonitoringGraph
from models.schemas import (
    Alert,
    ChangeRequest,
    ITTask,
    TaskOutcome,
    TaskResult,
    TaskType,
)
from utils.logger import get_logger

log = get_logger(__name__)


class ITWorkflowOrchestrator:
    """Central async dispatcher for all Enterprise IT-Automation workflows."""

    def __init__(
        self,
        *,
        llm: Any = None,
        incident_graph: IncidentResponseGraph | None = None,
        change_graph: ChangeManagementGraph | None = None,
        monitoring_graph: ContinuousMonitoringGraph | None = None,
        compliance_tool: Any = None,
        monitoring_targets: list[str] | None = None,
        poll_thread_id: str = "monitoring-loop",
    ) -> None:
        self._llm = resolve_llm(llm)
        self._incident_graph = incident_graph or IncidentResponseGraph(llm=self._llm)
        self._change_graph = change_graph or ChangeManagementGraph(llm=self._llm)
        self._monitoring_graph = monitoring_graph or ContinuousMonitoringGraph(llm=self._llm)
        self._compliance_tool = compliance_tool

        self._monitoring_targets = list(monitoring_targets or ["localhost"])
        self._poll_thread_id = poll_thread_id

        self._history: dict[str, TaskResult] = {}
        self._history_lock = asyncio.Lock()

        log.info("ITWorkflowOrchestrator.init", targets=self._monitoring_targets)

    # ------------------------------------------------------------------
    # Incident Response
    # ------------------------------------------------------------------

    async def handle_incident(self, alert: Alert | dict[str, Any]) -> TaskResult:
        """
        Process an Alert through the IncidentResponseGraph.

        For P1/P2 or high-risk incidents, the graph pauses before
        ``human_approval``. In that case, ``TaskResult.outcome`` is
        ``TaskOutcome.PARTIAL`` with ``artifacts["status"] == "awaiting_approval"``.
        Resume with ``await orchestrator.resume_incident_approval(thread_id, approved=True)``.
        """
        t0 = time.monotonic()
        alert_dict = model_to_dict(alert)
        run_id = f"incident-{uuid.uuid4().hex[:8]}"
        thread_id = str(alert_dict.get("incident_id") or alert_dict.get("id") or run_id)
        config = {"configurable": {"thread_id": thread_id}}

        initial_state: dict[str, Any] = {
            "task": alert_dict,
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {"run_id": run_id},
        }

        log.info("handle_incident.start", run_id=run_id, source=alert_dict.get("source"))

        try:
            final_state = await self._incident_graph.app.ainvoke(initial_state, config=config)
            snapshot = await self._incident_graph.app.aget_state(config)
            awaiting = bool(snapshot and getattr(snapshot, "next", None))
            duration = round(time.monotonic() - t0, 3)

            result = _incident_state_to_result(
                run_id=run_id,
                thread_id=thread_id,
                state=final_state,
                awaiting_approval=awaiting,
                next_nodes=list(snapshot.next) if awaiting else [],
                duration=duration,
            )
        except Exception as exc:
            log.exception("handle_incident.error", run_id=run_id, error=str(exc))
            result = _error_result(
                run_id, str(exc), agent_name="IncidentResponderAgent", duration=time.monotonic() - t0
            )

        await self._record(run_id, result)
        return result

    async def resume_incident_approval(self, thread_id: str, approved: bool) -> TaskResult:
        """Resume a paused incident workflow after a human approval decision."""
        t0 = time.monotonic()
        config = {"configurable": {"thread_id": thread_id}}
        decision = "approved" if approved else "rejected"
        log.info("resume_incident_approval", thread_id=thread_id, decision=decision)

        try:
            await self._incident_graph.app.aupdate_state(config, {"approval_status": decision})
            final_state = await self._incident_graph.app.ainvoke(None, config=config)
            snapshot = await self._incident_graph.app.aget_state(config)
            awaiting = bool(snapshot and getattr(snapshot, "next", None))
            duration = round(time.monotonic() - t0, 3)

            result = _incident_state_to_result(
                run_id=thread_id,
                thread_id=thread_id,
                state=final_state,
                awaiting_approval=awaiting,
                next_nodes=list(snapshot.next) if awaiting else [],
                duration=duration,
            )
        except Exception as exc:
            log.exception("resume_incident_approval.error", thread_id=thread_id, error=str(exc))
            result = _error_result(
                thread_id, str(exc), agent_name="IncidentResponderAgent", duration=time.monotonic() - t0
            )

        await self._record(thread_id, result)
        return result

    # ------------------------------------------------------------------
    # Change Management
    # ------------------------------------------------------------------

    async def handle_change_request(self, cr: ChangeRequest | dict[str, Any]) -> TaskResult:
        """Process a ChangeRequest through the ChangeManagementGraph."""
        t0 = time.monotonic()
        cr_dict = model_to_dict(cr)
        run_id = f"change-{uuid.uuid4().hex[:8]}"
        thread_id = str(cr_dict.get("change_id") or cr_dict.get("id") or run_id)
        config = {"configurable": {"thread_id": thread_id}}

        initial_state: dict[str, Any] = {
            "task": cr_dict,
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {"run_id": run_id},
        }

        log.info("handle_change_request.start", run_id=run_id, title=cr_dict.get("title"))

        try:
            final_state = await self._change_graph.app.ainvoke(initial_state, config=config)
            snapshot = await self._change_graph.app.aget_state(config)
            awaiting = bool(snapshot and getattr(snapshot, "next", None))
            duration = round(time.monotonic() - t0, 3)

            result = _change_state_to_result(
                run_id=run_id,
                thread_id=thread_id,
                state=final_state,
                awaiting_approval=awaiting,
                next_nodes=list(snapshot.next) if awaiting else [],
                duration=duration,
            )
        except Exception as exc:
            log.exception("handle_change_request.error", run_id=run_id, error=str(exc))
            result = _error_result(
                run_id, str(exc), agent_name="ChangeManagerAgent", duration=time.monotonic() - t0
            )

        await self._record(run_id, result)
        return result

    async def resume_change_approval(self, thread_id: str, approved: bool) -> TaskResult:
        """Resume a paused change workflow after a CAB vote."""
        t0 = time.monotonic()
        config = {"configurable": {"thread_id": thread_id}}
        decision = "approved" if approved else "rejected"
        log.info("resume_change_approval", thread_id=thread_id, decision=decision)

        try:
            await self._change_graph.app.aupdate_state(config, {"approval_status": decision})
            final_state = await self._change_graph.app.ainvoke(None, config=config)
            snapshot = await self._change_graph.app.aget_state(config)
            awaiting = bool(snapshot and getattr(snapshot, "next", None))
            duration = round(time.monotonic() - t0, 3)

            result = _change_state_to_result(
                run_id=thread_id,
                thread_id=thread_id,
                state=final_state,
                awaiting_approval=awaiting,
                next_nodes=list(snapshot.next) if awaiting else [],
                duration=duration,
            )
        except Exception as exc:
            log.exception("resume_change_approval.error", thread_id=thread_id, error=str(exc))
            result = _error_result(
                thread_id, str(exc), agent_name="ChangeManagerAgent", duration=time.monotonic() - t0
            )

        await self._record(thread_id, result)
        return result

    # ------------------------------------------------------------------
    # Compliance Audit
    # ------------------------------------------------------------------

    async def run_compliance_audit(
        self,
        targets: list[str],
        standard: str = "CIS",
    ) -> TaskResult:
        """
        Run a compliance audit against *targets* using ComplianceTool and
        ComplianceAuditorAgent.
        """
        t0 = time.monotonic()
        run_id = f"compliance-{uuid.uuid4().hex[:8]}"
        effective_targets = list(targets) if targets else ["localhost"]
        log.info("run_compliance_audit.start", run_id=run_id, targets=effective_targets, standard=standard)

        try:
            tool_injected = self._compliance_tool is not None
            if tool_injected:
                tool = self._compliance_tool
            else:
                from tools.compliance_tool import ComplianceTool

                tool = ComplianceTool()

            reports: list[dict[str, Any]] = []
            logs_list: list[str] = []

            for target in effective_targets:
                if tool_injected:
                    report = await asyncio.to_thread(tool.generate_compliance_report, target=target)
                else:
                    # Skip slow Windows Update COM scan by default unless custom tool is injected
                    report = await asyncio.to_thread(
                        tool.generate_compliance_report,
                        target=target,
                        checks=["password", "firewall", "users"],
                    )
                report_dict = model_to_dict(report)
                reports.append(report_dict)
                logs_list.append(
                    f"[{target}] score={report_dict.get('compliance_score', 0)}% — "
                    f"{report_dict.get('summary', '')}"
                )

            ai_report, mode = await asyncio.to_thread(
                run_agent_task,
                "agents.compliance_auditor:ComplianceAuditorAgent",
                "run_compliance_scan",
                {
                    "target_systems": ", ".join(effective_targets),
                    "frameworks": standard,
                },
                llm=self._llm,
                fallback_prompt=f"Summarize {standard} compliance audit for {effective_targets}: {logs_list}",
                fallback_fn=lambda: (
                    f"{standard} compliance audit completed across {len(effective_targets)} target(s)."
                ),
            )
            logs_list.append(f"Auditor ({mode}): {ai_report}")

            duration = round(time.monotonic() - t0, 3)
            result = TaskResult(
                task_id=run_id,
                outcome=TaskOutcome.SUCCESS,
                summary=ai_report,
                logs=logs_list,
                artifacts={
                    "standard": standard,
                    "targets": json.dumps(effective_targets),
                    "reports": json.dumps(reports, default=str),
                },
                duration_seconds=duration,
                agent_name="ComplianceAuditorAgent",
            )
        except Exception as exc:
            log.exception("run_compliance_audit.error", run_id=run_id, error=str(exc))
            result = _error_result(
                run_id, str(exc), agent_name="ComplianceAuditorAgent", duration=time.monotonic() - t0
            )

        await self._record(run_id, result)
        return result

    # ------------------------------------------------------------------
    # Continuous Monitoring
    # ------------------------------------------------------------------

    async def run_monitoring_cycle(self, targets: list[str] | None = None) -> TaskResult:
        """Execute a single monitoring cycle via ContinuousMonitoringGraph."""
        t0 = time.monotonic()
        run_id = f"monitor-{uuid.uuid4().hex[:8]}"
        effective_targets = list(targets) if targets else list(self._monitoring_targets)
        config = {"configurable": {"thread_id": self._poll_thread_id}}

        try:
            snapshot = await self._monitoring_graph.app.aget_state(config)
            has_checkpoint = bool(snapshot and getattr(snapshot, "values", None))
            if has_checkpoint:
                if targets is not None:
                    existing_task = dict((snapshot.values or {}).get("task") or {})
                    initial_state: dict[str, Any] = {
                        "task": {**existing_task, "targets": effective_targets}
                    }
                else:
                    initial_state = {}
            else:
                initial_state = {
                    "task": {"targets": effective_targets},
                    "messages": [],
                    "context": {},
                    "results": [],
                    "incidents_created": [],
                    "metadata": {"run_id": run_id},
                }

            log.info(
                "run_monitoring_cycle.start",
                run_id=run_id,
                seeded=not has_checkpoint,
                targets=effective_targets,
            )

            final_state = await self._monitoring_graph.app.ainvoke(initial_state, config=config)
            duration = round(time.monotonic() - t0, 3)

            health_score = final_state.get("health_score", 100.0)
            anomalies = final_state.get("anomalies", [])
            incidents = final_state.get("incidents_created", [])
            cycle = final_state.get("poll_cycle", 1)

            result = TaskResult(
                task_id=run_id,
                outcome=TaskOutcome.SUCCESS,
                summary=(
                    f"Monitoring cycle {cycle} complete. Health={health_score:.1f}/100, "
                    f"anomalies={len(anomalies)}, incidents_created={len(incidents)}."
                ),
                logs=[m.get("content", "") for m in final_state.get("messages", [])],
                artifacts={
                    "poll_cycle": str(cycle),
                    "health_score": str(health_score),
                    "anomalies": json.dumps(anomalies, default=str),
                    "incidents_created": json.dumps(incidents),
                    "metrics_snapshot": json.dumps(final_state.get("metrics_snapshot", {}), default=str),
                },
                duration_seconds=duration,
                agent_name="InfrastructureMonitorAgent",
            )
        except Exception as exc:
            log.exception("run_monitoring_cycle.error", run_id=run_id, error=str(exc))
            result = _error_result(
                run_id, str(exc), agent_name="InfrastructureMonitorAgent", duration=time.monotonic() - t0
            )

        await self._record(run_id, result)
        return result

    # ------------------------------------------------------------------
    # Unified task router
    # ------------------------------------------------------------------

    async def dispatch_task(self, task: ITTask | dict[str, Any]) -> TaskResult:
        """Route a generic ITTask to the matching workflow based on ``task.type``."""
        task_dict = model_to_dict(task)
        raw_type = str(task_dict.get("type") or TaskType.GENERAL.value).lower()

        if raw_type == TaskType.INCIDENT_RESPONSE.value:
            return await self.handle_incident({
                "id": task_dict.get("id"),
                "severity": "error" if task_dict.get("priority") in ("high", "critical") else "warning",
                "source": task_dict.get("target_system", "unknown"),
                "message": task_dict.get("description") or task_dict.get("title", ""),
                "affected_systems": [
                    s for s in [task_dict.get("target_system"), *task_dict.get("target_systems", [])] if s
                ],
            })
        if raw_type in (TaskType.CHANGE_MANAGEMENT.value, TaskType.PATCH_MANAGEMENT.value):
            return await self.handle_change_request({
                "id": task_dict.get("id"),
                "title": task_dict.get("title", "Automated Change"),
                "description": task_dict.get("description", "Automated IT task execution"),
                "risk_level": task_dict.get("priority", "medium"),
                "target_systems": [
                    s for s in [task_dict.get("target_system"), *task_dict.get("target_systems", [])] if s
                ] or ["localhost"],
            })
        if raw_type in (TaskType.COMPLIANCE_CHECK.value, TaskType.SECURITY_SCAN.value):
            targets = [
                s for s in [task_dict.get("target_system"), *task_dict.get("target_systems", [])] if s
            ]
            return await self.run_compliance_audit(targets)
        if raw_type == TaskType.INFRASTRUCTURE_MONITORING.value:
            targets = [
                s for s in [task_dict.get("target_system"), *task_dict.get("target_systems", [])] if s
            ]
            return await self.run_monitoring_cycle(targets=targets or None)

        return await self.handle_incident(task_dict)

    # ------------------------------------------------------------------
    # History helpers
    # ------------------------------------------------------------------

    async def get_history(self, run_id: str) -> TaskResult | None:
        """Return the TaskResult recorded for *run_id*, or None if not found."""
        async with self._history_lock:
            return self._history.get(run_id)

    async def list_history(self) -> list[TaskResult]:
        """Return all recorded TaskResult items, newest first."""
        async with self._history_lock:
            return list(reversed(list(self._history.values())))

    async def clear_history(self) -> None:
        """Clear all recorded workflow results."""
        async with self._history_lock:
            self._history.clear()

    async def _record(self, run_id: str, result: TaskResult) -> None:
        async with self._history_lock:
            self._history[run_id] = result


# ---------------------------------------------------------------------------
# Normalisation helpers
# ---------------------------------------------------------------------------

def _incident_state_to_result(
    *,
    run_id: str,
    thread_id: str,
    state: dict[str, Any],
    awaiting_approval: bool,
    next_nodes: list[str],
    duration: float,
) -> TaskResult:
    incident_id = str(state.get("incident_id") or thread_id)
    logs = [m.get("content", "") for m in state.get("messages", [])]

    if awaiting_approval:
        return TaskResult(
            task_id=run_id,
            outcome=TaskOutcome.PARTIAL,
            summary=f"Incident {incident_id} awaiting human approval before {next_nodes}.",
            logs=logs,
            artifacts={
                "status": "awaiting_approval",
                "thread_id": thread_id,
                "incident_id": incident_id,
                "severity": str(state.get("severity", "")),
                "next_nodes": json.dumps(next_nodes),
            },
            duration_seconds=duration,
            remediation_applied=False,
            agent_name="IncidentResponderAgent",
        )

    resolved = bool(state.get("resolved"))
    rejected = state.get("approval_status") == "rejected"
    if resolved:
        outcome = TaskOutcome.SUCCESS
        summary = f"Incident {incident_id} ({state.get('severity')}) resolved."
    elif rejected:
        outcome = TaskOutcome.SKIPPED
        summary = f"Incident {incident_id} remediation rejected by human approver."
    else:
        outcome = TaskOutcome.FAILURE
        summary = f"Incident {incident_id} unresolved after remediation retries."

    return TaskResult(
        task_id=run_id,
        outcome=outcome,
        summary=summary,
        logs=logs,
        artifacts={
            "incident_id": incident_id,
            "severity": str(state.get("severity", "")),
            "root_cause": str(state.get("root_cause") or ""),
            "results": json.dumps(state.get("results", []), default=str),
        },
        duration_seconds=duration,
        error=state.get("error"),
        remediation_applied=resolved,
        agent_name="IncidentResponderAgent",
    )


def _change_state_to_result(
    *,
    run_id: str,
    thread_id: str,
    state: dict[str, Any],
    awaiting_approval: bool,
    next_nodes: list[str],
    duration: float,
) -> TaskResult:
    change_id = str(state.get("change_id") or thread_id)
    logs = [m.get("content", "") for m in state.get("messages", [])]

    if awaiting_approval:
        return TaskResult(
            task_id=run_id,
            outcome=TaskOutcome.PARTIAL,
            summary=f"Change {change_id} awaiting CAB approval before {next_nodes}.",
            logs=logs,
            artifacts={
                "status": "awaiting_approval",
                "thread_id": thread_id,
                "change_id": change_id,
                "risk_level": str(state.get("risk_level", "")),
                "next_nodes": json.dumps(next_nodes),
            },
            duration_seconds=duration,
            agent_name="ChangeManagerAgent",
        )

    rejected = state.get("approval_status") == "rejected"
    rolled_back = bool(state.get("rollback_triggered"))

    if rejected:
        outcome = TaskOutcome.SKIPPED
        summary = f"Change {change_id} rejected during CAB review."
        error = None
    elif rolled_back:
        outcome = TaskOutcome.FAILURE
        summary = f"Change {change_id} failed validation and was rolled back."
        error = "Validation failed; rollback executed."
    else:
        outcome = TaskOutcome.SUCCESS
        summary = f"Change {change_id} ({state.get('risk_level')}) completed and validated."
        error = state.get("error")

    return TaskResult(
        task_id=run_id,
        outcome=outcome,
        summary=summary,
        logs=logs,
        artifacts={
            "change_id": change_id,
            "risk_level": str(state.get("risk_level", "")),
            "approval_status": str(state.get("approval_status") or ""),
            "rollback_triggered": str(rolled_back),
            "results": json.dumps(state.get("results", []), default=str),
        },
        duration_seconds=duration,
        error=error,
        remediation_applied=rolled_back,
        agent_name="ChangeManagerAgent",
    )


def _error_result(
    run_id: str,
    error: str,
    *,
    agent_name: str = "",
    duration: float = 0.0,
) -> TaskResult:
    return TaskResult(
        task_id=run_id,
        outcome=TaskOutcome.FAILURE,
        summary=f"Workflow {run_id} failed: {error}",
        logs=[f"ERROR: {error}"],
        artifacts={},
        duration_seconds=round(max(0.0, duration), 3),
        error=error,
        agent_name=agent_name,
    )
