"""
ContinuousMonitoringGraph — LangGraph polling loop for infrastructure observability.

Flow (single cycle)
-------------------
collect_metrics        (SystemTool + InfrastructureMonitorAgent)
  → detect_anomalies   (threshold comparison + AI analysis)
    → triage_anomalies
      → create_incidents   (threshold breaches found)
      → generate_report    (daily health report due)
      → idle               (healthy, report not due)
        → [END]

Continuous polling is driven via ``ContinuousMonitoringGraph.run_polling_loop()``
or repeated calls to ``ITWorkflowOrchestrator.run_monitoring_cycle()``.
"""

from __future__ import annotations

import asyncio
import functools
import uuid
from datetime import datetime, timezone
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from graphs._agent_runner import resolve_llm, run_agent_task
from graphs.state import MonitoringState
from utils.logger import get_logger

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_THRESHOLDS: dict[str, float] = {
    "cpu_pct": 85.0,
    "cpu_percent": 85.0,
    "mem_pct": 90.0,
    "memory_percent": 90.0,
    "disk_pct": 95.0,
    "disk_percent": 95.0,
    "error_rate": 5.0,
    "latency_ms": 2000.0,
}

DAILY_REPORT_HOUR = 7  # 07:00 UTC


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _now_iso() -> str:
    return _now().isoformat()


def _severity_from_breach(metric: str, value: float, threshold: float) -> str:
    """Map metric breach ratio to incident severity (P1-P4)."""
    ratio = value / threshold if threshold else 1.0
    if metric in ("cpu_pct", "cpu_percent", "mem_pct", "memory_percent", "disk_pct", "disk_percent"):
        if ratio >= 1.15:
            return "P1"
        if ratio >= 1.05:
            return "P2"
        return "P3"
    return "P2" if ratio >= 1.5 else "P3"


def _collect_local_metrics(system_tool: Any = None) -> dict[str, Any]:
    """Read live CPU, memory, and disk metrics using SystemTool."""
    try:
        tool_inst = system_tool
        if tool_inst is None:
            from tools.system_tool import SystemTool

            tool_inst = SystemTool()
        cpu = tool_inst.get_cpu_usage(interval=0.05)
        mem = tool_inst.get_memory_usage()
        disks = tool_inst.get_disk_usage()
        return {
            "cpu_pct": getattr(cpu, "percent_total", None),
            "mem_pct": getattr(mem, "percent_used", None),
            "disk_pct": disks[0].percent_used if disks else None,
        }
    except Exception as exc:
        log.debug("system_tool_collection_skipped", reason=str(exc))
        return {}


# ---------------------------------------------------------------------------
# Node implementations
# ---------------------------------------------------------------------------

def collect_metrics(
    state: MonitoringState,
    *,
    llm: Any = None,
    system_tool: Any = None,
) -> dict[str, Any]:
    """Collect infrastructure metrics for all monitored targets."""
    prev_cycle = state.get("poll_cycle") or 0
    cycle = prev_cycle + 1
    now_iso = _now_iso()
    context = state.get("context", {})
    existing_snapshot = state.get("metrics_snapshot") or {}

    targets = list(
        state.get("task", {}).get("targets")
        or list(existing_snapshot.keys())
        or ["localhost"]
    )
    log.info("collect_metrics", cycle=cycle, targets=targets)

    metrics_override = context.get("metrics_override") or {}
    snapshot: dict[str, Any] = {}

    for host in targets:
        if host in metrics_override:
            host_metrics = {**metrics_override[host], "collected_at": now_iso}
        elif prev_cycle == 0 and host in existing_snapshot and any(
            v is not None for k, v in existing_snapshot[host].items() if k != "collected_at"
        ):
            # Preserve pre-seeded metrics passed on initial graph invocation
            host_metrics = {**existing_snapshot[host], "collected_at": now_iso}
        elif host in ("localhost", "127.0.0.1") or system_tool is not None:
            live = _collect_local_metrics(system_tool=system_tool)
            host_metrics = {
                "cpu_pct": live.get("cpu_pct"),
                "mem_pct": live.get("mem_pct"),
                "disk_pct": live.get("disk_pct"),
                "error_rate": None,
                "latency_ms": None,
                "collected_at": now_iso,
            }
        else:
            host_metrics = {
                "cpu_pct": None,
                "mem_pct": None,
                "disk_pct": None,
                "error_rate": None,
                "latency_ms": None,
                "collected_at": now_iso,
            }
        snapshot[host] = host_metrics

    if llm is not None:
        run_agent_task(
            "agents.infrastructure_monitor:InfrastructureMonitorAgent",
            "collect_metrics",
            {"target_systems": ", ".join(targets)},
            llm=llm,
            fallback_prompt=f"Collect metrics for {', '.join(targets)}: {snapshot}",
            fallback_fn=lambda: f"Metrics collected for {len(targets)} target(s).",
        )

    return {
        "poll_cycle": cycle,
        "metrics_snapshot": snapshot,
        "current_agent": "infrastructure_monitor",
        "metadata": {
            **state.get("metadata", {}),
            "last_collection": now_iso,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "system",
                "content": f"[Cycle {cycle}] Metrics collected for {len(targets)} target(s).",
            }
        ],
    }


def detect_anomalies(state: MonitoringState, *, llm: Any = None) -> dict[str, Any]:
    """Detect anomalies via threshold comparisons and AI analysis."""
    cycle = state.get("poll_cycle", 1)
    snapshot = state.get("metrics_snapshot", {})
    context = state.get("context", {})
    thresholds = {**DEFAULT_THRESHOLDS, **context.get("thresholds", {})}

    anomalies: list[dict[str, Any]] = []
    new_alerts: list[dict[str, Any]] = []
    now_iso = _now_iso()

    for host, metrics in snapshot.items():
        if not isinstance(metrics, dict):
            continue
        for metric, value in metrics.items():
            if metric == "collected_at" or not isinstance(value, (int, float)):
                continue
            threshold = thresholds.get(metric)
            if threshold is not None and value > threshold:
                severity = _severity_from_breach(metric, float(value), float(threshold))
                anomaly = {
                    "host": host,
                    "metric": metric,
                    "value": float(value),
                    "threshold": float(threshold),
                    "severity": severity,
                    "type": "threshold_breach",
                    "detected_at": now_iso,
                }
                anomalies.append(anomaly)
                new_alerts.append({
                    "alert_id": f"ALT-{uuid.uuid4().hex[:6].upper()}",
                    "source": host,
                    "severity": severity,
                    "message": f"{metric} on {host} is {value:.1f} (threshold={threshold})",
                    "timestamp": now_iso,
                    "affected_systems": [host],
                })

    ai_analysis = ""
    mode = "threshold"
    if llm is not None and snapshot:
        ai_analysis, mode = run_agent_task(
            "agents.infrastructure_monitor:InfrastructureMonitorAgent",
            "detect_anomalies",
            {"metrics_data": str(snapshot)},
            llm=llm,
            fallback_prompt=f"Analyze infrastructure metrics for anomalies: {snapshot}",
            fallback_fn=lambda: f"Threshold analysis found {len(anomalies)} anomaly(ies).",
        )
        # If AI flags an anomaly even without a static threshold breach, record it
        if (
            not anomalies
            and "ANOMALY:" in ai_analysis.upper()
            and not context.get("ignore_ai_anomalies")
        ):
            first_host = next(iter(snapshot.keys()), "localhost")
            anomalies.append({
                "host": first_host,
                "metric": "ai_detected",
                "value": 1.0,
                "threshold": 0.0,
                "severity": "P3",
                "type": "ai_analysis",
                "details": ai_analysis,
                "detected_at": now_iso,
            })
            new_alerts.append({
                "alert_id": f"ALT-{uuid.uuid4().hex[:6].upper()}",
                "source": first_host,
                "severity": "P3",
                "message": ai_analysis[:200],
                "timestamp": now_iso,
                "affected_systems": [first_host],
            })

    log.info(
        "detect_anomalies",
        cycle=cycle,
        anomalies=len(anomalies),
        alerts=len(new_alerts),
        mode=mode,
    )

    return {
        "anomalies": anomalies,
        "alerts": state.get("alerts", []) + new_alerts,
        "current_agent": "infrastructure_monitor",
        "context": {
            **context,
            "anomaly_analysis": ai_analysis,
            "anomaly_mode": mode,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": (
                    f"Anomaly detection ({mode}): {len(anomalies)} anomaly(ies), "
                    f"{len(new_alerts)} alert(s) raised."
                ),
            }
        ],
    }


def triage_anomalies(state: MonitoringState) -> dict[str, Any]:
    """Compute overall infrastructure health score (0.0–100.0) and prepare routing."""
    anomalies = state.get("anomalies", [])
    penalty = sum(
        15.0 if a.get("severity") == "P1" else 10.0 if a.get("severity") == "P2" else 5.0
        for a in anomalies
    )
    health_score = max(0.0, min(100.0, 100.0 - penalty))

    log.info(
        "triage_anomalies",
        cycle=state.get("poll_cycle"),
        anomalies=len(anomalies),
        health_score=health_score,
    )

    return {
        "health_score": health_score,
        "current_agent": "infrastructure_monitor",
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Infrastructure health score: {health_score:.1f}/100.",
            }
        ],
    }


def create_incidents(state: MonitoringState) -> dict[str, Any]:
    """Auto-create incidents for newly raised alerts (deduplicated across cycles)."""
    context = state.get("context", {})
    processed_ids = set(context.get("processed_alert_ids", []))
    created_ids: list[str] = []
    created_records: list[dict[str, Any]] = list(context.get("created_incidents", []))

    for alert in state.get("alerts", []):
        alert_id = alert.get("alert_id")
        if alert_id and alert_id in processed_ids:
            continue
        incident_id = f"INC-{uuid.uuid4().hex[:8].upper()}"
        created_ids.append(incident_id)
        if alert_id:
            processed_ids.add(alert_id)
        created_records.append({
            "incident_id": incident_id,
            "alert_id": alert_id,
            "source": alert.get("source"),
            "severity": alert.get("severity"),
            "message": alert.get("message"),
            "created_at": _now_iso(),
        })
        log.info("auto_incident_created", incident_id=incident_id, alert_id=alert_id)

    return {
        "incidents_created": state.get("incidents_created", []) + created_ids,
        "current_agent": "incident_responder",
        "context": {
            **context,
            "processed_alert_ids": sorted(processed_ids),
            "created_incidents": created_records,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "system",
                "content": f"Auto-created {len(created_ids)} incident(s): {created_ids}.",
            }
        ],
    }


def generate_report(state: MonitoringState, *, llm: Any = None) -> dict[str, Any]:
    """Generate the daily infrastructure health report."""
    now_iso = _now_iso()
    health_score = state.get("health_score", 100.0)
    anomalies = state.get("anomalies", [])
    incidents = state.get("incidents_created", [])

    report_text, mode = run_agent_task(
        "agents.infrastructure_monitor:InfrastructureMonitorAgent",
        "generate_health_report",
        {
            "report_period": now_iso[:10],
            "metrics_summary": str(state.get("metrics_snapshot", {})),
            "anomalies_summary": str(anomalies),
            "capacity_summary": f"Health score={health_score}",
        },
        llm=llm,
        fallback_prompt=f"Generate daily IT health report: health={health_score}, anomalies={len(anomalies)}",
        fallback_fn=lambda: (
            f"Daily infrastructure health report. Health score: {health_score:.1f}/100. "
            f"Anomalies detected: {len(anomalies)}. Incidents created: {len(incidents)}."
        ),
    )

    report = {
        "report_id": f"RPT-{uuid.uuid4().hex[:8].upper()}",
        "generated_at": now_iso,
        "health_score": health_score,
        "total_anomalies": len(anomalies),
        "incidents_created": incidents,
        "mode": mode,
        "summary": report_text,
    }

    log.info("generate_report", report_id=report["report_id"], health_score=health_score)

    return {
        "last_report_time": now_iso,
        "health_report": report,
        "current_agent": "infrastructure_monitor",
        "results": state.get("results", []) + [report],
        "messages": state.get("messages", []) + [
            {"role": "assistant", "content": report["summary"]}
        ],
    }


def idle(state: MonitoringState) -> dict[str, Any]:
    """No-op terminal node when infrastructure is healthy and no report is due."""
    cycle = state.get("poll_cycle")
    log.info("idle", cycle=cycle, health_score=state.get("health_score"))
    return {
        "current_agent": "idle",
        "messages": state.get("messages", []) + [
            {"role": "system", "content": f"[Cycle {cycle}] Infrastructure healthy; no action required."}
        ],
    }


# ---------------------------------------------------------------------------
# Conditional-edge routing
# ---------------------------------------------------------------------------

def _is_daily_report_due(state: MonitoringState) -> bool:
    """Return True when a daily report is explicitly requested or 24h+ has elapsed."""
    context = state.get("context", {})
    if context.get("force_report"):
        return True

    now = _now()
    last_report = state.get("last_report_time")
    if last_report:
        last_dt = datetime.fromisoformat(last_report.replace("Z", "+00:00"))
        hours_since = (now - last_dt).total_seconds() / 3600.0
        return hours_since >= 24.0 and now.hour >= DAILY_REPORT_HOUR
    return now.hour >= DAILY_REPORT_HOUR


def route_after_triage(
    state: MonitoringState,
) -> Literal["create_incidents", "generate_report", "idle"]:
    """Route to incident creation if anomalies exist, else daily report or idle."""
    if state.get("anomalies"):
        return "create_incidents"
    if _is_daily_report_due(state):
        return "generate_report"
    return "idle"


def route_after_incidents(state: MonitoringState) -> Literal["generate_report", "idle"]:
    """After creating incidents, generate daily report if due; otherwise idle."""
    if _is_daily_report_due(state):
        return "generate_report"
    return "idle"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

class ContinuousMonitoringGraph:
    """Builds and exposes the LangGraph StateGraph for continuous monitoring."""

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
        self.app = self.graph.compile(checkpointer=self.checkpointer)

    def _build_graph(self) -> StateGraph:
        g = StateGraph(MonitoringState)

        g.add_node(
            "collect_metrics",
            functools.partial(collect_metrics, llm=self.llm, system_tool=self.system_tool),
        )
        g.add_node("detect_anomalies", functools.partial(detect_anomalies, llm=self.llm))
        g.add_node("triage_anomalies", triage_anomalies)
        g.add_node("create_incidents", create_incidents)
        g.add_node("generate_report", functools.partial(generate_report, llm=self.llm))
        g.add_node("idle", idle)

        g.set_entry_point("collect_metrics")

        g.add_edge("collect_metrics", "detect_anomalies")
        g.add_edge("detect_anomalies", "triage_anomalies")

        g.add_conditional_edges(
            "triage_anomalies",
            route_after_triage,
            {
                "create_incidents": "create_incidents",
                "generate_report": "generate_report",
                "idle": "idle",
            },
        )
        g.add_conditional_edges(
            "create_incidents",
            route_after_incidents,
            {
                "generate_report": "generate_report",
                "idle": "idle",
            },
        )

        g.add_edge("generate_report", END)
        g.add_edge("idle", END)

        return g

    def run_cycle(
        self,
        initial_state: MonitoringState | None = None,
        thread_id: str = "monitoring-loop",
    ) -> dict[str, Any]:
        """Execute one synchronous monitoring cycle."""
        return self.app.invoke(
            initial_state or {},
            config={"configurable": {"thread_id": thread_id}},
        )

    async def arun_cycle(
        self,
        initial_state: MonitoringState | None = None,
        thread_id: str = "monitoring-loop",
    ) -> dict[str, Any]:
        """Execute one async monitoring cycle."""
        return await self.app.ainvoke(
            initial_state or {},
            config={"configurable": {"thread_id": thread_id}},
        )

    async def run_polling_loop(
        self,
        *,
        targets: list[str] | None = None,
        interval_minutes: float = 5.0,
        max_cycles: int | None = None,
        thread_id: str = "monitoring-loop",
    ) -> list[dict[str, Any]]:
        """
        Continuously execute monitoring cycles every *interval_minutes*.

        Parameters
        ----------
        targets:
            Hostnames/services to monitor.
        interval_minutes:
            Sleep duration between cycles (can be 0 in tests).
        max_cycles:
            Optional cycle cap (``None`` runs indefinitely until cancelled).
        thread_id:
            LangGraph thread ID used to persist state across cycles.
        """
        outputs: list[dict[str, Any]] = []
        cycle = 0
        seed_targets = targets or ["localhost"]

        while max_cycles is None or cycle < max_cycles:
            cycle += 1
            payload: MonitoringState = (
                {
                    "task": {"targets": seed_targets},
                    "messages": [],
                    "context": {},
                    "results": [],
                    "incidents_created": [],
                }
                if cycle == 1
                else {}
            )
            state = await self.arun_cycle(payload, thread_id=thread_id)
            outputs.append(state)

            if max_cycles is not None and cycle >= max_cycles:
                break
            if interval_minutes > 0:
                await asyncio.sleep(interval_minutes * 60.0)

        return outputs
