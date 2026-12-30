"""
tests/test_cli.py — CLI unit tests for main.py (Typer + Rich + ITWorkflowOrchestrator).
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

from typer.testing import CliRunner

import main
from models.schemas import TaskOutcome, TaskResult

runner = CliRunner()


def _mock_orchestrator() -> MagicMock:
    orch = MagicMock()
    orch.handle_incident = AsyncMock(
        return_value=TaskResult(
            task_id="incident-1234",
            outcome=TaskOutcome.SUCCESS,
            summary="Incident INC-1234 (P3) resolved.",
            logs=["Incident processed"],
            artifacts={"incident_id": "INC-1234", "severity": "P3"},
            duration_seconds=0.42,
            remediation_applied=True,
            agent_name="IncidentResponderAgent",
        )
    )
    orch.resume_incident_approval = AsyncMock(
        return_value=TaskResult(
            task_id="INC-P1",
            outcome=TaskOutcome.SUCCESS,
            summary="Incident INC-P1 resolved after approval.",
            logs=["Approved and resolved"],
            artifacts={"incident_id": "INC-P1"},
            duration_seconds=0.5,
            remediation_applied=True,
            agent_name="IncidentResponderAgent",
        )
    )
    orch.handle_change_request = AsyncMock(
        return_value=TaskResult(
            task_id="change-1234",
            outcome=TaskOutcome.SUCCESS,
            summary="Change CR-1234 completed and validated.",
            logs=["Change processed"],
            artifacts={"change_id": "CR-1234"},
            duration_seconds=0.31,
            agent_name="ChangeManagerAgent",
        )
    )
    orch.run_compliance_audit = AsyncMock(
        return_value=TaskResult(
            task_id="compliance-1234",
            outcome=TaskOutcome.SUCCESS,
            summary="NIST compliance audit completed across 2 target(s).",
            logs=["[web01] score=100.0%", "[web02] score=100.0%"],
            artifacts={"standard": "NIST", "targets": '["web01", "web02"]'},
            duration_seconds=0.25,
            agent_name="ComplianceAuditorAgent",
        )
    )
    orch.run_monitoring_cycle = AsyncMock(
        return_value=TaskResult(
            task_id="monitor-1234",
            outcome=TaskOutcome.SUCCESS,
            summary="Monitoring cycle 1 complete. Health=100.0/100.",
            logs=["[Cycle 1] Metrics collected"],
            artifacts={"poll_cycle": "1", "health_score": "100.0"},
            duration_seconds=0.18,
            agent_name="InfrastructureMonitorAgent",
        )
    )
    return orch


class TestCLICommands:
    def test_help(self):
        res = runner.invoke(main.app, ["--help"])
        assert res.exit_code == 0
        for cmd in ("incident", "change-request", "audit", "monitor", "patch", "status"):
            assert cmd in res.output

    def test_incident_command_valid_and_invalid(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res = runner.invoke(
                main.app,
                ["incident", "DB connection pool exhausted", "--severity", "P1", "--system", "db01.prod"],
            )
        assert res.exit_code == 0
        assert "incident-1234" in res.output
        orch.handle_incident.assert_awaited_once()
        payload = orch.handle_incident.await_args.args[0]
        assert payload["severity"] == "P1"
        assert payload["source"] == "db01.prod"
        assert payload["affected_systems"] == ["db01.prod"]

        # Invalid severity
        res_bad = runner.invoke(main.app, ["incident", "DB down", "--severity", "P9"])
        assert res_bad.exit_code == 1

        # Too short description
        res_short = runner.invoke(main.app, ["incident", "bad"])
        assert res_short.exit_code == 1

    def test_incident_auto_approve_resumes_paused_p1(self):
        orch = _mock_orchestrator()
        orch.handle_incident = AsyncMock(
            return_value=TaskResult(
                task_id="incident-p1",
                outcome=TaskOutcome.PARTIAL,
                summary="Awaiting human approval.",
                logs=["Plan generated"],
                artifacts={"status": "awaiting_approval", "thread_id": "INC-P1"},
                agent_name="IncidentResponderAgent",
            )
        )
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res = runner.invoke(
                main.app,
                ["incident", "Core DB down", "--severity", "P1", "--auto-approve"],
            )
        assert res.exit_code == 0
        orch.resume_incident_approval.assert_awaited_once_with("INC-P1", approved=True)

    def test_change_request_command_valid_and_invalid(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res = runner.invoke(
                main.app,
                ["change-request", "Upgrade nginx to 1.26", "--description", "Security patch", "--risk", "low"],
            )
        assert res.exit_code == 0
        assert "change-1234" in res.output
        orch.handle_change_request.assert_awaited_once()
        payload = orch.handle_change_request.await_args.args[0]
        assert payload["risk_level"] == "low"
        assert payload["target_systems"] == ["localhost"]

        # Invalid risk
        res_bad = runner.invoke(main.app, ["change-request", "Upgrade nginx", "--risk", "extreme"])
        assert res_bad.exit_code == 1

    def test_audit_command_valid_and_invalid(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res = runner.invoke(
                main.app,
                ["audit", "--targets", "web01,web02", "--standard", "NIST"],
            )
        assert res.exit_code == 0
        assert "compliance-1234" in res.output
        orch.run_compliance_audit.assert_awaited_once_with(["web01", "web02"], standard="NIST")

        res_bad = runner.invoke(main.app, ["audit", "--standard", "HIPAA"])
        assert res_bad.exit_code == 1

    def test_monitor_command_runs_cycles_and_validates_interval(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch) as cls_mock:
            res = runner.invoke(
                main.app,
                ["monitor", "--interval", "1", "--hosts", "web01,db01", "--max-cycles", "1"],
            )
        assert res.exit_code == 0
        cls_mock.assert_called_once_with(monitoring_targets=["web01", "db01"])
        orch.run_monitoring_cycle.assert_awaited_once_with(targets=["web01", "db01"])

        res_bad = runner.invoke(main.app, ["monitor", "--interval", "0"])
        assert res_bad.exit_code == 1

    def test_patch_command_dry_run_and_apply(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res_dry = runner.invoke(main.app, ["patch", "--hosts", "web01,web02", "--dry-run"])
            res_apply = runner.invoke(main.app, ["patch", "--hosts", "web01"])

        assert res_dry.exit_code == 0
        assert res_apply.exit_code == 0
        dry_payload = orch.handle_change_request.await_args_list[0].args[0]
        apply_payload = orch.handle_change_request.await_args_list[1].args[0]
        assert dry_payload["dry_run"] is True
        assert dry_payload["risk_level"] == "low"
        assert apply_payload["dry_run"] is False
        assert apply_payload["risk_level"] == "medium"

    def test_status_command(self):
        orch = _mock_orchestrator()
        with patch("workflows.orchestrator.ITWorkflowOrchestrator", return_value=orch):
            res = runner.invoke(main.app, ["status"])
        assert res.exit_code == 0
        assert "Enterprise IT-Automation AI Agent" in res.output
        assert "LLM_PROVIDER" in res.output
        assert "OLLAMA_BASE_URL" in res.output
        assert "OLLAMA_MODEL_ID" in res.output
        assert "ollama" in res.output.lower()
        assert "ITWorkflowOrchestrator" in res.output
        assert "NotificationTool" in res.output
