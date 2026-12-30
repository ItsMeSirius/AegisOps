"""
System Tool — Monitor and control the local agent host.

Uses psutil for CPU/memory/disk/process metrics and subprocess for service
and script management. Compatible with CrewAI BaseTool and LangChain @tool.
Uses Pydantic models from models/schemas.py (SystemInfo, SystemMetrics, ServiceInfo).
"""

from __future__ import annotations

import os
import platform
import shlex
import socket
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Type, Union

import psutil
import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import (
    ServiceInfo,
    ServiceStatus as SchemaServiceStatus,
    SystemInfo,
    SystemMetrics,
)

logger = structlog.get_logger(__name__)


class DiskUsage(BaseModel):
    """Disk usage for a single mount point."""

    mountpoint: str
    total_gb: float
    used_gb: float
    free_gb: float
    percent_used: float


class MemoryUsage(BaseModel):
    """System memory statistics."""

    total_gb: float
    available_gb: float
    used_gb: float
    percent_used: float
    swap_total_gb: float
    swap_used_gb: float
    swap_percent: float


class CPUUsage(BaseModel):
    """CPU usage statistics."""

    percent_total: float
    per_cpu_percent: List[float]
    load_avg_1min: float = 0.0
    load_avg_5min: float = 0.0
    load_avg_15min: float = 0.0
    cpu_count_logical: int
    cpu_count_physical: Optional[int]


class ProcessInfo(BaseModel):
    """Information about a running process."""

    pid: int
    name: str
    status: str
    cpu_percent: float = 0.0
    memory_mb: float = 0.0
    username: str = ""
    cmdline: str = ""


class ServiceStatusResult(ServiceInfo):
    """Service check result extending models.schemas.ServiceInfo."""

    active: bool = False
    enabled: Optional[bool] = None
    error: Optional[str] = None


class ScriptResult(BaseModel):
    """Result of running a local script."""

    script_path: str
    args: List[str]
    stdout: str
    stderr: str
    exit_code: int
    success: bool


class SystemToolInput(BaseModel):
    """Input schema for CrewAI SystemTool execution."""

    action: str = Field(
        default="get_system_info",
        description=(
            "Operation: 'get_system_info', 'get_disk_usage', 'get_memory_usage', "
            "'get_cpu_usage', 'list_processes', 'kill_process', "
            "'check_service_status', 'restart_service', or 'run_script'."
        ),
    )
    path: str = Field(default="/", description="Disk path or mountpoint for get_disk_usage.")
    interval: float = Field(default=1.0, description="CPU sampling interval in seconds.")
    filter_name: str = Field(default="", description="Process name filter for list_processes.")
    top_n: int = Field(default=25, description="Max processes to return.")
    sort_by: str = Field(default="memory", description="Process sort key: 'memory' or 'cpu'.")
    pid: int = Field(default=0, description="Process ID for kill_process.")
    force: bool = Field(default=False, description="Force kill process.")
    service_name: str = Field(default="", description="Service name for status/restart.")
    script_path: str = Field(default="", description="Path to script for run_script.")
    args: str = Field(default="", description="Space-separated arguments for run_script.")
    timeout: float = Field(default=120.0, description="Script execution timeout in seconds.")


def _gb(bytes_val: int) -> float:
    return round(max(0, bytes_val) / (1024 ** 3), 2)


class SystemTool(CrewBaseTool):
    """
    System Tool for monitoring and managing the local (agent) host.

    Provides:
    - CPU, memory, and disk usage collection via psutil
    - Full host snapshot as models.schemas.SystemInfo
    - Process listing and termination
    - Service status checks and restarts (systemd / Windows SCM)
    - Script execution via subprocess
    - CrewAI BaseTool and LangChain @tool compatibility
    - Graceful error handling (never raises raw exceptions to callers)

    Usage (direct):
        sys_tool = SystemTool()
        mem = sys_tool.get_memory_usage()
        procs = sys_tool.list_processes(filter_name="python")

    Usage (CrewAI):
        agent = Agent(..., tools=[SystemTool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "system_tool"
    description: str = (
        "Inspect and manage the local host: disk/memory/CPU usage, running "
        "processes (list/kill), system service status/restart, and local script execution."
    )
    args_schema: Type[BaseModel] = SystemToolInput

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    @property
    def _is_windows(self) -> bool:
        return sys.platform.startswith("win")

    # ------------------------------------------------------------------
    # Resource metrics
    # ------------------------------------------------------------------

    def get_disk_usage(self, path: str = "/") -> List[DiskUsage]:
        """
        Return disk usage for all mounted partitions (or a specific path).

        Args:
            path: If provided (other than '/' or ''), return usage for that path.
                  Defaults to '/' which queries all mounted partitions.

        Returns:
            List of DiskUsage models, one per partition.
        """
        try:
            results: List[DiskUsage] = []
            if path and path != "/":
                partitions = [p for p in psutil.disk_partitions() if p.mountpoint == path]
                if not partitions:
                    usage = psutil.disk_usage(path)
                    return [
                        DiskUsage(
                            mountpoint=path,
                            total_gb=_gb(usage.total),
                            used_gb=_gb(usage.used),
                            free_gb=_gb(usage.free),
                            percent_used=float(usage.percent),
                        )
                    ]
            else:
                partitions = psutil.disk_partitions()

            for part in partitions:
                try:
                    usage = psutil.disk_usage(part.mountpoint)
                    results.append(
                        DiskUsage(
                            mountpoint=part.mountpoint,
                            total_gb=_gb(usage.total),
                            used_gb=_gb(usage.used),
                            free_gb=_gb(usage.free),
                            percent_used=float(usage.percent),
                        )
                    )
                except (PermissionError, OSError):
                    continue
            self._log.info("disk_usage_collected", partitions=len(results))
            return results
        except Exception as exc:
            self._log.error("disk_usage_error", error=str(exc))
            return []

    def get_memory_usage(self) -> MemoryUsage:
        """
        Return current system memory and swap statistics.

        Returns:
            MemoryUsage model with total, available, used, and swap fields.
        """
        try:
            vm = psutil.virtual_memory()
            sw = psutil.swap_memory()
            result = MemoryUsage(
                total_gb=_gb(vm.total),
                available_gb=_gb(vm.available),
                used_gb=_gb(vm.used),
                percent_used=float(vm.percent),
                swap_total_gb=_gb(sw.total),
                swap_used_gb=_gb(sw.used),
                swap_percent=float(sw.percent),
            )
            self._log.info("memory_usage_collected", percent=vm.percent)
            return result
        except Exception as exc:
            self._log.error("memory_usage_error", error=str(exc))
            return MemoryUsage(
                total_gb=0.0,
                available_gb=0.0,
                used_gb=0.0,
                percent_used=0.0,
                swap_total_gb=0.0,
                swap_used_gb=0.0,
                swap_percent=0.0,
            )

    def get_cpu_usage(self, interval: float = 1.0) -> CPUUsage:
        """
        Return CPU usage sampled over *interval* seconds.

        Args:
            interval: Sampling interval in seconds (default: 1.0).

        Returns:
            CPUUsage model with per-CPU percentages and load averages.
        """
        try:
            sample_interval = max(0.0, float(interval))
            total = float(psutil.cpu_percent(interval=sample_interval))
            per_cpu = [float(x) for x in psutil.cpu_percent(percpu=True)]
            load_avg = (0.0, 0.0, 0.0)
            try:
                if hasattr(psutil, "getloadavg"):
                    load_avg = psutil.getloadavg()
            except (AttributeError, OSError):
                load_avg = (0.0, 0.0, 0.0)

            result = CPUUsage(
                percent_total=total,
                per_cpu_percent=per_cpu,
                load_avg_1min=float(load_avg[0]),
                load_avg_5min=float(load_avg[1]),
                load_avg_15min=float(load_avg[2]),
                cpu_count_logical=psutil.cpu_count(logical=True) or 1,
                cpu_count_physical=psutil.cpu_count(logical=False),
            )
            self._log.info("cpu_usage_collected", total=total)
            return result
        except Exception as exc:
            self._log.error("cpu_usage_error", error=str(exc))
            return CPUUsage(
                percent_total=0.0,
                per_cpu_percent=[],
                cpu_count_logical=1,
                cpu_count_physical=None,
            )

    def get_system_info(self, cpu_interval: float = 0.2) -> SystemInfo:
        """
        Collect a full local host snapshot as a models.schemas.SystemInfo model.

        Populates OS metadata, uptime, and SystemMetrics (CPU, memory, disk, network).
        Never raises raw exceptions.
        """
        try:
            cpu = self.get_cpu_usage(interval=cpu_interval)
            vm = psutil.virtual_memory()
            disks = self.get_disk_usage("/")
            net = psutil.net_io_counters()
            boot_time = psutil.boot_time()
            uptime_seconds = max(0, int(time.time() - boot_time))

            disk_total = round(sum(d.total_gb for d in disks), 2)
            disk_used = round(sum(d.used_gb for d in disks), 2)
            disk_pct = (
                round(min(100.0, max(0.0, (disk_used / disk_total) * 100.0)), 2)
                if disk_total > 0
                else 0.0
            )

            metrics = SystemMetrics(
                cpu_percent=min(100.0, max(0.0, cpu.percent_total)),
                memory_total_mb=round(max(0.0, vm.total / (1024 * 1024)), 2),
                memory_used_mb=round(max(0.0, vm.used / (1024 * 1024)), 2),
                memory_percent=min(100.0, max(0.0, float(vm.percent))),
                disk_total_gb=max(0.0, disk_total),
                disk_used_gb=max(0.0, disk_used),
                disk_percent=disk_pct,
                network_bytes_sent=max(0, int(getattr(net, "bytes_sent", 0))),
                network_bytes_recv=max(0, int(getattr(net, "bytes_recv", 0))),
                load_average_1m=cpu.load_avg_1min,
                load_average_5m=cpu.load_avg_5min,
                load_average_15m=cpu.load_avg_15min,
            )

            hostname = socket.gethostname()
            try:
                ip_addr = socket.gethostbyname(hostname)
            except Exception:
                ip_addr = "127.0.0.1"

            return SystemInfo(
                hostname=hostname,
                ip_address=ip_addr,
                os_name=f"{platform.system()} {platform.release()}".strip() or "Unknown",
                os_version=platform.version(),
                kernel_version=platform.release(),
                architecture=platform.machine(),
                uptime_seconds=uptime_seconds,
                metrics=metrics,
                is_reachable=True,
            )
        except Exception as exc:
            self._log.error("get_system_info_error", error=str(exc))
            return SystemInfo(
                hostname=socket.gethostname() or "localhost",
                os_name=platform.system() or "Unknown",
                is_reachable=False,
            )

    # ------------------------------------------------------------------
    # Process management
    # ------------------------------------------------------------------

    def list_processes(
        self,
        filter_name: Optional[str] = None,
        top_n: int = 25,
        sort_by: str = "memory",
    ) -> List[ProcessInfo]:
        """
        List running processes, optionally filtered by name.

        Args:
            filter_name: Substring to filter process names by (case-insensitive).
            top_n:       Maximum number of processes to return (default: 25).
            sort_by:     Sort key — 'memory' or 'cpu' (default: 'memory').

        Returns:
            List of ProcessInfo models sorted by the chosen metric.
        """
        try:
            procs: List[ProcessInfo] = []
            for proc in psutil.process_iter(
                ["pid", "name", "status", "cpu_percent", "memory_info", "username", "cmdline"]
            ):
                try:
                    info = proc.info
                    name = info.get("name", "") or ""
                    if filter_name and filter_name.lower() not in name.lower():
                        continue
                    mem_mb = 0.0
                    if info.get("memory_info"):
                        mem_mb = round(info["memory_info"].rss / (1024 * 1024), 2)
                    cmdline = " ".join(info.get("cmdline") or [])[:256]
                    procs.append(
                        ProcessInfo(
                            pid=int(info["pid"]),
                            name=name,
                            status=str(info.get("status", "unknown")),
                            cpu_percent=float(info.get("cpu_percent", 0.0) or 0.0),
                            memory_mb=mem_mb,
                            username=info.get("username", "") or "",
                            cmdline=cmdline,
                        )
                    )
                except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
                    continue

            key_fn = (
                (lambda p: p.memory_mb) if sort_by == "memory" else (lambda p: p.cpu_percent)
            )
            procs.sort(key=key_fn, reverse=True)
            self._log.info("processes_listed", count=len(procs))
            return procs[: max(0, top_n)]
        except Exception as exc:
            self._log.error("list_processes_error", error=str(exc))
            return []

    def kill_process(self, pid: int, force: bool = False) -> Dict[str, Any]:
        """
        Terminate a process by PID.

        Args:
            pid:   Process ID to terminate.
            force: If True, send SIGKILL (Unix) or TerminateProcess (Windows).

        Returns:
            dict with keys: pid, killed (bool), error (str or None).
        """
        try:
            if pid <= 0:
                return {"pid": pid, "killed": False, "error": "Invalid PID (must be > 0)."}
            proc = psutil.Process(pid)
            name = proc.name()
            if force:
                proc.kill()
            else:
                proc.terminate()
            self._log.info("process_killed", pid=pid, name=name, force=force)
            return {"pid": pid, "name": name, "killed": True, "error": None}
        except psutil.NoSuchProcess:
            return {"pid": pid, "killed": False, "error": "Process not found"}
        except psutil.AccessDenied:
            return {"pid": pid, "killed": False, "error": "Access denied"}
        except Exception as exc:
            self._log.error("kill_process_error", pid=pid, error=str(exc))
            return {"pid": pid, "killed": False, "error": str(exc)}

    # ------------------------------------------------------------------
    # Service management
    # ------------------------------------------------------------------

    def check_service_status(self, service_name: str) -> ServiceStatusResult:
        """
        Check whether a system service is running.

        On Linux uses systemctl; on Windows uses sc query.

        Args:
            service_name: Name of the service (e.g. 'nginx', 'sshd').

        Returns:
            ServiceStatusResult (subclass of models.schemas.ServiceInfo).
        """
        try:
            if not service_name or not service_name.strip():
                return ServiceStatusResult(
                    name=service_name,
                    status=SchemaServiceStatus.UNKNOWN,
                    active=False,
                    error="Service name must not be empty.",
                )

            if self._is_windows:
                result = subprocess.run(
                    ["sc", "query", service_name],
                    capture_output=True,
                    text=True,
                    timeout=10,
                )
                if result.returncode != 0:
                    return ServiceStatusResult(
                        name=service_name,
                        status=SchemaServiceStatus.UNKNOWN,
                        active=False,
                        error=(result.stderr or result.stdout).strip() or "Service query failed",
                    )
                running = "RUNNING" in result.stdout
                paused = "PAUSED" in result.stdout
                svc_status = (
                    SchemaServiceStatus.RUNNING
                    if running
                    else (
                        SchemaServiceStatus.DEGRADED
                        if paused
                        else SchemaServiceStatus.STOPPED
                    )
                )
                return ServiceStatusResult(
                    name=service_name,
                    status=svc_status,
                    active=running,
                )

            result = subprocess.run(
                ["systemctl", "is-active", service_name],
                capture_output=True,
                text=True,
                timeout=10,
            )
            raw_status = result.stdout.strip().lower()
            active = raw_status == "active"

            if active:
                svc_status = SchemaServiceStatus.RUNNING
            elif raw_status in ("inactive", "dead"):
                svc_status = SchemaServiceStatus.STOPPED
            elif raw_status in ("failed", "activating", "deactivating", "reloading"):
                svc_status = SchemaServiceStatus.DEGRADED
            else:
                svc_status = SchemaServiceStatus.UNKNOWN

            enabled_result = subprocess.run(
                ["systemctl", "is-enabled", service_name],
                capture_output=True,
                text=True,
                timeout=10,
            )
            enabled = enabled_result.stdout.strip().lower() == "enabled"

            return ServiceStatusResult(
                name=service_name,
                status=svc_status,
                active=active,
                enabled=enabled,
            )
        except subprocess.TimeoutExpired:
            return ServiceStatusResult(
                name=service_name,
                status=SchemaServiceStatus.UNKNOWN,
                active=False,
                error="Command timed out",
            )
        except FileNotFoundError as exc:
            return ServiceStatusResult(
                name=service_name,
                status=SchemaServiceStatus.UNKNOWN,
                active=False,
                error=str(exc),
            )
        except Exception as exc:
            self._log.error("check_service_error", service=service_name, error=str(exc))
            return ServiceStatusResult(
                name=service_name,
                status=SchemaServiceStatus.UNKNOWN,
                active=False,
                error=str(exc),
            )

    def restart_service(self, service_name: str) -> Dict[str, Any]:
        """
        Restart a system service.

        On Linux uses `systemctl restart`; on Windows uses `net stop` / `net start`.

        Args:
            service_name: Name of the service to restart.

        Returns:
            dict with keys: service, success (bool), output (str), error (str or None).
        """
        try:
            if not service_name or not service_name.strip():
                return {
                    "service": service_name,
                    "success": False,
                    "output": "",
                    "error": "Service name must not be empty.",
                }

            if self._is_windows:
                stop = subprocess.run(
                    ["net", "stop", service_name],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                start = subprocess.run(
                    ["net", "start", service_name],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                success = start.returncode == 0
                output = stop.stdout + start.stdout
                error = (stop.stderr + start.stderr).strip() or None
            else:
                result = subprocess.run(
                    ["systemctl", "restart", service_name],
                    capture_output=True,
                    text=True,
                    timeout=30,
                )
                success = result.returncode == 0
                output = result.stdout
                error = result.stderr.strip() or None

            self._log.info("service_restarted", service=service_name, success=success)
            return {
                "service": service_name,
                "success": success,
                "output": output,
                "error": error,
            }
        except Exception as exc:
            self._log.error("restart_service_error", service=service_name, error=str(exc))
            return {
                "service": service_name,
                "success": False,
                "output": "",
                "error": str(exc),
            }

    # ------------------------------------------------------------------
    # Script execution
    # ------------------------------------------------------------------

    def run_script(
        self,
        script_path: str,
        args: Optional[Union[List[str], str]] = None,
        timeout: float = 120.0,
        cwd: Optional[str] = None,
        env: Optional[Dict[str, str]] = None,
    ) -> ScriptResult:
        """
        Execute a local script and capture its output.

        Args:
            script_path: Absolute or relative path to the script.
            args:        Arguments to pass to the script (list of strings or string).
            timeout:     Max seconds to wait (default: 120).
            cwd:         Working directory for the script.
            env:         Extra environment variables (merged with current env).

        Returns:
            ScriptResult with stdout, stderr, exit_code, and success flag.
        """
        if isinstance(args, str):
            parsed_args = shlex.split(args) if args.strip() else []
        elif args is None:
            parsed_args = []
        else:
            parsed_args = [str(a) for a in args]

        if not script_path or not script_path.strip():
            return ScriptResult(
                script_path=script_path,
                args=parsed_args,
                stdout="",
                stderr="script_path must not be empty.",
                exit_code=-1,
                success=False,
            )

        cmd = [script_path] + parsed_args
        run_env = {**os.environ, **(env or {})}
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout,
                cwd=cwd,
                env=run_env,
            )
            self._log.info(
                "script_executed",
                script=script_path,
                exit_code=result.returncode,
            )
            return ScriptResult(
                script_path=script_path,
                args=parsed_args,
                stdout=result.stdout,
                stderr=result.stderr,
                exit_code=result.returncode,
                success=(result.returncode == 0),
            )
        except subprocess.TimeoutExpired:
            return ScriptResult(
                script_path=script_path,
                args=parsed_args,
                stdout="",
                stderr=f"Script timed out after {timeout}s",
                exit_code=-1,
                success=False,
            )
        except Exception as exc:
            self._log.error("run_script_error", script=script_path, error=str(exc))
            return ScriptResult(
                script_path=script_path,
                args=parsed_args,
                stdout="",
                stderr=str(exc),
                exit_code=-1,
                success=False,
            )

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    def _run(
        self,
        action: str = "get_system_info",
        path: str = "/",
        interval: float = 1.0,
        filter_name: str = "",
        top_n: int = 25,
        sort_by: str = "memory",
        pid: int = 0,
        force: bool = False,
        service_name: str = "",
        script_path: str = "",
        args: str = "",
        timeout: float = 120.0,
    ) -> Any:
        """Execute a local system operation for CrewAI agents."""
        try:
            act = action.lower().strip()
            if act == "get_disk_usage":
                return [d.model_dump() for d in self.get_disk_usage(path)]
            if act == "get_memory_usage":
                return self.get_memory_usage().model_dump()
            if act == "get_cpu_usage":
                return self.get_cpu_usage(interval).model_dump()
            if act == "list_processes":
                return [
                    p.model_dump()
                    for p in self.list_processes(filter_name or None, top_n, sort_by)
                ]
            if act == "kill_process":
                return self.kill_process(pid, force)
            if act == "check_service_status":
                return self.check_service_status(service_name).model_dump(mode="json")
            if act == "restart_service":
                return self.restart_service(service_name)
            if act == "run_script":
                return self.run_script(script_path, args=args, timeout=timeout).model_dump()
            return self.get_system_info().model_dump(mode="json")
        except Exception as exc:
            self._log.error("system_tool_run_error", action=action, error=str(exc))
            return {"action": action, "success": False, "error": str(exc)}

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [
            system_get_disk_usage,
            system_get_memory_usage,
            system_get_cpu_usage,
            system_list_processes,
            system_kill_process,
            system_check_service_status,
            system_restart_service,
            system_run_script,
        ]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers
# ---------------------------------------------------------------------------


@tool
def system_get_disk_usage(path: str = "/") -> list:
    """
    Get disk usage for the local agent host.

    Returns usage statistics for all disk partitions (or a specific path).

    Args:
        path: Mountpoint or path to query (default: '/' for all partitions).

    Returns:
        List of dicts with mountpoint, total_gb, used_gb, free_gb, percent_used.
    """
    return [d.model_dump() for d in SystemTool().get_disk_usage(path)]


@tool
def system_get_memory_usage() -> dict:
    """
    Get current RAM and swap usage for the local agent host.

    Returns:
        dict with total_gb, available_gb, used_gb, percent_used, and swap fields.
    """
    return SystemTool().get_memory_usage().model_dump()


@tool
def system_get_cpu_usage(interval: float = 1.0) -> dict:
    """
    Get CPU utilisation for the local agent host, sampled over *interval* seconds.

    Args:
        interval: Sampling window in seconds (default: 1.0).

    Returns:
        dict with percent_total, per_cpu_percent list, load averages, and cpu count.
    """
    return SystemTool().get_cpu_usage(interval).model_dump()


@tool
def system_list_processes(filter_name: str = "", top_n: int = 25, sort_by: str = "memory") -> list:
    """
    List running processes on the local agent host.

    Args:
        filter_name: Filter by process name substring (empty = all processes).
        top_n:       Maximum processes to return (default: 25).
        sort_by:     Sort order — 'memory' or 'cpu' (default: 'memory').

    Returns:
        List of dicts with pid, name, status, cpu_percent, memory_mb, username.
    """
    return [
        p.model_dump()
        for p in SystemTool().list_processes(filter_name or None, top_n, sort_by)
    ]


@tool
def system_kill_process(pid: int, force: bool = False) -> dict:
    """
    Terminate a running process on the local agent host by its PID.

    Args:
        pid:   Process ID to terminate.
        force: If True, force-kill (SIGKILL on Unix); otherwise graceful terminate.

    Returns:
        dict with pid, killed (bool), and error (if any).
    """
    return SystemTool().kill_process(pid, force)


@tool
def system_check_service_status(service_name: str) -> dict:
    """
    Check whether a system service is running on the local agent host.

    Works with systemd (Linux) and Windows Service Control Manager.

    Args:
        service_name: Name of the service (e.g. 'nginx', 'postgresql').

    Returns:
        dict with name, status, active (bool), enabled (bool or None), error.
    """
    return SystemTool().check_service_status(service_name).model_dump(mode="json")


@tool
def system_restart_service(service_name: str) -> dict:
    """
    Restart a system service on the local agent host.

    Works with systemd (Linux) and Windows SCM.

    Args:
        service_name: Name of the service to restart.

    Returns:
        dict with service, success (bool), output, and error.
    """
    return SystemTool().restart_service(service_name)


@tool
def system_run_script(
    script_path: str,
    script_args: str = "",
    timeout: float = 120.0,
    cwd: str = "",
) -> dict:
    """
    Execute a local script on the agent host and capture its output.

    Args:
        script_path: Path to the script to run.
        script_args: Space-separated arguments to pass to the script.
        timeout:     Timeout in seconds (default: 120).
        cwd:         Working directory (defaults to current directory).

    Returns:
        dict with script_path, args, stdout, stderr, exit_code, success.
    """
    parsed_args = shlex.split(script_args) if script_args.strip() else []
    return SystemTool().run_script(
        script_path=script_path,
        args=parsed_args,
        timeout=timeout,
        cwd=cwd or None,
    ).model_dump()
