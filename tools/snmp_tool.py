"""
SNMP Tool — Poll SNMP OIDs for network device metrics (SNMP v2c and v3).

Compatible with both CrewAI BaseTool and LangChain @tool decorator.
Returns Pydantic SystemInfo / SystemMetrics models from models/schemas.py.
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Dict, List, Optional, Type

import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import SystemInfo, SystemMetrics

logger = structlog.get_logger(__name__)

# Standard OID constants
OID_SYSDESCR = "1.3.6.1.2.1.1.1.0"
OID_SYSUPTIME = "1.3.6.1.2.1.1.3.0"
OID_SYSCONTACT = "1.3.6.1.2.1.1.4.0"
OID_SYSNAME = "1.3.6.1.2.1.1.5.0"
OID_SYSLOCATION = "1.3.6.1.2.1.1.6.0"
OID_IF_TABLE = "1.3.6.1.2.1.2.2"
OID_CPU_LOAD = "1.3.6.1.4.1.2021.10.1.3"
OID_MEM_TOTAL = "1.3.6.1.4.1.2021.4.5.0"
OID_MEM_AVAIL = "1.3.6.1.4.1.2021.4.6.0"
OID_MEM_FREE = "1.3.6.1.4.1.2021.4.11.0"


class InterfaceStats(BaseModel):
    """Statistics for a single network interface polled via IF-MIB."""

    index: int
    description: str = ""
    admin_status: int = 0   # 1=up, 2=down, 3=testing
    oper_status: int = 0
    in_octets: int = 0
    out_octets: int = 0
    in_errors: int = 0
    out_errors: int = 0


class SNMPSystemInfo(SystemInfo):
    """
    SNMP-enriched SystemInfo extending models.schemas.SystemInfo.

    Preserves all standard SystemInfo fields (hostname, ip_address, os_name,
    uptime_seconds, metrics, is_reachable, created_at) alongside raw SNMP
    attributes and IF-MIB interface metrics.
    """

    sys_name: str = ""
    sys_descr: str = ""
    sys_uptime_ticks: int = 0
    sys_location: str = ""
    sys_contact: str = ""
    cpu_load_1min: float = 0.0
    cpu_load_5min: float = 0.0
    cpu_load_15min: float = 0.0
    mem_total_kb: int = 0
    mem_free_kb: int = 0
    mem_used_pct: float = 0.0
    interfaces: List[InterfaceStats] = Field(default_factory=list)
    raw_oids: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None


class SNMPv3Params(BaseModel):
    """Authentication and privacy parameters for SNMP v3 USM."""

    username: str
    auth_protocol: str = "SHA"         # SHA, SHA256, MD5, NONE
    auth_password: str = ""
    priv_protocol: str = "AES"         # AES, AES128, AES256, DES, NONE
    priv_password: str = ""
    security_level: str = "authPriv"   # noAuthNoPriv, authNoPriv, authPriv


class SNMPToolInput(BaseModel):
    """Input schema for CrewAI SNMPTool execution."""

    host: str = Field(..., description="Target device IP or hostname.")
    action: str = Field(
        default="get_system_info",
        description="Operation: 'get_system_info', 'get_cpu_memory', or 'get_interface_stats'.",
    )
    port: int = Field(default=161, description="SNMP UDP port (default: 161).")
    community: str = Field(default="public", description="SNMP v2c community string.")
    version: str = Field(default="v2c", description="SNMP version: 'v2c', '2c', 'v3', or '3'.")
    v3_username: str = Field(default="", description="SNMP v3 USM username.")
    v3_auth_protocol: str = Field(default="SHA", description="SNMP v3 auth protocol (SHA, MD5, SHA256).")
    v3_auth_password: str = Field(default="", description="SNMP v3 auth passphrase.")
    v3_priv_protocol: str = Field(default="AES", description="SNMP v3 priv protocol (AES, DES, AES256).")
    v3_priv_password: str = Field(default="", description="SNMP v3 privacy passphrase.")
    v3_security_level: str = Field(
        default="authPriv",
        description="SNMP v3 security level: 'noAuthNoPriv', 'authNoPriv', or 'authPriv'.",
    )


def _normalize_version(version: str) -> str:
    v = (version or "v2c").strip().lower()
    if v in ("3", "v3"):
        return "v3"
    if v in ("1", "v1"):
        return "v1"
    return "v2c"


def _build_auth_data(
    hlapi_mod: Any,
    community: str,
    version: str,
    v3_params: Optional[SNMPv3Params],
) -> Any:
    """Build CommunityData (v1/v2c) or UsmUserData (v3) from pysnmp hlapi."""
    norm_ver = _normalize_version(version)
    if norm_ver == "v3":
        if v3_params is None or not v3_params.username:
            raise ValueError("SNMP v3 requires v3_params with a non-empty username.")

        auth_map = {
            "MD5": getattr(hlapi_mod, "usmHMACMD5AuthProtocol", None),
            "SHA": getattr(hlapi_mod, "usmHMACSHAAuthProtocol", None),
            "SHA256": getattr(hlapi_mod, "usmHMAC192SHA256AuthProtocol", None),
            "SHA512": getattr(hlapi_mod, "usmHMAC384SHA512AuthProtocol", None),
            "NONE": getattr(hlapi_mod, "usmNoAuthProtocol", None),
        }
        priv_map = {
            "DES": getattr(hlapi_mod, "usmDESPrivProtocol", None),
            "AES": getattr(hlapi_mod, "usmAesCfb128Protocol", None),
            "AES128": getattr(hlapi_mod, "usmAesCfb128Protocol", None),
            "AES192": getattr(hlapi_mod, "usmAesCfb192Protocol", None),
            "AES256": getattr(hlapi_mod, "usmAesCfb256Protocol", None),
            "NONE": getattr(hlapi_mod, "usmNoPrivProtocol", None),
        }

        sec = v3_params.security_level
        no_auth = getattr(hlapi_mod, "usmNoAuthProtocol", None)
        no_priv = getattr(hlapi_mod, "usmNoPrivProtocol", None)

        if sec == "noAuthNoPriv":
            return hlapi_mod.UsmUserData(v3_params.username)
        if sec == "authNoPriv":
            auth_proto = auth_map.get(v3_params.auth_protocol.upper(), no_auth)
            return hlapi_mod.UsmUserData(
                v3_params.username,
                authKey=v3_params.auth_password or None,
                authProtocol=auth_proto,
            )

        auth_proto = auth_map.get(v3_params.auth_protocol.upper(), no_auth)
        priv_proto = priv_map.get(v3_params.priv_protocol.upper(), no_priv)
        return hlapi_mod.UsmUserData(
            v3_params.username,
            authKey=v3_params.auth_password or None,
            privKey=v3_params.priv_password or None,
            authProtocol=auth_proto,
            privProtocol=priv_proto,
        )

    mp_model = 0 if norm_ver == "v1" else 1
    return hlapi_mod.CommunityData(community or "public", mpModel=mp_model)


def _import_pysnmp_hlapi() -> tuple[Any, bool]:
    """
    Import pysnmp hlapi module.

    Returns (module, is_async_api).
    """
    try:
        from pysnmp import hlapi as hlapi_sync
        if hasattr(hlapi_sync, "getCmd") and hasattr(hlapi_sync, "CommunityData"):
            return hlapi_sync, False
    except ImportError:
        pass

    from pysnmp.hlapi import v3arch as v3_mod  # type: ignore[attr-defined]
    return v3_mod.asyncio, True


def _run_coro_sync(coro: Any) -> Any:
    """Execute an async coroutine safely from synchronous code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _parse_int(value: str, default: int = 0) -> int:
    try:
        cleaned = str(value).strip()
        if "(" in cleaned and ")" in cleaned:
            cleaned = cleaned.split("(")[-1].rstrip(")")
        return int(float(cleaned))
    except (ValueError, TypeError):
        return default


def _parse_float(value: str, default: float = 0.0) -> float:
    try:
        return float(str(value).strip())
    except (ValueError, TypeError):
        return default


def _snmp_get(
    host: str,
    port: int,
    community: str,
    oids: List[str],
    version: str = "v2c",
    v3_params: Optional[SNMPv3Params] = None,
    timeout: float = 5.0,
    retries: int = 2,
) -> Dict[str, str]:
    """
    Perform an SNMP GET for a list of OIDs using SNMP v2c or v3.

    Returns a dict mapping OID string -> value string.
    Returns empty dict on any error (error is logged).
    """
    try:
        hlapi_mod, is_async_api = _import_pysnmp_hlapi()
        auth_data = _build_auth_data(hlapi_mod, community, version, v3_params)
        engine = hlapi_mod.SnmpEngine()
        context = hlapi_mod.ContextData()

        if is_async_api or inspect.iscoroutinefunction(getattr(hlapi_mod, "getCmd", None)):
            async def _async_get() -> Dict[str, str]:
                results: Dict[str, str] = {}
                transport = await hlapi_mod.UdpTransportTarget.create(
                    (host, port), timeout=timeout, retries=retries
                )
                for oid in oids:
                    err_ind, err_stat, _, var_binds = await hlapi_mod.getCmd(
                        engine,
                        auth_data,
                        transport,
                        context,
                        hlapi_mod.ObjectType(hlapi_mod.ObjectIdentity(oid)),
                    )
                    if err_ind:
                        logger.warning("snmp_get_error", oid=oid, error=str(err_ind))
                        continue
                    if err_stat:
                        logger.warning("snmp_get_error_status", oid=oid, status=str(err_stat))
                        continue
                    for var_bind in var_binds:
                        results[str(var_bind[0])] = str(var_bind[1])
                return results

            return _run_coro_sync(_async_get())

        results: Dict[str, str] = {}
        transport = hlapi_mod.UdpTransportTarget((host, port), timeout=timeout, retries=retries)

        for oid in oids:
            err_ind, err_stat, _, var_binds = next(
                hlapi_mod.getCmd(
                    engine,
                    auth_data,
                    transport,
                    context,
                    hlapi_mod.ObjectType(hlapi_mod.ObjectIdentity(oid)),
                )
            )
            if err_ind:
                logger.warning("snmp_get_error", oid=oid, error=str(err_ind))
                continue
            if err_stat:
                logger.warning("snmp_get_error_status", oid=oid, status=str(err_stat))
                continue
            for var_bind in var_binds:
                results[str(var_bind[0])] = str(var_bind[1])
        return results
    except ImportError:
        logger.error("pysnmp_not_installed")
        return {}
    except Exception as exc:
        logger.error("snmp_get_exception", host=host, version=version, error=str(exc))
        return {}


def _snmp_walk(
    host: str,
    port: int,
    community: str,
    base_oid: str,
    version: str = "v2c",
    v3_params: Optional[SNMPv3Params] = None,
    timeout: float = 5.0,
    retries: int = 2,
) -> Dict[str, str]:
    """
    Walk an SNMP OID subtree using GETNEXT (supports v2c and v3).

    Returns dict of OID -> value strings. Never raises.
    """
    try:
        hlapi_mod, is_async_api = _import_pysnmp_hlapi()
        auth_data = _build_auth_data(hlapi_mod, community, version, v3_params)
        engine = hlapi_mod.SnmpEngine()
        context = hlapi_mod.ContextData()

        if is_async_api or inspect.iscoroutinefunction(getattr(hlapi_mod, "nextCmd", None)):
            async def _async_walk() -> Dict[str, str]:
                results: Dict[str, str] = {}
                transport = await hlapi_mod.UdpTransportTarget.create(
                    (host, port), timeout=timeout, retries=retries
                )
                current_oid = hlapi_mod.ObjectIdentity(base_oid)
                while True:
                    err_ind, err_stat, _, var_binds = await hlapi_mod.nextCmd(
                        engine,
                        auth_data,
                        transport,
                        context,
                        hlapi_mod.ObjectType(current_oid),
                        lexicographicMode=False,
                    )
                    if err_ind or err_stat or not var_binds:
                        break
                    first = var_binds[0]
                    oid_str = str(first[0])
                    if not oid_str.startswith(base_oid):
                        break
                    results[oid_str] = str(first[1])
                    current_oid = hlapi_mod.ObjectIdentity(oid_str)
                return results

            return _run_coro_sync(_async_walk())

        results: Dict[str, str] = {}
        transport = hlapi_mod.UdpTransportTarget((host, port), timeout=timeout, retries=retries)

        for err_ind, err_stat, _, var_binds in hlapi_mod.nextCmd(
            engine,
            auth_data,
            transport,
            context,
            hlapi_mod.ObjectType(hlapi_mod.ObjectIdentity(base_oid)),
            lexicographicMode=False,
        ):
            if err_ind or err_stat:
                break
            for var_bind in var_binds:
                results[str(var_bind[0])] = str(var_bind[1])
        return results
    except ImportError:
        logger.error("pysnmp_not_installed")
        return {}
    except Exception as exc:
        logger.error("snmp_walk_exception", host=host, version=version, error=str(exc))
        return {}


class SNMPTool(CrewBaseTool):
    """
    SNMP Tool for polling network devices and servers via SNMP v2c and v3.

    Returns models.schemas.SystemInfo (via SNMPSystemInfo subclass) and
    InterfaceStats records. Supports CrewAI BaseTool and LangChain @tool.

    Usage (direct):
        snmp = SNMPTool(host="10.0.0.1", community="public")
        info = snmp.get_system_info()

    Usage (SNMP v3):
        v3 = SNMPv3Params(username="netmon", auth_password="...", priv_password="...")
        snmp = SNMPTool(host="10.0.0.1", version="v3", v3_params=v3)
        info = snmp.get_system_info()

    Usage (CrewAI):
        agent = Agent(..., tools=[SNMPTool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "snmp_tool"
    description: str = (
        "Poll network devices and servers via SNMP v2c or v3 for system metadata, "
        "CPU/memory load metrics, and IF-MIB interface traffic/error statistics."
    )
    args_schema: Type[BaseModel] = SNMPToolInput

    host: str = ""
    port: int = 161
    community: str = "public"
    version: str = "v2c"
    v3_params: Optional[SNMPv3Params] = None
    timeout: float = 5.0
    retries: int = 2

    def __init__(
        self,
        host: str = "",
        port: int = 161,
        community: str = "public",
        version: str = "v2c",
        v3_params: Optional[SNMPv3Params] = None,
        timeout: float = 5.0,
        retries: int = 2,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            host=host,
            port=port,
            community=community,
            version=version,
            v3_params=v3_params,
            timeout=timeout,
            retries=retries,
            **kwargs,
        )

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    def _resolve_target(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> tuple[str, int, str, str, Optional[SNMPv3Params]]:
        return (
            host if host is not None else self.host,
            port if port is not None else self.port,
            community if community is not None else self.community,
            version if version is not None else self.version,
            v3_params if v3_params is not None else self.v3_params,
        )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def get_system_info(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> SystemInfo:
        """
        Poll basic system OIDs (sysName, sysDescr, sysUpTime, location, contact).

        Returns a SystemInfo model (SNMPSystemInfo subclass) populated with
        available data. Never raises raw exceptions.
        """
        t_host, t_port, t_comm, t_ver, t_v3 = self._resolve_target(
            host, port, community, version, v3_params
        )
        try:
            if not t_host:
                return SNMPSystemInfo(
                    hostname="unknown",
                    ip_address="",
                    os_name="Unknown",
                    is_reachable=False,
                    error="No target host specified for SNMP query.",
                )

            self._log.info("snmp_get_system_info", host=t_host, version=t_ver)
            oids = [
                OID_SYSNAME,
                OID_SYSDESCR,
                OID_SYSUPTIME,
                OID_SYSLOCATION,
                OID_SYSCONTACT,
            ]
            raw = _snmp_get(
                t_host,
                t_port,
                t_comm,
                oids,
                version=t_ver,
                v3_params=t_v3,
                timeout=self.timeout,
                retries=self.retries,
            )
            if not raw:
                return SNMPSystemInfo(
                    hostname=t_host,
                    ip_address=t_host,
                    os_name="Unknown (SNMP Unreachable)",
                    is_reachable=False,
                    error="SNMP GET returned no data.",
                )

            sys_name = raw.get(OID_SYSNAME, "")
            sys_descr = raw.get(OID_SYSDESCR, "")
            uptime_ticks = _parse_int(raw.get(OID_SYSUPTIME, "0"), 0)
            location = raw.get(OID_SYSLOCATION, "")
            contact = raw.get(OID_SYSCONTACT, "")

            tags = []
            if location:
                tags.append(f"location:{location}")
            if contact:
                tags.append(f"contact:{contact}")

            return SNMPSystemInfo(
                hostname=sys_name or t_host,
                ip_address=t_host,
                os_name=sys_descr or "SNMP Managed Device",
                uptime_seconds=uptime_ticks // 100 if uptime_ticks > 0 else None,
                tags=tags,
                is_reachable=True,
                sys_name=sys_name,
                sys_descr=sys_descr,
                sys_uptime_ticks=uptime_ticks,
                sys_location=location,
                sys_contact=contact,
                raw_oids=raw,
            )
        except Exception as exc:
            self._log.error("snmp_get_system_info_failed", host=t_host, error=str(exc))
            return SNMPSystemInfo(
                hostname=t_host or "unknown",
                ip_address=t_host,
                os_name="Unknown",
                is_reachable=False,
                error=str(exc),
            )

    async def get_system_info_async(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> SystemInfo:
        """Async wrapper around get_system_info()."""
        return await asyncio.to_thread(
            self.get_system_info, host, port, community, version, v3_params
        )

    def get_cpu_memory(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> SystemInfo:
        """
        Poll CPU load averages and memory statistics via UCD-SNMP MIB OIDs.

        Returns SystemInfo (SNMPSystemInfo) with both `metrics` (SystemMetrics)
        and convenience fields (`cpu_load_*`, `mem_total_kb`, `mem_free_kb`, `mem_used_pct`).
        """
        t_host, t_port, t_comm, t_ver, t_v3 = self._resolve_target(
            host, port, community, version, v3_params
        )
        try:
            if not t_host:
                return SNMPSystemInfo(
                    hostname="unknown",
                    ip_address="",
                    os_name="Unknown",
                    is_reachable=False,
                    error="No target host specified for SNMP query.",
                )

            self._log.info("snmp_get_cpu_memory", host=t_host, version=t_ver)
            cpu_oids = [
                f"{OID_CPU_LOAD}.1",
                f"{OID_CPU_LOAD}.2",
                f"{OID_CPU_LOAD}.3",
            ]
            mem_oids = [OID_MEM_TOTAL, OID_MEM_AVAIL, OID_MEM_FREE]
            raw = _snmp_get(
                t_host,
                t_port,
                t_comm,
                cpu_oids + mem_oids,
                version=t_ver,
                v3_params=t_v3,
                timeout=self.timeout,
                retries=self.retries,
            )

            cpu_1 = _parse_float(raw.get(f"{OID_CPU_LOAD}.1", "0.0"), 0.0)
            cpu_5 = _parse_float(raw.get(f"{OID_CPU_LOAD}.2", "0.0"), 0.0)
            cpu_15 = _parse_float(raw.get(f"{OID_CPU_LOAD}.3", "0.0"), 0.0)

            mem_total = max(0, _parse_int(raw.get(OID_MEM_TOTAL, "0"), 0))
            mem_free_raw = raw.get(OID_MEM_AVAIL) or raw.get(OID_MEM_FREE, "0")
            mem_free = max(0, _parse_int(mem_free_raw, 0))
            mem_used = max(0, mem_total - mem_free)
            mem_used_pct = (
                round(min(100.0, max(0.0, (mem_used / mem_total) * 100.0)), 2)
                if mem_total > 0
                else 0.0
            )

            metrics = SystemMetrics(
                cpu_percent=min(100.0, max(0.0, cpu_1)),
                memory_total_mb=round(mem_total / 1024.0, 2),
                memory_used_mb=round(mem_used / 1024.0, 2),
                memory_percent=mem_used_pct,
                disk_total_gb=0.0,
                disk_used_gb=0.0,
                disk_percent=0.0,
                network_bytes_sent=0,
                network_bytes_recv=0,
                load_average_1m=cpu_1,
                load_average_5m=cpu_5,
                load_average_15m=cpu_15,
            )

            return SNMPSystemInfo(
                hostname=t_host,
                ip_address=t_host,
                os_name="SNMP Managed Device",
                is_reachable=bool(raw),
                metrics=metrics,
                cpu_load_1min=cpu_1,
                cpu_load_5min=cpu_5,
                cpu_load_15min=cpu_15,
                mem_total_kb=mem_total,
                mem_free_kb=mem_free,
                mem_used_pct=mem_used_pct,
                raw_oids=raw,
                error=None if raw else "SNMP GET returned no CPU/memory OIDs.",
            )
        except Exception as exc:
            self._log.error("snmp_get_cpu_memory_failed", host=t_host, error=str(exc))
            return SNMPSystemInfo(
                hostname=t_host or "unknown",
                ip_address=t_host,
                os_name="Unknown",
                is_reachable=False,
                error=str(exc),
            )

    async def get_cpu_memory_async(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> SystemInfo:
        """Async wrapper around get_cpu_memory()."""
        return await asyncio.to_thread(
            self.get_cpu_memory, host, port, community, version, v3_params
        )

    def get_interface_stats(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> List[InterfaceStats]:
        """
        Walk the IF-MIB table to retrieve per-interface statistics.

        Returns a list of InterfaceStats for all discovered interfaces.
        Never raises raw exceptions.
        """
        t_host, t_port, t_comm, t_ver, t_v3 = self._resolve_target(
            host, port, community, version, v3_params
        )
        try:
            if not t_host:
                self._log.warning("snmp_interface_stats_no_host")
                return []

            self._log.info("snmp_get_interface_stats", host=t_host, version=t_ver)
            raw = _snmp_walk(
                t_host,
                t_port,
                t_comm,
                OID_IF_TABLE,
                version=t_ver,
                v3_params=t_v3,
                timeout=self.timeout,
                retries=self.retries,
            )
            interfaces: Dict[int, InterfaceStats] = {}

            for oid_str, value in raw.items():
                parts = oid_str.split(".")
                # OID format: 1.3.6.1.2.1.2.2.1.<column>.<index>
                try:
                    col = int(parts[-2])
                    idx = int(parts[-1])
                except (ValueError, IndexError):
                    continue

                if idx not in interfaces:
                    interfaces[idx] = InterfaceStats(index=idx)

                if col == 2:
                    interfaces[idx].description = value
                elif col == 7:
                    interfaces[idx].admin_status = _parse_int(value)
                elif col == 8:
                    interfaces[idx].oper_status = _parse_int(value)
                elif col == 10:
                    interfaces[idx].in_octets = _parse_int(value)
                elif col == 14:
                    interfaces[idx].in_errors = _parse_int(value)
                elif col == 16:
                    interfaces[idx].out_octets = _parse_int(value)
                elif col == 20:
                    interfaces[idx].out_errors = _parse_int(value)

            return list(interfaces.values())
        except Exception as exc:
            self._log.error("snmp_get_interface_stats_failed", host=t_host, error=str(exc))
            return []

    async def get_interface_stats_async(
        self,
        host: Optional[str] = None,
        port: Optional[int] = None,
        community: Optional[str] = None,
        version: Optional[str] = None,
        v3_params: Optional[SNMPv3Params] = None,
    ) -> List[InterfaceStats]:
        """Async wrapper around get_interface_stats()."""
        return await asyncio.to_thread(
            self.get_interface_stats, host, port, community, version, v3_params
        )

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    def _run(
        self,
        host: str,
        action: str = "get_system_info",
        port: int = 161,
        community: str = "public",
        version: str = "v2c",
        v3_username: str = "",
        v3_auth_protocol: str = "SHA",
        v3_auth_password: str = "",
        v3_priv_protocol: str = "AES",
        v3_priv_password: str = "",
        v3_security_level: str = "authPriv",
    ) -> Any:
        """Execute an SNMP polling operation for CrewAI agents."""
        try:
            v3 = (
                SNMPv3Params(
                    username=v3_username,
                    auth_protocol=v3_auth_protocol,
                    auth_password=v3_auth_password,
                    priv_protocol=v3_priv_protocol,
                    priv_password=v3_priv_password,
                    security_level=v3_security_level,
                )
                if _normalize_version(version) == "v3" and v3_username
                else self.v3_params
            )

            if action == "get_cpu_memory":
                return self.get_cpu_memory(
                    host=host, port=port, community=community, version=version, v3_params=v3
                ).model_dump(mode="json")
            if action == "get_interface_stats":
                stats = self.get_interface_stats(
                    host=host, port=port, community=community, version=version, v3_params=v3
                )
                return [s.model_dump(mode="json") for s in stats]

            return self.get_system_info(
                host=host, port=port, community=community, version=version, v3_params=v3
            ).model_dump(mode="json")
        except Exception as exc:
            self._log.error("snmp_tool_run_error", host=host, action=action, error=str(exc))
            return {"host": host, "action": action, "success": False, "error": str(exc)}

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [snmp_get_system_info, snmp_get_cpu_memory, snmp_get_interface_stats]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers
# ---------------------------------------------------------------------------


@tool
def snmp_get_system_info(
    host: str,
    community: str = "public",
    port: int = 161,
    version: str = "v2c",
    v3_username: str = "",
    v3_auth_protocol: str = "SHA",
    v3_auth_password: str = "",
    v3_priv_protocol: str = "AES",
    v3_priv_password: str = "",
) -> dict:
    """
    Poll a network device via SNMP (v2c or v3) to retrieve basic system information.

    Returns hostname, OS/sysDescr, uptime, location, contact, and reachability.

    Args:
        host:             IP address or hostname of the SNMP-enabled device.
        community:        SNMP v2c community string (default: 'public').
        port:             SNMP UDP port (default: 161).
        version:          SNMP version ('v2c' or 'v3').
        v3_username:      SNMP v3 USM username (when version='v3').
        v3_auth_protocol: SNMP v3 auth protocol ('SHA', 'MD5', 'SHA256').
        v3_auth_password: SNMP v3 auth passphrase.
        v3_priv_protocol: SNMP v3 priv protocol ('AES', 'DES', 'AES256').
        v3_priv_password: SNMP v3 privacy passphrase.

    Returns:
        dict representation of SystemInfo model.
    """
    try:
        v3 = (
            SNMPv3Params(
                username=v3_username,
                auth_protocol=v3_auth_protocol,
                auth_password=v3_auth_password,
                priv_protocol=v3_priv_protocol,
                priv_password=v3_priv_password,
            )
            if _normalize_version(version) == "v3" and v3_username
            else None
        )
        tool_inst = SNMPTool(
            host=host, port=port, community=community, version=version, v3_params=v3
        )
        return tool_inst.get_system_info().model_dump(mode="json")
    except Exception as exc:
        logger.error("snmp_get_system_info_tool_error", host=host, error=str(exc))
        return {"hostname": host, "is_reachable": False, "error": str(exc)}


@tool
def snmp_get_cpu_memory(
    host: str,
    community: str = "public",
    port: int = 161,
    version: str = "v2c",
    v3_username: str = "",
    v3_auth_protocol: str = "SHA",
    v3_auth_password: str = "",
    v3_priv_protocol: str = "AES",
    v3_priv_password: str = "",
) -> dict:
    """
    Poll a network device via SNMP (v2c or v3) for CPU load and memory statistics.

    Returns SystemInfo including populated SystemMetrics and load averages.

    Args:
        host:             IP address or hostname of the SNMP-enabled device.
        community:        SNMP community string (default: 'public').
        port:             SNMP UDP port (default: 161).
        version:          SNMP version ('v2c' or 'v3').
        v3_username:      SNMP v3 USM username (when version='v3').
        v3_auth_protocol: SNMP v3 auth protocol ('SHA', 'MD5', 'SHA256').
        v3_auth_password: SNMP v3 auth passphrase.
        v3_priv_protocol: SNMP v3 priv protocol ('AES', 'DES', 'AES256').
        v3_priv_password: SNMP v3 privacy passphrase.

    Returns:
        dict representation of SystemInfo with CPU and memory metrics populated.
    """
    try:
        v3 = (
            SNMPv3Params(
                username=v3_username,
                auth_protocol=v3_auth_protocol,
                auth_password=v3_auth_password,
                priv_protocol=v3_priv_protocol,
                priv_password=v3_priv_password,
            )
            if _normalize_version(version) == "v3" and v3_username
            else None
        )
        tool_inst = SNMPTool(
            host=host, port=port, community=community, version=version, v3_params=v3
        )
        return tool_inst.get_cpu_memory().model_dump(mode="json")
    except Exception as exc:
        logger.error("snmp_get_cpu_memory_tool_error", host=host, error=str(exc))
        return {"hostname": host, "is_reachable": False, "error": str(exc)}


@tool
def snmp_get_interface_stats(
    host: str,
    community: str = "public",
    port: int = 161,
    version: str = "v2c",
    v3_username: str = "",
    v3_auth_protocol: str = "SHA",
    v3_auth_password: str = "",
    v3_priv_protocol: str = "AES",
    v3_priv_password: str = "",
) -> list:
    """
    Walk the IF-MIB on a network device via SNMP (v2c or v3) for interface stats.

    Returns a list of per-interface stats including octets in/out and error counts.

    Args:
        host:             IP address or hostname of the SNMP-enabled device.
        community:        SNMP community string (default: 'public').
        port:             SNMP UDP port (default: 161).
        version:          SNMP version ('v2c' or 'v3').
        v3_username:      SNMP v3 USM username (when version='v3').
        v3_auth_protocol: SNMP v3 auth protocol ('SHA', 'MD5', 'SHA256').
        v3_auth_password: SNMP v3 auth passphrase.
        v3_priv_protocol: SNMP v3 priv protocol ('AES', 'DES', 'AES256').
        v3_priv_password: SNMP v3 privacy passphrase.

    Returns:
        List of dicts, each representing one InterfaceStats record.
    """
    try:
        v3 = (
            SNMPv3Params(
                username=v3_username,
                auth_protocol=v3_auth_protocol,
                auth_password=v3_auth_password,
                priv_protocol=v3_priv_protocol,
                priv_password=v3_priv_password,
            )
            if _normalize_version(version) == "v3" and v3_username
            else None
        )
        tool_inst = SNMPTool(
            host=host, port=port, community=community, version=version, v3_params=v3
        )
        results = tool_inst.get_interface_stats()
        return [r.model_dump(mode="json") for r in results]
    except Exception as exc:
        logger.error("snmp_get_interface_stats_tool_error", host=host, error=str(exc))
        return []
