"""
Incident Responder Agent for the Enterprise IT-Automation system.

Handles P1/P2 incident triage, root-cause analysis, automated remediation,
and escalation using ITIL best practices.
"""

from __future__ import annotations

from typing import Any, List, Optional

from crewai import Task

from agents.base_agent import BaseITAgent


class IncidentResponderAgent(BaseITAgent):
    """Senior IT Incident Responder agent.

    Responsibilities
    ----------------
    * Triage incoming alerts and classify severity (P1–P4).
    * Correlate symptoms and determine root cause.
    * Execute automated or guided remediation steps.
    * Escalate unresolved incidents to on-call engineers.
    * Document findings for post-incident review.

    Default tools
    -------------
    SSHTool, SystemTool, SNMPTool, NotificationTool
    """

    role = "Senior IT Incident Responder"

    goal = (
        "Analyze and resolve IT incidents—including outages, performance "
        "degradation, and security alerts—as quickly as possible using "
        "ITIL best practices, minimising mean time to resolution (MTTR) "
        "and business impact."
    )

    backstory = (
        "You have 10+ years of hands-on experience in Network Operations "
        "Centers (NOC) and Security Operations Centers (SOC). You are an "
        "expert in root-cause analysis, well-versed in triaging P1 and P2 "
        "incidents under pressure, and deeply familiar with ITIL frameworks "
        "for incident, problem, and change management. You know how to "
        "coordinate across network, server, database, and application teams "
        "to restore service in the shortest possible time."
    )

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Lazily import and instantiate default incident response tools."""
        from tools.notification_tool import NotificationTool
        from tools.snmp_tool import SNMPTool
        from tools.ssh_tool import SSHTool
        from tools.system_tool import SystemTool

        return [SSHTool(), SystemTool(), SNMPTool(), NotificationTool()]

    # ------------------------------------------------------------------ #
    # Named task factories                                                 #
    # ------------------------------------------------------------------ #

    def analyze_incident(
        self,
        alert_summary: str,
        affected_systems: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Triage and classify an incoming incident alert.

        Parameters
        ----------
        alert_summary:
            One-paragraph description of the alert (source, timestamp, metric).
        affected_systems:
            Comma-separated list of hostnames / services that are affected.
        context:
            Upstream tasks whose output is available as context.
        """
        return self.get_task(
            description=(
                f"Analyze the following IT incident and determine its severity, "
                f"scope, and urgency:\n\n"
                f"Alert: {alert_summary}\n"
                f"Affected Systems: {affected_systems}\n\n"
                "Classify the incident as P1/P2/P3/P4, identify impacted "
                "business services, and document initial findings."
            ),
            expected_output=(
                "A structured incident triage report containing: incident "
                "severity classification, list of affected systems and services, "
                "initial impact assessment, and recommended immediate actions."
            ),
            context=context,
        )

    def determine_root_cause(
        self,
        incident_id: str,
        triage_summary: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Perform root-cause analysis (RCA) for a confirmed incident.

        Parameters
        ----------
        incident_id:
            ITSM ticket ID for reference.
        triage_summary:
            Output of the initial triage / analysis task.
        context:
            Upstream tasks (e.g., analyze_incident output).
        """
        return self.get_task(
            description=(
                f"Conduct a thorough root-cause analysis for incident {incident_id}.\n\n"
                f"Triage Summary:\n{triage_summary}\n\n"
                "Collect logs, metrics, and configuration history from affected "
                "systems. Use the 5-Whys or Ishikawa methodology to identify "
                "the underlying cause. Rule out false positives."
            ),
            expected_output=(
                "A root-cause analysis document with: timeline of events, "
                "identified root cause(s), contributing factors, evidence "
                "gathered (log snippets, metrics), and a confidence score."
            ),
            context=context,
        )

    def execute_remediation(
        self,
        incident_id: str,
        root_cause: str,
        remediation_steps: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Execute the remediation plan to restore service.

        Parameters
        ----------
        incident_id:
            ITSM ticket ID.
        root_cause:
            Brief description of the confirmed root cause.
        remediation_steps:
            Ordered list of remediation actions to execute.
        context:
            Upstream tasks (e.g., determine_root_cause output).
        """
        return self.get_task(
            description=(
                f"Execute the remediation plan for incident {incident_id}.\n\n"
                f"Root Cause: {root_cause}\n"
                f"Remediation Steps:\n{remediation_steps}\n\n"
                "Apply fixes on affected systems, monitor key metrics for "
                "recovery confirmation, and document each action taken with "
                "outcome and timestamp."
            ),
            expected_output=(
                "A remediation log with: each action executed, the system it "
                "was performed on, success/failure status, before-and-after "
                "metrics, and an overall restoration status (resolved / partial "
                "/ failed)."
            ),
            context=context,
        )

    def escalate_if_needed(
        self,
        incident_id: str,
        current_status: str,
        escalation_reason: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Escalate an unresolved incident to the appropriate on-call team.

        Parameters
        ----------
        incident_id:
            ITSM ticket ID.
        current_status:
            Current state of the incident (e.g., "remediation failed").
        escalation_reason:
            Reason escalation is required.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Evaluate whether incident {incident_id} requires escalation.\n\n"
                f"Current Status: {current_status}\n"
                f"Escalation Reason: {escalation_reason}\n\n"
                "If escalation is required: identify the correct escalation path "
                "(L2/L3/vendor), draft the escalation notification with full "
                "incident context, send via NotificationTool (Slack + PagerDuty), "
                "and update the ITSM ticket accordingly."
            ),
            expected_output=(
                "Escalation decision (yes/no with justification). If escalated: "
                "escalation path chosen, notification content sent, recipients "
                "notified, and updated incident ticket summary."
            ),
            context=context,
        )
