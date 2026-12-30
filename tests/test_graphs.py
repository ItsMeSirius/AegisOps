"""
tests/test_graphs.py — Unit and state-transition tests for LangGraph state machines
and ITWorkflowOrchestrator.

Covers:
  - IncidentResponseGraph: node-by-node tests, routing functions, P3/P4 auto-approve flow,
    P1/P2 human_approval interrupt + approve/reject resume, retry exhaustion
  - ChangeManagementGraph: node-by-node tests, risk scoring rules, CAB approval & rejection
    paths (both automatic policy and interrupt_before_cab), validation pass vs. rollback path
  - ContinuousMonitoringGraph: node-by-node tests, threshold breach & AI alert detection,
    severity-weighted health score, incident deduplication, daily report routing, multi-cycle
  - ITWorkflowOrchestrator: async routing and history tracking with mocked LLM
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from graphs.change_graph import (
    ChangeManagementGraph,
    cab_review,
    execute_change,
    post_change_review,
    pre_change_backup,
    receive_change_request,
    risk_assessment,
    rollback,
    route_after_cab,
    route_after_validate,
    schedule_maintenance,
    validate_change,
)
from graphs.incident_graph import (
    MAX_REMEDIATION_RETRIES,
    IncidentResponseGraph,
    analyze_root_cause,
    classify_incident,
    close_incident,
    execute_remediation,
    gather_context,
    human_approval,
    increment_retry,
    notify_stakeholders,
    plan_remediation,
    receive_alert,
    route_after_approval,
    route_after_plan,
    route_after_verify,
    verify_resolution,
)
from graphs.monitoring_graph import (
    ContinuousMonitoringGraph,
    _severity_from_breach,
    collect_metrics,
    create_incidents,
    detect_anomalies,
    generate_report,
    idle,
    route_after_incidents,
    route_after_triage,
    triage_anomalies,
)
from models.schemas import TaskOutcome
from workflows.orchestrator import ITWorkflowOrchestrator


# ===========================================================================
# IncidentResponseGraph — Node-by-node tests
# ===========================================================================


class TestIncidentGraphNodes:
    def test_receive_alert_bootstraps_state(self, base_incident_state):
        state = {"task": base_incident_state["task"], "messages": [], "metadata": {}}
        out = receive_alert(state)

        assert out["incident_id"] == base_incident_state["incident_id"]
        assert out["severity"] == "P1"
        assert out["affected_systems"] == ["db01.prod.internal"]
        assert out["retry_count"] == 0
        assert out["resolved"] is False
        assert out["approval_status"] is None
        assert len(out["messages"]) == 1

    def test_receive_alert_maps_alert_severity_enum(self, sample_alert):
        out = receive_alert({"task": sample_alert.model_dump(mode="json"), "messages": [], "metadata": {}})
        assert out["severity"] == "P1"  # AlertSeverity.CRITICAL -> P1

    def test_classify_incident_categories_and_fallback_severity(self):
        cases = [
            ("Packet loss and high network latency on switch", "network", "P3"),
            ("Disk almost full on server", "server", "P3"),
            ("High CPU and disk full on server", "server", "P2"),
            ("Critical CVE intrusion detected", "security", "P1"),
            ("Checkout service returning HTTP 500", "app", "P3"),
        ]
        for msg, expected_cat, expected_sev in cases:
            out = classify_incident(
                {
                    "incident_id": "INC-1",
                    "severity": "INVALID",
                    "task": {"message": msg},
                    "context": {},
                    "messages": [],
                },
                llm=None,
            )
            assert out["severity"] == expected_sev
            assert out["context"]["category"] == expected_cat

    def test_gather_context_collects_metrics_with_system_tool(self, base_incident_state, mock_llm):
        fake_sys = MagicMock()
        fake_sys.get_cpu_usage.return_value = SimpleNamespace(percent_total=45.0)
        fake_sys.get_memory_usage.return_value = SimpleNamespace(percent_used=62.0)
        fake_sys.get_disk_usage.return_value = [SimpleNamespace(percent_used=38.0)]

        out = gather_context(base_incident_state, llm=mock_llm, system_tool=fake_sys)
        assert out["current_agent"] == "infrastructure_monitor"
        host_metrics = out["context"]["metrics"]["db01.prod.internal"]
        assert host_metrics["cpu_pct"] == 45.0
        assert host_metrics["mem_pct"] == 62.0
        assert host_metrics["disk_pct"] == 38.0

    def test_analyze_root_cause_with_override_and_mock_llm(self, base_incident_state, mock_llm):
        base_incident_state["context"] = {"root_cause_override": "Exhausted pool"}
        out_override = analyze_root_cause(base_incident_state, llm=mock_llm)
        assert out_override["root_cause"] == "Exhausted pool"
        assert out_override["context"]["rca_mode"] == "override"

        base_incident_state["context"] = {}
        out_llm = analyze_root_cause(base_incident_state, llm=mock_llm)
        assert isinstance(out_llm["root_cause"], str) and len(out_llm["root_cause"]) > 0
        assert out_llm["current_agent"] == "incident_responder"

    def test_plan_remediation_creates_remediation_plan(self, base_incident_state):
        base_incident_state["root_cause"] = "Connection leak in app pool"
        base_incident_state["context"] = {"category": "app"}
        out = plan_remediation(base_incident_state)

        assert len(out["remediation_steps"]) == 3
        assert out["remediation_plan"]["linked_task_id"] == base_incident_state["incident_id"]
        assert out["context"]["high_risk"] is True
        assert "Connection leak" in out["remediation_steps"][1]["action"]

    def test_human_approval_sets_pending_when_unset(self, base_incident_state):
        out = human_approval(base_incident_state)
        assert out["approval_status"] == "pending"
        assert out["current_agent"] == "human"

    def test_execute_remediation_and_verify_resolution(self, base_incident_state, mock_llm):
        base_incident_state["remediation_steps"] = [
            {"step": 1, "action": "Restart pool"},
            {"step": 2, "action": "Verify connections"},
        ]
        exec_out = execute_remediation(base_incident_state, llm=mock_llm)
        assert len(exec_out["context"]["execution_log"]) == 2
        assert all(s["status"] == "executed" for s in exec_out["context"]["execution_log"])

        base_incident_state["context"] = exec_out["context"]
        ver_out = verify_resolution(base_incident_state)
        assert ver_out["resolved"] is True

    def test_verify_resolution_false_on_failed_step_or_simulation(self, base_incident_state):
        base_incident_state["context"] = {"execution_log": [{"step": 1, "status": "failed"}]}
        assert verify_resolution(base_incident_state)["resolved"] is False

        base_incident_state["context"] = {
            "execution_log": [{"step": 1, "status": "executed"}],
            "simulate_unresolved": True,
        }
        assert verify_resolution(base_incident_state)["resolved"] is False

    def test_notify_and_close_incident(self, base_incident_state):
        base_incident_state["resolved"] = True
        notify_out = notify_stakeholders(base_incident_state)
        assert notify_out["current_agent"] == "notification"

        close_out = close_incident(base_incident_state)
        assert close_out["metadata"]["resolution"] == "resolved"
        assert close_out["results"][0]["incident_id"] == base_incident_state["incident_id"]

        rejected_state = {**base_incident_state, "resolved": False, "approval_status": "rejected"}
        assert close_incident(rejected_state)["metadata"]["resolution"] == "rejected"

    def test_increment_retry(self):
        assert increment_retry({"retry_count": 0})["retry_count"] == 1
        assert increment_retry({"retry_count": 2})["retry_count"] == 3


class TestIncidentGraphRoutingAndTransitions:
    def test_route_after_plan(self):
        assert route_after_plan({"severity": "P1"}) == "human_approval"
        assert route_after_plan({"severity": "P2"}) == "human_approval"
        assert route_after_plan({"severity": "P3"}) == "execute_remediation"
        assert route_after_plan({"severity": "P4"}) == "execute_remediation"
        assert route_after_plan({"severity": "P3", "context": {"high_risk": True}}) == "human_approval"
        assert route_after_plan({"severity": "P1", "retry_count": 1, "approval_status": "approved"}) == "execute_remediation"

    def test_route_after_approval(self):
        assert route_after_approval({"approval_status": "approved"}) == "execute_remediation"
        assert route_after_approval({"approval_status": "rejected"}) == "close_incident"
        assert route_after_approval({"approval_status": None}) == "close_incident"

    def test_route_after_verify(self):
        assert route_after_verify({"resolved": True, "retry_count": 0}) == "notify_stakeholders"
        assert route_after_verify({"resolved": False, "retry_count": 0}) == "analyze_root_cause"
        assert route_after_verify({"resolved": False, "retry_count": 2}) == "analyze_root_cause"
        assert (
            route_after_verify({"resolved": False, "retry_count": MAX_REMEDIATION_RETRIES})
            == "close_incident"
        )

    @pytest.mark.asyncio
    async def test_p3_incident_auto_executes_and_closes(self, mock_llm):
        graph = IncidentResponseGraph(llm=mock_llm)
        config = {"configurable": {"thread_id": "test-p3-001"}}
        initial = {
            "task": {
                "incident_id": "INC-P3-001",
                "severity": "P3",
                "source": "web01.prod",
                "message": "High CPU on web01 server",
            },
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {},
        }

        final_state = await graph.app.ainvoke(initial, config=config)
        assert final_state["incident_id"] == "INC-P3-001"
        assert final_state["severity"] == "P3"
        assert final_state["resolved"] is True
        assert final_state["metadata"]["resolution"] == "resolved"
        assert len(final_state["results"]) == 1

    @pytest.mark.asyncio
    async def test_p1_incident_pauses_then_approves_and_resolves(self, mock_llm):
        graph = IncidentResponseGraph(llm=mock_llm)
        thread_id = "test-p1-approve"
        initial = {
            "task": {
                "incident_id": "INC-P1-001",
                "severity": "P1",
                "source": "db01.prod",
                "message": "Database pool exhausted",
            },
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {},
        }

        paused = await graph.arun(initial, thread_id=thread_id)
        assert await graph.ais_awaiting_approval(thread_id) is True
        assert len(paused.get("remediation_steps", [])) == 3

        resumed = await graph.aresume_approval(thread_id, approved=True)
        assert resumed["approval_status"] == "approved"
        assert resumed["resolved"] is True
        assert resumed["metadata"]["resolution"] == "resolved"

    @pytest.mark.asyncio
    async def test_p1_incident_rejected_closes_without_remediation(self, mock_llm):
        graph = IncidentResponseGraph(llm=mock_llm)
        thread_id = "test-p1-reject"
        initial = {
            "task": {
                "incident_id": "INC-P1-002",
                "severity": "P1",
                "source": "auth01.prod",
                "message": "Security breach alert",
            },
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {},
        }

        await graph.arun(initial, thread_id=thread_id)
        resumed = await graph.aresume_approval(thread_id, approved=False)

        assert resumed["approval_status"] == "rejected"
        assert resumed["resolved"] is False
        assert resumed["metadata"]["resolution"] == "rejected"
        assert "execution_log" not in resumed.get("context", {})

    @pytest.mark.asyncio
    async def test_retry_exhaustion_closes_as_escalated_unresolved(self, mock_llm):
        graph = IncidentResponseGraph(llm=mock_llm)
        initial = {
            "task": {
                "incident_id": "INC-RETRY-001",
                "severity": "P3",
                "source": "app01.prod",
                "message": "Intermittent timeout",
            },
            "messages": [],
            "context": {"simulate_unresolved": True},
            "results": [],
            "metadata": {},
        }

        final_state = await graph.arun(initial, thread_id="test-retry-exhaust")
        assert final_state["resolved"] is False
        assert final_state["retry_count"] == MAX_REMEDIATION_RETRIES
        assert final_state["metadata"]["resolution"] == "escalated_unresolved"


# ===========================================================================
# ChangeManagementGraph — Node, Routing & Transition tests
# ===========================================================================


class TestChangeGraphNodesAndRouting:
    def test_receive_change_request(self, base_change_state):
        out = receive_change_request(
            {"task": base_change_state["task"], "messages": [], "metadata": {}}
        )
        assert out["change_id"] == base_change_state["change_id"]
        assert out["risk_level"] == "medium"
        assert out["rollback_triggered"] is False
        assert len(out["change_steps"]) == 1

    def test_risk_assessment_escalation_rules(self, mock_llm):
        out_high = risk_assessment(
            {
                "change_id": "CHG-1",
                "risk_level": "low",
                "task": {"description": "Restart production database cluster"},
                "context": {"target_systems": ["db01"]},
                "messages": [],
            },
            llm=mock_llm,
        )
        assert out_high["risk_level"] == "high"
        assert out_high["context"]["risk_score"] == 75

        out_med = risk_assessment(
            {
                "change_id": "CHG-2",
                "risk_level": "low",
                "task": {"description": "Apply network switch firmware upgrade"},
                "context": {"target_systems": ["sw01"]},
                "messages": [],
            },
            llm=mock_llm,
        )
        assert out_med["risk_level"] == "medium"
        assert out_med["context"]["risk_score"] == 45

        out_low = risk_assessment(
            {
                "change_id": "CHG-3",
                "risk_level": "low",
                "task": {"description": "Fix readme typo in docs"},
                "context": {"target_systems": ["docs01"]},
                "messages": [],
            },
            llm=mock_llm,
        )
        assert out_low["risk_level"] == "low"
        assert out_low["context"]["risk_score"] == 15

    def test_cab_review_approval_and_rejection_paths(self, mock_llm):
        assert cab_review({"change_id": "C1", "risk_level": "low", "context": {}, "messages": []})["approval_status"] == "approved"
        assert cab_review({"change_id": "C2", "risk_level": "medium", "context": {}, "messages": []})["approval_status"] == "approved"
        assert cab_review({"change_id": "C3", "risk_level": "critical", "context": {}, "task": {}, "messages": []})["approval_status"] == "rejected"
        assert cab_review({"change_id": "C4", "risk_level": "high", "approval_status": "approved", "context": {}, "messages": []})["approval_status"] == "approved"
        assert cab_review({"change_id": "C5", "risk_level": "high", "approval_status": "rejected", "context": {}, "messages": []})["approval_status"] == "rejected"
        assert cab_review({"change_id": "C6", "risk_level": "low", "context": {"force_reject": True}, "messages": []})["approval_status"] == "rejected"

        # High-risk with LLM simulation rejecting
        reject_llm = MagicMock()
        reject_llm.invoke.return_value = "REJECT: Insufficient rollback verification"
        res_llm = cab_review(
            {
                "change_id": "C7",
                "risk_level": "high",
                "context": {"approver": "cab@example.com"},
                "task": {},
                "messages": [],
            },
            llm=reject_llm,
        )
        assert res_llm["approval_status"] == "rejected"

    def test_route_after_cab(self):
        assert route_after_cab({"approval_status": "approved"}) == "schedule_maintenance"
        assert route_after_cab({"approval_status": "rejected"}) == "__end__"
        assert route_after_cab({"approval_status": None}) == "__end__"

    def test_schedule_backup_execute_validate_and_rollback(self, base_change_state, mock_llm):
        win_out = schedule_maintenance(base_change_state)
        assert win_out["maintenance_window"]["timezone"] == "UTC"
        assert win_out["maintenance_window"]["duration_hours"] == 4

        bkp_out = pre_change_backup(base_change_state)
        assert len(bkp_out["backups"]) == 2

        base_change_state["change_steps"] = [{"step": 1, "action": "Upgrade nginx"}]
        exec_out = execute_change(base_change_state, llm=mock_llm)
        assert exec_out["context"]["execution_log"][0]["status"] == "executed"

        base_change_state["context"] = exec_out["context"]
        val_out = validate_change(base_change_state, llm=mock_llm)
        assert val_out["validation_results"][0]["result"] == "pass"
        assert route_after_validate(val_out) == "post_change_review"

        failed_val = {"validation_results": [{"check": "healthz", "result": "fail"}]}
        assert route_after_validate(failed_val) == "rollback"

        rb_out = rollback(
            {
                "change_id": "CHG-1",
                "rollback_plan": {"steps": [{"action": "Downgrade"}]},
                "context": {},
                "messages": [],
            },
            llm=mock_llm,
        )
        assert rb_out["rollback_triggered"] is True

        pcr_out = post_change_review(
            {
                "change_id": "CHG-1",
                "risk_level": "high",
                "validation_results": failed_val["validation_results"],
                "rollback_triggered": True,
                "metadata": {},
                "results": [],
                "messages": [],
            },
            llm=mock_llm,
        )
        assert pcr_out["metadata"]["outcome"] == "rolled_back"


class TestChangeGraphTransitions:
    @pytest.mark.asyncio
    async def test_low_risk_change_approved_end_to_end(self, mock_llm):
        graph = ChangeManagementGraph(llm=mock_llm)
        initial = {
            "task": {
                "change_id": "CHG-LOW-1",
                "title": "Fix documentation typo",
                "description": "Update readme documentation typo",
                "risk_level": "low",
                "target_systems": ["docs01"],
            },
            "messages": [],
            "context": {},
            "results": [],
            "metadata": {},
        }

        final_state = await graph.arun(initial, thread_id="chg-low-001")
        assert final_state["approval_status"] == "approved"
        assert final_state["maintenance_window"] is not None
        assert final_state["rollback_triggered"] is False
        assert final_state["metadata"]["outcome"] == "success"

    @pytest.mark.asyncio
    async def test_interrupt_before_cab_approve_and_reject_paths(self, mock_llm):
        graph = ChangeManagementGraph(llm=mock_llm, interrupt_before_cab=True)

        # Path 1: Approve
        await graph.arun(
            {
                "task": {
                    "change_id": "CHG-CAB-OK",
                    "title": "Upgrade nginx",
                    "description": "Routine web server upgrade",
                    "risk_level": "high",
                    "target_systems": ["web01.prod"],
                },
                "messages": [],
                "context": {},
                "results": [],
                "metadata": {},
            },
            thread_id="chg-cab-approve",
        )
        assert await graph.ais_awaiting_approval("chg-cab-approve") is True
        approved_state = await graph.aresume_cab("chg-cab-approve", approved=True)
        assert approved_state["approval_status"] == "approved"
        assert approved_state["maintenance_window"] is not None
        assert approved_state["metadata"]["outcome"] == "success"

        # Path 2: Reject
        await graph.arun(
            {
                "task": {
                    "change_id": "CHG-CAB-REJ",
                    "title": "Risky core auth change",
                    "description": "Modify core authentication firewall policy",
                    "risk_level": "high",
                    "target_systems": ["auth01.prod"],
                },
                "messages": [],
                "context": {},
                "results": [],
                "metadata": {},
            },
            thread_id="chg-cab-reject",
        )
        rejected_state = await graph.aresume_cab("chg-cab-reject", approved=False)
        assert rejected_state["approval_status"] == "rejected"
        assert rejected_state["maintenance_window"] is None
        assert rejected_state["results"][0]["outcome"] == "rejected"

    @pytest.mark.asyncio
    async def test_validation_failure_triggers_rollback_path(self, mock_llm):
        graph = ChangeManagementGraph(llm=mock_llm)
        final_state = await graph.arun(
            {
                "task": {
                    "change_id": "CHG-RB-001",
                    "title": "Deploy config update",
                    "description": "Roll out updated worker config",
                    "risk_level": "low",
                    "target_systems": ["app01.prod"],
                    "rollback_plan": "Restore previous config",
                },
                "messages": [],
                "context": {"simulate_validation_failure": True},
                "results": [],
                "metadata": {},
            },
            thread_id="chg-rb-001",
        )

        assert final_state["rollback_triggered"] is True
        assert final_state["metadata"]["outcome"] == "rolled_back"


# ===========================================================================
# ContinuousMonitoringGraph — Alert Detection & Transition tests
# ===========================================================================


class TestMonitoringGraphNodesAndTransitions:
    def test_collect_metrics_increments_cycle_and_uses_system_tool(self, base_monitoring_state, mock_llm):
        fake_sys = MagicMock()
        fake_sys.get_cpu_usage.return_value = SimpleNamespace(percent_total=12.0)
        fake_sys.get_memory_usage.return_value = SimpleNamespace(percent_used=34.0)
        fake_sys.get_disk_usage.return_value = [SimpleNamespace(percent_used=56.0)]

        out = collect_metrics(base_monitoring_state, llm=mock_llm, system_tool=fake_sys)
        assert out["poll_cycle"] == 1
        assert out["metrics_snapshot"]["web01.prod"]["cpu_pct"] == 12.0
        assert out["metrics_snapshot"]["db01.prod"]["mem_pct"] == 34.0

    def test_detect_anomalies_no_breach(self, base_monitoring_state):
        base_monitoring_state["metrics_snapshot"] = {
            "web01.prod": {"cpu_pct": 45.0, "mem_pct": 60.0, "disk_pct": 50.0, "collected_at": "now"}
        }
        out = detect_anomalies(base_monitoring_state)
        assert out["anomalies"] == []
        assert out["alerts"] == []

    def test_detect_anomalies_threshold_breaches_and_severities(self, base_monitoring_state):
        base_monitoring_state["metrics_snapshot"] = {
            "web01.prod": {"cpu_pct": 99.0, "mem_pct": 96.0, "latency_ms": 3500.0, "collected_at": "now"},
            "db01.prod": {"cpu_pct": 30.0, "mem_pct": None, "collected_at": "now"},
        }
        out = detect_anomalies(base_monitoring_state)

        assert len(out["anomalies"]) == 3
        assert len(out["alerts"]) == 3
        severities = {a["message"].split()[0]: a["severity"] for a in out["alerts"]}
        assert severities["cpu_pct"] == "P1"
        assert severities["mem_pct"] == "P2"
        assert severities["latency_ms"] == "P2"

    def test_detect_anomalies_ai_detected(self, base_monitoring_state):
        base_monitoring_state["metrics_snapshot"] = {
            "web01.prod": {"cpu_pct": 45.0, "collected_at": "now"}
        }
        ai_llm = MagicMock()
        ai_llm.invoke.return_value = "ANOMALY: steady memory leak pattern on web01.prod"

        out = detect_anomalies(base_monitoring_state, llm=ai_llm)
        assert len(out["anomalies"]) == 1
        assert out["anomalies"][0]["type"] == "ai_analysis"
        assert len(out["alerts"]) == 1

    def test_severity_from_breach_helper(self):
        assert _severity_from_breach("cpu_pct", 99.0, 85.0) == "P1"
        assert _severity_from_breach("cpu_pct", 91.0, 85.0) == "P2"
        assert _severity_from_breach("cpu_pct", 86.0, 85.0) == "P3"
        assert _severity_from_breach("error_rate", 10.0, 5.0) == "P2"
        assert _severity_from_breach("error_rate", 6.0, 5.0) == "P3"

    def test_triage_anomalies_weighted_health_score(self):
        assert triage_anomalies({"anomalies": [], "poll_cycle": 1, "messages": []})["health_score"] == 100.0
        weighted = [
            {"severity": "P1"},
            {"severity": "P2"},
            {"severity": "P3"},
        ]
        # 100 - (15 + 10 + 5) = 70
        assert triage_anomalies({"anomalies": weighted, "poll_cycle": 1, "messages": []})["health_score"] == 70.0
        many_p1 = [{"severity": "P1"} for _ in range(10)]
        assert triage_anomalies({"anomalies": many_p1, "poll_cycle": 1, "messages": []})["health_score"] == 0.0

    def test_create_incidents_deduplicates_and_reports(self, mock_llm):
        alerts = [
            {"alert_id": "ALT-1", "source": "web01", "severity": "P1", "message": "CPU 99%"},
            {"alert_id": "ALT-2", "source": "db01", "severity": "P2", "message": "Mem 96%"},
        ]
        inc_out = create_incidents({"alerts": alerts, "incidents_created": [], "context": {}, "messages": []})
        assert len(inc_out["incidents_created"]) == 2

        # Second invocation with same alerts skips already processed alert_ids
        inc_out_2 = create_incidents(
            {"alerts": alerts, "incidents_created": inc_out["incidents_created"], "context": inc_out["context"], "messages": []}
        )
        assert len(inc_out_2["incidents_created"]) == 2

        rep_out = generate_report(
            {"poll_cycle": 3, "health_score": 85.0, "anomalies": [{}], "incidents_created": ["INC-1"], "results": [], "messages": []},
            llm=mock_llm,
        )
        assert rep_out["last_report_time"] is not None
        assert len(rep_out["results"]) == 1

        idle_out = idle({"poll_cycle": 4, "health_score": 100.0, "messages": []})
        assert idle_out["current_agent"] == "idle"

    def test_route_after_triage_and_incidents(self):
        assert route_after_triage({"anomalies": [{"metric": "cpu_pct"}]}) == "create_incidents"

        fixed_now = datetime(2026, 1, 2, 8, 0, tzinfo=timezone.utc)
        recent_report = (fixed_now - timedelta(hours=1)).isoformat()
        old_report = (fixed_now - timedelta(hours=25)).isoformat()

        with patch("graphs.monitoring_graph._now", return_value=fixed_now):
            assert route_after_triage({"anomalies": [], "last_report_time": recent_report}) == "idle"
            assert route_after_incidents({"last_report_time": recent_report}) == "idle"
            assert route_after_triage({"anomalies": [], "last_report_time": old_report}) == "generate_report"
            assert route_after_incidents({"last_report_time": old_report}) == "generate_report"

    @pytest.mark.asyncio
    async def test_monitoring_graph_multi_cycle_and_alert_path(self, mock_llm):
        fake_sys = MagicMock()
        fake_sys.get_cpu_usage.return_value = SimpleNamespace(percent_total=20.0)
        fake_sys.get_memory_usage.return_value = SimpleNamespace(percent_used=30.0)
        fake_sys.get_disk_usage.return_value = [SimpleNamespace(percent_used=40.0)]

        graph = ContinuousMonitoringGraph(llm=mock_llm, system_tool=fake_sys)
        outputs = await graph.run_polling_loop(
            targets=["localhost"],
            interval_minutes=0.0,
            max_cycles=2,
            thread_id="mon-test-loop",
        )
        assert len(outputs) == 2
        assert outputs[0]["poll_cycle"] == 1
        assert outputs[1]["poll_cycle"] == 2
        assert outputs[1]["health_score"] == 100.0

        # Threshold breach path using metrics_override
        alert_graph = ContinuousMonitoringGraph(llm=mock_llm)
        res = await alert_graph.arun_cycle(
            {
                "task": {"targets": ["web01.prod"]},
                "messages": [],
                "context": {"metrics_override": {"web01.prod": {"cpu_pct": 99.5}}},
                "results": [],
                "incidents_created": [],
                "metadata": {},
            },
            thread_id="mon-alert-001",
        )
        assert len(res["anomalies"]) == 1
        assert res["anomalies"][0]["severity"] == "P1"
        assert res["health_score"] == 85.0
        assert len(res["incidents_created"]) == 1


# ===========================================================================
# ITWorkflowOrchestrator integration tests
# ===========================================================================


class TestITWorkflowOrchestrator:
    @pytest.mark.asyncio
    async def test_orchestrator_incident_change_audit_and_monitoring(
        self, mock_llm, sample_alert, sample_change_request
    ):
        fake_compliance = MagicMock()
        fake_compliance.generate_compliance_report.return_value = {
            "target": "web01",
            "compliance_score": 100.0,
            "summary": "100% compliant",
        }
        fake_sys = MagicMock()
        fake_sys.get_cpu_usage.return_value = SimpleNamespace(percent_total=15.0)
        fake_sys.get_memory_usage.return_value = SimpleNamespace(percent_used=40.0)
        fake_sys.get_disk_usage.return_value = [SimpleNamespace(percent_used=30.0)]

        orch = ITWorkflowOrchestrator(
            llm=mock_llm,
            compliance_tool=fake_compliance,
            monitoring_graph=ContinuousMonitoringGraph(llm=mock_llm, system_tool=fake_sys),
        )

        # P1 alert pauses at human_approval -> PARTIAL, then approve -> SUCCESS
        inc_res = await orch.handle_incident(sample_alert)
        assert inc_res.outcome == TaskOutcome.PARTIAL
        assert inc_res.artifacts["status"] == "awaiting_approval"

        resumed = await orch.resume_incident_approval(inc_res.artifacts["thread_id"], approved=True)
        assert resumed.outcome == TaskOutcome.SUCCESS
        assert resumed.remediation_applied is True

        # Change request -> SUCCESS
        cr_res = await orch.handle_change_request(sample_change_request)
        assert cr_res.outcome == TaskOutcome.SUCCESS

        # Compliance audit -> SUCCESS
        audit_res = await orch.run_compliance_audit(["web01"], standard="NIST")
        assert audit_res.outcome == TaskOutcome.SUCCESS
        assert audit_res.artifacts["standard"] == "NIST"

        # Monitoring cycle -> SUCCESS
        mon_res = await orch.run_monitoring_cycle()
        assert mon_res.outcome == TaskOutcome.SUCCESS

        history = await orch.list_history()
        assert len(history) >= 4


# ===========================================================================
# _agent_runner / Ollama backend integration tests
# ===========================================================================


class TestAgentRunnerOllama:
    def test_resolve_llm_defaults_to_ollama(self, tmp_path, monkeypatch):
        import os

        from config.settings import get_settings
        from graphs._agent_runner import resolve_llm
        from utils.watsonx_llm import OllamaLLM

        monkeypatch.chdir(tmp_path)
        for key in list(os.environ):
            if key.startswith(("WATSONX_", "LLM_", "OLLAMA_")):
                monkeypatch.delenv(key, raising=False)
        get_settings.cache_clear()

        try:
            llm = resolve_llm()
            assert isinstance(llm, OllamaLLM)
            assert llm.provider_name == "ollama"
            assert llm.model_id == "llama3.2"
            assert llm.base_url == "http://localhost:11434"
        finally:
            get_settings.cache_clear()

    def test_resolve_crewai_llm_converts_ollama_without_litellm(self, tmp_path, monkeypatch):
        import os

        from config.settings import LLMProvider, get_settings
        from graphs._agent_runner import _resolve_crewai_llm
        from utils.watsonx_llm import OllamaLLM

        monkeypatch.chdir(tmp_path)
        for key in list(os.environ):
            if key.startswith(("WATSONX_", "LLM_", "OLLAMA_")):
                monkeypatch.delenv(key, raising=False)
        monkeypatch.setenv("LLM_PROVIDER", LLMProvider.WATSONX.value)
        get_settings.cache_clear()

        try:
            ollama_llm = OllamaLLM(
                model_id="llama3.2",
                base_url="http://localhost:11434",
                temperature=0.2,
                max_tokens=512,
            )
            fake_crewai_llm = MagicMock(name="CrewAILLM")
            with patch("crewai.LLM", return_value=fake_crewai_llm) as crew_llm_cls:
                resolved = _resolve_crewai_llm(ollama_llm)

            assert resolved is fake_crewai_llm
            crew_llm_cls.assert_called_once_with(
                model="llama3.2",
                custom_openai=True,
                base_url="http://localhost:11434/v1",
                api_key="ollama",
                temperature=0.2,
                max_tokens=512,
            )

            # Non-Ollama objects (e.g. mocks / WatsonxLLM) pass through unchanged
            non_ollama = MagicMock(name="WatsonxOrMock")
            assert _resolve_crewai_llm(non_ollama) is non_ollama
        finally:
            get_settings.cache_clear()

