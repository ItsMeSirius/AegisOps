"""
Compliance Auditor Agent for the Enterprise IT-Automation system.

Continuously audits infrastructure against security policies, patch
levels, and regulatory frameworks (ISO 27001, NIST, PCI-DSS, CIS).
"""

from __future__ import annotations

from typing import Any, List, Optional

from crewai import Task

from agents.base_agent import BaseITAgent


class ComplianceAuditorAgent(BaseITAgent):
    """IT Compliance and Security Auditor agent.

    Responsibilities
    ----------------
    * Run automated compliance scans against CIS / NIST / PCI-DSS controls.
    * Identify vulnerabilities and unpatched CVEs across the fleet.
    * Generate formal audit reports for internal and external stakeholders.
    * Track compliance exceptions with risk acceptance and remediation SLAs.

    Default tools
    -------------
    ComplianceTool, SSHTool, APITool
    """

    role = "IT Compliance and Security Auditor"

    goal = (
        "Continuously audit IT systems for compliance with security policies, "
        "patch levels, and regulatory requirements. Identify gaps, generate "
        "actionable audit reports, and track remediation of findings to closure."
    )

    backstory = (
        "You hold a CISSP certification and have 15 years of experience "
        "conducting IT security audits for Fortune 500 companies. You are an "
        "expert in ISO 27001, NIST Cybersecurity Framework, PCI-DSS, and "
        "CIS Benchmarks. You have led audits resulting in zero critical "
        "findings for three consecutive years, and your reports are praised "
        "for their clarity, evidence quality, and actionable remediation "
        "guidance. You understand both the technical and regulatory dimensions "
        "of compliance."
    )

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Lazily import and instantiate default compliance audit tools."""
        from tools.api_tool import APITool
        from tools.compliance_tool import ComplianceTool
        from tools.ssh_tool import SSHTool

        return [ComplianceTool(), SSHTool(), APITool()]

    # ------------------------------------------------------------------ #
    # Named task factories                                                 #
    # ------------------------------------------------------------------ #

    def run_compliance_scan(
        self,
        target_systems: str,
        frameworks: str = "CIS,NIST,PCI-DSS",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Execute a compliance scan against one or more targets.

        Parameters
        ----------
        target_systems:
            Comma-separated list of hostnames or CIDR ranges to scan.
        frameworks:
            Comma-separated list of compliance frameworks to check against.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Run a comprehensive compliance scan against: {target_systems}\n"
                f"Frameworks: {frameworks}\n\n"
                "Check: password policy enforcement, firewall rules, "
                "patch levels, SSL/TLS certificate validity, user account "
                "hygiene (stale accounts, excessive privileges), audit log "
                "configuration, and encryption at rest/in-transit. "
                "Record each control check with pass/fail evidence."
            ),
            expected_output=(
                "Compliance scan results with: total controls checked, "
                "pass/fail count per framework, list of failed controls with "
                "evidence, severity classification (Critical/High/Medium/Low) "
                "for each finding, and affected system details."
            ),
            context=context,
        )

    def assess_vulnerabilities(
        self,
        scan_results: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Prioritise and analyse vulnerabilities discovered in a scan.

        Parameters
        ----------
        scan_results:
            Raw findings from :meth:`run_compliance_scan`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Assess and prioritise the vulnerabilities found in the "
                f"compliance scan:\n\n{scan_results}\n\n"
                "For each finding: look up relevant CVE IDs and CVSS scores, "
                "determine exploitability and potential business impact, "
                "identify compensating controls already in place, and assign "
                "a remediation priority (Immediate / 7-day / 30-day / 90-day)."
            ),
            expected_output=(
                "Vulnerability assessment report with: prioritised finding list "
                "(CVSS-scored), CVE references, exploitability assessment, "
                "business impact rating, compensating controls noted, "
                "and recommended remediation timeline per finding."
            ),
            context=context,
        )

    def generate_audit_report(
        self,
        audit_id: str,
        scan_results: str,
        vulnerability_assessment: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Produce a formal audit report for stakeholders and regulators.

        Parameters
        ----------
        audit_id:
            Unique audit identifier (e.g., AUDIT-2024-Q4-001).
        scan_results:
            Output from :meth:`run_compliance_scan`.
        vulnerability_assessment:
            Output from :meth:`assess_vulnerabilities`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Generate a formal compliance audit report for {audit_id}.\n\n"
                f"Scan Results Summary:\n{scan_results}\n\n"
                f"Vulnerability Assessment:\n{vulnerability_assessment}\n\n"
                "The report must follow audit documentation standards and include: "
                "executive summary, audit scope and methodology, compliance "
                "scorecard per framework, detailed findings with evidence, "
                "risk heat map, remediation roadmap with owners and due dates, "
                "and an attestation statement."
            ),
            expected_output=(
                "A complete audit report document containing: executive summary "
                "(≤1 page), scope and methodology, framework compliance scorecards, "
                "detailed findings table with severity/evidence/recommendation, "
                "remediation roadmap, and open/closed findings trend chart data."
            ),
            context=context,
        )

    def track_exceptions(
        self,
        audit_id: str,
        open_findings: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Track compliance exceptions and monitor remediation progress.

        Parameters
        ----------
        audit_id:
            Reference audit identifier.
        open_findings:
            List of unresolved findings from a previous audit.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Review and track compliance exceptions for audit {audit_id}.\n\n"
                f"Open Findings:\n{open_findings}\n\n"
                "For each open finding: check if remediation has been completed "
                "or an exception has been formally approved, verify exception "
                "approval documentation is on file, flag overdue items, and "
                "update finding status in the ITSM/GRC system via APITool."
            ),
            expected_output=(
                "Exception tracking report with: each open finding status "
                "(remediated / exception approved / overdue / in-progress), "
                "exception approval details where applicable, overdue items "
                "escalation list, and updated GRC system confirmation."
            ),
            context=context,
        )
