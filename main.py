"""
Enterprise IT-Automation AI Agent — CLI entrypoint.

Usage:
    python main.py incident "Database unreachable" --severity P1 --system db01.prod
    python main.py change-request "Upgrade nginx" --risk medium
    python main.py audit --targets web01,web02 --standard CIS
    python main.py monitor --interval 5 --hosts web01,db01
    python main.py patch --hosts web01 --dry-run
    python main.py status
"""

from __future__ import annotations

import asyncio
import importlib
import json
from datetime import datetime, timezone
from typing import Any, Optional

import structlog
import typer
from rich.console import Console
from rich.panel import Panel
from rich.progress import BarColumn, Progress, SpinnerColumn, TextColumn, TimeElapsedColumn
from rich.table import Table
from rich.text import Text

# ---------------------------------------------------------------------------
# Logging & Console setup
# ---------------------------------------------------------------------------

if not structlog.is_configured():
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.add_log_level,
            structlog.dev.ConsoleRenderer(),
        ],
        wrapper_class=structlog.BoundLogger,
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=False,
    )

logger = structlog.get_logger(__name__)

app = typer.Typer(
    name="it-agent",
    help="Enterprise IT-Automation AI Agent — powered by LangGraph + CrewAI + Ollama / IBM watsonx.ai",
    add_completion=False,
    rich_markup_mode="rich",
)

console = Console()

_SEVERITY_TO_ALERT = {
    "P1": "critical",
    "P2": "error",
    "P3": "warning",
    "P4": "info",
}

_VALID_SEVERITIES = ("P1", "P2", "P3", "P4")
_VALID_RISKS = ("low", "medium", "high")
_VALID_STANDARDS = ("CIS", "NIST", "PCI")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _run_async(coro: Any) -> Any:
    """Run an async coroutine from a synchronous Typer command."""
    return asyncio.run(coro)


def _parse_csv(value: Optional[str], default: list[str] | None = None) -> list[str]:
    """Parse a comma-separated CLI option into a clean list of strings."""
    if not value:
        return list(default) if default is not None else []
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or (list(default) if default is not None else [])


def _render_exit_error(title: str, message: str) -> None:
    """Display an error panel and exit with non-zero code."""
    console.print(Panel(f"[red]{message}[/red]", title=title, border_style="red"))
    raise typer.Exit(code=1)


def _format_artifact_value(value: Any) -> str:
    """Format an artifact value for Rich table display."""
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.startswith(("{", "[")):
            try:
                parsed = json.loads(stripped)
                return json.dumps(parsed, indent=2)
            except Exception:
                return value
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, indent=2, default=str)
    return str(value)


def _print_task_result(result: Any, title: str = "Result") -> None:
    """Pretty-print a models.schemas.TaskResult (or dict) using Rich."""
    if hasattr(result, "model_dump"):
        data = result.model_dump(mode="json")
    elif isinstance(result, dict):
        data = dict(result)
    else:
        console.print(Panel(str(result), title=title, border_style="blue"))
        return

    task_id = data.get("task_id") or data.get("run_id") or "N/A"
    outcome = str(data.get("outcome", "unknown")).lower()
    summary = data.get("summary") or ""
    agent_name = data.get("agent_name") or ""
    duration = data.get("duration_seconds")
    error = data.get("error")
    logs = data.get("logs") or []
    artifacts = data.get("artifacts") or {}

    is_awaiting = (
        isinstance(artifacts, dict) and artifacts.get("status") == "awaiting_approval"
    )

    if error or outcome == "failure":
        color, icon = "red", "❌"
    elif is_awaiting or outcome in ("partial", "skipped"):
        color, icon = "yellow", "⏳"
    elif outcome in ("success", "completed"):
        color, icon = "green", "✅"
    else:
        color, icon = "cyan", "ℹ️"

    lines = [
        f"[bold]Task ID:[/bold]  {task_id}",
        f"[bold]Outcome:[/bold]  [{color}]{outcome.upper()}[/{color}]",
    ]
    if agent_name:
        lines.append(f"[bold]Agent:[/bold]    {agent_name}")
    if duration is not None:
        lines.append(f"[bold]Duration:[/bold] {duration:.3f}s")
    if summary:
        lines.append(f"[bold]Summary:[/bold]  {summary}")
    if error:
        lines.append(f"[bold red]Error:[/bold red]    {error}")

    console.print(Panel("\n".join(lines), title=f"{icon}  {title}", border_style=color))

    if isinstance(artifacts, dict) and artifacts:
        art_table = Table(title="Artifacts", show_header=True, header_style="bold cyan")
        art_table.add_column("Key", style="bold")
        art_table.add_column("Value")
        for k, v in artifacts.items():
            art_table.add_row(str(k), _format_artifact_value(v))
        console.print(art_table)
    elif isinstance(artifacts, list) and artifacts:
        art_table = Table(title="Artifacts / Findings", show_header=True, header_style="bold cyan")
        art_table.add_column("Item")
        for item in artifacts:
            art_table.add_row(_format_artifact_value(item))
        console.print(art_table)

    if logs:
        log_table = Table(title="Execution Log", show_header=False, box=None)
        log_table.add_column("Entry", style="dim")
        for entry in logs[-20:]:
            log_table.add_row(f"• {entry}")
        console.print(log_table)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


@app.command()
def incident(
    description: str = typer.Argument(..., help="Plain-language description of the incident"),
    severity: str = typer.Option(
        "P3",
        "--severity",
        "-s",
        help="Severity level [P1|P2|P3|P4]",
        metavar="SEVERITY",
    ),
    system: Optional[str] = typer.Option(
        None,
        "--system",
        "-H",
        help="Hostname / IP of the affected system",
    ),
    auto_approve: bool = typer.Option(
        False,
        "--auto-approve",
        help="Automatically approve P1/P2 remediation if human approval gate pauses",
    ),
) -> None:
    """
    [bold red]Trigger an incident-response workflow.[/bold red]

    Examples:

      it-agent incident "DB connection pool exhausted" --severity P1 --system db01.prod

      it-agent incident "High CPU on web server" --severity P2 --system web02.prod
    """
    sev_norm = severity.strip().upper()
    if sev_norm not in _VALID_SEVERITIES:
        _render_exit_error(
            "Invalid Severity",
            f"Invalid severity '{severity}'. Choose from P1, P2, P3, P4.",
        )

    desc_clean = description.strip()
    if len(desc_clean) < 5:
        _render_exit_error(
            "Invalid Description",
            "Incident description must be at least 5 characters long.",
        )

    from models.schemas import Alert, AlertSeverity
    from workflows.orchestrator import ITWorkflowOrchestrator

    target_host = (system or "unknown").strip() or "unknown"
    alert = Alert(
        severity=AlertSeverity(_SEVERITY_TO_ALERT[sev_norm]),
        source=target_host,
        message=desc_clean,
        details={"cli_severity": sev_norm},
    )

    alert_payload = alert.model_dump(mode="json")
    alert_payload.update(
        {
            "severity": sev_norm,
            "alert_severity": alert.severity.value,
            "affected_systems": [target_host],
            "timestamp": alert.created_at.isoformat(),
        }
    )

    console.print(
        Panel(
            f"[bold]Alert ID:[/bold]    {alert.id}\n"
            f"[bold]Description:[/bold] {desc_clean}\n"
            f"[bold]Severity:[/bold]    [{'red' if sev_norm in ('P1', 'P2') else 'yellow'}]{sev_norm}[/]\n"
            f"[bold]System:[/bold]      {target_host}",
            title="🚨  Incident Response",
            border_style="red" if sev_norm in ("P1", "P2") else "yellow",
        )
    )

    logger.info(
        "incident_triggered",
        alert_id=alert.id,
        description=desc_clean,
        severity=sev_norm,
        system=target_host,
    )

    orchestrator = ITWorkflowOrchestrator()

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task("Running incident-response workflow…", total=None)
        try:
            result = _run_async(orchestrator.handle_incident(alert_payload))
            artifacts = getattr(result, "artifacts", None) or (
                result.get("artifacts") if isinstance(result, dict) else {}
            )
            if (
                auto_approve
                and isinstance(artifacts, dict)
                and artifacts.get("status") == "awaiting_approval"
                and artifacts.get("thread_id")
            ):
                progress.update(task_id, description="Auto-approving and resuming remediation…")
                result = _run_async(
                    orchestrator.resume_incident_approval(str(artifacts["thread_id"]), approved=True)
                )
        except Exception as exc:
            progress.stop()
            logger.exception("incident_workflow_error", error=str(exc))
            _render_exit_error("Workflow Error", f"Incident workflow failed: {exc}")
        finally:
            if task_id in progress.task_ids:
                progress.remove_task(task_id)

    _print_task_result(result, title="Incident Result")


@app.command(name="change-request")
def change_request(
    title: str = typer.Argument(..., help="Short title for the change request"),
    description: str = typer.Option(
        "",
        "--description",
        "-d",
        help="Detailed description of the change",
    ),
    risk: str = typer.Option(
        "medium",
        "--risk",
        "-r",
        help="Risk level [low|medium|high]",
        metavar="RISK",
    ),
    targets: Optional[str] = typer.Option(
        None,
        "--targets",
        "-t",
        help="Comma-separated target systems (defaults to localhost)",
    ),
) -> None:
    """
    [bold blue]Submit a change request through the approval workflow.[/bold blue]

    Example:

      it-agent change-request "Upgrade nginx to 1.26" --description "Security patch" --risk low
    """
    risk_norm = risk.strip().lower()
    if risk_norm not in _VALID_RISKS:
        _render_exit_error(
            "Invalid Risk Level",
            f"Invalid risk '{risk}'. Choose from low, medium, high.",
        )

    title_clean = title.strip()
    if len(title_clean) < 5:
        _render_exit_error(
            "Invalid Title",
            "Change request title must be at least 5 characters long.",
        )

    desc_clean = description.strip()
    if not desc_clean:
        schema_desc = f"Change request submitted via CLI: {title_clean}"
    elif len(desc_clean) < 20:
        schema_desc = f"{desc_clean} — Change request: {title_clean}"
    else:
        schema_desc = desc_clean
    if len(schema_desc) < 20:
        schema_desc = schema_desc.ljust(20)

    target_list = _parse_csv(targets, default=["localhost"])

    from models.schemas import ChangeRequest, RiskLevel
    from workflows.orchestrator import ITWorkflowOrchestrator

    cr = ChangeRequest(
        title=title_clean,
        description=schema_desc,
        risk_level=RiskLevel(risk_norm),
        target_systems=target_list,
    )

    cr_payload = cr.model_dump(mode="json")
    cr_payload.update(
        {
            "change_id": cr.id,
            "affected_systems": cr.target_systems,
        }
    )

    color_map = {"low": "green", "medium": "yellow", "high": "red"}
    console.print(
        Panel(
            f"[bold]CR ID:[/bold]       {cr.id}\n"
            f"[bold]Title:[/bold]       {cr.title}\n"
            f"[bold]Description:[/bold] {desc_clean or schema_desc}\n"
            f"[bold]Targets:[/bold]     {', '.join(cr.target_systems)}\n"
            f"[bold]Risk:[/bold]        [{color_map[risk_norm]}]{risk_norm.upper()}[/]",
            title="📋  Change Request",
            border_style=color_map[risk_norm],
        )
    )

    logger.info(
        "change_request_submitted",
        change_id=cr.id,
        title=cr.title,
        risk=risk_norm,
        targets=cr.target_systems,
    )

    orchestrator = ITWorkflowOrchestrator()

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task("Processing change request…", total=None)
        try:
            result = _run_async(orchestrator.handle_change_request(cr_payload))
        except Exception as exc:
            progress.stop()
            logger.exception("change_request_workflow_error", error=str(exc))
            _render_exit_error("Workflow Error", f"Change request failed: {exc}")
        finally:
            if task_id in progress.task_ids:
                progress.remove_task(task_id)

    _print_task_result(result, title="Change Request Result")


@app.command()
def audit(
    targets: Optional[str] = typer.Option(
        None,
        "--targets",
        "-t",
        help="Comma-separated list of hostnames to audit (e.g. web01,db01)",
    ),
    standard: str = typer.Option(
        "CIS",
        "--standard",
        "-s",
        help="Compliance standard [CIS|NIST|PCI]",
        metavar="STANDARD",
    ),
) -> None:
    """
    [bold cyan]Run a compliance audit against one or more hosts.[/bold cyan]

    Example:

      it-agent audit --targets web01,web02 --standard NIST
    """
    std_norm = standard.strip().upper()
    if std_norm not in _VALID_STANDARDS:
        _render_exit_error(
            "Invalid Standard",
            f"Invalid standard '{standard}'. Choose from CIS, NIST, PCI.",
        )

    target_list = _parse_csv(targets, default=["localhost"])

    console.print(
        Panel(
            f"[bold]Standard:[/bold] {std_norm}\n"
            f"[bold]Targets:[/bold]  {', '.join(target_list)}",
            title="🔍  Compliance Audit",
            border_style="cyan",
        )
    )

    logger.info("audit_started", standard=std_norm, targets=target_list)

    from workflows.orchestrator import ITWorkflowOrchestrator

    orchestrator = ITWorkflowOrchestrator()

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task(f"Running {std_norm} audit…", total=None)
        try:
            result = _run_async(orchestrator.run_compliance_audit(target_list, standard=std_norm))
        except Exception as exc:
            progress.stop()
            logger.exception("audit_error", error=str(exc))
            _render_exit_error("Audit Error", f"Compliance audit failed: {exc}")
        finally:
            if task_id in progress.task_ids:
                progress.remove_task(task_id)

    _print_task_result(result, title=f"{std_norm} Audit Result")


@app.command()
def monitor(
    interval: int = typer.Option(5, "--interval", "-i", help="Polling interval in minutes"),
    hosts: Optional[str] = typer.Option(
        None,
        "--hosts",
        "-H",
        help="Comma-separated list of hosts to monitor",
    ),
    max_cycles: Optional[int] = typer.Option(
        None,
        "--max-cycles",
        "-c",
        help="Stop after N cycles (default: run continuously until Ctrl+C)",
    ),
) -> None:
    """
    [bold green]Start the continuous monitoring loop.[/bold green]

    Press Ctrl+C to stop.

    Example:

      it-agent monitor --interval 2 --hosts web01,db01,cache01
    """
    if interval < 1:
        _render_exit_error("Invalid Interval", "Polling interval must be >= 1 minute.")

    if max_cycles is not None and max_cycles < 1:
        _render_exit_error("Invalid Cycle Count", "--max-cycles must be >= 1.")

    host_list = _parse_csv(hosts, default=["localhost"])

    console.print(
        Panel(
            f"[bold]Interval:[/bold] {interval} minute(s)\n"
            f"[bold]Hosts:[/bold]    {', '.join(host_list)}\n\n"
            "[dim]Press Ctrl+C to stop.[/dim]",
            title="📡  Monitoring Loop",
            border_style="green",
        )
    )

    logger.info("monitoring_started", interval=interval, hosts=host_list, max_cycles=max_cycles)

    from workflows.orchestrator import ITWorkflowOrchestrator

    orchestrator = ITWorkflowOrchestrator(monitoring_targets=host_list)

    async def _loop() -> None:
        cycle = 0
        while True:
            cycle += 1
            now_iso = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            console.rule(f"[dim]Cycle {cycle} — {now_iso}[/dim]")
            try:
                result = await orchestrator.run_monitoring_cycle(targets=host_list)
                _print_task_result(result, title=f"Monitoring Cycle {cycle}")
            except Exception as exc:
                console.print(f"[red]Monitoring cycle error:[/red] {exc}")
                logger.exception("monitoring_cycle_error", cycle=cycle, error=str(exc))

            if max_cycles is not None and cycle >= max_cycles:
                break

            console.print(f"[dim]Sleeping {interval} minute(s)…[/dim]")
            await asyncio.sleep(interval * 60)

    try:
        _run_async(_loop())
    except KeyboardInterrupt:
        console.print("\n[yellow]Monitoring stopped by user.[/yellow]")


@app.command()
def patch(
    hosts: Optional[str] = typer.Option(
        None,
        "--hosts",
        "-H",
        help="Comma-separated list of hosts to patch",
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Scan only; do not apply patches"),
) -> None:
    """
    [bold magenta]Run patch management scan and optionally deploy patches.[/bold magenta]

    Example:

      it-agent patch --hosts web01,web02 --dry-run
    """
    host_list = _parse_csv(hosts, default=["localhost"])
    mode = "[yellow]DRY RUN (scan only)[/yellow]" if dry_run else "[green]APPLY[/green]"

    console.print(
        Panel(
            f"[bold]Mode:[/bold]  {mode}\n"
            f"[bold]Hosts:[/bold] {', '.join(host_list)}",
            title="🩹  Patch Management",
            border_style="magenta",
        )
    )

    logger.info("patch_started", hosts=host_list, dry_run=dry_run)

    from models.schemas import ChangeRequest, RiskLevel
    from workflows.orchestrator import ITWorkflowOrchestrator

    action_label = "dry-run scan" if dry_run else "deployment"
    cr = ChangeRequest(
        title="Automated Patch Scan" if dry_run else "Automated Patch Deployment",
        description=f"Automated patch management {action_label} on hosts: {', '.join(host_list)}",
        risk_level=RiskLevel.LOW if dry_run else RiskLevel.MEDIUM,
        target_systems=host_list,
    )

    cr_payload = cr.model_dump(mode="json")
    cr_payload.update(
        {
            "change_id": cr.id,
            "affected_systems": host_list,
            "dry_run": dry_run,
            "type": "patch",
        }
    )

    orchestrator = ITWorkflowOrchestrator()

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        TimeElapsedColumn(),
        console=console,
    ) as progress:
        task_id = progress.add_task(
            f"{'Scanning' if dry_run else 'Applying'} patches…", total=None
        )
        try:
            result = _run_async(orchestrator.handle_change_request(cr_payload))
        except Exception as exc:
            progress.stop()
            logger.exception("patch_error", error=str(exc))
            _render_exit_error("Patch Error", f"Patch workflow failed: {exc}")
        finally:
            if task_id in progress.task_ids:
                progress.remove_task(task_id)

    _print_task_result(result, title="Patch Management Result")


@app.command()
def status() -> None:
    """
    [bold]Show current agent, orchestrator, configuration, and tool status.[/bold]
    """
    from config.settings import get_settings
    from workflows.orchestrator import ITWorkflowOrchestrator

    logger.info("status_requested")
    cfg = get_settings()

    console.print(
        Panel(
            Text("Enterprise IT-Automation AI Agent", style="bold"),
            subtitle="System & Agent Status Report",
            border_style="blue",
        )
    )

    config_table = Table(title="Configuration", show_header=True, header_style="bold cyan")
    config_table.add_column("Setting", style="bold")
    config_table.add_column("Value")

    rows = [
        ("Environment", cfg.app.env.value),
        ("Log Level", cfg.app.log_level.value),
        ("LLM_PROVIDER", cfg.llm.provider.value),
        ("OLLAMA_BASE_URL", cfg.ollama.base_url),
        ("OLLAMA_MODEL_ID", cfg.ollama.model_id),
        ("WATSONX_URL", cfg.watsonx.url),
        ("WATSONX_MODEL_ID", cfg.watsonx.model_id),
        ("WATSONX_PROJECT_ID", cfg.watsonx.project_id or "[dim]not set[/dim]"),
        ("WATSONX_API_KEY", "***" if cfg.watsonx.api_key else "[dim]not set[/dim]"),
        ("ITSM Integration", cfg.itsm.tool.value),
    ]
    for key, val in rows:
        config_table.add_row(key, val)
    console.print(config_table)

    orch = ITWorkflowOrchestrator()
    wf_table = Table(title="Workflows & Agents", show_header=True, header_style="bold cyan")
    wf_table.add_column("Component", style="bold")
    wf_table.add_column("Status")

    wf_table.add_row("ITWorkflowOrchestrator", "[green]✓ initialized[/green]")
    wf_table.add_row(
        "IncidentResponseGraph",
        "[green]✓ compiled[/green]" if getattr(orch, "_incident_graph", None) else "[red]✗ unavailable[/red]",
    )
    wf_table.add_row(
        "ChangeManagementGraph",
        "[green]✓ compiled[/green]" if getattr(orch, "_change_graph", None) else "[red]✗ unavailable[/red]",
    )
    wf_table.add_row(
        "ContinuousMonitoringGraph",
        "[green]✓ compiled[/green]" if getattr(orch, "_monitoring_graph", None) else "[red]✗ unavailable[/red]",
    )

    agent_modules = [
        ("IncidentResponderAgent", "agents.incident_responder"),
        ("ChangeManagerAgent", "agents.change_manager"),
        ("ComplianceAuditorAgent", "agents.compliance_auditor"),
        ("InfrastructureMonitorAgent", "agents.infrastructure_monitor"),
        ("PatchManagerAgent", "agents.patch_manager"),
    ]
    for agent_name, mod_name in agent_modules:
        try:
            importlib.import_module(mod_name)
            wf_table.add_row(agent_name, "[green]✓ ready[/green]")
        except ImportError as exc:
            wf_table.add_row(agent_name, f"[red]✗ missing ({exc})[/red]")

    console.print(wf_table)

    tools_table = Table(title="Tool & Package Availability", show_header=True, header_style="bold cyan")
    tools_table.add_column("Component", style="bold")
    tools_table.add_column("Status")

    it_tools = [
        ("SSHTool", "tools.ssh_tool"),
        ("SNMPTool", "tools.snmp_tool"),
        ("APITool", "tools.api_tool"),
        ("SystemTool", "tools.system_tool"),
        ("ComplianceTool", "tools.compliance_tool"),
        ("NotificationTool", "tools.notification_tool"),
    ]
    for label, mod_name in it_tools:
        try:
            importlib.import_module(mod_name)
            tools_table.add_row(label, "[green]✓ ready[/green]")
        except ImportError as exc:
            tools_table.add_row(label, f"[red]✗ missing ({exc})[/red]")

    pkg_checks = {
        "paramiko (SSH)": "paramiko",
        "httpx (REST API)": "httpx",
        "psutil (System)": "psutil",
        "pysnmp (SNMP)": "pysnmp",
        "structlog (Logging)": "structlog",
        "rich (UI)": "rich",
        "typer (CLI)": "typer",
        "langchain-core": "langchain_core",
        "langgraph": "langgraph",
        "langchain-ibm": "langchain_ibm",
        "crewai": "crewai",
    }
    for label, module in pkg_checks.items():
        try:
            importlib.import_module(module)
            tools_table.add_row(label, "[green]✓ available[/green]")
        except ImportError:
            tools_table.add_row(label, "[red]✗ missing[/red]")

    console.print(tools_table)

    console.print(
        Panel(
            "[green]✓[/green] CLI and workflows ready\n"
            "[dim]Run [bold]it-agent --help[/bold] to see all commands.[/dim]",
            title="System Status",
            border_style="green",
        )
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------


if __name__ == "__main__":
    app()
