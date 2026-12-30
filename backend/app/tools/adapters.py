"""
Simulated Enterprise Infrastructure State Adapter and Category 1/2 tool handlers.

Every tool operates exclusively against ``SystemConfiguration(key="sim_infra_state")``
in the database and explicitly marks outputs with ``is_simulated=True`` and
``data_source="simulated_infrastructure_adapter"`` so simulated telemetry is never
presented as real enterprise infrastructure output.
"""

from __future__ import annotations

import copy
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.db.base import utc_now
from app.db.models import SystemConfiguration
from app.db.seed import default_sim_infra_state

DATA_SOURCE = "simulated_infrastructure_adapter"
SIM_INFRA_CONFIG_KEY = "sim_infra_state"
_MAX_RECENT_LOGS = 50


def _base_output(
    tool_name: str,
    *,
    success: bool,
    message: str,
    **fields: Any,
) -> dict[str, Any]:
    """Build standardized simulated tool output with mandatory provenance markers."""
    payload: dict[str, Any] = {
        "tool_name": tool_name,
        "success": bool(success),
        "is_simulated": True,
        "simulated": True,
        "data_source": DATA_SOURCE,
        "timestamp": utc_now().isoformat(),
        "message": f"[SIMULATED] {message}",
    }
    payload.update(fields)
    return payload


def _append_host_log(host_data: dict[str, Any], log_line: str) -> None:
    logs = list(host_data.get("recent_logs") or [])
    logs.append(log_line)
    if len(logs) > _MAX_RECENT_LOGS:
        logs = logs[-_MAX_RECENT_LOGS:]
    host_data["recent_logs"] = logs


def _refresh_host_status(state: dict[str, Any], hostname: str) -> None:
    """Recompute host overall health when services, disk, and linked accounts are healthy."""
    hosts = state.get("hosts", {})
    host_data = hosts.get(hostname)
    if not host_data:
        return
    if host_data.get("quarantined") or host_data.get("status") == "quarantined":
        host_data["status"] = "quarantined"
        return

    services = host_data.get("services") or {}
    all_services_healthy = all(
        svc.get("status") == "running" and float(svc.get("error_rate_pct", 0.0)) < 2.0
        for svc in services.values()
    )
    disk_ok = float(host_data.get("disk_pct", 0.0)) < 85.0
    accounts = state.get("accounts") or {}
    linked_accounts_ok = all(
        not acct.get("locked", False) and not acct.get("mfa_sync_error", False)
        for acct in accounts.values()
        if acct.get("directory_host") == hostname
    )

    if all_services_healthy and disk_ok and linked_accounts_ok:
        host_data["status"] = "healthy"
    else:
        host_data["status"] = "degraded"


def _find_account_key(accounts: dict[str, Any], username: str) -> str | None:
    if username in accounts:
        return username
    lowered = username.lower()
    for key in accounts:
        if key.lower() == lowered:
            return key
    return None


class SimulatedInfraAdapter:
    """
    Database-backed adapter managing simulated enterprise hosts and directory accounts
    inside ``SystemConfiguration(key="sim_infra_state")``.
    """

    @staticmethod
    def _load_or_init_config(db: Session) -> SystemConfiguration:
        row = db.scalar(
            select(SystemConfiguration).where(SystemConfiguration.key == SIM_INFRA_CONFIG_KEY)
        )
        if row is None:
            row = SystemConfiguration(
                key=SIM_INFRA_CONFIG_KEY,
                value_json=default_sim_infra_state(),
                description=(
                    "Simulated enterprise host, service, and directory state for "
                    "diagnostic and remediation adapters."
                ),
            )
            db.add(row)
            db.flush()
        return row

    @classmethod
    def get_state(cls, db: Session) -> dict[str, Any]:
        """Return a deep copy of the simulated infrastructure state dictionary."""
        row = cls._load_or_init_config(db)
        raw = row.value_json if isinstance(row.value_json, dict) else default_sim_infra_state()
        state = copy.deepcopy(raw)
        state.setdefault("hosts", {})
        state.setdefault("accounts", {})
        return state

    @classmethod
    def save_state(
        cls,
        db: Session,
        state: dict[str, Any],
        *,
        updated_by_id: str | None = None,
    ) -> dict[str, Any]:
        """Persist updated state using copy-on-write JSON replacement + ``flag_modified``."""
        row = cls._load_or_init_config(db)
        persisted = copy.deepcopy(state)
        row.value_json = persisted
        if updated_by_id is not None:
            row.updated_by_id = updated_by_id
        flag_modified(row, "value_json")
        db.add(row)
        db.flush()
        return copy.deepcopy(persisted)

    # ------------------------------------------------------------------
    # Category 1 Diagnostic Handlers (Read-Only)
    # ------------------------------------------------------------------

    @classmethod
    def network_ping(cls, db: Session, *, host: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "network_ping",
                success=False,
                message=f"Host '{host}' not found in simulated infrastructure inventory.",
                host=host,
                reachable=False,
                packet_loss_pct=100.0,
                latency_ms=None,
                error=f"Unknown simulated host '{host}'.",
            )
        if host_data.get("quarantined") or host_data.get("status") == "quarantined":
            return _base_output(
                "network_ping",
                success=True,
                message=f"Ping blocked: host '{host}' is currently quarantined.",
                host=host,
                ip=host_data.get("ip"),
                reachable=False,
                quarantined=True,
                host_status="quarantined",
                packet_loss_pct=100.0,
                latency_ms=None,
            )
        return _base_output(
            "network_ping",
            success=True,
            message=f"Host '{host}' ({host_data.get('ip')}) responded in {host_data.get('latency_ms')}ms.",
            host=host,
            ip=host_data.get("ip"),
            reachable=True,
            host_status=host_data.get("status"),
            latency_ms=host_data.get("latency_ms", 0.0),
            packet_loss_pct=host_data.get("packet_loss_pct", 0.0),
        )

    @classmethod
    def dns_lookup(cls, db: Session, *, host: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "dns_lookup",
                success=False,
                message=f"DNS resolution failed (NXDOMAIN) for '{host}'.",
                host=host,
                resolved=False,
                ip=None,
                error=f"Host '{host}' has no simulated DNS A record.",
            )
        dns_ok = bool(host_data.get("dns_ok", True))
        return _base_output(
            "dns_lookup",
            success=dns_ok,
            message=(
                f"Resolved '{host}' -> {host_data.get('ip')}."
                if dns_ok
                else f"DNS lookup failed for '{host}'."
            ),
            host=host,
            dns_ok=dns_ok,
            resolved=dns_ok,
            ip=host_data.get("ip") if dns_ok else None,
            record_type="A",
            ttl=300,
        )

    @classmethod
    def check_port(cls, db: Session, *, host: str, port: int) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "check_port",
                success=False,
                message=f"Host '{host}' not found for TCP port check {port}.",
                host=host,
                port=port,
                port_open=False,
                listening=False,
                error=f"Unknown simulated host '{host}'.",
            )
        if host_data.get("quarantined") or host_data.get("status") == "quarantined":
            return _base_output(
                "check_port",
                success=True,
                message=f"Port {port} unreachable on '{host}' (host quarantined).",
                host=host,
                port=port,
                port_open=False,
                listening=False,
                quarantined=True,
                status="quarantined",
            )
        open_ports = set(host_data.get("open_ports") or [])
        services = host_data.get("services") or {}
        bound_services = [
            (svc_name, svc_info)
            for svc_name, svc_info in services.items()
            if svc_info.get("port") == port
        ]
        if bound_services:
            listening = any(svc_info.get("status") == "running" for _, svc_info in bound_services)
            service_name, svc_info = bound_services[0]
            service_status = svc_info.get("status")
        else:
            listening = port in open_ports
            service_name = None
            service_status = None

        return _base_output(
            "check_port",
            success=True,
            message=(
                f"Port {port}/tcp on '{host}' is {'OPEN/LISTENING' if listening else 'CLOSED'}."
            ),
            host=host,
            port=port,
            port_open=listening,
            listening=listening,
            status="open" if listening else "closed",
            bound_service=service_name,
            bound_service_status=service_status,
        )

    @classmethod
    def http_health_check(cls, db: Session, *, host: str, path: str = "/health") -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "http_health_check",
                success=False,
                message=f"Host '{host}' not found for HTTP health check '{path}'.",
                host=host,
                path=path,
                healthy=False,
                http_status=None,
                error=f"Unknown simulated host '{host}'.",
            )
        if host_data.get("quarantined") or host_data.get("status") == "quarantined":
            return _base_output(
                "http_health_check",
                success=True,
                message=f"HTTP probe to '{host}{path}' failed: host is quarantined.",
                host=host,
                path=path,
                healthy=False,
                quarantined=True,
                http_status=503,
                status="quarantined",
            )

        services = host_data.get("services") or {}
        http_services = [
            (name, info)
            for name, info in services.items()
            if "http_status" in info or info.get("port") in (80, 443, 8080)
        ]
        if not http_services:
            return _base_output(
                "http_health_check",
                success=True,
                message=f"Host '{host}' exposes no HTTP health endpoint.",
                host=host,
                path=path,
                healthy=False,
                http_status=404,
                status="no_http_service",
            )

        unhealthy_svc = next(
            (
                (name, info)
                for name, info in http_services
                if info.get("status") != "running" or int(info.get("http_status", 200)) >= 400
            ),
            None,
        )
        if unhealthy_svc is not None:
            svc_name, svc_info = unhealthy_svc
            code = int(svc_info.get("http_status") or 502)
            return _base_output(
                "http_health_check",
                success=True,
                message=f"HTTP health check '{host}{path}' returned {code} ({svc_name}: {svc_info.get('status')}).",
                host=host,
                path=path,
                service=svc_name,
                service_status=svc_info.get("status"),
                http_status=code,
                healthy=False,
                status="unhealthy",
                response_time_ms=host_data.get("latency_ms", 0.0),
            )

        svc_name, svc_info = http_services[0]
        code = int(svc_info.get("http_status") or 200)
        return _base_output(
            "http_health_check",
            success=True,
            message=f"HTTP health check '{host}{path}' returned {code} OK.",
            host=host,
            path=path,
            service=svc_name,
            service_status=svc_info.get("status"),
            http_status=code,
            healthy=True,
            status="healthy",
            response_time_ms=host_data.get("latency_ms", 0.0),
        )

    @classmethod
    def get_host_metrics(cls, db: Session, *, host: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "get_host_metrics",
                success=False,
                message=f"Host '{host}' not found in simulated telemetry.",
                host=host,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        return _base_output(
            "get_host_metrics",
            success=True,
            message=f"Collected metrics for '{host}' (status={host_data.get('status')}).",
            host=host,
            ip=host_data.get("ip"),
            os=host_data.get("os"),
            role=host_data.get("role"),
            host_status=host_data.get("status"),
            quarantined=bool(host_data.get("quarantined", False)),
            cpu_pct=host_data.get("cpu_pct"),
            memory_pct=host_data.get("memory_pct"),
            disk_pct=host_data.get("disk_pct"),
            temp_logs_gb=host_data.get("temp_logs_gb", 0.0),
            latency_ms=host_data.get("latency_ms"),
            packet_loss_pct=host_data.get("packet_loss_pct", 0.0),
            ssl_days_remaining=host_data.get("ssl_days_remaining"),
            services_summary={name: info.get("status") for name, info in services.items()},
        )

    @classmethod
    def check_service_status(cls, db: Session, *, host: str, service: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "check_service_status",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        svc = services.get(service)
        if svc is None:
            return _base_output(
                "check_service_status",
                success=False,
                message=f"Service '{service}' not registered on host '{host}'.",
                host=host,
                service=service,
                available_services=sorted(services.keys()),
                error=f"Service '{service}' not found on '{host}'.",
            )
        svc_status = svc.get("status", "unknown")
        err_rate = float(svc.get("error_rate_pct", 0.0))
        healthy = svc_status == "running" and err_rate < 2.0
        return _base_output(
            "check_service_status",
            success=True,
            message=f"Service '{service}' on '{host}' is '{svc_status}' (error_rate={err_rate}%).",
            host=host,
            service=service,
            service_status=svc_status,
            status=svc_status,
            healthy=healthy,
            pid=svc.get("pid"),
            port=svc.get("port"),
            error_rate_pct=err_rate,
            http_status=svc.get("http_status"),
            active_connections=svc.get("active_connections"),
            max_connections=svc.get("max_connections"),
        )

    @classmethod
    def inspect_logs(
        cls, db: Session, *, host: str, service: str = "", lines: int = 20
    ) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "inspect_logs",
                success=False,
                message=f"Host '{host}' not found for log inspection.",
                host=host,
                service=service,
                logs=[],
                error=f"Unknown simulated host '{host}'.",
            )
        all_logs = list(host_data.get("recent_logs") or [])
        if service:
            needle = service.lower()
            filtered = [line for line in all_logs if needle in line.lower()]
        else:
            filtered = all_logs
        selected = filtered[-lines:]
        error_count = sum(1 for line in selected if "ERROR" in line or "CRITICAL" in line)
        warning_count = sum(1 for line in selected if "WARN" in line)
        return _base_output(
            "inspect_logs",
            success=True,
            message=f"Retrieved {len(selected)} log line(s) from '{host}'.",
            host=host,
            service=service,
            lines_requested=lines,
            line_count=len(selected),
            logs=selected,
            error_count=error_count,
            warning_count=warning_count,
        )

    @classmethod
    def check_disk_usage(cls, db: Session, *, host: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "check_disk_usage",
                success=False,
                message=f"Host '{host}' not found for disk inspection.",
                host=host,
                error=f"Unknown simulated host '{host}'.",
            )
        disk_pct = float(host_data.get("disk_pct", 0.0))
        temp_logs_gb = float(host_data.get("temp_logs_gb", 0.0))
        disk_pressure = disk_pct >= 85.0
        critical_disk = disk_pct >= 90.0
        disk_status = "critical" if critical_disk else ("warning" if disk_pressure else "healthy")
        return _base_output(
            "check_disk_usage",
            success=True,
            message=f"Disk usage on '{host}' is {disk_pct:.1f}% ({disk_status}).",
            host=host,
            disk_pct=disk_pct,
            temp_logs_gb=temp_logs_gb,
            disk_pressure=disk_pressure,
            critical_disk=critical_disk,
            mount_point="/var/log" if temp_logs_gb > 0 else "/",
            status=disk_status,
        )

    @classmethod
    def get_account_status(cls, db: Session, *, username: str) -> dict[str, Any]:
        state = cls.get_state(db)
        accounts = state["accounts"]
        key = _find_account_key(accounts, username)
        if key is None:
            return _base_output(
                "get_account_status",
                success=False,
                message=f"Directory account '{username}' not found.",
                username=username,
                found=False,
                error=f"Unknown simulated account '{username}'.",
            )
        acct = accounts[key]
        return _base_output(
            "get_account_status",
            success=True,
            message=f"Account '{key}' status is '{acct.get('status')}' (locked={acct.get('locked')}).",
            username=key,
            found=True,
            account_status=acct.get("status"),
            status=acct.get("status"),
            locked=bool(acct.get("locked", False)),
            failed_attempts=int(acct.get("failed_attempts", 0)),
            mfa_enrolled=bool(acct.get("mfa_enrolled", False)),
            mfa_sync_error=bool(acct.get("mfa_sync_error", False)),
            password_expired=bool(acct.get("password_expired", False)),
            directory_host=acct.get("directory_host", "auth01.prod"),
        )

    @classmethod
    def check_mfa_status(cls, db: Session, *, username: str) -> dict[str, Any]:
        state = cls.get_state(db)
        accounts = state["accounts"]
        key = _find_account_key(accounts, username)
        if key is None:
            return _base_output(
                "check_mfa_status",
                success=False,
                message=f"Directory account '{username}' not found for MFA check.",
                username=username,
                found=False,
                error=f"Unknown simulated account '{username}'.",
            )
        acct = accounts[key]
        enrolled = bool(acct.get("mfa_enrolled", False))
        sync_error = bool(acct.get("mfa_sync_error", False))
        healthy = enrolled and not sync_error
        return _base_output(
            "check_mfa_status",
            success=True,
            message=(
                f"MFA status for '{key}': enrolled={enrolled}, sync_error={sync_error}."
            ),
            username=key,
            found=True,
            mfa_enrolled=enrolled,
            mfa_sync_error=sync_error,
            healthy=healthy,
            status="healthy" if healthy else "degraded",
            directory_host=acct.get("directory_host", "auth01.prod"),
        )

    @classmethod
    def get_app_diagnostics(
        cls, db: Session, *, host: str, service: str = ""
    ) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "get_app_diagnostics",
                success=False,
                message=f"Host '{host}' not found for application diagnostics.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        if service:
            if service not in services:
                return _base_output(
                    "get_app_diagnostics",
                    success=False,
                    message=f"Service '{service}' not found on host '{host}'.",
                    host=host,
                    service=service,
                    error=f"Service '{service}' not registered on '{host}'.",
                )
            selected_services = {service: services[service]}
        else:
            selected_services = dict(services)

        logs = list(host_data.get("recent_logs") or [])
        if service:
            logs = [line for line in logs if service.lower() in line.lower()]
        recent_errors = [
            line for line in logs if "ERROR" in line or "CRITICAL" in line or "WARN" in line
        ][-10:]
        healthy = (
            host_data.get("status") == "healthy"
            and all(
                info.get("status") == "running" and float(info.get("error_rate_pct", 0.0)) < 2.0
                for info in selected_services.values()
            )
        )
        statuses = [str(info.get("status") or "") for info in selected_services.values()]
        if "stopped" in statuses:
            aggregate_svc_status = "stopped"
        elif "degraded" in statuses:
            aggregate_svc_status = "degraded"
        else:
            aggregate_svc_status = "running" if statuses else str(host_data.get("status") or "unknown")
        http_codes = [
            int(info["http_status"])
            for info in selected_services.values()
            if info.get("http_status") is not None
        ]
        worst_http_status = max(http_codes) if http_codes else None
        max_error_rate = max(
            (float(info.get("error_rate_pct", 0.0)) for info in selected_services.values()),
            default=0.0,
        )
        return _base_output(
            "get_app_diagnostics",
            success=True,
            message=f"Application diagnostics collected for '{host}'.",
            host=host,
            service=service,
            host_status=host_data.get("status"),
            service_status=aggregate_svc_status,
            status=aggregate_svc_status,
            http_status=worst_http_status,
            error_rate_pct=max_error_rate,
            quarantined=bool(host_data.get("quarantined", False)),
            cpu_pct=host_data.get("cpu_pct"),
            memory_pct=host_data.get("memory_pct"),
            latency_ms=host_data.get("latency_ms"),
            services=selected_services,
            recent_errors=recent_errors,
            healthy=healthy,
        )

    # ------------------------------------------------------------------
    # Category 1 Low-Risk Autonomous Remediation
    # ------------------------------------------------------------------

    @classmethod
    def clear_stale_cache(cls, db: Session, *, host: str, service: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "clear_stale_cache",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        svc = services.get(service)
        if svc is None:
            return _base_output(
                "clear_stale_cache",
                success=False,
                message=f"Service '{service}' not found on host '{host}'.",
                host=host,
                service=service,
                error=f"Service '{service}' not found on '{host}'.",
            )

        prev_latency = float(host_data.get("latency_ms", 0.0))
        if svc.get("status") == "running":
            host_data["latency_ms"] = round(min(prev_latency, 8.5), 2)
            svc["error_rate_pct"] = round(min(float(svc.get("error_rate_pct", 0.0)), 0.1), 2)
        svc["cache_cleared_at"] = utc_now().isoformat()
        _append_host_log(
            host_data,
            f"INFO {service}: [SIMULATED] stale cache flushed safely without service interruption",
        )
        cls.save_state(db, state)
        return _base_output(
            "clear_stale_cache",
            success=True,
            message=f"Cleared stale cache for '{service}' on '{host}' without outage.",
            host=host,
            service=service,
            cache_cleared=True,
            previous_latency_ms=prev_latency,
            latency_ms=host_data.get("latency_ms"),
            service_status=svc.get("status"),
        )

    # ------------------------------------------------------------------
    # Category 2 Sensitive Remediation Handlers (Approval Required)
    # ------------------------------------------------------------------

    @classmethod
    def restart_service(
        cls, db: Session, *, host: str, service: str, graceful: bool = True
    ) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "restart_service",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        svc = services.get(service)
        if svc is None:
            return _base_output(
                "restart_service",
                success=False,
                message=f"Service '{service}' not found on host '{host}'.",
                host=host,
                service=service,
                error=f"Service '{service}' not found on '{host}'.",
            )

        if host_data.get("simulate_restart_failure") is True or svc.get("simulate_restart_failure") is True:
            _append_host_log(
                host_data,
                f"ERROR {service}: [SIMULATED] restart failed due to persistent startup fault",
            )
            cls.save_state(db, state)
            return _base_output(
                "restart_service",
                success=False,
                message=f"Failed to restart '{service}' on '{host}' (simulated restart failure active).",
                host=host,
                service=service,
                graceful=graceful,
                service_status=svc.get("status"),
                error=f"Simulated restart failure on {host}/{service}.",
            )

        previous_status = svc.get("status")
        svc["status"] = "running"
        svc["pid"] = svc.get("pid") or 4801
        svc["error_rate_pct"] = 0.1
        if "http_status" in svc or svc.get("port") in (80, 443, 8080):
            svc["http_status"] = 200

        if float(host_data.get("cpu_pct", 0.0)) > 75.0:
            host_data["cpu_pct"] = 42.0
        if float(host_data.get("memory_pct", 0.0)) > 75.0:
            host_data["memory_pct"] = 58.0
        if float(host_data.get("latency_ms", 0.0)) > 50.0:
            host_data["latency_ms"] = 14.0
        host_data["packet_loss_pct"] = 0.0

        _refresh_host_status(state, host)
        _append_host_log(
            host_data,
            f"INFO {service}: [SIMULATED] service restarted (graceful={graceful}); status=running, error_rate=0.1%",
        )
        cls.save_state(db, state)

        return _base_output(
            "restart_service",
            success=True,
            message=f"Service '{service}' on '{host}' restarted successfully (running).",
            host=host,
            service=service,
            graceful=graceful,
            previous_status=previous_status,
            service_status=svc["status"],
            http_status=svc.get("http_status"),
            error_rate_pct=svc["error_rate_pct"],
            host_status=host_data.get("status"),
        )

    @classmethod
    def clear_temp_logs(
        cls, db: Session, *, host: str, path: str = "/var/log"
    ) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "clear_temp_logs",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                path=path,
                error=f"Unknown simulated host '{host}'.",
            )

        previous_disk_pct = float(host_data.get("disk_pct", 0.0))
        previous_temp_logs_gb = float(host_data.get("temp_logs_gb", 0.0))
        new_disk_pct = round(min(54.0, previous_disk_pct), 1) if previous_disk_pct > 54.0 else previous_disk_pct
        host_data["disk_pct"] = new_disk_pct
        host_data["temp_logs_gb"] = 0.0
        if float(host_data.get("cpu_pct", 0.0)) > 65.0:
            host_data["cpu_pct"] = 44.0

        _refresh_host_status(state, host)
        _append_host_log(
            host_data,
            f"INFO logrotate: [SIMULATED] cleared temporary logs at {path}; disk usage reduced from {previous_disk_pct:.1f}% to {new_disk_pct:.1f}%",
        )
        cls.save_state(db, state)

        return _base_output(
            "clear_temp_logs",
            success=True,
            message=f"Cleared temporary logs under '{path}' on '{host}' (disk {previous_disk_pct:.1f}% -> {new_disk_pct:.1f}%).",
            host=host,
            path=path,
            previous_disk_pct=previous_disk_pct,
            new_disk_pct=new_disk_pct,
            reclaimed_gb=previous_temp_logs_gb,
            host_status=host_data.get("status"),
        )

    @classmethod
    def unlock_user_account(cls, db: Session, *, username: str) -> dict[str, Any]:
        state = cls.get_state(db)
        accounts = state["accounts"]
        key = _find_account_key(accounts, username)
        if key is None:
            return _base_output(
                "unlock_user_account",
                success=False,
                message=f"Directory account '{username}' not found.",
                username=username,
                error=f"Unknown simulated account '{username}'.",
            )
        acct = accounts[key]
        previous_status = acct.get("status")
        acct["locked"] = False
        acct["status"] = "active"
        acct["failed_attempts"] = 0

        directory_host = acct.get("directory_host", "auth01.prod")
        if directory_host in state["hosts"]:
            _append_host_log(
                state["hosts"][directory_host],
                f"INFO sso-idp: [SIMULATED] unlocked account {key}; failed_attempts reset to 0",
            )
            _refresh_host_status(state, directory_host)

        cls.save_state(db, state)
        return _base_output(
            "unlock_user_account",
            success=True,
            message=f"Unlocked directory account '{key}' (status='active', failed_attempts=0).",
            username=key,
            previous_status=previous_status,
            status="active",
            locked=False,
            failed_attempts=0,
            directory_host=directory_host,
        )

    @classmethod
    def reset_mfa_session(cls, db: Session, *, username: str) -> dict[str, Any]:
        state = cls.get_state(db)
        accounts = state["accounts"]
        key = _find_account_key(accounts, username)
        if key is None:
            return _base_output(
                "reset_mfa_session",
                success=False,
                message=f"Directory account '{username}' not found.",
                username=username,
                error=f"Unknown simulated account '{username}'.",
            )
        acct = accounts[key]
        acct["mfa_sync_error"] = False
        directory_host = acct.get("directory_host", "auth01.prod")
        if directory_host in state["hosts"]:
            _append_host_log(
                state["hosts"][directory_host],
                f"INFO sso-idp: [SIMULATED] MFA session reset and resynchronized for {key}",
            )
            _refresh_host_status(state, directory_host)

        cls.save_state(db, state)
        return _base_output(
            "reset_mfa_session",
            success=True,
            message=f"Reset MFA token synchronization for '{key}'.",
            username=key,
            mfa_enrolled=bool(acct.get("mfa_enrolled", True)),
            mfa_sync_error=False,
            directory_host=directory_host,
        )

    @classmethod
    def failover_service_node(cls, db: Session, *, host: str, service: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "failover_service_node",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        svc = services.get(service)
        if svc is None:
            return _base_output(
                "failover_service_node",
                success=False,
                message=f"Service '{service}' not found on host '{host}'.",
                host=host,
                service=service,
                error=f"Service '{service}' not found on '{host}'.",
            )

        svc["status"] = "running"
        svc["pid"] = svc.get("pid") or 5201
        svc["error_rate_pct"] = 0.05
        if "http_status" in svc or svc.get("port") in (80, 443, 8080):
            svc["http_status"] = 200
        svc["active_node"] = f"{host}-standby"
        host_data["latency_ms"] = min(float(host_data.get("latency_ms", 12.0)), 12.0)
        host_data["packet_loss_pct"] = 0.0

        _refresh_host_status(state, host)
        _append_host_log(
            host_data,
            f"INFO failover: [SIMULATED] failed over {service} on {host} to standby node {svc['active_node']}",
        )
        cls.save_state(db, state)
        return _base_output(
            "failover_service_node",
            success=True,
            message=f"Failed over '{service}' on '{host}' to standby node '{svc['active_node']}'.",
            host=host,
            service=service,
            active_node=svc["active_node"],
            service_status=svc["status"],
            http_status=svc.get("http_status"),
            host_status=host_data.get("status"),
        )

    @classmethod
    def quarantine_host(cls, db: Session, *, host: str, reason: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "quarantine_host",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                reason=reason,
                error=f"Unknown simulated host '{host}'.",
            )

        previous_status = host_data.get("status")
        host_data["quarantined"] = True
        host_data["status"] = "quarantined"
        host_data["quarantine_reason"] = reason
        host_data["quarantined_at"] = utc_now().isoformat()
        _append_host_log(
            host_data,
            f"WARN security: [SIMULATED] host {host} placed in quarantine ({reason})",
        )
        cls.save_state(db, state)
        return _base_output(
            "quarantine_host",
            success=True,
            message=f"Host '{host}' placed into simulated quarantine.",
            host=host,
            previous_status=previous_status,
            status="quarantined",
            quarantined=True,
            reason=reason,
        )

    @classmethod
    def rotate_service_secret(cls, db: Session, *, host: str, service: str) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "rotate_service_secret",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                service=service,
                error=f"Unknown simulated host '{host}'.",
            )
        services = host_data.get("services") or {}
        svc = services.get(service)
        if svc is None:
            return _base_output(
                "rotate_service_secret",
                success=False,
                message=f"Service '{service}' not found on host '{host}'.",
                host=host,
                service=service,
                error=f"Service '{service}' not found on '{host}'.",
            )

        new_version = int(svc.get("secret_version", 1)) + 1
        rotated_at = utc_now().isoformat()
        svc["secret_version"] = new_version
        svc["secret_rotated_at"] = rotated_at
        _append_host_log(
            host_data,
            f"INFO vault: [SIMULATED] rotated credential metadata for {service} on {host} (version={new_version})",
        )
        cls.save_state(db, state)
        return _base_output(
            "rotate_service_secret",
            success=True,
            message=f"Rotated credential metadata for '{service}' on '{host}' to version {new_version}.",
            host=host,
            service=service,
            secret_version=new_version,
            rotated_at=rotated_at,
        )

    @classmethod
    def apply_config_patch(
        cls, db: Session, *, host: str, parameter: str, value: int
    ) -> dict[str, Any]:
        state = cls.get_state(db)
        host_data = state["hosts"].get(host)
        if host_data is None:
            return _base_output(
                "apply_config_patch",
                success=False,
                message=f"Host '{host}' not found.",
                host=host,
                parameter=parameter,
                value=value,
                error=f"Unknown simulated host '{host}'.",
            )

        overrides = dict(host_data.get("config_overrides") or {})
        previous_value = overrides.get(parameter)
        overrides[parameter] = value
        host_data["config_overrides"] = overrides

        services = host_data.get("services") or {}
        for svc_info in services.values():
            if parameter == "max_connections" and "max_connections" in svc_info:
                svc_info["max_connections"] = value
                active = int(svc_info.get("active_connections", 0))
                if value > active and float(host_data.get("disk_pct", 0.0)) < 85.0:
                    svc_info["status"] = "running"
                    svc_info["error_rate_pct"] = 0.2

        _refresh_host_status(state, host)
        _append_host_log(
            host_data,
            f"INFO config: [SIMULATED] applied allowlisted config patch {parameter}={value} on {host}",
        )
        cls.save_state(db, state)
        return _base_output(
            "apply_config_patch",
            success=True,
            message=f"Applied config patch {parameter}={value} on '{host}'.",
            host=host,
            parameter=parameter,
            previous_value=previous_value,
            value=value,
            applied=True,
            host_status=host_data.get("status"),
        )


__all__ = ["DATA_SOURCE", "SIM_INFRA_CONFIG_KEY", "SimulatedInfraAdapter"]
