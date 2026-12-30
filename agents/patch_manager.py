"""
Patch Manager Agent for the Enterprise IT-Automation system.

Manages the full patch lifecycle: discovery, risk assessment, scheduling,
deployment, and verification across the infrastructure fleet.
"""

from __future__ import annotations

from typing import Any, List, Optional

from crewai import Task

from agents.base_agent import BaseITAgent


class PatchManagerAgent(BaseITAgent):
    """Patch Management Specialist agent.

    Responsibilities
    ----------------
    * Scan the fleet for missing OS and application patches.
    * Assess patch risk (CVE severity, compatibility, blast radius).
    * Schedule maintenance windows that minimise business disruption.
    * Deploy patches using SSH-based automation and system tools.
    * Verify patch success and roll back on failure.

    Default tools
    -------------
    SSHTool, SystemTool, ComplianceTool, NotificationTool
    """

    role = "Patch Management Specialist"

    goal = (
        "Identify, test, schedule, and deploy patches across the infrastructure "
        "fleet to maintain security posture and regulatory compliance, while "
        "minimising service disruption through careful risk assessment and "
        "phased rollout strategies."
    )

    backstory = (
        "You are an expert in vulnerability management and software supply "
        "chain security with 10 years of experience running enterprise patch "
        "programs across hybrid environments. You have managed patch cycles "
        "covering thousands of servers, maintaining 95%+ patch compliance "
        "while keeping emergency-patch SLAs under 48 hours for Critical CVEs. "
        "You are well-versed in Windows Update, WSUS, Red Hat Satellite, "
        "Ansible patching playbooks, and third-party patch management tools. "
        "You understand the importance of testing patches in lower environments "
        "before broad production rollouts."
    )

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Lazily import and instantiate default patch management tools."""
        from tools.compliance_tool import ComplianceTool
        from tools.notification_tool import NotificationTool
        from tools.ssh_tool import SSHTool
        from tools.system_tool import SystemTool

        return [SSHTool(), SystemTool(), ComplianceTool(), NotificationTool()]

    # ------------------------------------------------------------------ #
    # Named task factories                                                 #
    # ------------------------------------------------------------------ #

    def scan_for_patches(
        self,
        target_systems: str,
        severity_filter: str = "Critical,High,Medium",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Scan the fleet for missing patches and security updates.

        Parameters
        ----------
        target_systems:
            Comma-separated hostnames or groups to scan.
        severity_filter:
            Only report patches at or above these severity levels.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Scan the following systems for missing patches: {target_systems}\n"
                f"Severity filter: {severity_filter}\n\n"
                "Connect to each system and retrieve: installed package/update "
                "inventory, available updates from vendor repositories, associated "
                "CVE IDs and CVSS scores, and patch release dates. "
                "Flag any patch older than 30 days as overdue. "
                "Cross-reference with the NIST NVD and vendor security advisories."
            ),
            expected_output=(
                "Patch scan report with: per-system missing patch list "
                "(patch name, KB/package ID, CVE references, CVSS score, "
                "release date, overdue flag), fleet-level summary statistics "
                "(total missing, by severity, by OS family), and "
                "top 10 most critical patches requiring immediate attention."
            ),
            context=context,
        )

    def assess_patch_risk(
        self,
        patch_list: str,
        environment: str = "production",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Evaluate risk of applying each identified patch.

        Parameters
        ----------
        patch_list:
            Output from :meth:`scan_for_patches`.
        environment:
            Target environment tier (e.g., 'production', 'staging', 'dev').
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Assess the risk of applying the following patches in "
                f"{environment}:\n\n{patch_list}\n\n"
                "For each patch evaluate: known compatibility issues or "
                "regression reports from vendor, service restart requirements, "
                "reboot requirements, estimated downtime, dependency conflicts, "
                "and whether a test/staging validation is mandatory. "
                "Group patches into: emergency (deploy <48h), routine monthly "
                "cycle, and defer (further testing needed)."
            ),
            expected_output=(
                "Patch risk assessment with: per-patch risk rating (Low/Medium/"
                "High), deployment category (Emergency/Routine/Defer), "
                "reboot-required flag, estimated downtime per system, "
                "pre-patch test recommendations, and a prioritised deployment queue."
            ),
            context=context,
        )

    def schedule_maintenance(
        self,
        patch_deployment_plan: str,
        maintenance_constraints: str = "No deployments Friday 4pm–Monday 8am",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Create and communicate a patching maintenance schedule.

        Parameters
        ----------
        patch_deployment_plan:
            Prioritised patch queue from :meth:`assess_patch_risk`.
        maintenance_constraints:
            Business rules governing when patching may occur.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Schedule maintenance windows for the following patch "
                f"deployment plan:\n\n{patch_deployment_plan}\n\n"
                f"Constraints: {maintenance_constraints}\n\n"
                "Group systems into logical batches (by tier: dev → staging → "
                "prod; by criticality). Assign specific maintenance windows "
                "respecting the constraints. Notify system owners and "
                "stakeholders at least 5 days in advance for planned patches "
                "and immediately for emergency patches. Create ITSM change "
                "requests for each maintenance window."
            ),
            expected_output=(
                "Maintenance schedule with: batch groupings and rationale, "
                "per-window date/time/duration/affected systems, stakeholder "
                "notification log, ITSM change request IDs created, and "
                "emergency patch fast-track plan if applicable."
            ),
            context=context,
        )

    def deploy_patches(
        self,
        maintenance_window_id: str,
        systems_and_patches: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Deploy patches to target systems during the maintenance window.

        Parameters
        ----------
        maintenance_window_id:
            Reference ID for the scheduled maintenance window.
        systems_and_patches:
            Mapping of system → list of patches to apply.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Deploy patches for maintenance window {maintenance_window_id}.\n\n"
                f"Systems and Patches:\n{systems_and_patches}\n\n"
                "Pre-deployment: snapshot/backup confirmation, pre-patch health "
                "check, disable monitoring alerts for the window. "
                "Deployment: connect via SSHTool, run patch commands, capture "
                "output, handle reboots as required, re-enable monitoring. "
                "Log every action with timestamp and outcome per system."
            ),
            expected_output=(
                "Patch deployment log with: per-system deployment status "
                "(success / failed / skipped), packages applied, reboot "
                "performed flag, pre/post health check results, total "
                "deployment duration, and a summary table of fleet patch status."
            ),
            context=context,
        )

    def verify_patch_success(
        self,
        maintenance_window_id: str,
        deployment_log: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Verify patches were applied successfully and services are healthy.

        Parameters
        ----------
        maintenance_window_id:
            Reference ID for the maintenance window.
        deployment_log:
            Output from :meth:`deploy_patches`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Verify patch success for maintenance window {maintenance_window_id}.\n\n"
                f"Deployment Log:\n{deployment_log}\n\n"
                "For each patched system: re-run ComplianceTool patch-level check "
                "to confirm patches show as installed, verify all critical services "
                "are running, check application health endpoints, and review "
                "system logs for patch-related errors. "
                "For any failed system: initiate rollback procedure and open "
                "a P2 incident ticket."
            ),
            expected_output=(
                "Patch verification report with: per-system verification status "
                "(verified / failed / pending-recheck), compliance score "
                "improvement metrics, service health confirmation, any rollback "
                "actions triggered, updated patch compliance percentage for the "
                "fleet, and final sign-off recommendation."
            ),
            context=context,
        )
