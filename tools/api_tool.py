"""
API Tool — Generic async REST API caller with ITSM (ServiceNow-like) helpers.

Compatible with both CrewAI BaseTool and LangChain @tool decorator.
Uses httpx.AsyncClient with exponential-backoff retry logic and accepts
Pydantic models from models/schemas.py (Alert, ChangeRequest).
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, List, Optional, Type, Union

import httpx
import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import Alert, AlertSeverity, ChangeRequest, TaskOutcome, TaskResult

logger = structlog.get_logger(__name__)

DEFAULT_TIMEOUT = 30.0
DEFAULT_RETRIES = 3
RETRY_BACKOFF_BASE = 1.5  # seconds


class APIResponse(BaseModel):
    """Structured response from an HTTP / ITSM API call."""

    url: str
    method: str
    status_code: int
    body: Any = None
    headers: Dict[str, str] = Field(default_factory=dict)
    duration_seconds: float = 0.0
    success: bool = False
    error: Optional[str] = None

    def to_task_result(self, task_id: str = "") -> TaskResult:
        """Convert this APIResponse into a models.schemas.TaskResult."""
        return TaskResult(
            task_id=task_id or f"api-{self.method.lower()}",
            outcome=TaskOutcome.SUCCESS if self.success else TaskOutcome.FAILURE,
            summary=f"{self.method} {self.url} -> HTTP {self.status_code}",
            duration_seconds=max(0.0, self.duration_seconds),
            error=self.error,
            agent_name="APITool",
        )


class IncidentPayload(BaseModel):
    """Fields for creating/updating an ITSM incident."""

    short_description: str
    description: str = ""
    urgency: int = 2        # 1=High, 2=Medium, 3=Low
    impact: int = 2
    category: str = "software"
    caller_id: str = "agent"
    assignment_group: str = ""


class ChangeRequestPayload(BaseModel):
    """Fields for creating an ITSM change request."""

    short_description: str
    description: str = ""
    type: str = "normal"    # normal, standard, emergency
    risk: str = "low"       # low, medium, high, critical
    impact: int = 3
    requested_by: str = "agent"
    assignment_group: str = ""
    start_date: Optional[str] = None
    end_date: Optional[str] = None


class APIToolInput(BaseModel):
    """Input schema for CrewAI APITool execution."""

    action: str = Field(
        default="get",
        description=(
            "Action: 'get', 'post', 'put', 'delete', 'create_incident', "
            "'update_incident', 'get_cmdb_item', or 'create_change_request'."
        ),
    )
    path: str = Field(default="", description="API path or full URL for generic REST calls.")
    base_url: str = Field(default="", description="Override base URL (e.g. https://instance.service-now.com).")
    params: Optional[Dict[str, Any]] = Field(default=None, description="Query parameters for GET.")
    payload: Optional[Dict[str, Any]] = Field(default=None, description="JSON request payload.")
    sys_id: str = Field(default="", description="ITSM record sys_id (for update_incident).")
    ci_name: str = Field(default="", description="CMDB CI name (for get_cmdb_item).")
    username: str = Field(default="", description="Optional basic auth username.")
    password: str = Field(default="", description="Optional basic auth password.")
    api_key: str = Field(default="", description="Optional API key / bearer token.")


def _load_default_itsm_settings() -> tuple[str, Optional[str]]:
    """Safely load ITSM URL and API token from config.settings if available."""
    try:
        from config.settings import get_settings

        settings = get_settings()
        return settings.itsm.url or "", settings.itsm.api_token or None
    except Exception:
        return "", None


def _run_async(coro: Any) -> Any:
    """Run an async coroutine safely from synchronous code."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    import concurrent.futures

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class APITool(CrewBaseTool):
    """
    Generic async REST API Tool with ITSM (ServiceNow-compatible) helpers.

    Wraps httpx.AsyncClient to provide:
    - GET / POST / PUT / DELETE with exponential-backoff retry logic
    - ServiceNow-compatible incident, CMDB, and change-request operations
    - Seamless integration with Alert and ChangeRequest models from models/schemas.py
    - CrewAI BaseTool and LangChain @tool compatibility
    - Graceful error handling (never raises raw exceptions to callers)

    Usage (direct, with or without async context manager):
        async with APITool(base_url="https://myinstance.service-now.com",
                           auth=("admin", "pass")) as api:
            incident = await api.create_incident(alert_or_payload)

    Usage (CrewAI):
        agent = Agent(..., tools=[APITool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "api_tool"
    description: str = (
        "Call external REST APIs (GET/POST/PUT/DELETE) and integrate with ITSM "
        "systems (create/update incidents, look up CMDB configuration items, "
        "and create change requests)."
    )
    args_schema: Type[BaseModel] = APIToolInput

    base_url: str = ""
    auth: Any = None
    api_key: Optional[str] = None
    api_key_header: str = "X-API-Key"
    timeout: float = DEFAULT_TIMEOUT
    retries: int = DEFAULT_RETRIES
    verify_ssl: bool = True

    _client: Optional[httpx.AsyncClient] = PrivateAttr(default=None)

    def __init__(
        self,
        base_url: Optional[str] = None,
        auth: Any = None,
        api_key: Optional[str] = None,
        api_key_header: str = "X-API-Key",
        timeout: float = DEFAULT_TIMEOUT,
        retries: int = DEFAULT_RETRIES,
        verify_ssl: bool = True,
        **kwargs: Any,
    ) -> None:
        default_url, default_key = ("", None)
        if base_url is None or api_key is None:
            default_url, default_key = _load_default_itsm_settings()

        resolved_url = (default_url if base_url is None else base_url).rstrip("/")
        resolved_key = default_key if api_key is None else api_key

        super().__init__(
            base_url=resolved_url,
            auth=auth,
            api_key=resolved_key,
            api_key_header=api_key_header,
            timeout=timeout,
            retries=retries,
            verify_ssl=verify_ssl,
            **kwargs,
        )

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    # ------------------------------------------------------------------
    # Context manager & client lifecycle
    # ------------------------------------------------------------------

    def _build_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers[self.api_key_header] = self.api_key
        return headers

    def _create_client(self) -> httpx.AsyncClient:
        client_kwargs: Dict[str, Any] = {
            "headers": self._build_headers(),
            "timeout": self.timeout,
            "verify": self.verify_ssl,
        }
        if self.base_url:
            client_kwargs["base_url"] = self.base_url
        if self.auth:
            client_kwargs["auth"] = self.auth
        return httpx.AsyncClient(**client_kwargs)

    async def __aenter__(self) -> "APITool":
        self._client = self._create_client()
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the managed httpx.AsyncClient if open."""
        if self._client is not None:
            try:
                await self._client.aclose()
            except Exception as exc:
                self._log.warning("api_client_close_error", error=str(exc))
            finally:
                self._client = None

    # ------------------------------------------------------------------
    # Core request with retry
    # ------------------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        json: Optional[Any] = None,
    ) -> APIResponse:
        """
        Send an HTTP request with exponential-backoff retry on 429 / 5xx and
        transient network errors.

        Works both inside ``async with APITool(...)`` and on standalone calls.
        Never raises raw exceptions.
        """
        is_absolute = path.startswith(("http://", "https://"))
        if not self.base_url and not is_absolute:
            return APIResponse(
                url=path,
                method=method.upper(),
                status_code=0,
                success=False,
                error="No base_url configured and path is not an absolute URL.",
            )

        url = path if is_absolute else f"{self.base_url}/{path.lstrip('/')}"
        max_attempts = max(1, self.retries)

        async def _execute_with_client(client: httpx.AsyncClient) -> APIResponse:
            for attempt in range(1, max_attempts + 1):
                t0 = time.monotonic()
                try:
                    resp = await client.request(
                        method.upper(), path, params=params, json=json
                    )
                    duration = round(time.monotonic() - t0, 3)

                    try:
                        body: Any = resp.json()
                    except Exception:
                        body = getattr(resp, "text", None)

                    status_code = int(getattr(resp, "status_code", 0))
                    is_success = (
                        resp.is_success
                        if isinstance(getattr(resp, "is_success", None), bool)
                        else (200 <= status_code < 300)
                    )

                    resp_headers: Dict[str, str] = {}
                    raw_headers = getattr(resp, "headers", None)
                    if raw_headers is not None and hasattr(raw_headers, "items"):
                        try:
                            resp_headers = {str(k): str(v) for k, v in raw_headers.items()}
                        except Exception:
                            resp_headers = {}

                    self._log.info(
                        "api_request",
                        method=method.upper(),
                        url=url,
                        status=status_code,
                        attempt=attempt,
                        duration=duration,
                    )

                    if status_code in (429, 500, 502, 503, 504) and attempt < max_attempts:
                        wait = RETRY_BACKOFF_BASE ** attempt
                        self._log.warning("api_retry", status=status_code, wait=wait)
                        await asyncio.sleep(wait)
                        continue

                    return APIResponse(
                        url=url,
                        method=method.upper(),
                        status_code=status_code,
                        body=body,
                        headers=resp_headers,
                        duration_seconds=duration,
                        success=is_success,
                        error=None if is_success else f"HTTP {status_code}",
                    )
                except httpx.RequestError as exc:
                    duration = round(time.monotonic() - t0, 3)
                    self._log.warning(
                        "api_request_error",
                        url=url,
                        attempt=attempt,
                        error=str(exc),
                    )
                    if attempt >= max_attempts:
                        return APIResponse(
                            url=url,
                            method=method.upper(),
                            status_code=0,
                            duration_seconds=duration,
                            success=False,
                            error=f"Request failed after {attempt} attempt(s): {exc}",
                        )
                    await asyncio.sleep(RETRY_BACKOFF_BASE ** attempt)
                except Exception as exc:
                    duration = round(time.monotonic() - t0, 3)
                    self._log.error("api_unexpected_error", url=url, error=str(exc))
                    return APIResponse(
                        url=url,
                        method=method.upper(),
                        status_code=0,
                        duration_seconds=duration,
                        success=False,
                        error=str(exc),
                    )

            return APIResponse(
                url=url,
                method=method.upper(),
                status_code=0,
                success=False,
                error="Max retries exceeded",
            )

        try:
            if self._client is not None:
                return await _execute_with_client(self._client)
            async with self._create_client() as temp_client:
                return await _execute_with_client(temp_client)
        except Exception as exc:
            self._log.error("api_client_error", url=url, error=str(exc))
            return APIResponse(
                url=url,
                method=method.upper(),
                status_code=0,
                success=False,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Generic HTTP verbs
    # ------------------------------------------------------------------

    async def get(self, path: str, params: Optional[Dict[str, Any]] = None) -> APIResponse:
        """Perform an async HTTP GET request."""
        return await self._request("GET", path, params=params)

    async def post(self, path: str, json: Any = None) -> APIResponse:
        """Perform an async HTTP POST request."""
        return await self._request("POST", path, json=json)

    async def put(self, path: str, json: Any = None) -> APIResponse:
        """Perform an async HTTP PUT request."""
        return await self._request("PUT", path, json=json)

    async def delete(self, path: str) -> APIResponse:
        """Perform an async HTTP DELETE request."""
        return await self._request("DELETE", path)

    # ------------------------------------------------------------------
    # ITSM helpers (ServiceNow Table API style)
    # ------------------------------------------------------------------

    @staticmethod
    def _incident_to_dict(
        payload: Union[Alert, IncidentPayload, Dict[str, Any], str],
    ) -> Dict[str, Any]:
        if isinstance(payload, Alert):
            urgency_map = {
                AlertSeverity.CRITICAL: 1,
                AlertSeverity.ERROR: 1,
                AlertSeverity.WARNING: 2,
                AlertSeverity.INFO: 3,
            }
            urgency = urgency_map.get(payload.severity, 2)
            return IncidentPayload(
                short_description=payload.message[:160],
                description=(
                    f"Alert ID: {payload.id}\n"
                    f"Source: {payload.source}\n"
                    f"Severity: {payload.severity.value}\n"
                    f"Message: {payload.message}\n"
                    f"Details: {payload.details}"
                ),
                urgency=urgency,
                impact=urgency,
                caller_id=payload.source,
            ).model_dump()
        if isinstance(payload, IncidentPayload):
            return payload.model_dump()
        if isinstance(payload, str):
            return IncidentPayload(short_description=payload).model_dump()
        return dict(payload)

    @staticmethod
    def _change_request_to_dict(
        payload: Union[ChangeRequest, ChangeRequestPayload, Dict[str, Any], str],
    ) -> Dict[str, Any]:
        if isinstance(payload, ChangeRequest):
            return ChangeRequestPayload(
                short_description=payload.title,
                description=(
                    f"{payload.description}\n\n"
                    f"Target Systems: {', '.join(payload.target_systems)}\n"
                    f"Impact: {payload.impact_description}\n"
                    f"Rollback Plan: {payload.rollback_plan}\n"
                    f"Test Plan: {payload.test_plan}"
                ),
                risk=payload.risk_level.value,
                requested_by=payload.requester,
                start_date=payload.scheduled_at.isoformat() if payload.scheduled_at else None,
            ).model_dump()
        if isinstance(payload, ChangeRequestPayload):
            return payload.model_dump()
        if isinstance(payload, str):
            return ChangeRequestPayload(short_description=payload).model_dump()
        return dict(payload)

    async def create_incident(
        self,
        payload: Union[Alert, IncidentPayload, Dict[str, Any], str],
    ) -> APIResponse:
        """
        Create an incident in the ITSM system.

        Accepts a models.schemas.Alert, IncidentPayload, dict, or string summary.
        POSTs to /api/now/table/incident.
        """
        try:
            body = self._incident_to_dict(payload)
            self._log.info("itsm_create_incident", description=body.get("short_description", ""))
            return await self.post("/api/now/table/incident", json=body)
        except Exception as exc:
            self._log.error("itsm_create_incident_error", error=str(exc))
            return APIResponse(
                url="/api/now/table/incident",
                method="POST",
                status_code=0,
                success=False,
                error=str(exc),
            )

    async def update_incident(
        self,
        sys_id: str,
        fields: Optional[Dict[str, Any]] = None,
        **kwargs: Any,
    ) -> APIResponse:
        """
        Update an existing incident by its sys_id.

        PATCHes /api/now/table/incident/<sys_id>.
        """
        try:
            merged = {**(fields or {}), **kwargs}
            self._log.info("itsm_update_incident", sys_id=sys_id)
            return await self._request("PATCH", f"/api/now/table/incident/{sys_id}", json=merged)
        except Exception as exc:
            self._log.error("itsm_update_incident_error", sys_id=sys_id, error=str(exc))
            return APIResponse(
                url=f"/api/now/table/incident/{sys_id}",
                method="PATCH",
                status_code=0,
                success=False,
                error=str(exc),
            )

    async def get_cmdb_item(self, ci_name: str) -> APIResponse:
        """
        Retrieve a CMDB configuration item by name.

        GETs /api/now/table/cmdb_ci with a name= query filter.
        """
        try:
            self._log.info("itsm_get_cmdb_item", ci_name=ci_name)
            return await self.get(
                "/api/now/table/cmdb_ci",
                params={"sysparm_query": f"name={ci_name}", "sysparm_limit": 1},
            )
        except Exception as exc:
            self._log.error("itsm_get_cmdb_item_error", ci_name=ci_name, error=str(exc))
            return APIResponse(
                url="/api/now/table/cmdb_ci",
                method="GET",
                status_code=0,
                success=False,
                error=str(exc),
            )

    async def create_change_request(
        self,
        payload: Union[ChangeRequest, ChangeRequestPayload, Dict[str, Any], str],
    ) -> APIResponse:
        """
        Create a change request in the ITSM system.

        Accepts a models.schemas.ChangeRequest, ChangeRequestPayload, dict, or string.
        POSTs to /api/now/table/change_request.
        """
        try:
            body = self._change_request_to_dict(payload)
            self._log.info(
                "itsm_create_change_request",
                description=body.get("short_description", ""),
            )
            return await self.post("/api/now/table/change_request", json=body)
        except Exception as exc:
            self._log.error("itsm_create_change_request_error", error=str(exc))
            return APIResponse(
                url="/api/now/table/change_request",
                method="POST",
                status_code=0,
                success=False,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    async def _arun(
        self,
        action: str = "get",
        path: str = "",
        base_url: str = "",
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        sys_id: str = "",
        ci_name: str = "",
        username: str = "",
        password: str = "",
        api_key: str = "",
    ) -> dict[str, Any]:
        """Async execution handler for APITool."""
        try:
            resolved_url = (base_url or self.base_url).rstrip("/")
            resolved_auth = (username, password) if username else self.auth
            resolved_key = api_key or self.api_key

            async with APITool(
                base_url=resolved_url,
                auth=resolved_auth,
                api_key=resolved_key,
                api_key_header=self.api_key_header,
                timeout=self.timeout,
                retries=self.retries,
                verify_ssl=self.verify_ssl,
            ) as client:
                act = action.lower().strip()
                if act == "get":
                    resp = await client.get(path, params=params)
                elif act == "post":
                    resp = await client.post(path, json=payload)
                elif act == "put":
                    resp = await client.put(path, json=payload)
                elif act == "delete":
                    resp = await client.delete(path)
                elif act == "create_incident":
                    resp = await client.create_incident(payload or {})
                elif act == "update_incident":
                    resp = await client.update_incident(sys_id, payload or {})
                elif act == "get_cmdb_item":
                    resp = await client.get_cmdb_item(ci_name)
                elif act == "create_change_request":
                    resp = await client.create_change_request(payload or {})
                else:
                    return {
                        "success": False,
                        "error": f"Unsupported APITool action: {action}",
                    }
                return resp.model_dump()
        except Exception as exc:
            self._log.error("api_tool_arun_error", action=action, error=str(exc))
            return {"action": action, "success": False, "error": str(exc)}

    def _run(
        self,
        action: str = "get",
        path: str = "",
        base_url: str = "",
        params: Optional[Dict[str, Any]] = None,
        payload: Optional[Dict[str, Any]] = None,
        sys_id: str = "",
        ci_name: str = "",
        username: str = "",
        password: str = "",
        api_key: str = "",
    ) -> dict[str, Any]:
        """Execute a REST/ITSM API call synchronously for CrewAI agents."""
        try:
            return _run_async(
                self._arun(
                    action=action,
                    path=path,
                    base_url=base_url,
                    params=params,
                    payload=payload,
                    sys_id=sys_id,
                    ci_name=ci_name,
                    username=username,
                    password=password,
                    api_key=api_key,
                )
            )
        except Exception as exc:
            self._log.error("api_tool_run_error", action=action, error=str(exc))
            return {"action": action, "success": False, "error": str(exc)}

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [
            api_request,
            itsm_create_incident,
            itsm_update_incident,
            itsm_get_cmdb_item,
            itsm_create_change_request,
        ]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers
# ---------------------------------------------------------------------------


@tool
def api_request(
    method: str,
    url: str,
    payload: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
    api_key: str = "",
) -> dict:
    """
    Execute a generic HTTP REST request (GET, POST, PUT, DELETE) with retries.

    Args:
        method:  HTTP verb ('GET', 'POST', 'PUT', 'DELETE').
        url:     Full target URL (e.g. 'https://api.example.com/v1/health').
        payload: Optional JSON request body for POST/PUT.
        params:  Optional URL query parameters.
        api_key: Optional API key sent in X-API-Key header.

    Returns:
        dict with url, method, status_code, body, duration_seconds, success, error.
    """
    try:
        async def _run() -> APIResponse:
            async with APITool(base_url="", api_key=api_key) as api:
                return await api._request(method.upper(), url, params=params, json=payload)

        return _run_async(_run()).model_dump()
    except Exception as exc:
        logger.error("api_request_tool_error", method=method, url=url, error=str(exc))
        return APIResponse(
            url=url, method=method.upper(), status_code=0, success=False, error=str(exc)
        ).model_dump()


@tool
def itsm_create_incident(
    base_url: str,
    username: str,
    password: str,
    short_description: str,
    description: str = "",
    urgency: int = 2,
    impact: int = 2,
    category: str = "software",
) -> dict:
    """
    Create an incident in an ITSM system (ServiceNow-compatible API).

    Use this tool to log a new incident when an IT issue is detected, such as
    a server outage, service degradation, or security event.

    Args:
        base_url:          Base URL of the ITSM instance (e.g. https://dev.service-now.com).
        username:          API username.
        password:          API password.
        short_description: Brief one-line description of the incident.
        description:       Detailed description of the issue.
        urgency:           1=High, 2=Medium, 3=Low.
        impact:            1=High, 2=Medium, 3=Low.
        category:          Incident category (default: software).

    Returns:
        dict with APIResponse fields including the created incident's sys_id.
    """
    try:
        payload = IncidentPayload(
            short_description=short_description,
            description=description,
            urgency=urgency,
            impact=impact,
            category=category,
        )

        async def _run() -> APIResponse:
            async with APITool(base_url=base_url, auth=(username, password)) as api:
                return await api.create_incident(payload)

        return _run_async(_run()).model_dump()
    except Exception as exc:
        logger.error("itsm_create_incident_tool_error", error=str(exc))
        return APIResponse(
            url=base_url, method="POST", status_code=0, success=False, error=str(exc)
        ).model_dump()


@tool
def itsm_update_incident(
    base_url: str,
    username: str,
    password: str,
    sys_id: str,
    state: Optional[int] = None,
    work_notes: str = "",
    close_notes: str = "",
) -> dict:
    """
    Update an existing ITSM incident by its sys_id.

    Use this to add work notes, change state, or close an incident.

    Args:
        base_url:    Base URL of the ITSM instance.
        username:    API username.
        password:    API password.
        sys_id:      The sys_id of the incident to update.
        state:       Incident state code (1=New, 2=In Progress, 6=Resolved, 7=Closed).
        work_notes:  Notes to append to the incident's work notes.
        close_notes: Closing notes (required when setting state=6/7).

    Returns:
        dict with APIResponse fields.
    """
    try:
        fields: Dict[str, Any] = {}
        if state is not None:
            fields["state"] = state
        if work_notes:
            fields["work_notes"] = work_notes
        if close_notes:
            fields["close_notes"] = close_notes

        async def _run() -> APIResponse:
            async with APITool(base_url=base_url, auth=(username, password)) as api:
                return await api.update_incident(sys_id, fields)

        return _run_async(_run()).model_dump()
    except Exception as exc:
        logger.error("itsm_update_incident_tool_error", sys_id=sys_id, error=str(exc))
        return APIResponse(
            url=base_url, method="PATCH", status_code=0, success=False, error=str(exc)
        ).model_dump()


@tool
def itsm_get_cmdb_item(
    base_url: str,
    username: str,
    password: str,
    ci_name: str,
) -> dict:
    """
    Look up a CMDB configuration item (CI) by name in the ITSM system.

    Use this to find server records, network devices, or any managed asset.

    Args:
        base_url: Base URL of the ITSM instance.
        username: API username.
        password: API password.
        ci_name:  Exact name of the CI to retrieve.

    Returns:
        dict with APIResponse including the CI record(s) in body.
    """
    try:
        async def _run() -> APIResponse:
            async with APITool(base_url=base_url, auth=(username, password)) as api:
                return await api.get_cmdb_item(ci_name)

        return _run_async(_run()).model_dump()
    except Exception as exc:
        logger.error("itsm_get_cmdb_item_tool_error", ci_name=ci_name, error=str(exc))
        return APIResponse(
            url=base_url, method="GET", status_code=0, success=False, error=str(exc)
        ).model_dump()


@tool
def itsm_create_change_request(
    base_url: str,
    username: str,
    password: str,
    short_description: str,
    description: str = "",
    change_type: str = "normal",
    risk: str = "low",
    start_date: str = "",
    end_date: str = "",
) -> dict:
    """
    Create a change request in an ITSM system.

    Use this when a planned change to IT infrastructure needs to be tracked,
    approved, and scheduled (e.g. patching, upgrades, config changes).

    Args:
        base_url:          Base URL of the ITSM instance.
        username:          API username.
        password:          API password.
        short_description: Brief description of the change.
        description:       Full details of what will be changed and why.
        change_type:       'normal', 'standard', or 'emergency'.
        risk:              'low', 'medium', 'high', or 'critical'.
        start_date:        Planned start datetime string (ISO 8601).
        end_date:          Planned end datetime string (ISO 8601).

    Returns:
        dict with APIResponse including the new change request's sys_id.
    """
    try:
        payload = ChangeRequestPayload(
            short_description=short_description,
            description=description,
            type=change_type,
            risk=risk,
            start_date=start_date or None,
            end_date=end_date or None,
        )

        async def _run() -> APIResponse:
            async with APITool(base_url=base_url, auth=(username, password)) as api:
                return await api.create_change_request(payload)

        return _run_async(_run()).model_dump()
    except Exception as exc:
        logger.error("itsm_create_change_request_tool_error", error=str(exc))
        return APIResponse(
            url=base_url, method="POST", status_code=0, success=False, error=str(exc)
        ).model_dump()
