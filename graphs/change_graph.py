"""
ChangeManagementGraph — LangGraph state machine for end-to-end change management.

Flow
----
receive_change_request
  → risk_assessment          (ChangeManagerAgent AI risk scoring)
    → cab_review             (Change Advisory Board simulation / optional interrupt)
      → schedule_maintenance (approved)
      → [END]                (rejected)
        → pre_change_backup
          → execute_change
            → validate_change
              → post_change_review  (validation passed)
              → rollback            (validation failed)
                → post_change_review
                  → [END]
"""

from __future__ import annotations

import functools
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, StateGraph

from graphs._agent_runner import resolve_llm, run_agent_task
from graphs.state import ChangeState
from utils.logger import get_logger

log = get_logger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

HIGH_RISK_LEVELS = {"high", "critical", "very_high"}
CRITICAL_RISK_LEVELS = {"critical", "very_high"}
AUTO_APPROVE_RISK_LEVELS = {"low", "medium"}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_rollback_plan(raw_rollback: Any) -> dict[str, Any] | None:
    """Normalize ChangeRequest.rollback_plan (str or dict) into a dict."""
    if not raw_rollback:
        return None
    if isinstance(raw_rollback, dict):
        return raw_rollback
    return {
        "description": str(raw_rollback),
        "steps": [{"action": str(raw_rollback)}],
    }


def _resolve_targets(state: ChangeState) -> list[str]:
    """Resolve target systems from context, falling back to task fields or localhost."""
    context_targets = state.get("context", {}).get("target_systems")
    if context_targets:
        return list(context_targets)
    task = state.get("task", {})
    task_targets = task.get("target_systems") or task.get("affected_systems")
    if task_targets:
        return list(task_targets)
    return ["localhost"]


# ---------------------------------------------------------------------------
# Node implementations
# ---------------------------------------------------------------------------

def receive_change_request(state: ChangeState) -> dict[str, Any]:
    """Parse and validate the incoming ChangeRequest dict or state seed."""
    task = state.get("task", {})
    change_id = (
        state.get("change_id")
        or task.get("change_id")
        or task.get("id")
        or f"CHG-{uuid.uuid4().hex[:8].upper()}"
    )
    now = _now_iso()

    target_systems = list(
        task.get("target_systems") or task.get("affected_systems") or ["localhost"]
    )
    steps = state.get("change_steps") or task.get("steps") or [
        {
            "step": 1,
            "action": task.get("title") or "Execute approved change",
            "target_systems": target_systems,
            "timeout_seconds": 1800,
        }
    ]
    rollback_plan = state.get("rollback_plan") or _normalize_rollback_plan(
        task.get("rollback_plan")
    )

    log.info("receive_change_request", change_id=change_id, targets=target_systems)

    return {
        "change_id": change_id,
        "risk_level": str(state.get("risk_level") or task.get("risk_level") or "medium").lower(),
        "approval_status": state.get("approval_status"),
        "rollback_plan": rollback_plan,
        "validation_results": state.get("validation_results", []),
        "maintenance_window": state.get("maintenance_window"),
        "change_steps": steps,
        "backups": state.get("backups", []),
        "rollback_triggered": False,
        "current_agent": "change_manager",
        "context": {
            **state.get("context", {}),
            "target_systems": target_systems,
            "approver": task.get("approver", ""),
            "test_plan": task.get("test_plan", ""),
        },
        "metadata": {
            **state.get("metadata", {}),
            "change_id": change_id,
            "created_at": now,
        },
        "messages": state.get("messages", []) + [
            {"role": "system", "content": f"Change request {change_id} received at {now}."}
        ],
    }


def risk_assessment(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """Perform AI-powered risk scoring via ChangeManagerAgent with deterministic guardrails."""
    change_id = state.get("change_id", "unknown")
    task = state.get("task", {})
    description = str(task.get("description") or task.get("title") or "")
    lower_desc = description.lower()
    targets = ", ".join(_resolve_targets(state))

    risk_level = str(state.get("risk_level") or "medium").lower()
    if any(kw in lower_desc for kw in ("production database", "core auth", "firewall")):
        if risk_level not in CRITICAL_RISK_LEVELS:
            risk_level = "high"
    elif any(kw in lower_desc for kw in ("database", "migration", "schema", "network", "upgrade")):
        if risk_level == "low":
            risk_level = "medium"

    ai_assessment, mode = run_agent_task(
        "agents.change_manager:ChangeManagerAgent",
        "assess_change_risk",
        {
            "change_request_id": change_id,
            "change_description": description or f"Change {change_id}",
            "affected_systems": targets,
        },
        llm=llm,
        fallback_prompt=(
            f"Assess risk for change {change_id} on {targets}: {description}. "
            f"Initial rating: {risk_level}."
        ),
        fallback_fn=lambda: f"Risk evaluated as {risk_level} for {targets}.",
    )

    risk_scores = {"low": 15, "medium": 45, "high": 75, "very_high": 92, "critical": 95}
    risk_score = risk_scores.get(risk_level, 45)

    log.info("risk_assessment", change_id=change_id, risk_level=risk_level, score=risk_score, mode=mode)

    return {
        "risk_level": risk_level,
        "current_agent": "change_manager",
        "context": {
            **state.get("context", {}),
            "risk_score": risk_score,
            "risk_assessment_notes": ai_assessment,
            "risk_assessment_mode": mode,
            "risk_assessed_at": _now_iso(),
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Risk assessment complete: {risk_level} (score={risk_score}, mode={mode}).",
            }
        ],
    }


def cab_review(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """
    Simulate Change Advisory Board (CAB) review.

    Respects explicit ``approval_status`` (e.g. from human resume or test inputs),
    rejects critical/very_high risk requests lacking both an approver and a
    rollback plan, and otherwise simulates CAB evaluation via ChangeManagerAgent.
    """
    change_id = state.get("change_id", "unknown")
    risk_level = str(state.get("risk_level") or "medium").lower()
    context = state.get("context", {})
    approver = context.get("approver") or state.get("task", {}).get("approver", "")
    has_rollback = bool(state.get("rollback_plan") or state.get("task", {}).get("rollback_plan"))

    preset = state.get("approval_status") or context.get("cab_decision")
    if preset in ("approved", "rejected"):
        approval_status = preset
        cab_notes = f"CAB decision supplied: {preset}."
    elif context.get("force_reject"):
        approval_status = "rejected"
        cab_notes = "CAB policy check rejected the change."
    elif risk_level in CRITICAL_RISK_LEVELS and not (approver or has_rollback):
        approval_status = "rejected"
        cab_notes = (
            f"Rejected by CAB: {risk_level} risk change requires an approver or rollback plan."
        )
    elif risk_level in AUTO_APPROVE_RISK_LEVELS:
        approval_status = "approved"
        cab_notes = f"Auto-approved by CAB policy for {risk_level}-risk change."
    else:
        # High/critical risk with approver or rollback plan: simulate CAB evaluation
        cab_eval, mode = run_agent_task(
            "agents.change_manager:ChangeManagerAgent",
            "create_change_plan",
            {
                "change_request_id": change_id,
                "risk_assessment": context.get("risk_assessment_notes", risk_level),
            },
            llm=llm,
            fallback_prompt=(
                f"Simulate CAB review for {change_id} (risk={risk_level}, "
                f"approver={approver or 'CAB-Panel'}, has_rollback={has_rollback}). "
                "Respond APPROVE or REJECT."
            ),
            fallback_fn=lambda: f"APPROVE: {risk_level}-risk change meets CAB prerequisites.",
        )
        upper_eval = cab_eval.upper()
        if "REJECT" in upper_eval and "APPROVE" not in upper_eval:
            approval_status = "rejected"
        else:
            approval_status = "approved"
        cab_notes = f"CAB simulation ({mode}): {approval_status}."

    log.info("cab_review", change_id=change_id, risk=risk_level, status=approval_status)

    results_update = list(state.get("results", []))
    if approval_status == "rejected":
        results_update.append({
            "change_id": change_id,
            "risk_level": risk_level,
            "outcome": "rejected",
            "cab_notes": cab_notes,
            "closed_at": _now_iso(),
        })

    return {
        "approval_status": approval_status,
        "current_agent": "change_manager",
        "results": results_update,
        "context": {
            **context,
            "cab_notes": cab_notes,
            "cab_reviewed_at": _now_iso(),
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"CAB review result: {approval_status}. {cab_notes}",
            }
        ],
    }


def schedule_maintenance(state: ChangeState) -> dict[str, Any]:
    """Identify and reserve an optimal maintenance window."""
    change_id = state.get("change_id", "unknown")
    scheduled_at = state.get("task", {}).get("scheduled_at")

    if scheduled_at:
        start_dt = datetime.fromisoformat(str(scheduled_at).replace("Z", "+00:00"))
    else:
        now = datetime.now(timezone.utc)
        days_until_sunday = (6 - now.weekday()) % 7 or 7
        start_dt = (now + timedelta(days=days_until_sunday)).replace(
            hour=2, minute=0, second=0, microsecond=0
        )
    end_dt = start_dt + timedelta(hours=4)

    window = {
        "start": start_dt.isoformat(),
        "end": end_dt.isoformat(),
        "timezone": "UTC",
        "duration_hours": 4,
    }

    log.info("schedule_maintenance", change_id=change_id, window_start=window["start"])

    return {
        "maintenance_window": window,
        "current_agent": "change_manager",
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Maintenance window scheduled: {window['start']} → {window['end']}.",
            }
        ],
    }


def pre_change_backup(state: ChangeState) -> dict[str, Any]:
    """Trigger pre-change snapshots/backups for all target systems."""
    change_id = state.get("change_id", "unknown")
    targets = _resolve_targets(state)

    backup_records = [
        {
            "host": host,
            "backup_id": f"BKP-{uuid.uuid4().hex[:6].upper()}",
            "taken_at": _now_iso(),
            "status": "completed",
        }
        for host in targets
    ]

    log.info("pre_change_backup", change_id=change_id, count=len(backup_records))

    return {
        "backups": backup_records,
        "current_agent": "change_manager",
        "context": {
            **state.get("context", {}),
            "backups": backup_records,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Pre-change backups completed for {len(backup_records)} target(s).",
            }
        ],
    }


def execute_change(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """Execute the ordered change implementation steps."""
    change_id = state.get("change_id", "unknown")
    steps = state.get("change_steps", [])
    context = state.get("context", {})
    force_fail = bool(context.get("simulate_execution_failure"))

    log.info("execute_change", change_id=change_id, steps=len(steps))

    plan_text = "\n".join(f"{s.get('step', i + 1)}. {s.get('action')}" for i, s in enumerate(steps))
    agent_output, mode = run_agent_task(
        "agents.change_manager:ChangeManagerAgent",
        "execute_change",
        {"change_request_id": change_id, "implementation_plan": plan_text or "Execute change"},
        llm=llm,
        fallback_prompt=f"Execute change {change_id}:\n{plan_text}",
        fallback_fn=lambda: f"Executed {len(steps)} change step(s).",
    )

    execution_log = [
        {
            "step": s.get("step", idx + 1),
            "action": s.get("action"),
            "status": "failed" if force_fail else "executed",
            "executed_at": _now_iso(),
        }
        for idx, s in enumerate(steps)
    ]

    return {
        "current_agent": "change_manager",
        "context": {
            **context,
            "execution_log": execution_log,
            "execution_output": agent_output,
            "execution_mode": mode,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Change execution complete ({len(execution_log)} steps, mode={mode}).",
            }
        ],
    }


def validate_change(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """Verify post-change health and acceptance criteria."""
    change_id = state.get("change_id", "unknown")
    context = state.get("context", {})
    execution_log = context.get("execution_log", [])
    simulate_failure = bool(context.get("simulate_validation_failure"))

    checks = [
        {
            "check": f"Post-change verification for step {entry.get('step')}",
            "result": "fail" if (simulate_failure or entry.get("status") != "executed") else "pass",
            "checked_at": _now_iso(),
        }
        for entry in execution_log
    ]
    if not checks:
        checks.append({
            "check": "Post-change baseline verification",
            "result": "fail" if simulate_failure else "pass",
            "checked_at": _now_iso(),
        })

    all_pass = all(c["result"] == "pass" for c in checks)

    run_agent_task(
        "agents.change_manager:ChangeManagerAgent",
        "validate_change",
        {
            "change_request_id": change_id,
            "success_criteria": context.get("test_plan") or "All services healthy post-change",
        },
        llm=llm,
        fallback_prompt=f"Validate change {change_id}. Checks: {checks}",
        fallback_fn=lambda: "PASSED" if all_pass else "FAILED",
    )

    log.info("validate_change", change_id=change_id, passed=all_pass, checks=len(checks))

    return {
        "validation_results": checks,
        "current_agent": "change_manager",
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Change validation {'PASSED' if all_pass else 'FAILED'} ({len(checks)} check(s)).",
            }
        ],
    }


def rollback(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """Execute the rollback plan after a failed change validation."""
    change_id = state.get("change_id", "unknown")
    rollback_plan = state.get("rollback_plan") or {}
    raw_steps = rollback_plan.get("steps") or [{"action": "Restore from pre-change backup"}]

    log.warning("rollback", change_id=change_id, steps=len(raw_steps))

    run_agent_task(
        "agents.change_manager:ChangeManagerAgent",
        "rollback_if_failed",
        {
            "change_request_id": change_id,
            "failure_reason": "Post-change validation failed",
            "rollback_procedure": str(rollback_plan),
        },
        llm=llm,
        fallback_prompt=f"Rollback change {change_id} using plan: {rollback_plan}",
        fallback_fn=lambda: "Rollback executed from pre-change backup.",
    )

    rollback_log = [
        {
            "action": step.get("action") if isinstance(step, dict) else str(step),
            "status": "executed",
            "executed_at": _now_iso(),
        }
        for step in raw_steps
    ]

    return {
        "rollback_triggered": True,
        "current_agent": "change_manager",
        "context": {
            **state.get("context", {}),
            "rollback_log": rollback_log,
        },
        "messages": state.get("messages", []) + [
            {
                "role": "assistant",
                "content": f"Rollback executed ({len(rollback_log)} step(s)).",
            }
        ],
    }


def post_change_review(state: ChangeState, *, llm: Any = None) -> dict[str, Any]:
    """Document lessons learned and record final change outcome."""
    change_id = state.get("change_id", "unknown")
    validation_results = state.get("validation_results", [])
    success = all(c.get("result") == "pass" for c in validation_results) and not state.get(
        "rollback_triggered"
    )
    outcome = "success" if success else "rolled_back"
    closed_at = _now_iso()

    lessons = (
        f"Change {change_id} completed cleanly with all {len(validation_results)} validation check(s) passing."
        if success
        else f"Change {change_id} failed validation and was rolled back safely."
    )
    if llm is not None and hasattr(llm, "invoke"):
        try:
            resp = llm.invoke(f"Summarize lessons learned for change {change_id} (outcome={outcome}).")
            if isinstance(resp, str) and resp.strip():
                lessons = resp.strip()
        except Exception as exc:
            log.debug("post_change_review_llm_skipped", reason=str(exc))

    log.info("post_change_review", change_id=change_id, outcome=outcome)

    record = {
        "change_id": change_id,
        "risk_level": state.get("risk_level"),
        "outcome": outcome,
        "validation_results": validation_results,
        "rollback_triggered": bool(state.get("rollback_triggered")),
        "lessons_learned": lessons,
        "closed_at": closed_at,
    }

    return {
        "lessons_learned": lessons,
        "current_agent": "change_manager",
        "metadata": {
            **state.get("metadata", {}),
            "closed_at": closed_at,
            "outcome": outcome,
        },
        "results": state.get("results", []) + [record],
        "messages": state.get("messages", []) + [
            {
                "role": "system",
                "content": f"Change {change_id} closed ({outcome}) at {closed_at}.",
            }
        ],
    }


# ---------------------------------------------------------------------------
# Conditional-edge routing functions
# ---------------------------------------------------------------------------

def route_after_cab(state: ChangeState) -> Literal["schedule_maintenance", "__end__"]:
    """Proceed to maintenance scheduling if CAB approved; otherwise end."""
    if state.get("approval_status") == "approved":
        return "schedule_maintenance"
    return "__end__"


def route_after_validate(state: ChangeState) -> Literal["post_change_review", "rollback"]:
    """Proceed to post-change review if validation passed; otherwise trigger rollback."""
    all_pass = all(c.get("result") == "pass" for c in state.get("validation_results", []))
    return "post_change_review" if all_pass else "rollback"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

class ChangeManagementGraph:
    """Builds and exposes the LangGraph StateGraph for change management."""

    def __init__(
        self,
        *,
        llm: Any = None,
        checkpointer: Any = None,
        interrupt_before_cab: bool = False,
    ) -> None:
        self.llm = resolve_llm(llm)
        self.checkpointer = checkpointer or MemorySaver()
        self.interrupt_before_cab = interrupt_before_cab
        self.graph = self._build_graph()
        compile_kwargs: dict[str, Any] = {"checkpointer": self.checkpointer}
        if interrupt_before_cab:
            compile_kwargs["interrupt_before"] = ["cab_review"]
        self.app = self.graph.compile(**compile_kwargs)

    def _build_graph(self) -> StateGraph:
        g = StateGraph(ChangeState)

        g.add_node("receive_change_request", receive_change_request)
        g.add_node("risk_assessment", functools.partial(risk_assessment, llm=self.llm))
        g.add_node("cab_review", functools.partial(cab_review, llm=self.llm))
        g.add_node("schedule_maintenance", schedule_maintenance)
        g.add_node("pre_change_backup", pre_change_backup)
        g.add_node("execute_change", functools.partial(execute_change, llm=self.llm))
        g.add_node("validate_change", functools.partial(validate_change, llm=self.llm))
        g.add_node("rollback", functools.partial(rollback, llm=self.llm))
        g.add_node("post_change_review", functools.partial(post_change_review, llm=self.llm))

        g.set_entry_point("receive_change_request")

        g.add_edge("receive_change_request", "risk_assessment")
        g.add_edge("risk_assessment", "cab_review")

        g.add_conditional_edges(
            "cab_review",
            route_after_cab,
            {
                "schedule_maintenance": "schedule_maintenance",
                "__end__": END,
            },
        )

        g.add_edge("schedule_maintenance", "pre_change_backup")
        g.add_edge("pre_change_backup", "execute_change")
        g.add_edge("execute_change", "validate_change")

        g.add_conditional_edges(
            "validate_change",
            route_after_validate,
            {
                "post_change_review": "post_change_review",
                "rollback": "rollback",
            },
        )

        g.add_edge("rollback", "post_change_review")
        g.add_edge("post_change_review", END)

        return g

    def is_awaiting_approval(self, thread_id: str) -> bool:
        """Return True if the thread is paused before ``cab_review``."""
        snapshot = self.app.get_state({"configurable": {"thread_id": thread_id}})
        return bool(snapshot and getattr(snapshot, "next", None))

    async def ais_awaiting_approval(self, thread_id: str) -> bool:
        """Async check whether the thread is paused before ``cab_review``."""
        snapshot = await self.app.aget_state({"configurable": {"thread_id": thread_id}})
        return bool(snapshot and getattr(snapshot, "next", None))

    def run(self, initial_state: ChangeState, thread_id: str = "default") -> dict[str, Any]:
        """Synchronously invoke the change management graph."""
        return self.app.invoke(initial_state, config={"configurable": {"thread_id": thread_id}})

    async def arun(self, initial_state: ChangeState, thread_id: str = "default") -> dict[str, Any]:
        """Asynchronously invoke the change management graph."""
        return await self.app.ainvoke(initial_state, config={"configurable": {"thread_id": thread_id}})

    def resume_cab(self, thread_id: str, *, approved: bool) -> dict[str, Any]:
        """Supply a CAB vote on a paused thread and resume execution."""
        config = {"configurable": {"thread_id": thread_id}}
        self.app.update_state(config, {"approval_status": "approved" if approved else "rejected"})
        return self.app.invoke(None, config=config)

    async def aresume_cab(self, thread_id: str, *, approved: bool) -> dict[str, Any]:
        """Async CAB vote update and resume on a paused thread."""
        config = {"configurable": {"thread_id": thread_id}}
        await self.app.aupdate_state(
            config, {"approval_status": "approved" if approved else "rejected"}
        )
        return await self.app.ainvoke(None, config=config)
