"""
Change Manager Agent for the Enterprise IT-Automation system.

Manages the full ITIL change lifecycle: risk assessment, change advisory
board (CAB) planning, controlled execution, validation, and rollback.
"""

from __future__ import annotations

from typing import Any, List, Optional

from crewai import Task

from agents.base_agent import BaseITAgent


class ChangeManagerAgent(BaseITAgent):
    """IT Change Manager agent.

    Responsibilities
    ----------------
    * Assess the technical and business risk of incoming change requests.
    * Build detailed change plans with rollback procedures.
    * Coordinate and execute changes in approved maintenance windows.
    * Validate that changes achieved their intended outcome.
    * Initiate rollback automatically when validation fails.

    Default tools
    -------------
    APITool, SystemTool, NotificationTool
    """

    role = "IT Change Manager"

    goal = (
        "Evaluate, plan, and execute IT change requests while minimising "
        "risk and business impact. Ensure every change follows the approved "
        "CAB process, has a tested rollback plan, and is fully documented "
        "in the ITSM system."
    )

    backstory = (
        "You are ITIL v4 certified with over 12 years of experience managing "
        "complex IT changes in highly regulated enterprises. You specialise in "
        "Change Advisory Board (CAB) processes, risk assessment frameworks, "
        "and designing bulletproof rollback strategies. You have guided "
        "hundreds of zero-downtime migrations and are known for your meticulous "
        "change documentation and stakeholder communications."
    )

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Lazily import and instantiate default change management tools."""
        from tools.api_tool import APITool
        from tools.notification_tool import NotificationTool
        from tools.system_tool import SystemTool

        return [APITool(), SystemTool(), NotificationTool()]

    # ------------------------------------------------------------------ #
    # Named task factories                                                 #
    # ------------------------------------------------------------------ #

    def assess_change_risk(
        self,
        change_request_id: str,
        change_description: str,
        affected_systems: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Perform risk assessment for a change request.

        Parameters
        ----------
        change_request_id:
            Unique identifier for the change request (e.g., CR-2024-0042).
        change_description:
            Full description of the proposed change.
        affected_systems:
            Systems/services that will be impacted.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Assess the risk profile for change request {change_request_id}.\n\n"
                f"Change Description: {change_description}\n"
                f"Affected Systems: {affected_systems}\n\n"
                "Evaluate: blast radius, business criticality of affected systems, "
                "time-of-change risk, dependency impacts, and historical change "
                "failure rate for similar changes. Assign an overall risk rating "
                "(LOW / MEDIUM / HIGH / CRITICAL) with justification."
            ),
            expected_output=(
                "A change risk assessment containing: risk rating, risk factors "
                "identified, affected business services, recommended change window, "
                "required approvers (standard / CAB / emergency CAB), and any "
                "pre-change prerequisites."
            ),
            context=context,
        )

    def create_change_plan(
        self,
        change_request_id: str,
        risk_assessment: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Build a detailed implementation and rollback plan.

        Parameters
        ----------
        change_request_id:
            Change request identifier.
        risk_assessment:
            Output from :meth:`assess_change_risk`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Create a comprehensive change plan for {change_request_id}.\n\n"
                f"Risk Assessment Summary:\n{risk_assessment}\n\n"
                "The plan must include: step-by-step implementation instructions, "
                "pre-change validation checks, success criteria, rollback trigger "
                "conditions, and a detailed rollback procedure. Estimate duration "
                "for each step and the full change window required."
            ),
            expected_output=(
                "A change implementation plan document with: numbered implementation "
                "steps, pre/post validation checks, estimated duration per step, "
                "total change window, rollback procedure (numbered steps), and "
                "communication plan for stakeholders."
            ),
            context=context,
        )

    def execute_change(
        self,
        change_request_id: str,
        implementation_plan: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Execute an approved change following the implementation plan.

        Parameters
        ----------
        change_request_id:
            Change request identifier.
        implementation_plan:
            The approved plan from :meth:`create_change_plan`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Execute the approved change {change_request_id} during the "
                f"approved maintenance window.\n\n"
                f"Implementation Plan:\n{implementation_plan}\n\n"
                "Follow each step exactly as documented. Record the actual start "
                "time, completion time, and outcome of every step. Update the "
                "ITSM change ticket with real-time progress. Pause and alert "
                "if any step deviates from expected results."
            ),
            expected_output=(
                "Change execution log with: actual start/end timestamps, "
                "step-by-step outcomes (success / failure / skipped), any "
                "deviations from plan, and overall change status "
                "(implemented / partially implemented / failed)."
            ),
            context=context,
        )

    def validate_change(
        self,
        change_request_id: str,
        success_criteria: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Validate that the change achieved its intended outcome.

        Parameters
        ----------
        change_request_id:
            Change request identifier.
        success_criteria:
            The acceptance criteria defined in the change plan.
        context:
            Upstream tasks (e.g., execute_change output).
        """
        return self.get_task(
            description=(
                f"Validate the outcome of change {change_request_id}.\n\n"
                f"Success Criteria:\n{success_criteria}\n\n"
                "Run all post-change validation checks: verify service availability, "
                "check application health endpoints, compare key metrics to baseline, "
                "and confirm no unintended side-effects. Poll monitoring systems "
                "for at least 15 minutes post-change."
            ),
            expected_output=(
                "Change validation report with: each success criterion and its "
                "pass/fail status, monitoring metrics captured post-change, "
                "any anomalies detected, and a final validation verdict "
                "(PASSED / FAILED / CONDITIONAL)."
            ),
            context=context,
        )

    def rollback_if_failed(
        self,
        change_request_id: str,
        failure_reason: str,
        rollback_procedure: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Execute rollback when change validation fails.

        Parameters
        ----------
        change_request_id:
            Change request identifier.
        failure_reason:
            Why the change is being rolled back.
        rollback_procedure:
            The rollback steps from the original change plan.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Initiate rollback for failed change {change_request_id}.\n\n"
                f"Failure Reason: {failure_reason}\n"
                f"Rollback Procedure:\n{rollback_procedure}\n\n"
                "Execute each rollback step, verify the system returns to its "
                "pre-change state, notify all stakeholders of the rollback, "
                "update the ITSM ticket as 'rolled back', and schedule a "
                "post-implementation review (PIR)."
            ),
            expected_output=(
                "Rollback execution report with: each rollback step outcome, "
                "pre-change state restoration confirmation, stakeholder "
                "notification summary, updated ITSM ticket status, and "
                "recommended PIR agenda items."
            ),
            context=context,
        )
