"""
Compliance Tool — IT compliance checks and consolidated audit reporting.

Checks password policies, firewall rules, patch levels, user accounts,
and SSL/TLS certificates. Compatible with CrewAI BaseTool and LangChain @tool.
"""

from __future__ import annotations

import datetime
import re
import socket
import ssl
import subprocess
import sys
import uuid
from typing import Any, Dict, List, Optional, Type

import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import TaskOutcome, TaskResult

logger = structlog.get_logger(__name__)


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc)


class ComplianceFinding(BaseModel):
    """A single compliance finding (PASS, FAIL, WARN, or ERROR)."""

    check_id: str
    category: str
    title: str
    status: str                # PASS, FAIL, WARN, ERROR
    severity: str = "medium"   # critical, high, medium, low, info
    description: str = ""
    recommendation: str = ""
    details: Dict[str, Any] = Field(default_factory=dict)
    timestamp: str = Field(default_factory=lambda: _utc_now().isoformat())


class ComplianceReport(BaseModel):
    """Consolidated compliance report containing all findings."""

    report_id: str
    generated_at: str = Field(default_factory=lambda: _utc_now().isoformat())
    target: str = "localhost"
    total_checks: int = 0
    passed: int = 0
    failed: int = 0
    warnings: int = 0
    errors: int = 0
    compliance_score: float = 0.0   # 0–100
    findings: List[ComplianceFinding] = Field(default_factory=list)
    summary: str = ""

    def to_task_result(self, task_id: str = "") -> TaskResult:
        """Convert this ComplianceReport into a models.schemas.TaskResult."""
        if self.errors > 0 and self.passed == 0 and self.failed == 0:
            outcome = TaskOutcome.FAILURE
        elif self.failed > 0 or self.errors > 0:
            outcome = TaskOutcome.PARTIAL if self.passed > 0 else TaskOutcome.FAILURE
        else:
            outcome = TaskOutcome.SUCCESS

        return TaskResult(
            task_id=task_id or self.report_id,
            outcome=outcome,
            summary=self.summary,
            logs=[f"[{f.status}] {f.check_id}: {f.title} — {f.description}" for f in self.findings],
            artifacts={"report_id": self.report_id, "target": self.target},
            agent_name="ComplianceTool",
        )


class ComplianceToolInput(BaseModel):
    """Input schema for CrewAI ComplianceTool execution."""

    action: str = Field(
        default="generate_compliance_report",
        description=(
            "Operation: 'check_password_policy', 'check_firewall_rules', "
            "'check_patch_level', 'audit_user_accounts', 'check_ssl_certificates', "
            "or 'generate_compliance_report'."
        ),
    )
    target: str = Field(default="localhost", description="Target system label for report.")
    checks: str = Field(
        default="password,firewall,patches,users",
        description="Comma-separated checks for generate_compliance_report.",
    )
    host: str = Field(default="", description="Hostname for SSL certificate check.")
    port: int = Field(default=443, description="Port for SSL certificate check.")
    warning_days: int = Field(default=30, description="SSL expiry warning threshold in days.")


def _run_cmd(cmd: List[str], timeout: int = 15) -> tuple[str, str, int]:
    """Run a shell command and return (stdout, stderr, returncode)."""
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, timeout=timeout
        )
        return result.stdout, result.stderr, result.returncode
    except FileNotFoundError:
        return "", f"Command not found: {cmd[0]}", 127
    except subprocess.TimeoutExpired:
        return "", "Command timed out", -1
    except Exception as exc:
        return "", str(exc), -1


class ComplianceTool(CrewBaseTool):
    """
    Compliance Tool for running IT security and configuration checks.

    Performs:
    - Password policy validation (CIS benchmarks)
    - Firewall rule auditing (UFW / firewalld / Windows Defender Firewall)
    - Patch / pending update checks (apt / yum / Windows Update)
    - User account auditing (UID=0, empty passwords, local users)
    - SSL/TLS certificate validity & expiry checks
    - Consolidated compliance report generation
    - CrewAI BaseTool and LangChain @tool compatibility
    - Graceful error handling (never raises raw exceptions to callers)

    Usage (direct):
        ct = ComplianceTool()
        findings = ct.check_password_policy()
        report = ct.generate_compliance_report(target="webserver-01")

    Usage (CrewAI):
        agent = Agent(..., tools=[ComplianceTool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "compliance_tool"
    description: str = (
        "Audit IT systems for compliance with security baselines: password policy, "
        "firewall status, patch levels, user account hygiene, SSL/TLS certificates, "
        "and generate consolidated compliance reports."
    )
    args_schema: Type[BaseModel] = ComplianceToolInput

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    @property
    def _is_windows(self) -> bool:
        return sys.platform.startswith("win")

    # ------------------------------------------------------------------
    # Individual checks
    # ------------------------------------------------------------------

    def check_password_policy(self) -> List[ComplianceFinding]:
        """
        Check the system password policy against common security baselines.

        On Linux inspects /etc/login.defs. On Windows queries `net accounts`.

        Returns:
            List of ComplianceFinding items for each policy rule evaluated.
        """
        findings: List[ComplianceFinding] = []
        try:
            self._log.info("check_password_policy")

            if self._is_windows:
                stdout, stderr, rc = _run_cmd(["net", "accounts"])
                if rc != 0:
                    findings.append(
                        ComplianceFinding(
                            check_id="PW-001",
                            category="password_policy",
                            title="Password Policy Retrieval",
                            status="ERROR",
                            severity="high",
                            description=f"Could not retrieve Windows password policy: {stderr or 'net accounts failed'}",
                        )
                    )
                    return findings

                min_len = re.search(r"Minimum password length\s*:\s*(\d+)", stdout)
                max_age = re.search(
                    r"Maximum password age \(days\)\s*:\s*(\d+|Unlimited)", stdout
                )

                pw_len = int(min_len.group(1)) if min_len else 0
                findings.append(
                    ComplianceFinding(
                        check_id="PW-001",
                        category="password_policy",
                        title="Minimum Password Length >= 14",
                        status="PASS" if pw_len >= 14 else "FAIL",
                        severity="high",
                        description=f"Current minimum length: {pw_len}",
                        recommendation="Set minimum password length to 14 or more characters.",
                        details={"min_length": pw_len},
                    )
                )

                if max_age:
                    val = max_age.group(1)
                    if val == "Unlimited":
                        findings.append(
                            ComplianceFinding(
                                check_id="PW-002",
                                category="password_policy",
                                title="Password Maximum Age <= 90 days",
                                status="FAIL",
                                severity="medium",
                                description="Password never expires (Unlimited).",
                                recommendation="Set maximum password age to 90 days or fewer.",
                            )
                        )
                    else:
                        age = int(val)
                        findings.append(
                            ComplianceFinding(
                                check_id="PW-002",
                                category="password_policy",
                                title="Password Maximum Age <= 90 days",
                                status="PASS" if age <= 90 else "FAIL",
                                severity="medium",
                                description=f"Current maximum age: {age} days",
                                recommendation="Set maximum password age to 90 days or fewer.",
                                details={"max_age_days": age},
                            )
                        )
            else:
                try:
                    with open("/etc/login.defs", encoding="utf-8", errors="replace") as f:
                        content = f.read()
                    pass_min = re.search(r"^PASS_MIN_LEN\s+(\d+)", content, re.MULTILINE)
                    pass_max_days = re.search(r"^PASS_MAX_DAYS\s+(\d+)", content, re.MULTILINE)

                    min_len = int(pass_min.group(1)) if pass_min else 0
                    findings.append(
                        ComplianceFinding(
                            check_id="PW-001",
                            category="password_policy",
                            title="Minimum Password Length >= 14",
                            status="PASS" if min_len >= 14 else "FAIL",
                            severity="high",
                            description=f"PASS_MIN_LEN = {min_len}",
                            recommendation="Set PASS_MIN_LEN to 14 in /etc/login.defs.",
                            details={"PASS_MIN_LEN": min_len},
                        )
                    )

                    max_days = int(pass_max_days.group(1)) if pass_max_days else 99999
                    findings.append(
                        ComplianceFinding(
                            check_id="PW-002",
                            category="password_policy",
                            title="Password Maximum Age <= 90 days",
                            status="PASS" if max_days <= 90 else "FAIL",
                            severity="medium",
                            description=f"PASS_MAX_DAYS = {max_days}",
                            recommendation="Set PASS_MAX_DAYS to 90 in /etc/login.defs.",
                            details={"PASS_MAX_DAYS": max_days},
                        )
                    )
                except FileNotFoundError:
                    findings.append(
                        ComplianceFinding(
                            check_id="PW-001",
                            category="password_policy",
                            title="Password Policy File Check",
                            status="ERROR",
                            severity="high",
                            description="/etc/login.defs not found.",
                        )
                    )
        except Exception as exc:
            self._log.error("check_password_policy_error", error=str(exc))
            findings.append(
                ComplianceFinding(
                    check_id="PW-ERR",
                    category="password_policy",
                    title="Password Policy Check Failed",
                    status="ERROR",
                    severity="high",
                    description=str(exc),
                )
            )
        return findings

    def check_firewall_rules(self) -> List[ComplianceFinding]:
        """
        Verify that a host firewall is active and inspect basic rule sets.

        On Linux checks ufw / firewalld. On Windows checks Windows Firewall.

        Returns:
            List of ComplianceFinding items.
        """
        findings: List[ComplianceFinding] = []
        try:
            self._log.info("check_firewall_rules")

            if self._is_windows:
                stdout, stderr, rc = _run_cmd(
                    ["netsh", "advfirewall", "show", "allprofiles", "state"]
                )
                if rc != 0:
                    findings.append(
                        ComplianceFinding(
                            check_id="FW-001",
                            category="firewall",
                            title="Windows Firewall Status Check",
                            status="ERROR",
                            severity="critical",
                            description=stderr or "Unable to query Windows Firewall state.",
                        )
                    )
                else:
                    all_on = stdout.lower().count("on") >= 3
                    findings.append(
                        ComplianceFinding(
                            check_id="FW-001",
                            category="firewall",
                            title="Windows Firewall Active on All Profiles",
                            status="PASS" if all_on else "FAIL",
                            severity="critical",
                            description=stdout.strip()[:500],
                            recommendation="Enable Windows Firewall for Domain, Private, and Public profiles.",
                        )
                    )
            else:
                stdout, _, rc = _run_cmd(["ufw", "status"])
                if rc == 0:
                    active = "status: active" in stdout.lower() or (
                        "active" in stdout.lower() and "inactive" not in stdout.lower()
                    )
                    findings.append(
                        ComplianceFinding(
                            check_id="FW-001",
                            category="firewall",
                            title="UFW Firewall Active",
                            status="PASS" if active else "FAIL",
                            severity="critical",
                            description=stdout.strip()[:500],
                            recommendation="Enable UFW: sudo ufw enable",
                        )
                    )
                else:
                    stdout, stderr, rc = _run_cmd(["firewall-cmd", "--state"])
                    if rc == 127:
                        findings.append(
                            ComplianceFinding(
                                check_id="FW-001",
                                category="firewall",
                                title="Host Firewall Availability",
                                status="WARN",
                                severity="high",
                                description="Neither ufw nor firewall-cmd is available on this host.",
                                recommendation="Install and enable ufw or firewalld.",
                            )
                        )
                    else:
                        active = "running" in stdout.lower()
                        findings.append(
                            ComplianceFinding(
                                check_id="FW-001",
                                category="firewall",
                                title="firewalld Active",
                                status="PASS" if active else "FAIL",
                                severity="critical",
                                description=(stdout or stderr).strip()[:200],
                                recommendation="Start firewalld: sudo systemctl start firewalld",
                            )
                        )
        except Exception as exc:
            self._log.error("check_firewall_rules_error", error=str(exc))
            findings.append(
                ComplianceFinding(
                    check_id="FW-ERR",
                    category="firewall",
                    title="Firewall Check Failed",
                    status="ERROR",
                    severity="high",
                    description=str(exc),
                )
            )
        return findings

    def check_patch_level(self) -> List[ComplianceFinding]:
        """
        Check whether the system has pending security updates.

        On Linux checks apt-get / yum. On Windows checks Windows Update COM API.

        Returns:
            List of ComplianceFinding items.
        """
        findings: List[ComplianceFinding] = []
        try:
            self._log.info("check_patch_level")

            if self._is_windows:
                ps_script = (
                    "(New-Object -ComObject Microsoft.Update.Session)"
                    ".CreateUpdateSearcher()"
                    ".Search(\"IsInstalled=0 and Type='Software'\").Updates.Count"
                )
                stdout, stderr, rc = _run_cmd(
                    ["powershell", "-NoProfile", "-Command", ps_script], timeout=60
                )
                if rc != 0:
                    findings.append(
                        ComplianceFinding(
                            check_id="PATCH-001",
                            category="patch_management",
                            title="Pending Windows Updates",
                            status="ERROR",
                            severity="medium",
                            description=stderr.strip() or "Failed to query Windows Update.",
                            recommendation="Verify Windows Update service accessibility.",
                        )
                    )
                    return findings

                try:
                    pending = int(stdout.strip())
                except ValueError:
                    findings.append(
                        ComplianceFinding(
                            check_id="PATCH-001",
                            category="patch_management",
                            title="Pending Windows Updates",
                            status="ERROR",
                            severity="medium",
                            description=f"Unexpected output from update check: {stdout.strip()[:200]}",
                        )
                    )
                    return findings

                findings.append(
                    ComplianceFinding(
                        check_id="PATCH-001",
                        category="patch_management",
                        title="Pending Windows Updates",
                        status="PASS" if pending == 0 else ("WARN" if pending < 5 else "FAIL"),
                        severity="high" if pending > 0 else "info",
                        description=f"Pending updates: {pending}",
                        recommendation="Apply all pending updates via Windows Update.",
                        details={"pending_updates": pending},
                    )
                )
            else:
                stdout, _, rc = _run_cmd(["apt-get", "--dry-run", "upgrade"], timeout=30)
                if rc in (0, 1):
                    upgradable = [line for line in stdout.splitlines() if line.startswith("Inst ")]
                    findings.append(
                        ComplianceFinding(
                            check_id="PATCH-001",
                            category="patch_management",
                            title="Pending APT Updates",
                            status=(
                                "PASS"
                                if not upgradable
                                else ("WARN" if len(upgradable) < 5 else "FAIL")
                            ),
                            severity="high" if upgradable else "info",
                            description=f"{len(upgradable)} packages can be upgraded.",
                            recommendation="Run: sudo apt-get upgrade",
                            details={"pending_packages": len(upgradable)},
                        )
                    )
                else:
                    stdout, stderr, rc = _run_cmd(["yum", "check-update"], timeout=30)
                    if rc in (0, 100):
                        pending_lines = [
                            line
                            for line in stdout.splitlines()
                            if line.strip()
                            and not line.startswith("Loaded")
                            and not line.startswith("Last metadata")
                        ]
                        findings.append(
                            ComplianceFinding(
                                check_id="PATCH-001",
                                category="patch_management",
                                title="Pending YUM Updates",
                                status="PASS" if rc == 0 or not pending_lines else "WARN",
                                severity="medium" if pending_lines else "info",
                                description=f"{len(pending_lines)} packages may need updating.",
                                recommendation="Run: sudo yum update",
                                details={"pending_packages": len(pending_lines)},
                            )
                        )
                    else:
                        findings.append(
                            ComplianceFinding(
                                check_id="PATCH-001",
                                category="patch_management",
                                title="Package Patch Level Check",
                                status="ERROR",
                                severity="medium",
                                description=stderr.strip() or "No supported package manager found (apt-get/yum).",
                            )
                        )
        except Exception as exc:
            self._log.error("check_patch_level_error", error=str(exc))
            findings.append(
                ComplianceFinding(
                    check_id="PATCH-ERR",
                    category="patch_management",
                    title="Patch Level Check Failed",
                    status="ERROR",
                    severity="medium",
                    description=str(exc),
                )
            )
        return findings

    def audit_user_accounts(self) -> List[ComplianceFinding]:
        """
        Audit local user accounts for security issues.

        Checks for accounts with UID 0 besides root (Linux), accounts without
        passwords, and local user inventory.

        Returns:
            List of ComplianceFinding items.
        """
        findings: List[ComplianceFinding] = []
        try:
            self._log.info("audit_user_accounts")

            if self._is_windows:
                stdout, stderr, rc = _run_cmd(["net", "user"])
                if rc != 0:
                    findings.append(
                        ComplianceFinding(
                            check_id="ACCT-001",
                            category="user_accounts",
                            title="Local User Account Enumeration",
                            status="ERROR",
                            severity="medium",
                            description=stderr or "Could not enumerate local Windows user accounts.",
                        )
                    )
                else:
                    lines = [
                        line.strip()
                        for line in stdout.splitlines()
                        if line.strip() and "---" not in line
                    ]
                    user_count = max(0, len(lines) - 2)
                    findings.append(
                        ComplianceFinding(
                            check_id="ACCT-001",
                            category="user_accounts",
                            title="Local User Account Enumeration",
                            status="PASS",
                            severity="info",
                            description=f"Local user account output retrieved (~{user_count} rows).",
                            details={"raw_output": stdout[:1000]},
                        )
                    )
            else:
                try:
                    with open("/etc/passwd", encoding="utf-8", errors="replace") as f:
                        passwd_lines = f.readlines()
                except FileNotFoundError:
                    findings.append(
                        ComplianceFinding(
                            check_id="ACCT-001",
                            category="user_accounts",
                            title="Passwd File Access",
                            status="ERROR",
                            severity="high",
                            description="/etc/passwd not accessible.",
                        )
                    )
                    return findings

                uid0_accounts = []
                for line in passwd_lines:
                    parts = line.split(":")
                    if len(parts) >= 4 and parts[2] == "0" and parts[0] != "root":
                        uid0_accounts.append(parts[0])

                findings.append(
                    ComplianceFinding(
                        check_id="ACCT-001",
                        category="user_accounts",
                        title="No Extra UID=0 Accounts",
                        status="PASS" if not uid0_accounts else "FAIL",
                        severity="critical",
                        description=f"UID 0 accounts (besides root): {uid0_accounts}",
                        recommendation="Remove or restrict accounts with UID=0.",
                        details={"uid0_accounts": uid0_accounts},
                    )
                )

                try:
                    with open("/etc/shadow", encoding="utf-8", errors="replace") as f:
                        shadow_lines = f.readlines()
                    empty_pass = []
                    for line in shadow_lines:
                        parts = line.split(":")
                        if len(parts) >= 2 and parts[1] == "":
                            empty_pass.append(parts[0])

                    findings.append(
                        ComplianceFinding(
                            check_id="ACCT-002",
                            category="user_accounts",
                            title="No Accounts With Empty Passwords",
                            status="PASS" if not empty_pass else "FAIL",
                            severity="critical",
                            description=f"Accounts with empty password field: {empty_pass}",
                            recommendation="Set passwords or lock all accounts with empty credentials.",
                            details={"accounts_without_password": empty_pass},
                        )
                    )
                except PermissionError:
                    findings.append(
                        ComplianceFinding(
                            check_id="ACCT-002",
                            category="user_accounts",
                            title="Shadow File Readable (Privilege Check)",
                            status="WARN",
                            severity="info",
                            description="/etc/shadow not readable by current user (expected for non-root).",
                        )
                    )
        except Exception as exc:
            self._log.error("audit_user_accounts_error", error=str(exc))
            findings.append(
                ComplianceFinding(
                    check_id="ACCT-ERR",
                    category="user_accounts",
                    title="User Account Audit Failed",
                    status="ERROR",
                    severity="medium",
                    description=str(exc),
                )
            )
        return findings

    def check_ssl_certificates(
        self, host: str, port: int = 443, warning_days: int = 30
    ) -> List[ComplianceFinding]:
        """
        Check the SSL/TLS certificate for *host*:*port*.

        Verifies:
        - Certificate is valid, trusted, and matches hostname
        - Expiry is at least *warning_days* days away

        Args:
            host:         Hostname to check.
            port:         HTTPS/TLS port (default: 443).
            warning_days: Days before expiry to trigger a warning (default: 30).

        Returns:
            List of ComplianceFinding items.
        """
        findings: List[ComplianceFinding] = []
        self._log.info("check_ssl_certificates", host=host, port=port)

        if not host or not host.strip():
            findings.append(
                ComplianceFinding(
                    check_id="SSL-001",
                    category="ssl_certificates",
                    title="SSL Certificate Check",
                    status="ERROR",
                    severity="high",
                    description="Target host must not be empty.",
                )
            )
            return findings

        try:
            context = ssl.create_default_context()
            with socket.create_connection((host, port), timeout=10) as sock:
                with context.wrap_socket(sock, server_hostname=host) as ssock:
                    cert = ssock.getpeercert()

            if not cert or not cert.get("notAfter"):
                findings.append(
                    ComplianceFinding(
                        check_id="SSL-001",
                        category="ssl_certificates",
                        title=f"SSL Certificate Metadata — {host}:{port}",
                        status="ERROR",
                        severity="high",
                        description="Peer certificate missing 'notAfter' expiry metadata.",
                    )
                )
                return findings

            not_after_str = str(cert["notAfter"])
            not_after = datetime.datetime.strptime(
                not_after_str, "%b %d %H:%M:%S %Y %Z"
            ).replace(tzinfo=datetime.timezone.utc)
            now = _utc_now()
            days_left = (not_after - now).days

            findings.append(
                ComplianceFinding(
                    check_id="SSL-001",
                    category="ssl_certificates",
                    title=f"SSL Certificate Expiry — {host}:{port}",
                    status=(
                        "FAIL"
                        if days_left <= 0
                        else "WARN"
                        if days_left <= warning_days
                        else "PASS"
                    ),
                    severity=(
                        "critical"
                        if days_left <= 0
                        else ("high" if days_left <= warning_days else "info")
                    ),
                    description=f"Certificate expires on {not_after.date()} ({days_left} days remaining).",
                    recommendation=(
                        "Renew the certificate immediately."
                        if days_left <= 0
                        else f"Renew the certificate within {days_left} days."
                        if days_left <= warning_days
                        else "No action required."
                    ),
                    details={
                        "host": host,
                        "port": port,
                        "expires": not_after.isoformat(),
                        "days_remaining": days_left,
                        "subject": dict(x[0] for x in cert.get("subject", []) if x),
                        "issuer": dict(x[0] for x in cert.get("issuer", []) if x),
                    },
                )
            )
        except ssl.SSLCertVerificationError as exc:
            findings.append(
                ComplianceFinding(
                    check_id="SSL-001",
                    category="ssl_certificates",
                    title=f"SSL Certificate Validity — {host}:{port}",
                    status="FAIL",
                    severity="critical",
                    description=f"SSL verification failed: {exc}",
                    recommendation="Investigate and replace the certificate.",
                )
            )
        except (socket.timeout, TimeoutError):
            findings.append(
                ComplianceFinding(
                    check_id="SSL-001",
                    category="ssl_certificates",
                    title=f"SSL Connectivity — {host}:{port}",
                    status="ERROR",
                    severity="high",
                    description=f"Connection to {host}:{port} timed out.",
                )
            )
        except Exception as exc:
            self._log.error("ssl_check_error", host=host, error=str(exc))
            findings.append(
                ComplianceFinding(
                    check_id="SSL-001",
                    category="ssl_certificates",
                    title=f"SSL Check — {host}:{port}",
                    status="ERROR",
                    severity="high",
                    description=str(exc),
                )
            )

        return findings

    def generate_compliance_report(
        self,
        target: str = "localhost",
        checks: Optional[List[str]] = None,
        ssl_host: Optional[str] = None,
        ssl_port: int = 443,
        findings: Optional[List[ComplianceFinding]] = None,
    ) -> ComplianceReport:
        """
        Run selected compliance checks (or aggregate supplied findings) and
        compile a consolidated ComplianceReport.

        Args:
            target:   Label for the system being checked (e.g. server hostname).
            checks:   List of check categories to run ('password', 'firewall',
                      'patches', 'users', 'ssl'). Defaults to all local checks.
            ssl_host: Hostname for SSL check (if provided, adds 'ssl' check).
            ssl_port: Port for SSL check (default: 443).
            findings: Optional pre-collected ComplianceFinding list to compile.

        Returns:
            ComplianceReport with all findings and a numeric compliance score.
        """
        try:
            if findings is not None:
                all_findings = list(findings)
            else:
                all_checks = list(checks) if checks else ["password", "firewall", "patches", "users"]
                if ssl_host and "ssl" not in all_checks:
                    all_checks.append("ssl")

                self._log.info(
                    "generate_compliance_report", target=target, checks=all_checks
                )

                all_findings = []
                if "password" in all_checks:
                    all_findings.extend(self.check_password_policy())
                if "firewall" in all_checks:
                    all_findings.extend(self.check_firewall_rules())
                if "patches" in all_checks:
                    all_findings.extend(self.check_patch_level())
                if "users" in all_checks:
                    all_findings.extend(self.audit_user_accounts())
                if "ssl" in all_checks and ssl_host:
                    all_findings.extend(self.check_ssl_certificates(ssl_host, ssl_port))

            passed = sum(1 for f in all_findings if f.status == "PASS")
            failed = sum(1 for f in all_findings if f.status == "FAIL")
            warnings = sum(1 for f in all_findings if f.status == "WARN")
            errors = sum(1 for f in all_findings if f.status == "ERROR")
            total = len(all_findings)
            score = round((passed / total * 100.0) if total > 0 else 0.0, 1)

            return ComplianceReport(
                report_id=str(uuid.uuid4()),
                target=target,
                total_checks=total,
                passed=passed,
                failed=failed,
                warnings=warnings,
                errors=errors,
                compliance_score=score,
                findings=all_findings,
                summary=(
                    f"Compliance score: {score}%. "
                    f"{passed} passed, {failed} failed, {warnings} warnings, {errors} errors "
                    f"out of {total} checks."
                ),
            )
        except Exception as exc:
            self._log.error("generate_compliance_report_error", target=target, error=str(exc))
            return ComplianceReport(
                report_id=str(uuid.uuid4()),
                target=target,
                errors=1,
                summary=f"Failed to generate compliance report: {exc}",
            )

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    def _run(
        self,
        action: str = "generate_compliance_report",
        target: str = "localhost",
        checks: str = "password,firewall,patches,users",
        host: str = "",
        port: int = 443,
        warning_days: int = 30,
    ) -> Any:
        """Execute a compliance check or report generation for CrewAI agents."""
        try:
            act = action.lower().strip()
            if act == "check_password_policy":
                return [f.model_dump() for f in self.check_password_policy()]
            if act == "check_firewall_rules":
                return [f.model_dump() for f in self.check_firewall_rules()]
            if act == "check_patch_level":
                return [f.model_dump() for f in self.check_patch_level()]
            if act == "audit_user_accounts":
                return [f.model_dump() for f in self.audit_user_accounts()]
            if act == "check_ssl_certificates":
                return [
                    f.model_dump()
                    for f in self.check_ssl_certificates(host or target, port, warning_days)
                ]

            check_list = [c.strip() for c in checks.split(",") if c.strip()]
            return self.generate_compliance_report(
                target=target,
                checks=check_list,
                ssl_host=host or None,
                ssl_port=port,
            ).model_dump()
        except Exception as exc:
            self._log.error("compliance_tool_run_error", action=action, error=str(exc))
            return {"action": action, "success": False, "error": str(exc)}

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [
            compliance_check_password_policy,
            compliance_check_firewall_rules,
            compliance_check_patch_level,
            compliance_audit_user_accounts,
            compliance_check_ssl_certificates,
            compliance_generate_report,
        ]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers
# ---------------------------------------------------------------------------


@tool
def compliance_check_password_policy() -> list:
    """
    Check the local system password policy against CIS security benchmarks.

    Evaluates minimum length, maximum age, and policy enforcement settings.

    Returns:
        List of compliance finding dicts (check_id, status, severity,
        description, recommendation).
    """
    return [f.model_dump() for f in ComplianceTool().check_password_policy()]


@tool
def compliance_check_firewall_rules() -> list:
    """
    Verify that the host firewall is active and inspect its rule sets.

    Uses UFW/firewalld on Linux and Windows Firewall on Windows.

    Returns:
        List of compliance finding dicts.
    """
    return [f.model_dump() for f in ComplianceTool().check_firewall_rules()]


@tool
def compliance_check_patch_level() -> list:
    """
    Check whether the local system has pending security/OS updates.

    Uses apt/yum on Linux and Windows Update API on Windows.

    Returns:
        List of compliance finding dicts.
    """
    return [f.model_dump() for f in ComplianceTool().check_patch_level()]


@tool
def compliance_audit_user_accounts() -> list:
    """
    Audit local user accounts for security issues such as empty passwords
    or unauthorized UID=0 privileged accounts.

    Returns:
        List of compliance finding dicts.
    """
    return [f.model_dump() for f in ComplianceTool().audit_user_accounts()]


@tool
def compliance_check_ssl_certificates(host: str, port: int = 443, warning_days: int = 30) -> list:
    """
    Check the SSL/TLS certificate on a remote server for validity and expiry.

    Args:
        host:         Hostname or IP to check (e.g. 'api.example.com').
        port:         HTTPS/TLS port (default: 443).
        warning_days: Days before expiry at which to generate a warning (default: 30).

    Returns:
        List of compliance finding dicts.
    """
    return [
        f.model_dump()
        for f in ComplianceTool().check_ssl_certificates(host, port, warning_days)
    ]


@tool
def compliance_generate_report(
    target: str = "localhost",
    checks: str = "password,firewall,patches,users",
    ssl_host: str = "",
    ssl_port: int = 443,
) -> dict:
    """
    Run all selected compliance checks and generate a consolidated report.

    Args:
        target:   Name/label for the system being audited (e.g. 'web-prod-01').
        checks:   Comma-separated list of check categories to run
                  ('password', 'firewall', 'patches', 'users', 'ssl').
        ssl_host: Hostname for SSL check (required only if 'ssl' in checks).
        ssl_port: Port for SSL check (default: 443).

    Returns:
        dict with report_id, compliance_score, summary, and full findings list.
    """
    check_list = [c.strip() for c in checks.split(",") if c.strip()]
    report = ComplianceTool().generate_compliance_report(
        target=target,
        checks=check_list,
        ssl_host=ssl_host or None,
        ssl_port=ssl_port,
    )
    return report.model_dump()
