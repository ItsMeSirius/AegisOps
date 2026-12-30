"""
Notification Tool — Send IT operational notifications across Email, Slack,
Microsoft Teams, and PagerDuty.

Compatible with both CrewAI BaseTool and LangChain @tool decorator.
Integrates with Alert and TaskResult models from models/schemas.py.
"""

from __future__ import annotations

import asyncio
import datetime
import smtplib
import ssl
from email.message import EmailMessage
from typing import Any, Dict, List, Optional, Type, Union

import httpx
import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import Alert, AlertSeverity, TaskOutcome, TaskResult

logger = structlog.get_logger(__name__)

PAGERDUTY_EVENTS_URL = "https://events.pagerduty.com/v2/enqueue"


def _utc_now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _load_default_alerting_settings() -> tuple[str, str]:
    """Safely load Slack webhook URL and PagerDuty key from config.settings."""
    try:
        from config.settings import get_settings

        settings = get_settings()
        return (
            settings.alerting.slack_webhook_url or "",
            settings.alerting.pagerduty_api_key or "",
        )
    except Exception:
        return "", ""


def _normalize_pagerduty_severity(severity: str) -> str:
    """Normalize arbitrary IT severity strings to PagerDuty v2 values."""
    mapping = {
        "critical": "critical",
        "p1": "critical",
        "sev1": "critical",
        "error": "error",
        "high": "error",
        "p2": "error",
        "sev2": "error",
        "warning": "warning",
        "warn": "warning",
        "medium": "warning",
        "p3": "warning",
        "sev3": "warning",
        "info": "info",
        "low": "info",
        "p4": "info",
        "sev4": "info",
    }
    return mapping.get((severity or "error").strip().lower(), "error")


def _extract_is_success(resp: Any) -> tuple[int, bool]:
    """Safely inspect an httpx.Response (or MagicMock) status code and success."""
    status_code = int(getattr(resp, "status_code", 0))
    is_success_attr = getattr(resp, "is_success", None)
    is_success = (
        is_success_attr
        if isinstance(is_success_attr, bool)
        else (200 <= status_code < 300)
    )
    return status_code, is_success


class NotificationResult(BaseModel):
    """Structured result of sending a notification."""

    channel_type: str          # email, slack, teams, pagerduty
    recipient: str
    success: bool = False
    status_code: Optional[int] = None
    message_id: Optional[str] = None
    error: Optional[str] = None
    timestamp: str = Field(default_factory=_utc_now_iso)

    def to_task_result(self, task_id: str = "") -> TaskResult:
        """Convert this NotificationResult into a models.schemas.TaskResult."""
        return TaskResult(
            task_id=task_id or f"notify-{self.channel_type}",
            outcome=TaskOutcome.SUCCESS if self.success else TaskOutcome.FAILURE,
            summary=(
                f"{self.channel_type.title()} notification to '{self.recipient}' "
                f"{'delivered' if self.success else 'failed'}."
            ),
            error=self.error,
            agent_name="NotificationTool",
        )


class NotificationToolInput(BaseModel):
    """Input schema for CrewAI NotificationTool execution."""

    action: str = Field(
        default="send_slack_message",
        description=(
            "Action: 'send_email', 'send_slack_message', 'send_teams_message', "
            "or 'create_pagerduty_alert'."
        ),
    )
    to: str = Field(default="", description="Recipient email address(es), comma-separated.")
    subject: str = Field(default="", description="Email subject line.")
    body: str = Field(default="", description="Email body text.")
    channel: str = Field(default="#it-ops", description="Slack channel name (e.g. '#it-ops').")
    message: str = Field(default="", description="Message text for Slack or Teams.")
    webhook_url: str = Field(default="", description="Webhook URL for Slack or Teams.")
    service_key: str = Field(default="", description="PagerDuty routing/integration key.")
    description: str = Field(default="", description="PagerDuty alert summary/description.")
    severity: str = Field(
        default="error",
        description="Severity: 'critical', 'error', 'warning', or 'info' (or P1-P4).",
    )


class NotificationTool(CrewBaseTool):
    """
    Notification Tool for delivering IT alerts and status updates.

    Supports:
    - Email via SMTP / SMTPS (`send_email`)
    - Slack incoming webhooks (`send_slack_message`)
    - Microsoft Teams incoming webhooks (`send_teams_message`)
    - PagerDuty Events API v2 (`create_pagerduty_alert`)
    - Convenience dispatch from models.schemas.Alert (`notify_from_alert`)
    - CrewAI BaseTool and LangChain @tool compatibility
    - Graceful error handling (never raises raw exceptions to callers)

    Usage (direct):
        notifier = NotificationTool(slack_webhook_url="https://hooks.slack.com/...")
        res = notifier.send_slack_message("#incidents", "DB server unreachable")

    Usage (CrewAI):
        agent = Agent(..., tools=[NotificationTool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "notification_tool"
    description: str = (
        "Send notifications and escalate alerts via Email (SMTP), Slack webhook, "
        "Microsoft Teams webhook, or PagerDuty Events API v2."
    )
    args_schema: Type[BaseModel] = NotificationToolInput

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = ""
    smtp_from: str = "it-agent@enterprise.local"
    smtp_use_tls: bool = True
    slack_webhook_url: str = ""
    teams_webhook_url: str = ""
    pagerduty_routing_key: str = ""
    timeout: float = 15.0

    def __init__(
        self,
        smtp_host: str = "",
        smtp_port: int = 587,
        smtp_username: str = "",
        smtp_password: str = "",
        smtp_from: str = "it-agent@enterprise.local",
        smtp_use_tls: bool = True,
        slack_webhook_url: Optional[str] = None,
        teams_webhook_url: str = "",
        pagerduty_routing_key: Optional[str] = None,
        timeout: float = 15.0,
        **kwargs: Any,
    ) -> None:
        default_slack, default_pd = ("", "")
        if slack_webhook_url is None or pagerduty_routing_key is None:
            default_slack, default_pd = _load_default_alerting_settings()

        resolved_slack = default_slack if slack_webhook_url is None else slack_webhook_url
        resolved_pd = default_pd if pagerduty_routing_key is None else pagerduty_routing_key

        super().__init__(
            smtp_host=smtp_host,
            smtp_port=smtp_port,
            smtp_username=smtp_username,
            smtp_password=smtp_password,
            smtp_from=smtp_from,
            smtp_use_tls=smtp_use_tls,
            slack_webhook_url=resolved_slack,
            teams_webhook_url=teams_webhook_url,
            pagerduty_routing_key=resolved_pd,
            timeout=timeout,
            **kwargs,
        )

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    # ------------------------------------------------------------------
    # Email via SMTP
    # ------------------------------------------------------------------

    def send_email(
        self,
        to: Union[str, List[str]],
        subject: str,
        body: str,
        html: bool = False,
    ) -> NotificationResult:
        """
        Send an email notification via SMTP.

        Args:
            to:      Recipient email address (or comma-separated / list of addresses).
            subject: Email subject line.
            body:    Email message content (plain text or HTML if html=True).
            html:    Set True to send body as text/html.

        Returns:
            NotificationResult indicating delivery outcome.
        """
        recipients = (
            [addr.strip() for addr in to.split(",") if addr.strip()]
            if isinstance(to, str)
            else [str(addr).strip() for addr in to if str(addr).strip()]
        )
        recipient_display = ", ".join(recipients)

        try:
            if not recipients:
                return NotificationResult(
                    channel_type="email",
                    recipient="",
                    success=False,
                    error="No recipient email address provided.",
                )
            if not self.smtp_host:
                return NotificationResult(
                    channel_type="email",
                    recipient=recipient_display,
                    success=False,
                    error="SMTP host is not configured.",
                )

            msg = EmailMessage()
            msg["Subject"] = subject
            msg["From"] = self.smtp_from
            msg["To"] = recipient_display
            if html:
                msg.set_content("This message requires an HTML-capable email client.")
                msg.add_alternative(body, subtype="html")
            else:
                msg.set_content(body)

            if self.smtp_port == 465:
                context = ssl.create_default_context()
                with smtplib.SMTP_SSL(
                    self.smtp_host, self.smtp_port, timeout=self.timeout, context=context
                ) as server:
                    if self.smtp_username and self.smtp_password:
                        server.login(self.smtp_username, self.smtp_password)
                    server.send_message(msg)
            else:
                with smtplib.SMTP(
                    self.smtp_host, self.smtp_port, timeout=self.timeout
                ) as server:
                    if self.smtp_use_tls:
                        server.starttls(context=ssl.create_default_context())
                    if self.smtp_username and self.smtp_password:
                        server.login(self.smtp_username, self.smtp_password)
                    server.send_message(msg)

            self._log.info("email_sent", to=recipient_display, subject=subject)
            return NotificationResult(
                channel_type="email",
                recipient=recipient_display,
                success=True,
                message_id=msg.get("Message-ID"),
            )
        except Exception as exc:
            self._log.error("email_send_failed", to=recipient_display, error=str(exc))
            return NotificationResult(
                channel_type="email",
                recipient=recipient_display,
                success=False,
                error=str(exc),
            )

    async def send_email_async(
        self,
        to: Union[str, List[str]],
        subject: str,
        body: str,
        html: bool = False,
    ) -> NotificationResult:
        """Async wrapper around send_email()."""
        return await asyncio.to_thread(self.send_email, to, subject, body, html)

    # ------------------------------------------------------------------
    # Slack webhook
    # ------------------------------------------------------------------

    def send_slack_message(
        self,
        channel: str,
        message: str,
        webhook_url: Optional[str] = None,
        username: str = "Enterprise IT Agent",
    ) -> NotificationResult:
        """
        Post a message to a Slack channel via an Incoming Webhook URL.

        Args:
            channel:     Target Slack channel (e.g. '#it-ops', '@oncall').
            message:     Message body (supports Slack mrkdwn).
            webhook_url: Optional webhook override (defaults to configured slack_webhook_url).
            username:    Display name for the webhook bot.

        Returns:
            NotificationResult with HTTP status and success flag.
        """
        url = (webhook_url or self.slack_webhook_url).strip()
        try:
            if not url:
                return NotificationResult(
                    channel_type="slack",
                    recipient=channel,
                    success=False,
                    error="Slack webhook URL is not configured.",
                )
            if not message:
                return NotificationResult(
                    channel_type="slack",
                    recipient=channel,
                    success=False,
                    error="Slack message text must not be empty.",
                )

            payload = {
                "channel": channel,
                "username": username,
                "text": message,
            }
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)

            status_code, is_success = _extract_is_success(resp)
            self._log.info(
                "slack_message_sent",
                channel=channel,
                status=status_code,
                success=is_success,
            )
            return NotificationResult(
                channel_type="slack",
                recipient=channel,
                success=is_success,
                status_code=status_code,
                error=None if is_success else f"HTTP {status_code}: {getattr(resp, 'text', '')}",
            )
        except Exception as exc:
            self._log.error("slack_send_failed", channel=channel, error=str(exc))
            return NotificationResult(
                channel_type="slack",
                recipient=channel,
                success=False,
                error=str(exc),
            )

    async def send_slack_message_async(
        self,
        channel: str,
        message: str,
        webhook_url: Optional[str] = None,
        username: str = "Enterprise IT Agent",
    ) -> NotificationResult:
        """Async version of send_slack_message() using httpx.AsyncClient."""
        url = (webhook_url or self.slack_webhook_url).strip()
        try:
            if not url:
                return NotificationResult(
                    channel_type="slack",
                    recipient=channel,
                    success=False,
                    error="Slack webhook URL is not configured.",
                )
            payload = {"channel": channel, "username": username, "text": message}
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload)
            status_code, is_success = _extract_is_success(resp)
            return NotificationResult(
                channel_type="slack",
                recipient=channel,
                success=is_success,
                status_code=status_code,
                error=None if is_success else f"HTTP {status_code}",
            )
        except Exception as exc:
            self._log.error("slack_send_async_failed", channel=channel, error=str(exc))
            return NotificationResult(
                channel_type="slack", recipient=channel, success=False, error=str(exc)
            )

    # ------------------------------------------------------------------
    # Microsoft Teams webhook
    # ------------------------------------------------------------------

    def send_teams_message(
        self,
        webhook_url: str,
        message: str,
        title: str = "Enterprise IT-Automation Notification",
        theme_color: str = "0076D7",
    ) -> NotificationResult:
        """
        Send a message card to a Microsoft Teams channel via webhook.

        Args:
            webhook_url: Microsoft Teams Incoming Webhook URL.
            message:     Message body text (Markdown supported).
            title:       Card title displayed at the top of the message.
            theme_color: Hex color accent for the Teams card (without '#').

        Returns:
            NotificationResult with HTTP status and success flag.
        """
        url = (webhook_url or self.teams_webhook_url).strip()
        try:
            if not url:
                return NotificationResult(
                    channel_type="teams",
                    recipient="teams_webhook",
                    success=False,
                    error="Microsoft Teams webhook URL is not configured.",
                )
            if not message:
                return NotificationResult(
                    channel_type="teams",
                    recipient=url,
                    success=False,
                    error="Teams message text must not be empty.",
                )

            payload = {
                "@type": "MessageCard",
                "@context": "http://schema.org/extensions",
                "themeColor": theme_color,
                "summary": title,
                "sections": [
                    {
                        "activityTitle": title,
                        "text": message,
                    }
                ],
            }
            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(url, json=payload)

            status_code, is_success = _extract_is_success(resp)
            self._log.info("teams_message_sent", status=status_code, success=is_success)
            return NotificationResult(
                channel_type="teams",
                recipient=url,
                success=is_success,
                status_code=status_code,
                error=None if is_success else f"HTTP {status_code}: {getattr(resp, 'text', '')}",
            )
        except Exception as exc:
            self._log.error("teams_send_failed", error=str(exc))
            return NotificationResult(
                channel_type="teams",
                recipient=url or "teams_webhook",
                success=False,
                error=str(exc),
            )

    async def send_teams_message_async(
        self,
        webhook_url: str,
        message: str,
        title: str = "Enterprise IT-Automation Notification",
        theme_color: str = "0076D7",
    ) -> NotificationResult:
        """Async version of send_teams_message() using httpx.AsyncClient."""
        url = (webhook_url or self.teams_webhook_url).strip()
        try:
            if not url:
                return NotificationResult(
                    channel_type="teams",
                    recipient="teams_webhook",
                    success=False,
                    error="Microsoft Teams webhook URL is not configured.",
                )
            payload = {
                "@type": "MessageCard",
                "@context": "http://schema.org/extensions",
                "themeColor": theme_color,
                "summary": title,
                "sections": [{"activityTitle": title, "text": message}],
            }
            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(url, json=payload)
            status_code, is_success = _extract_is_success(resp)
            return NotificationResult(
                channel_type="teams",
                recipient=url,
                success=is_success,
                status_code=status_code,
                error=None if is_success else f"HTTP {status_code}",
            )
        except Exception as exc:
            self._log.error("teams_send_async_failed", error=str(exc))
            return NotificationResult(
                channel_type="teams",
                recipient=url or "teams_webhook",
                success=False,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # PagerDuty Events API v2
    # ------------------------------------------------------------------

    def create_pagerduty_alert(
        self,
        service_key: str,
        description: str,
        severity: str = "error",
        source: str = "enterprise-it-agent",
        dedup_key: Optional[str] = None,
        custom_details: Optional[Dict[str, Any]] = None,
    ) -> NotificationResult:
        """
        Trigger an incident alert via the PagerDuty Events API v2.

        Args:
            service_key:    PagerDuty integration/routing key.
            description:    Human-readable alert summary (max 1024 chars).
            severity:       Alert severity ('critical', 'error', 'warning', 'info', or P1-P4).
            source:         Originating host or service name.
            dedup_key:      Optional deduplication key for grouping alerts.
            custom_details: Optional structured context dictionary.

        Returns:
            NotificationResult with HTTP status, PagerDuty dedup_key (message_id), and success.
        """
        routing_key = (service_key or self.pagerduty_routing_key).strip()
        masked_key = f"...{routing_key[-4:]}" if len(routing_key) >= 4 else "pagerduty"
        try:
            if not routing_key:
                return NotificationResult(
                    channel_type="pagerduty",
                    recipient=masked_key,
                    success=False,
                    error="PagerDuty service/routing key is required.",
                )
            if not description:
                return NotificationResult(
                    channel_type="pagerduty",
                    recipient=masked_key,
                    success=False,
                    error="Alert description must not be empty.",
                )

            norm_sev = _normalize_pagerduty_severity(severity)
            payload: Dict[str, Any] = {
                "routing_key": routing_key,
                "event_action": "trigger",
                "payload": {
                    "summary": description[:1024],
                    "source": source,
                    "severity": norm_sev,
                    "timestamp": _utc_now_iso(),
                    "custom_details": custom_details or {},
                },
            }
            if dedup_key:
                payload["dedup_key"] = dedup_key

            with httpx.Client(timeout=self.timeout) as client:
                resp = client.post(PAGERDUTY_EVENTS_URL, json=payload)

            status_code, is_success = _extract_is_success(resp)
            pd_dedup_key: Optional[str] = dedup_key
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("dedup_key"):
                    pd_dedup_key = str(body["dedup_key"])
            except Exception:
                pass

            self._log.info(
                "pagerduty_alert_created",
                severity=norm_sev,
                source=source,
                status=status_code,
                success=is_success,
            )
            return NotificationResult(
                channel_type="pagerduty",
                recipient=masked_key,
                success=is_success,
                status_code=status_code,
                message_id=pd_dedup_key,
                error=None if is_success else f"HTTP {status_code}: {getattr(resp, 'text', '')}",
            )
        except Exception as exc:
            self._log.error("pagerduty_alert_failed", error=str(exc))
            return NotificationResult(
                channel_type="pagerduty",
                recipient=masked_key,
                success=False,
                error=str(exc),
            )

    async def create_pagerduty_alert_async(
        self,
        service_key: str,
        description: str,
        severity: str = "error",
        source: str = "enterprise-it-agent",
        dedup_key: Optional[str] = None,
        custom_details: Optional[Dict[str, Any]] = None,
    ) -> NotificationResult:
        """Async version of create_pagerduty_alert() using httpx.AsyncClient."""
        routing_key = (service_key or self.pagerduty_routing_key).strip()
        masked_key = f"...{routing_key[-4:]}" if len(routing_key) >= 4 else "pagerduty"
        try:
            if not routing_key:
                return NotificationResult(
                    channel_type="pagerduty",
                    recipient=masked_key,
                    success=False,
                    error="PagerDuty service/routing key is required.",
                )
            norm_sev = _normalize_pagerduty_severity(severity)
            payload: Dict[str, Any] = {
                "routing_key": routing_key,
                "event_action": "trigger",
                "payload": {
                    "summary": description[:1024],
                    "source": source,
                    "severity": norm_sev,
                    "timestamp": _utc_now_iso(),
                    "custom_details": custom_details or {},
                },
            }
            if dedup_key:
                payload["dedup_key"] = dedup_key

            async with httpx.AsyncClient(timeout=self.timeout) as client:
                resp = await client.post(PAGERDUTY_EVENTS_URL, json=payload)

            status_code, is_success = _extract_is_success(resp)
            pd_dedup_key: Optional[str] = dedup_key
            try:
                body = resp.json()
                if isinstance(body, dict) and body.get("dedup_key"):
                    pd_dedup_key = str(body["dedup_key"])
            except Exception:
                pass
            return NotificationResult(
                channel_type="pagerduty",
                recipient=masked_key,
                success=is_success,
                status_code=status_code,
                message_id=pd_dedup_key,
                error=None if is_success else f"HTTP {status_code}",
            )
        except Exception as exc:
            self._log.error("pagerduty_alert_async_failed", error=str(exc))
            return NotificationResult(
                channel_type="pagerduty",
                recipient=masked_key,
                success=False,
                error=str(exc),
            )

    # ------------------------------------------------------------------
    # Schemas.Alert convenience helper
    # ------------------------------------------------------------------

    def notify_from_alert(
        self,
        alert: Alert,
        slack_channel: str = "#it-ops",
        email_to: Optional[str] = None,
        teams_webhook: Optional[str] = None,
        pagerduty_service_key: Optional[str] = None,
    ) -> List[NotificationResult]:
        """
        Dispatch notifications across all configured channels for a models.schemas.Alert.

        Returns a list of NotificationResult objects for every channel attempted.
        """
        results: List[NotificationResult] = []
        try:
            summary = f"[{alert.severity.value.upper()}] {alert.source}: {alert.message}"
            if self.slack_webhook_url:
                results.append(self.send_slack_message(slack_channel, summary))
            if teams_webhook or self.teams_webhook_url:
                color = (
                    "D63333"
                    if alert.severity in (AlertSeverity.CRITICAL, AlertSeverity.ERROR)
                    else "FFA500"
                )
                results.append(
                    self.send_teams_message(
                        teams_webhook or self.teams_webhook_url,
                        alert.message,
                        title=f"IT Alert ({alert.severity.value.upper()}) — {alert.source}",
                        theme_color=color,
                    )
                )
            if email_to and self.smtp_host:
                results.append(
                    self.send_email(
                        email_to,
                        summary[:120],
                        f"Alert ID: {alert.id}\nSource: {alert.source}\n"
                        f"Severity: {alert.severity.value}\nMessage: {alert.message}\n"
                        f"Details: {alert.details}",
                    )
                )
            if (pagerduty_service_key or self.pagerduty_routing_key) and alert.severity in (
                AlertSeverity.CRITICAL,
                AlertSeverity.ERROR,
            ):
                results.append(
                    self.create_pagerduty_alert(
                        service_key=pagerduty_service_key or self.pagerduty_routing_key,
                        description=summary,
                        severity=alert.severity.value,
                        source=alert.source,
                        dedup_key=alert.id,
                        custom_details=alert.details,
                    )
                )
        except Exception as exc:
            self._log.error("notify_from_alert_error", error=str(exc))
            results.append(
                NotificationResult(
                    channel_type="alert_dispatch",
                    recipient=alert.source,
                    success=False,
                    error=str(exc),
                )
            )
        return results

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    def _run(
        self,
        action: str = "send_slack_message",
        to: str = "",
        subject: str = "",
        body: str = "",
        channel: str = "#it-ops",
        message: str = "",
        webhook_url: str = "",
        service_key: str = "",
        description: str = "",
        severity: str = "error",
    ) -> dict[str, Any]:
        """Execute a notification action for CrewAI agents."""
        try:
            act = action.lower().strip()
            if act == "send_email":
                return self.send_email(to=to, subject=subject, body=body).model_dump()
            if act == "send_teams_message":
                return self.send_teams_message(
                    webhook_url=webhook_url, message=message
                ).model_dump()
            if act == "create_pagerduty_alert":
                return self.create_pagerduty_alert(
                    service_key=service_key,
                    description=description or message,
                    severity=severity,
                ).model_dump()
            return self.send_slack_message(
                channel=channel,
                message=message or body or description,
                webhook_url=webhook_url or None,
            ).model_dump()
        except Exception as exc:
            self._log.error("notification_tool_run_error", action=action, error=str(exc))
            return {
                "channel_type": action,
                "success": False,
                "error": str(exc),
            }

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [
            notify_send_email,
            notify_send_slack_message,
            notify_send_teams_message,
            notify_create_pagerduty_alert,
        ]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers
# ---------------------------------------------------------------------------


@tool
def notify_send_email(
    to: str,
    subject: str,
    body: str,
    smtp_host: str = "",
    smtp_port: int = 587,
    smtp_username: str = "",
    smtp_password: str = "",
    smtp_from: str = "it-agent@enterprise.local",
) -> dict:
    """
    Send an email notification via SMTP.

    Args:
        to:            Recipient email address (or comma-separated addresses).
        subject:       Email subject line.
        body:          Plain-text email body.
        smtp_host:     SMTP server hostname.
        smtp_port:     SMTP server port (default: 587).
        smtp_username: Optional SMTP auth username.
        smtp_password: Optional SMTP auth password.
        smtp_from:     Sender email address.

    Returns:
        dict representation of NotificationResult.
    """
    notifier = NotificationTool(
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        smtp_from=smtp_from,
        slack_webhook_url="",
        pagerduty_routing_key="",
    )
    return notifier.send_email(to=to, subject=subject, body=body).model_dump()


@tool
def notify_send_slack_message(
    channel: str,
    message: str,
    webhook_url: str = "",
) -> dict:
    """
    Send a notification to a Slack channel using an Incoming Webhook URL.

    Args:
        channel:     Slack channel name (e.g. '#it-ops').
        message:     Message content to post.
        webhook_url: Slack Incoming Webhook URL (falls back to configured setting).

    Returns:
        dict representation of NotificationResult.
    """
    notifier = NotificationTool(
        slack_webhook_url=webhook_url or None,
        pagerduty_routing_key="",
    )
    return notifier.send_slack_message(
        channel=channel, message=message, webhook_url=webhook_url or None
    ).model_dump()


@tool
def notify_send_teams_message(
    webhook_url: str,
    message: str,
    title: str = "Enterprise IT-Automation Notification",
) -> dict:
    """
    Send a notification card to a Microsoft Teams channel via webhook.

    Args:
        webhook_url: Microsoft Teams Incoming Webhook URL.
        message:     Notification message text.
        title:       Card header title.

    Returns:
        dict representation of NotificationResult.
    """
    notifier = NotificationTool(
        teams_webhook_url=webhook_url,
        slack_webhook_url="",
        pagerduty_routing_key="",
    )
    return notifier.send_teams_message(
        webhook_url=webhook_url, message=message, title=title
    ).model_dump()


@tool
def notify_create_pagerduty_alert(
    service_key: str,
    description: str,
    severity: str = "error",
    source: str = "enterprise-it-agent",
) -> dict:
    """
    Trigger an alert in PagerDuty via the Events API v2.

    Args:
        service_key: PagerDuty integration/routing key.
        description: Summary of the incident or alert.
        severity:    Alert severity ('critical', 'error', 'warning', 'info', or P1-P4).
        source:      Originating hostname or service.

    Returns:
        dict representation of NotificationResult including dedup_key.
    """
    notifier = NotificationTool(
        slack_webhook_url="",
        pagerduty_routing_key=service_key or None,
    )
    return notifier.create_pagerduty_alert(
        service_key=service_key,
        description=description,
        severity=severity,
        source=source,
    ).model_dump()
