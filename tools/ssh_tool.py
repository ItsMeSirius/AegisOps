"""
SSH Tool — Execute commands and transfer files on remote hosts via SSH (paramiko).

Compatible with both CrewAI BaseTool and LangChain @tool decorator.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any, List, Optional, Type

import paramiko
import structlog
from langchain_core.tools import BaseTool as LangChainBaseTool, tool
from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, model_validator

try:
    from crewai.tools import BaseTool as CrewBaseTool
except ImportError:  # pragma: no cover
    from crewai_tools import BaseTool as CrewBaseTool  # type: ignore[no-redef]

from models.schemas import TaskOutcome, TaskResult

logger = structlog.get_logger(__name__)


class SSHCommandResult(BaseModel):
    """Structured result of an SSH command execution."""

    host: str
    command: str
    stdout: str = ""
    stderr: str = ""
    exit_code: int = -1
    duration: float = 0.0
    success: bool = False

    @model_validator(mode="before")
    @classmethod
    def _accept_duration_alias(cls, data: Any) -> Any:
        if isinstance(data, dict) and "duration" not in data and "duration_seconds" in data:
            data = {**data, "duration": data["duration_seconds"]}
        return data

    @property
    def duration_seconds(self) -> float:
        """Backward-compatible alias for duration."""
        return self.duration

    def to_task_result(self, task_id: str = "") -> TaskResult:
        """Convert this SSH command result into a schemas.TaskResult."""
        return TaskResult(
            task_id=task_id or f"ssh-{self.host}",
            outcome=TaskOutcome.SUCCESS if self.success else TaskOutcome.FAILURE,
            summary=(
                f"SSH command '{self.command}' on {self.host} "
                f"{'succeeded' if self.success else 'failed'} (exit={self.exit_code})."
            ),
            logs=[line for line in self.stdout.splitlines() if line],
            duration_seconds=max(0.0, self.duration),
            error=self.stderr or None if not self.success else None,
            agent_name="SSHTool",
        )


class SSHConnectionConfig(BaseModel):
    """SSH connection parameters."""

    host: str
    port: int = 22
    username: str
    password: Optional[str] = None
    key_filename: Optional[str] = None
    timeout: float = 30.0


class SSHToolInput(BaseModel):
    """Input schema for CrewAI SSHTool execution."""

    host: str = Field(..., description="Hostname or IP address of the remote server.")
    username: str = Field(default="admin", description="SSH login username.")
    command: str = Field(default="", description="Shell command to execute on the remote host.")
    action: str = Field(
        default="execute_command",
        description="Operation to perform: 'execute_command', 'upload_file', or 'download_file'.",
    )
    password: str = Field(default="", description="SSH password (optional if using key_filename).")
    key_filename: str = Field(default="", description="Path to private key file.")
    port: int = Field(default=22, description="SSH port (default: 22).")
    timeout: float = Field(default=60.0, description="Connection/command timeout in seconds.")
    local_path: str = Field(default="", description="Local file path for upload/download.")
    remote_path: str = Field(default="", description="Remote file path for upload/download.")


class SSHTool(CrewBaseTool):
    """
    SSH Tool for executing commands and transferring files on remote hosts.

    Wraps paramiko's SSHClient to provide:
    - Synchronous and async-compatible command execution with timeout support
    - File upload / download via SFTP
    - Structured output (stdout, stderr, exit_code, duration)
    - CrewAI BaseTool and LangChain @tool compatibility
    - Graceful error handling (never raises raw exceptions to callers)

    Usage (direct):
        ssh = SSHTool()
        ssh.connect("10.0.0.1", username="admin", password="secret")
        result = ssh.execute_command("uptime")
        ssh.close()

    Usage (CrewAI):
        agent = Agent(..., tools=[SSHTool()])
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    name: str = "ssh_tool"
    description: str = (
        "Execute shell commands or transfer files (upload/download) on remote "
        "Linux/Unix hosts over SSH using paramiko. Returns structured output "
        "with stdout, stderr, exit_code, and duration."
    )
    args_schema: Type[BaseModel] = SSHToolInput

    default_port: int = 22
    default_timeout: float = 30.0

    _client: Optional[paramiko.SSHClient] = PrivateAttr(default=None)
    _connected_host: Optional[str] = PrivateAttr(default=None)

    def __init__(
        self,
        default_port: int = 22,
        default_timeout: float = 30.0,
        **kwargs: Any,
    ) -> None:
        super().__init__(
            default_port=default_port,
            default_timeout=default_timeout,
            **kwargs,
        )

    @property
    def _log(self) -> Any:
        return structlog.get_logger(self.__class__.__name__)

    # ------------------------------------------------------------------
    # Context manager support
    # ------------------------------------------------------------------

    def __enter__(self) -> "SSHTool":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    async def __aenter__(self) -> "SSHTool":
        return self

    async def __aexit__(self, *_: Any) -> None:
        await self.close_async()

    # ------------------------------------------------------------------
    # Connection management
    # ------------------------------------------------------------------

    def connect(
        self,
        host: str,
        username: str,
        port: Optional[int] = None,
        password: Optional[str] = None,
        key_filename: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> bool:
        """
        Establish an SSH connection to *host*.

        Returns True on success, False on failure (details logged).
        """
        resolved_port = port if port is not None else self.default_port
        resolved_timeout = timeout if timeout is not None else self.default_timeout
        try:
            if not host or not username:
                self._log.error("ssh_connect_invalid_args", host=host, username=username)
                return False

            if self._client is not None:
                self.close()

            client = paramiko.SSHClient()
            client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            connect_kwargs: dict[str, Any] = {
                "hostname": host,
                "port": resolved_port,
                "username": username,
                "timeout": resolved_timeout,
            }
            if password:
                connect_kwargs["password"] = password
            if key_filename:
                connect_kwargs["key_filename"] = key_filename

            client.connect(**connect_kwargs)
            self._client = client
            self._connected_host = host
            self._log.info("ssh_connected", host=host, port=resolved_port, username=username)
            return True
        except paramiko.AuthenticationException as exc:
            self._log.error("ssh_auth_failed", host=host, error=str(exc))
            return False
        except Exception as exc:
            self._log.error("ssh_connect_failed", host=host, error=str(exc))
            return False

    async def connect_async(
        self,
        host: str,
        username: str,
        port: Optional[int] = None,
        password: Optional[str] = None,
        key_filename: Optional[str] = None,
        timeout: Optional[float] = None,
    ) -> bool:
        """Async wrapper around connect()."""
        return await asyncio.to_thread(
            self.connect, host, username, port, password, key_filename, timeout
        )

    def close(self) -> None:
        """Close the SSH connection if open."""
        try:
            if self._client is not None:
                self._client.close()
                self._log.info("ssh_disconnected", host=self._connected_host)
        except Exception as exc:
            self._log.warning("ssh_close_error", host=self._connected_host, error=str(exc))
        finally:
            self._client = None
            self._connected_host = None

    async def close_async(self) -> None:
        """Async wrapper around close()."""
        await asyncio.to_thread(self.close)

    # ------------------------------------------------------------------
    # Command execution
    # ------------------------------------------------------------------

    def execute_command(
        self,
        command: str,
        timeout: float = 60.0,
    ) -> SSHCommandResult:
        """
        Run *command* on the remote host and return a structured result.

        Args:
            command: Shell command to execute remotely.
            timeout: Max seconds to wait for the command to complete.

        Returns:
            SSHCommandResult with stdout, stderr, exit_code, duration, and success.
        """
        host = self._connected_host or "unknown"
        if not self._client:
            return SSHCommandResult(
                host=host,
                command=command,
                stdout="",
                stderr="No active SSH connection.",
                exit_code=-1,
                duration=0.0,
                success=False,
            )

        if not command or not command.strip():
            return SSHCommandResult(
                host=host,
                command=command,
                stdout="",
                stderr="Command must not be empty.",
                exit_code=-1,
                duration=0.0,
                success=False,
            )

        t0 = time.monotonic()
        try:
            stdin, stdout, stderr = self._client.exec_command(command, timeout=timeout)
            try:
                if hasattr(stdout, "channel") and stdout.channel is not None:
                    stdout.channel.settimeout(timeout)
            except Exception:
                pass

            raw_stdout = stdout.read()
            raw_stderr = stderr.read()
            stdout_str = (
                raw_stdout.decode("utf-8", errors="replace")
                if isinstance(raw_stdout, (bytes, bytearray))
                else str(raw_stdout)
            )
            stderr_str = (
                raw_stderr.decode("utf-8", errors="replace")
                if isinstance(raw_stderr, (bytes, bytearray))
                else str(raw_stderr)
            )
            exit_code = int(stdout.channel.recv_exit_status())
            duration = round(time.monotonic() - t0, 3)

            for stream in (stdin, stdout, stderr):
                try:
                    stream.close()
                except Exception:
                    pass

            result = SSHCommandResult(
                host=host,
                command=command,
                stdout=stdout_str,
                stderr=stderr_str,
                exit_code=exit_code,
                duration=duration,
                success=(exit_code == 0),
            )
            self._log.info(
                "ssh_command_executed",
                host=host,
                command=command,
                exit_code=exit_code,
                duration=duration,
            )
            return result
        except Exception as exc:
            duration = round(time.monotonic() - t0, 3)
            self._log.error("ssh_command_failed", host=host, command=command, error=str(exc))
            return SSHCommandResult(
                host=host,
                command=command,
                stdout="",
                stderr=str(exc),
                exit_code=-1,
                duration=duration,
                success=False,
            )

    async def execute_command_async(
        self,
        command: str,
        timeout: float = 60.0,
    ) -> SSHCommandResult:
        """Async wrapper around execute_command() with asyncio timeout guard."""
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self.execute_command, command, timeout),
                timeout=timeout + 2.0,
            )
        except asyncio.TimeoutError:
            host = self._connected_host or "unknown"
            self._log.error("ssh_command_async_timeout", host=host, command=command, timeout=timeout)
            return SSHCommandResult(
                host=host,
                command=command,
                stdout="",
                stderr=f"Command timed out after {timeout}s",
                exit_code=-1,
                duration=float(timeout),
                success=False,
            )
        except Exception as exc:
            host = self._connected_host or "unknown"
            self._log.error("ssh_command_async_error", host=host, command=command, error=str(exc))
            return SSHCommandResult(
                host=host,
                command=command,
                stdout="",
                stderr=str(exc),
                exit_code=-1,
                duration=0.0,
                success=False,
            )

    # ------------------------------------------------------------------
    # File transfer (SFTP)
    # ------------------------------------------------------------------

    def upload_file(self, local_path: str, remote_path: str) -> bool:
        """
        Upload a local file to the remote host via SFTP.

        Returns True on success, False on failure.
        """
        if not self._client:
            self._log.error("sftp_upload_no_connection")
            return False
        sftp = None
        try:
            sftp = self._client.open_sftp()
            sftp.put(local_path, remote_path)
            self._log.info(
                "sftp_uploaded",
                local=local_path,
                remote=remote_path,
                host=self._connected_host,
            )
            return True
        except Exception as exc:
            self._log.error(
                "sftp_upload_failed",
                local=local_path,
                remote=remote_path,
                error=str(exc),
            )
            return False
        finally:
            if sftp is not None:
                try:
                    sftp.close()
                except Exception:
                    pass

    async def upload_file_async(self, local_path: str, remote_path: str) -> bool:
        """Async wrapper around upload_file()."""
        return await asyncio.to_thread(self.upload_file, local_path, remote_path)

    def download_file(self, remote_path: str, local_path: str) -> bool:
        """
        Download a file from the remote host via SFTP.

        Returns True on success, False on failure.
        """
        if not self._client:
            self._log.error("sftp_download_no_connection")
            return False
        sftp = None
        try:
            sftp = self._client.open_sftp()
            sftp.get(remote_path, local_path)
            self._log.info(
                "sftp_downloaded",
                remote=remote_path,
                local=local_path,
                host=self._connected_host,
            )
            return True
        except Exception as exc:
            self._log.error(
                "sftp_download_failed",
                remote=remote_path,
                local=local_path,
                error=str(exc),
            )
            return False
        finally:
            if sftp is not None:
                try:
                    sftp.close()
                except Exception:
                    pass

    async def download_file_async(self, remote_path: str, local_path: str) -> bool:
        """Async wrapper around download_file()."""
        return await asyncio.to_thread(self.download_file, remote_path, local_path)

    # ------------------------------------------------------------------
    # CrewAI BaseTool interface
    # ------------------------------------------------------------------

    def _run(
        self,
        host: str,
        username: str = "admin",
        command: str = "",
        action: str = "execute_command",
        password: str = "",
        key_filename: str = "",
        port: int = 22,
        timeout: float = 60.0,
        local_path: str = "",
        remote_path: str = "",
    ) -> dict[str, Any]:
        """Execute an SSH operation for CrewAI agents."""
        ssh = SSHTool(default_port=port, default_timeout=timeout)
        try:
            connected = ssh.connect(
                host=host,
                username=username,
                port=port,
                password=password or None,
                key_filename=key_filename or None,
                timeout=timeout,
            )
            if not connected:
                return {
                    "host": host,
                    "action": action,
                    "success": False,
                    "stderr": "Failed to establish SSH connection.",
                    "exit_code": -1,
                }

            if action == "upload_file":
                ok = ssh.upload_file(local_path, remote_path)
                return {
                    "host": host,
                    "action": action,
                    "local_path": local_path,
                    "remote_path": remote_path,
                    "success": ok,
                }
            if action == "download_file":
                ok = ssh.download_file(remote_path, local_path)
                return {
                    "host": host,
                    "action": action,
                    "remote_path": remote_path,
                    "local_path": local_path,
                    "success": ok,
                }

            return ssh.execute_command(command, timeout=timeout).model_dump()
        except Exception as exc:
            self._log.error("ssh_tool_run_error", host=host, action=action, error=str(exc))
            return {"host": host, "action": action, "success": False, "error": str(exc)}
        finally:
            ssh.close()

    @staticmethod
    def as_langchain_tools() -> List[LangChainBaseTool]:
        """Return LangChain @tool equivalents for LangChain / LangGraph workflows."""
        return [ssh_execute_command, ssh_upload_file, ssh_download_file]


# ---------------------------------------------------------------------------
# LangChain @tool wrappers (stateless, one-shot connections)
# ---------------------------------------------------------------------------


@tool
def ssh_execute_command(
    host: str,
    username: str,
    command: str,
    password: str = "",
    key_filename: str = "",
    port: int = 22,
    timeout: float = 60.0,
) -> dict:
    """
    Execute a shell command on a remote host via SSH and return structured output.

    Use this tool to run ad-hoc commands on Linux/Unix servers (e.g. check
    disk space, restart a service, read a log file).

    Args:
        host:         IP address or hostname of the remote server.
        username:     SSH login username.
        command:      Shell command to run on the remote host.
        password:     SSH password (leave blank when using key-based auth).
        key_filename: Path to private key file (leave blank when using password).
        port:         SSH port (default 22).
        timeout:      Command timeout in seconds (default 60).

    Returns:
        dict with keys: host, command, stdout, stderr, exit_code, duration, success.
    """
    ssh = SSHTool()
    try:
        connected = ssh.connect(
            host=host,
            username=username,
            port=port,
            password=password or None,
            key_filename=key_filename or None,
            timeout=timeout,
        )
        if not connected:
            return SSHCommandResult(
                host=host,
                command=command,
                stderr="Failed to establish SSH connection.",
                exit_code=-1,
                duration=0.0,
                success=False,
            ).model_dump()
        return ssh.execute_command(command, timeout=timeout).model_dump()
    except Exception as exc:
        logger.error("ssh_execute_command_tool_error", host=host, error=str(exc))
        return SSHCommandResult(
            host=host,
            command=command,
            stderr=str(exc),
            exit_code=-1,
            duration=0.0,
            success=False,
        ).model_dump()
    finally:
        ssh.close()


@tool
def ssh_upload_file(
    host: str,
    username: str,
    local_path: str,
    remote_path: str,
    password: str = "",
    key_filename: str = "",
    port: int = 22,
    timeout: float = 60.0,
) -> dict:
    """
    Upload a local file to a remote host over SFTP/SSH.

    Args:
        host:         Remote hostname or IP address.
        username:     SSH login username.
        local_path:   Path to the local file to upload.
        remote_path:  Destination path on the remote host.
        password:     SSH password (optional when using key_filename).
        key_filename: Path to private key file (optional).
        port:         SSH port (default 22).
        timeout:      Connection timeout in seconds (default 60).

    Returns:
        dict with host, local_path, remote_path, success (bool), and error if any.
    """
    ssh = SSHTool()
    try:
        if not ssh.connect(
            host=host,
            username=username,
            port=port,
            password=password or None,
            key_filename=key_filename or None,
            timeout=timeout,
        ):
            return {
                "host": host,
                "local_path": local_path,
                "remote_path": remote_path,
                "success": False,
                "error": "Failed to establish SSH connection.",
            }
        ok = ssh.upload_file(local_path, remote_path)
        return {
            "host": host,
            "local_path": local_path,
            "remote_path": remote_path,
            "success": ok,
        }
    except Exception as exc:
        logger.error("ssh_upload_file_tool_error", host=host, error=str(exc))
        return {
            "host": host,
            "local_path": local_path,
            "remote_path": remote_path,
            "success": False,
            "error": str(exc),
        }
    finally:
        ssh.close()


@tool
def ssh_download_file(
    host: str,
    username: str,
    remote_path: str,
    local_path: str,
    password: str = "",
    key_filename: str = "",
    port: int = 22,
    timeout: float = 60.0,
) -> dict:
    """
    Download a file from a remote host over SFTP/SSH.

    Args:
        host:         Remote hostname or IP address.
        username:     SSH login username.
        remote_path:  Source file path on the remote host.
        local_path:   Local destination path.
        password:     SSH password (optional when using key_filename).
        key_filename: Path to private key file (optional).
        port:         SSH port (default 22).
        timeout:      Connection timeout in seconds (default 60).

    Returns:
        dict with host, remote_path, local_path, success (bool), and error if any.
    """
    ssh = SSHTool()
    try:
        if not ssh.connect(
            host=host,
            username=username,
            port=port,
            password=password or None,
            key_filename=key_filename or None,
            timeout=timeout,
        ):
            return {
                "host": host,
                "remote_path": remote_path,
                "local_path": local_path,
                "success": False,
                "error": "Failed to establish SSH connection.",
            }
        ok = ssh.download_file(remote_path, local_path)
        return {
            "host": host,
            "remote_path": remote_path,
            "local_path": local_path,
            "success": ok,
        }
    except Exception as exc:
        logger.error("ssh_download_file_tool_error", host=host, error=str(exc))
        return {
            "host": host,
            "remote_path": remote_path,
            "local_path": local_path,
            "success": False,
            "error": str(exc),
        }
    finally:
        ssh.close()
