"""
IncidentResponseGraph — LangGraph state machine for end-to-end incident management.

Flow
----
receive_alert
  → classify_incident
    → gather_context            (InfrastructureMonitorAgent + SystemTool)
      → analyze_root_cause      (IncidentResponderAgent)
        → plan_remediation      (generates RemediationPlan)
          → [conditional] human_approval   (P1/P2 or high-risk; interrupt_before)
            → execute_remediation   (approved) | close_incident (rejected)
          → execute_remediation   (P3/P4 auto-execute)
            → verify_resolution
              → notify_stakeholders  (resolved)
              → analyze_root_cause   (not resolved, max 3 retries)
              → close_incident       (retries exhausted)
                → [END]
              ↑ notify_stakeholders → close_incident → [END]
"""

from __future__ import annotations

import functools
import re
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from graphs._agent_runner import resolve_llm, run_agent_task
from graphs.state import IncidentState
from models.schemas import RemediationPlan, RemediationStep, RiskLevel
from utils.logger import get_logger

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_REMEDIATION_RETRIES = 3

SEVERITY_LABELS = ("P1", "P2", "P3", "P4")
CATEGORY_LABELS = ("network", "server", "app", "security")
APPROVAL_REQUIRED_SEVERITIES = {"P1", "P2"}
HIGH_RISK_LEVELS = {"high", "critical", "very_high"}

_ALERT_SEVERITY_TO_PRIORITY = {
    "critical": "P1",
    "error": "P2",
    "warning": "P3",
    "info": "P4",
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_severity(raw: Any, message: str = "") -> str:
    """Map AlertSeverity values or P1-P4 strings into canonical P1-P4 labels."""
    if isinstance(raw, str):
        upper = raw.strip().upper()
        if upper in SEVERITY_LABELS:
            return upper
        mapped = _ALERT_SEVERITY_TO_PRIORITY.get(raw.strip().lower())
        if mapped:
            return mapped

    lower_msg = message.lower()
    if any(kw in lower_msg for kw in ("outage", "down", "unreachable", "critical", "breach")):
        return "P1"
    if any(kw in lower_msg for kw in ("degraded", "timeout", "high cpu", "exhausted", "error")):
        return "P2"
    return "P3"


def _detect_category(message: str) -> str:
    """Classify an incident into network/server/app/security."""
    lower = message.lower()
    if any(kw in lower for kw in ("security", "breach", "intrusion", "malware", "cve", "ssl", "auth")):
        return "security"
    if any(kw in lower for kw in ("network", "latency", "packet loss", "bgp", "interface", "dns", "firewall")):
        return "network"
    if any(kw in lower for kw in ("disk", "cpu", "memory", "server", "host", "oom", "swap")):
        return "server"
    return "app"


# ---------------------------------------------------------------------------
# Node implementations
# ---------------------------------------------------------------------------

def receive_alert(state: IncidentState) -> dict[str, Any]:
    """Parse an incoming alert dict and bootstrap the incident record."""
    task = state.get("task", {})
    incident_id = (
        state.get("incident_id")
        or task.get("incident_id")
        or task.get("id")
        or f"INC-{uuid.uuid4().hex[:8].upper()}"
    )
    now = _now_iso()
    message = str(task.get("message") or task.get("description") or "")
    severity = _normalize_severity(state.get("severity") or task.get("severity"), message)

    raw_affected = state.get("affected_systems") or task.get("affected_systems") or task.get("target_systems")
    if raw_affected:
        affected_systems = list(raw_affected)
    else:
        source = task.get("source") or task.get("target_system") or "unknown"
        affected_systems = [source]

    log.info("receive_alert", incident_id=incident_id, severity=severity, systems=affected_systems)

    return {
        "incident_id": incident_id,
        "severity": severity,
        "affected_systems": affected_systems,
        "root_cause": state.get("root_cause"),
        "remediation_steps": state.get("remediation_steps", []),
        "retry_count": state.get("retry_count", 0),
        "approval_status": state.get("approval_status"),
        "resolved": False,
        "current_agent": "receive_alert",
        "metadata": {
            **state.get("metadata", {}),
            "incident_id": incident_id,
            "created_at": now,
        },
        "messages": state.get("messages", []) + [
            {"role": "system", "content": f"Incident {incident_id} created at {now}."}
        ],
    }


def classify_incident(state: IncidentState, *, llm: Any = None) -> dict[str, Any]:
    """Classify the incident by severity (P1-P4) and category (network/server/app/security)."""
    incident_id = state.get("incident_id", "unknown")
    task = state.get("task", {})
    message = str(task.get("message") or task.get("description") or "")
    affected = ", ".join(state.get("affected_systems", ["unknown"]))

    heuristic_severity = _normalize_severity(state.get("severity") or task.get("severity"), message)
    heuristic_category = _detect_category(message)

    ai_summary, mode = run_agent_task(
        "agents.incident_responder:IncidentResponderAgent",
        "analyze_incident",
        {
            "alert_summary": message or f"Alert from {affected}",
            "affected_systems": affected,
        },
        llm=llm,
        fallback_prompt=(
            f"Classify incident {incident_id}: '{message}' on {affected}. "
            f"Return severity (P1-P4) and category (network/server/app/security)."
        ),
        fallback_fn=lambda: f"Classified as {heuristic_severity} / {heuristic_category}",
    )

    severity = heuristic_severity
    category = heuristic_category
    upper_ai = ai_summary.upper()
    # Allow explicit AI P1-P4 override only when caller didn't supply a P1-P4 code
    if str(task.get("severity", "")).upper() not in SEVERITY_LABELS:
        for label in SEVERITY_LABELS:
            if re.search(rf"\b{label}\b", upper_ai):
                severity = label
                break
    lower_ai = ai_summary.lower()
    for cat in CATEGORY_LABELS:
        if re.search(rf"(?:category:\s*|/\s*){cat}\b", lower_ai):
            category = cat
            break

    log.info(
        "classify_incident",
        incident_id=incident_id,
        severity=severity,
        category=category,
        mode=mode,
    )

    return {
        "severity": severity,
        "category": category,
        "current_agent": "incident_responder",
        "context": {
            **state.get("context", {}),
            "category": category,
            "triage_summary": ai_summary,
            "classification_mode": mode,
            "classified_at": _now_iso(),
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Incident {incident_id} classified as {severity} / {category} ({mode}).",
            }
        ],
    }


def gather_context(
    state: IncidentState,
    *,
    llm: Any = None,
    system_tool: Any = None,
) -> dict[str, Any]:
    """Use InfrastructureMonitorAgent (and SystemTool for local host) to pull metrics."""
    incident_id = state.get("incident_id", "unknown")
    affected = state.get("affected_systems", ["localhost"])
    log.info("gather_context", incident_id=incident_id, systems=affected)

    metrics: dict[str, Any] = {}
    for host in affected:
        host_metrics: dict[str, Any] = {"collected_at": _now_iso(), "reachable": True}
        if host in ("localhost", "127.0.0.1", "unknown") or system_tool is not None:
            try:
                tool_inst = system_tool
                if tool_inst is None:
                    from tools.system_tool import SystemTool

                    tool_inst = SystemTool()
                cpu = tool_inst.get_cpu_usage(interval=0.05)
                mem = tool_inst.get_memory_usage()
                disks = tool_inst.get_disk_usage()
                host_metrics.update({
                    "cpu_pct": getattr(cpu, "percent_total", None),
                    "mem_pct": getattr(mem, "percent_used", None),
                    "disk_pct": disks[0].percent_used if disks else None,
                })
            except Exception as exc:
                log.debug("local_metric_collection_skipped", host=host, reason=str(exc))
        metrics[host] = host_metrics

    monitor_notes, mode = run_agent_task(
        "agents.infrastructure_monitor:InfrastructureMonitorAgent",
        "collect_metrics",
        {"target_systems": ", ".join(affected)},
        llm=llm,
        fallback_prompt=f"Collect infrastructure metrics and system state for: {', '.join(affected)}.",
        fallback_fn=lambda: f"Metrics snapshot collected for {', '.join(affected)}.",
    )

    return {
        "current_agent": "infrastructure_monitor",
        "context": {
            **state.get("context", {}),
            "metrics": metrics,
            "monitor_notes": monitor_notes,
            "context_gathered_at": _now_iso(),
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Context gathered for {', '.join(affected)} ({mode}).",
            }
        ],
    }


def analyze_root_cause(state: IncidentState, *, llm: Any = None) -> dict[str, Any]:
    """Use IncidentResponderAgent to perform AI-driven root-cause analysis."""
    incident_id = state.get("incident_id", "unknown")
    retry_count = state.get("retry_count", 0)
    context = state.get("context", {})
    category = state.get("category") or context.get("category", "app")
    task = state.get("task", {})
    message = str(task.get("message") or task.get("description") or "Unspecified alert")

    log.info("analyze_root_cause", incident_id=incident_id, retry=retry_count)

    if context.get("root_cause_override"):
        root_cause = str(context["root_cause_override"])
        mode = "override"
    else:
        triage_summary = (
            f"Severity={state.get('severity')}, Category={category}, "
            f"Alert='{message}', RetryAttempt={retry_count}, "
            f"Metrics={context.get('metrics', {})}"
        )
        root_cause, mode = run_agent_task(
            "agents.incident_responder:IncidentResponderAgent",
            "determine_root_cause",
            {"incident_id": incident_id, "triage_summary": triage_summary},
            llm=llm,
            fallback_prompt=f"Determine root cause for incident {incident_id}: {triage_summary}",
            fallback_fn=lambda: (
                f"Probable {category} resource/configuration fault triggered '{message}' "
                f"(attempt {retry_count + 1})."
            ),
        )

    return {
        "root_cause": root_cause,
        "current_agent": "incident_responder",
        "context": {
            **context,
            "rca_mode": mode,
            "rca_at": _now_iso(),
        },
        "messages": state.get("messages", []) + [
            {"role": "assistant", "content": f"Root cause identified: {root_cause}"}
        ],
    }


def plan_remediation(state: IncidentState, *, llm: Any = None) -> dict[str, Any]:
    """Generate a structured RemediationPlan model and serialize its steps."""
    incident_id = state.get("incident_id", "unknown")
    severity = state.get("severity", "P3")
    category = state.get("category") or state.get("context", {}).get("category", "app")
    root_cause = state.get("root_cause") or "unknown root cause"
    affected = state.get("affected_systems", ["localhost"])
    primary_target = affected[0] if affected else "localhost"

    log.info("plan_remediation", incident_id=incident_id, severity=severity)

    risk_map = {
        "P1": RiskLevel.HIGH,
        "P2": RiskLevel.HIGH,
        "P3": RiskLevel.LOW,
        "P4": RiskLevel.LOW,
    }
    plan_risk = risk_map.get(severity, RiskLevel.MEDIUM)
    requires_approval = severity in APPROVAL_REQUIRED_SEVERITIES or plan_risk.value in HIGH_RISK_LEVELS

    steps_models = [
        RemediationStep(
            order=1,
            action=f"Capture diagnostic state and isolate affected {category} component",
            target_system=primary_target,
            expected_outcome="Diagnostic snapshot saved; fault isolated",
            timeout_seconds=180,
            requires_approval=requires_approval,
        ),
        RemediationStep(
            order=2,
            action=f"Apply corrective remediation for: {root_cause[:120]}",
            target_system=primary_target,
            expected_outcome="Service metrics return within normal thresholds",
            timeout_seconds=300,
            requires_approval=requires_approval,
        ),
        RemediationStep(
            order=3,
            action="Verify health checks and confirm service recovery",
            target_system=primary_target,
            expected_outcome="All health checks pass",
            timeout_seconds=120,
            requires_approval=False,
        ),
    ]

    rollback_models = [
        RemediationStep(
            order=1,
            action=f"Revert configuration/service changes on {primary_target}",
            target_system=primary_target,
            expected_outcome="System restored to pre-remediation baseline",
            timeout_seconds=180,
        )
    ]

    plan = RemediationPlan(
        linked_alert_id=state.get("task", {}).get("id"),
        linked_task_id=incident_id,
        summary=f"Remediation plan for {incident_id} ({severity}/{category})",
        steps=steps_models,
        rollback_steps=rollback_models,
        estimated_duration_seconds=sum(s.timeout_seconds for s in steps_models),
        risk_level=plan_risk,
        approved=(not requires_approval),
    )

    plan_dict = plan.model_dump(mode="json")
    serialized_steps = [
        {
            "step": s.order,
            "order": s.order,
            "action": s.action,
            "target_system": s.target_system,
            "expected_outcome": s.expected_outcome,
            "timeout_seconds": s.timeout_seconds,
            "requires_approval": s.requires_approval,
        }
        for s in steps_models
    ]

    return {
        "remediation_steps": serialized_steps,
        "remediation_plan": plan_dict,
        "current_agent": "incident_responder",
        "context": {
            **state.get("context", {}),
            "remediation_plan": plan_dict,
            "high_risk": plan_risk.value in HIGH_RISK_LEVELS,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"RemediationPlan {plan.id} generated ({len(serialized_steps)} steps, risk={plan_risk.value}).",
            }
        ],
    }


def human_approval(state: IncidentState) -> dict[str, Any]:
    """
    Human-in-the-loop gate for P1/P2 or high-risk incidents.

    The compiled graph uses ``interrupt_before=["human_approval"]`` so execution
    pauses prior to entering this node. Callers resume by updating
    ``approval_status`` to ``"approved"`` or ``"rejected"`` and invoking ``None``.
    """
    incident_id = state.get("incident_id", "unknown")
    status = state.get("approval_status") or "pending"
    log.info("human_approval", incident_id=incident_id, severity=state.get("severity"), status=status)

    return {
        "approval_status": status,
        "current_agent": "human",
        "messages": state.get("messages", []) + [
            {
                "role": "system",
                "content": f"Human approval status for {incident_id}: {status}.",
            }
        ],
    }


def execute_remediation(state: IncidentState, *, llm: Any = None) -> dict[str, Any]:
    """Execute the remediation steps via IncidentResponderAgent."""
    incident_id = state.get("incident_id", "unknown")
    steps = state.get("remediation_steps", [])
    context = state.get("context", {})
    force_fail = bool(context.get("simulate_remediation_failure"))

    log.info("execute_remediation", incident_id=incident_id, steps=len(steps))

    steps_text = "\n".join(f"{s.get('order', idx + 1)}. {s.get('action')}" for idx, s in enumerate(steps))
    agent_output, mode = run_agent_task(
        "agents.incident_responder:IncidentResponderAgent",
        "execute_remediation",
        {
            "incident_id": incident_id,
            "root_cause": state.get("root_cause") or "unspecified",
            "remediation_steps": steps_text or "Standard recovery procedure",
        },
        llm=llm,
        fallback_prompt=f"Execute remediation for {incident_id}:\n{steps_text}",
        fallback_fn=lambda: f"Executed {len(steps)} remediation step(s).",
    )

    execution_log = [
        {
            "step": s.get("order") or s.get("step") or idx + 1,
            "action": s.get("action"),
            "status": "failed" if force_fail else "executed",
            "executed_at": _now_iso(),
        }
        for idx, s in enumerate(steps)
    ]

    return {
        "current_agent": "incident_responder",
        "context": {
            **context,
            "execution_log": execution_log,
            "execution_output": agent_output,
            "execution_mode": mode,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Remediation executed ({len(execution_log)} steps, mode={mode}).",
            }
        ],
    }


def verify_resolution(state: IncidentState, *, llm: Any = None) -> dict[str, Any]:
    """Confirm whether the incident is resolved."""
    incident_id = state.get("incident_id", "unknown")
    context = state.get("context", {})
    retry_count = state.get("retry_count", 0)
    execution_log = context.get("execution_log", [])

    # Test hooks for deterministic simulation of unresolved / retry behavior
    sim_unresolved = context.get("simulate_unresolved") or context.get("force_unresolved")
    if isinstance(sim_unresolved, int) and not isinstance(sim_unresolved, bool):
        resolved = retry_count >= sim_unresolved
    elif sim_unresolved:
        resolved = False
    elif not execution_log:
        resolved = False
    else:
        resolved = all(entry.get("status") == "executed" for entry in execution_log)

    log.info(
        "verify_resolution",
        incident_id=incident_id,
        resolved=resolved,
        retry_count=retry_count,
    )

    return {
        "resolved": resolved,
        "current_agent": "infrastructure_monitor",
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Resolution verification: {'RESOLVED' if resolved else 'NOT RESOLVED'}.",
            }
        ],
    }


def notify_stakeholders(state: IncidentState) -> dict[str, Any]:
    """Send incident resolution notifications to stakeholders."""
    incident_id = state.get("incident_id", "unknown")
    log.info("notify_stakeholders", incident_id=incident_id, severity=state.get("severity"))

    notification = {
        "incident_id": incident_id,
        "severity": state.get("severity"),
        "resolved": state.get("resolved"),
        "root_cause": state.get("root_cause"),
        "notified_at": _now_iso(),
    }

    return {
        "current_agent": "notification",
        "context": {
            **state.get("context", {}),
            "notification_sent": notification,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Stakeholders notified for incident {incident_id}.",
            }
        ],
    }


def close_incident(state: IncidentState) -> dict[str, Any]:
    """Update ITSM status and close the incident."""
    incident_id = state.get("incident_id", "unknown")
    closed_at = _now_iso()

    if state.get("resolved"):
        resolution_label = "resolved"
    elif state.get("approval_status") == "rejected":
        resolution_label = "rejected"
    else:
        resolution_label = "escalated_unresolved"

    log.info("close_incident", incident_id=incident_id, resolution=resolution_label)

    record = {
        "incident_id": incident_id,
        "severity": state.get("severity"),
        "category": state.get("category") or state.get("context", {}).get("category"),
        "root_cause": state.get("root_cause"),
        "resolved": bool(state.get("resolved")),
        "resolution": resolution_label,
        "retry_count": state.get("retry_count", 0),
        "closed_at": closed_at,
    }

    return {
        "current_agent": "itsm",
        "metadata": {
            **state.get("metadata", {}),
            "closed_at": closed_at,
            "resolution": resolution_label,
        },
        "results": state.get("results", []) + [record],
        "messages": state.get("messages", []) + [
            {
                "role": "system",
                "content": f"Incident {incident_id} closed ({resolution_label}) at {closed_at}.",
            }
        ],
    }


def increment_retry(state: IncidentState) -> dict[str, Any]:
    """Increment retry_count on the loopback edge before re-analyzing root cause."""
    next_retry = (state.get("retry_count") or 0) + 1
    log.warning("remediation_retry", incident_id=state.get("incident_id"), retry_count=next_retry)
    return {"retry_count": next_retry}


# ---------------------------------------------------------------------------
# Conditional-edge routing functions
# ---------------------------------------------------------------------------

def route_after_plan(state: IncidentState) -> Literal["human_approval", "execute_remediation"]:
    """
    Route P1/P2 or high-risk incidents to ``human_approval``; skip straight to
    ``execute_remediation`` for P3/P4 (and for retries that were already approved).
    """
    retry_count = state.get("retry_count") or 0
    if retry_count > 0 and state.get("approval_status") == "approved":
        return "execute_remediation"

    severity = state.get("severity", "P3")
    high_risk = bool(state.get("context", {}).get("high_risk"))
    if severity in APPROVAL_REQUIRED_SEVERITIES or high_risk:
        return "human_approval"
    return "execute_remediation"


def route_after_approval(state: IncidentState) -> Literal["execute_remediation", "close_incident"]:
    """Proceed to remediation only when approved; otherwise close incident."""
    if state.get("approval_status") == "approved":
        return "execute_remediation"
    return "close_incident"


def route_after_verify(
    state: IncidentState,
) -> Literal["notify_stakeholders", "analyze_root_cause", "close_incident"]:
    """
    After ``verify_resolution``:
    - resolved -> ``notify_stakeholders``
    - unresolved & retries < MAX_REMEDIATION_RETRIES (3) -> ``analyze_root_cause``
    - retries exhausted -> ``close_incident``
    """
    if state.get("resolved"):
        return "notify_stakeholders"
    if (state.get("retry_count") or 0) < MAX_REMEDIATION_RETRIES:
        return "analyze_root_cause"
    log.warning("max_retries_exhausted", incident_id=state.get("incident_id"))
    return "close_incident"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

class IncidentResponseGraph:
    """Builds and exposes the LangGraph StateGraph for incident response."""

    def __init__(
        self,
        *,
        llm: Any = None,
        checkpointer: Any = None,
        system_tool: Any = None,
    ) -> None:
        self.llm = resolve_llm(llm)
        self.system_tool = system_tool
        self.checkpointer = checkpointer or MemorySaver()
        self.graph = self._build_graph()
        self.app = self.graph.compile(
            checkpointer=self.checkpointer,
            interrupt_before=["human_approval"],
        )

    def _build_graph(self) -> StateGraph:
        g = StateGraph(IncidentState)

        g.add_node("receive_alert", receive_alert)
        g.add_node("classify_incident", functools.partial(classify_incident, llm=self.llm))
        g.add_node(
            "gather_context",
            functools.partial(gather_context, llm=self.llm, system_tool=self.system_tool),
        )
        g.add_node("analyze_root_cause", functools.partial(analyze_root_cause, llm=self.llm))
        g.add_node("plan_remediation", functools.partial(plan_remediation, llm=self.llm))
        g.add_node("human_approval", human_approval)
        g.add_node("execute_remediation", functools.partial(execute_remediation, llm=self.llm))
        g.add_node("verify_resolution", functools.partial(verify_resolution, llm=self.llm))
        g.add_node("notify_stakeholders", notify_stakeholders)
        g.add_node("close_incident", close_incident)
        g.add_node("_increment_retry", increment_retry)

        g.set_entry_point("receive_alert")

        g.add_edge("receive_alert", "classify_incident")
        g.add_edge("classify_incident", "gather_context")
        g.add_edge("gather_context", "analyze_root_cause")
        g.add_edge("analyze_root_cause", "plan_remediation")

        g.add_conditional_edges(
            "plan_remediation",
            route_after_plan,
            {
                "human_approval": "human_approval",
                "execute_remediation": "execute_remediation",
            },
        )
        g.add_conditional_edges(
            "human_approval",
            route_after_approval,
            {
                "execute_remediation": "execute_remediation",
                "close_incident": "close_incident",
            },
        )

        g.add_edge("execute_remediation", "verify_resolution")

        g.add_conditional_edges(
            "verify_resolution",
            route_after_verify,
            {
                "notify_stakeholders": "notify_stakeholders",
                "analyze_root_cause": "_increment_retry",
                "close_incident": "close_incident",
            },
        )
        g.add_edge("_increment_retry", "analyze_root_cause")
        g.add_edge("notify_stakeholders", "close_incident")
        g.add_edge("close_incident", END)

        return g

    def is_awaiting_approval(self, thread_id: str) -> bool:
        """Return True if the thread is currently paused before ``human_approval``."""
        snapshot = self.app.get_state({"configurable": {"thread_id": thread_id}})
        return bool(snapshot and getattr(snapshot, "next", None))

    async def ais_awaiting_approval(self, thread_id: str) -> bool:
        """Async check whether the thread is paused before ``human_approval``."""
        snapshot = await self.app.aget_state({"configurable": {"thread_id": thread_id}})
        return bool(snapshot and getattr(snapshot, "next", None))

    def run(self, initial_state: IncidentState, thread_id: str = "default") -> dict[str, Any]:
        """Synchronously invoke the incident graph for *thread_id*."""
        return self.app.invoke(initial_state, config={"configurable": {"thread_id": thread_id}})

    async def arun(self, initial_state: IncidentState, thread_id: str = "default") -> dict[str, Any]:
        """Asynchronously invoke the incident graph for *thread_id*."""
        return await self.app.ainvoke(initial_state, config={"configurable": {"thread_id": thread_id}})

    def resume_approval(self, thread_id: str, *, approved: bool) -> dict[str, Any]:
        """Update human approval decision on a paused thread and resume execution."""
        config = {"configurable": {"thread_id": thread_id}}
        self.app.update_state(config, {"approval_status": "approved" if approved else "rejected"})
        return self.app.invoke(None, config=config)

    async def aresume_approval(self, thread_id: str, *, approved: bool) -> dict[str, Any]:
        """Async update of human approval decision on a paused thread and resume."""
        config = {"configurable": {"thread_id": thread_id}}
        await self.app.aupdate_state(
            config, {"approval_status": "approved" if approved else "rejected"}
        )
        return await self.app.ainvoke(None, config=config)
