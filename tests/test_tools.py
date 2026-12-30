"""
tests/test_tools.py — Mock-based unit tests for all IT automation tools.

Covers:
  - SSHTool (paramiko mocked): connect, execute_command, async, upload/download, errors, @tools
  - APITool (httpx mocked): GET/POST/PUT/DELETE, ITSM + schema models, retries, timeouts, @tools
  - SystemTool (psutil & subprocess mocked): disk, memory, cpu, system_info, processes, services, scripts, @tools
  - SNMPTool (_snmp_get/_snmp_walk & v3 mocked): system_info, cpu_memory, interfaces, errors, @tools
  - ComplianceTool (subprocess, open, ssl/socket mocked): password, firewall, patches, users, ssl, report, @tools
  - NotificationTool (smtplib & httpx mocked): email, slack, teams, pagerduty, alert dispatch, @tools
"""

from __future__ import annotations

import datetime
import io
import socket
import ssl
import subprocess
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, mock_open, patch

import httpx
import paramiko
import psutil
import pytest

from models.schemas import ServiceStatus as SchemaServiceStatus
from tools.api_tool import (
    APITool,
    ChangeRequestPayload,
    IncidentPayload,
    api_request,
    itsm_create_change_request,
    itsm_create_incident,
    itsm_get_cmdb_item,
    itsm_update_incident,
)
from tools.compliance_tool import (
    ComplianceTool,
    compliance_audit_user_accounts,
    compliance_check_firewall_rules,
    compliance_check_password_policy,
    compliance_check_patch_level,
    compliance_check_ssl_certificates,
    compliance_generate_report,
)
from tools.notification_tool import (
    NotificationTool,
    notify_create_pagerduty_alert,
    notify_send_email,
    notify_send_slack_message,
    notify_send_teams_message,
)
from tools.snmp_tool import (
    OID_CPU_LOAD,
    OID_MEM_FREE,
    OID_MEM_TOTAL,
    OID_SYSCONTACT,
    OID_SYSDESCR,
    OID_SYSLOCATION,
    OID_SYSNAME,
    OID_SYSUPTIME,
    SNMPTool,
    SNMPv3Params,
    snmp_get_cpu_memory,
    snmp_get_interface_stats,
    snmp_get_system_info,
)
from tools.ssh_tool import (
    SSHTool,
    ssh_download_file,
    ssh_execute_command,
    ssh_upload_file,
)
from tools.system_tool import (
    SystemTool,
    system_check_service_status,
    system_get_cpu_usage,
    system_get_disk_usage,
    system_get_memory_usage,
    system_kill_process,
    system_list_processes,
    system_restart_service,
    system_run_script,
)


# ===========================================================================
# SSHTool Tests
# ===========================================================================


class TestSSHTool:
    def test_connect_success_with_password(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ok = ssh.connect("10.0.0.10", username="admin", password="secret", port=2222)
            assert ok is True
            mock_ssh_client.connect.assert_called_once_with(
                hostname="10.0.0.10",
                port=2222,
                username="admin",
                timeout=30.0,
                password="secret",
            )

    def test_connect_success_with_key(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ok = ssh.connect("10.0.0.10", username="ubuntu", key_filename="/home/u/.ssh/id_rsa")
            assert ok is True
            mock_ssh_client.connect.assert_called_once_with(
                hostname="10.0.0.10",
                port=22,
                username="ubuntu",
                timeout=30.0,
                key_filename="/home/u/.ssh/id_rsa",
            )

    def test_connect_invalid_args_and_auth_failure(self, mock_ssh_client):
        ssh = SSHTool()
        assert ssh.connect("", username="admin") is False

        mock_ssh_client.connect.side_effect = paramiko.AuthenticationException("bad creds")
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            assert ssh.connect("10.0.0.10", username="admin", password="wrong") is False

    def test_connect_generic_exception(self, mock_ssh_client):
        mock_ssh_client.connect.side_effect = OSError("Network unreachable")
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            assert ssh.connect("10.0.0.10", username="admin") is False

    def test_execute_command_without_connection_and_empty_cmd(self, mock_ssh_client):
        ssh = SSHTool()
        res = ssh.execute_command("uptime")
        assert res.success is False
        assert res.exit_code == -1
        assert "No active SSH connection" in res.stderr

        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh.connect("web01.prod", username="admin", password="pw")
            res_empty = ssh.execute_command("   ")
            assert res_empty.success is False
            assert "must not be empty" in res_empty.stderr

    def test_execute_command_success(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ssh.connect("web01.prod", username="admin", password="pw")
            res = ssh.execute_command("uptime")

            assert res.success is True
            assert res.exit_code == 0
            assert res.host == "web01.prod"
            assert "mock command output" in res.stdout
            assert res.stderr == ""
            assert res.duration_seconds >= 0.0

    def test_execute_command_nonzero_exit(self, mock_ssh_client):
        _, stdout_m, stderr_m = mock_ssh_client.exec_command.return_value
        stdout_m.read.return_value = b""
        stderr_m.read.return_value = b"service not found\n"
        stdout_m.channel.recv_exit_status.return_value = 4

        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ssh.connect("web01.prod", username="admin", password="pw")
            res = ssh.execute_command("systemctl status bogus")

            assert res.success is False
            assert res.exit_code == 4
            assert "service not found" in res.stderr
            task_res = res.to_task_result()
            assert task_res.outcome.value == "failure"

    def test_execute_command_exception(self, mock_ssh_client):
        mock_ssh_client.exec_command.side_effect = paramiko.SSHException("Channel closed")
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ssh.connect("web01.prod", username="admin", password="pw")
            res = ssh.execute_command("ls")
            assert res.success is False
            assert res.exit_code == -1
            assert "Channel closed" in res.stderr

    @pytest.mark.asyncio
    async def test_execute_command_async_and_timeout(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            async with SSHTool() as ssh:
                assert await ssh.connect_async("web01.prod", username="admin", password="pw") is True
                res = await ssh.execute_command_async("whoami")
                assert res.success is True
                assert res.exit_code == 0

        def _close_and_timeout(coro, *args, **kwargs):
            coro.close()
            raise __import__("asyncio").TimeoutError()

        ssh2 = SSHTool()
        with patch("tools.ssh_tool.asyncio.wait_for", side_effect=_close_and_timeout):
            res_to = await ssh2.execute_command_async("sleep 999", timeout=1.0)
            assert res_to.success is False
            assert "timed out" in res_to.stderr.lower()

    def test_upload_and_download_file(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ssh.connect("web01.prod", username="admin", password="pw")

            assert ssh.upload_file("/tmp/a.txt", "/remote/a.txt") is True
            mock_ssh_client.open_sftp().put.assert_called_once_with("/tmp/a.txt", "/remote/a.txt")

            assert ssh.download_file("/remote/b.txt", "/tmp/b.txt") is True
            mock_ssh_client.open_sftp().get.assert_called_once_with("/remote/b.txt", "/tmp/b.txt")

    def test_sftp_without_connection_and_error(self, mock_ssh_client):
        ssh = SSHTool()
        assert ssh.upload_file("/a", "/b") is False
        assert ssh.download_file("/a", "/b") is False

        mock_ssh_client.open_sftp.side_effect = OSError("SFTP failure")
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh.connect("web01.prod", username="admin", password="pw")
            assert ssh.upload_file("/a", "/b") is False
            assert ssh.download_file("/a", "/b") is False

    def test_close_and_crewai_run(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            ssh = SSHTool()
            ssh.connect("web01.prod", username="admin", password="pw")
            ssh.close()
            mock_ssh_client.close.assert_called_once()
            assert ssh._client is None

            run_res = ssh._run(host="web01.prod", username="admin", command="uptime")
            assert run_res["success"] is True

    def test_langchain_ssh_tools(self, mock_ssh_client):
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            res = ssh_execute_command.invoke(
                {"host": "web01", "username": "admin", "command": "uptime", "password": "pw"}
            )
            assert res["success"] is True
            assert res["exit_code"] == 0

            up = ssh_upload_file.invoke(
                {"host": "web01", "username": "admin", "local_path": "/a", "remote_path": "/b"}
            )
            assert up["success"] is True

            dn = ssh_download_file.invoke(
                {"host": "web01", "username": "admin", "remote_path": "/b", "local_path": "/a"}
            )
            assert dn["success"] is True

        mock_ssh_client.connect.side_effect = RuntimeError("refused")
        with patch("tools.ssh_tool.paramiko.SSHClient", return_value=mock_ssh_client):
            res_fail = ssh_execute_command.invoke(
                {"host": "web01", "username": "admin", "command": "uptime", "password": "pw"}
            )
            assert res_fail["success"] is False
            assert res_fail["exit_code"] == -1


# ===========================================================================
# APITool Tests
# ===========================================================================


def _make_httpx_response(status_code: int, json_body=None, text_body: str = "") -> MagicMock:
    resp = MagicMock(spec=httpx.Response)
    resp.status_code = status_code
    resp.is_success = 200 <= status_code < 300
    resp.headers = {"content-type": "application/json"}
    if json_body is not None:
        resp.json.return_value = json_body
    else:
        resp.json.side_effect = ValueError("No JSON")
    resp.text = text_body
    return resp


class TestAPITool:
    @pytest.mark.asyncio
    async def test_http_verbs_success(self):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(
            return_value=_make_httpx_response(200, json_body={"ok": True})
        )

        with patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client):
            async with APITool("https://itsm.example.com", api_key="secret") as api:
                r_get = await api.get("/items", params={"limit": 1})
                r_post = await api.post("/items", json={"a": 1})
                r_put = await api.put("/items/1", json={"a": 2})
                r_del = await api.delete("/items/1")

        assert r_get.success is True and r_get.body == {"ok": True}
        assert r_post.success is True
        assert r_put.success is True
        assert r_del.success is True
        assert mock_client.request.await_count == 4
        mock_client.aclose.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_non_json_body_and_missing_base_url(self):
        api_no_url = APITool(base_url="")
        bad = await api_no_url.get("/relative")
        assert bad.success is False
        assert "No base_url configured" in (bad.error or "")

        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(
            return_value=_make_httpx_response(200, json_body=None, text_body="plain text ok")
        )

        with patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client):
            async with APITool("https://itsm.example.com") as api:
                resp = await api.get("/healthz")

        assert resp.success is True
        assert resp.body == "plain text ok"

    @pytest.mark.asyncio
    async def test_retry_on_503_then_succeed(self):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(
            side_effect=[
                _make_httpx_response(503, json_body={"error": "busy"}),
                _make_httpx_response(201, json_body={"sys_id": "INC001"}),
            ]
        )

        with (
            patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client),
            patch("tools.api_tool.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        ):
            async with APITool("https://itsm.example.com", retries=3) as api:
                resp = await api.create_incident(
                    IncidentPayload(short_description="DB unreachable")
                )

        assert resp.success is True
        assert resp.status_code == 201
        assert resp.body["sys_id"] == "INC001"
        mock_sleep.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_timeout_retries_then_fails(self):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(side_effect=httpx.TimeoutException("read timeout"))

        with (
            patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client),
            patch("tools.api_tool.asyncio.sleep", new_callable=AsyncMock),
        ):
            async with APITool("https://itsm.example.com", retries=2) as api:
                resp = await api.get("/slow")

        assert resp.success is False
        assert resp.status_code == 0
        assert "timeout" in (resp.error or "").lower()
        assert "2 attempt(s)" in (resp.error or "")
        assert mock_client.request.await_count == 2

    @pytest.mark.asyncio
    async def test_connect_error_returns_error_response(self):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(side_effect=httpx.ConnectError("DNS failed"))

        with (
            patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client),
            patch("tools.api_tool.asyncio.sleep", new_callable=AsyncMock),
        ):
            async with APITool("https://invalid.local", retries=2) as api:
                resp = await api.get("/status")

        assert resp.success is False
        assert resp.status_code == 0
        assert "DNS failed" in (resp.error or "")

    @pytest.mark.asyncio
    async def test_itsm_helpers_and_schema_models(self, sample_alert, sample_change_request):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(
            return_value=_make_httpx_response(200, json_body={"result": {"sys_id": "123"}})
        )

        with patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client):
            async with APITool("https://sn.example.com", auth=("u", "p")) as api:
                r0 = await api.create_incident(sample_alert)
                r1 = await api.update_incident("123", {"state": 6})
                r2 = await api.get_cmdb_item("web01.prod")
                r3 = await api.create_change_request(sample_change_request)

        assert all(r.success for r in (r0, r1, r2, r3))
        calls = [c.args for c in mock_client.request.await_args_list]
        assert calls[0] == ("POST", "/api/now/table/incident")
        assert calls[1] == ("PATCH", "/api/now/table/incident/123")
        assert calls[2] == ("GET", "/api/now/table/cmdb_ci")
        assert calls[3] == ("POST", "/api/now/table/change_request")

    def test_langchain_api_and_itsm_tools(self):
        mock_client = MagicMock()
        mock_client.aclose = AsyncMock()
        mock_client.request = AsyncMock(
            return_value=_make_httpx_response(200, json_body={"result": {"sys_id": "abc"}})
        )
        # AsyncClient used as `async with self._create_client() as temp_client:`
        mock_client.__aenter__ = AsyncMock(return_value=mock_client)
        mock_client.__aexit__ = AsyncMock(return_value=None)

        with patch("tools.api_tool.httpx.AsyncClient", return_value=mock_client):
            r0 = api_request.invoke({"method": "GET", "url": "https://sn.example.com/healthz"})
            r1 = itsm_create_incident.invoke(
                {
                    "base_url": "https://sn.example.com",
                    "username": "u",
                    "password": "p",
                    "short_description": "Disk full",
                }
            )
            r2 = itsm_update_incident.invoke(
                {
                    "base_url": "https://sn.example.com",
                    "username": "u",
                    "password": "p",
                    "sys_id": "abc",
                    "state": 6,
                    "work_notes": "Cleared logs",
                }
            )
            r3 = itsm_get_cmdb_item.invoke(
                {
                    "base_url": "https://sn.example.com",
                    "username": "u",
                    "password": "p",
                    "ci_name": "db01",
                }
            )
            r4 = itsm_create_change_request.invoke(
                {
                    "base_url": "https://sn.example.com",
                    "username": "u",
                    "password": "p",
                    "short_description": "Upgrade kernel",
                }
            )

        assert all(r["success"] is True for r in (r0, r1, r2, r3, r4))


# ===========================================================================
# SystemTool Tests
# ===========================================================================


class TestSystemTool:
    def test_get_disk_usage_all_and_error(self):
        part = SimpleNamespace(mountpoint="/")
        usage = SimpleNamespace(total=100 * 1024**3, used=40 * 1024**3, free=60 * 1024**3, percent=40.0)
        tool_inst = SystemTool()

        with (
            patch("tools.system_tool.psutil.disk_partitions", return_value=[part]),
            patch("tools.system_tool.psutil.disk_usage", return_value=usage),
        ):
            disks = tool_inst.get_disk_usage()
            assert len(disks) == 1
            assert disks[0].mountpoint == "/"
            assert disks[0].total_gb == 100.0
            assert disks[0].percent_used == 40.0

        with patch("tools.system_tool.psutil.disk_partitions", side_effect=RuntimeError("boom")):
            assert tool_inst.get_disk_usage() == []

    def test_get_disk_usage_specific_path(self):
        usage = SimpleNamespace(total=50 * 1024**3, used=10 * 1024**3, free=40 * 1024**3, percent=20.0)
        tool_inst = SystemTool()
        with (
            patch("tools.system_tool.psutil.disk_partitions", return_value=[]),
            patch("tools.system_tool.psutil.disk_usage", return_value=usage),
        ):
            disks = tool_inst.get_disk_usage("/var")
            assert len(disks) == 1
            assert disks[0].mountpoint == "/var"

    def test_get_memory_usage_and_error(self):
        vm = SimpleNamespace(total=16 * 1024**3, available=8 * 1024**3, used=8 * 1024**3, percent=50.0)
        sw = SimpleNamespace(total=4 * 1024**3, used=1 * 1024**3, percent=25.0)
        tool_inst = SystemTool()

        with (
            patch("tools.system_tool.psutil.virtual_memory", return_value=vm),
            patch("tools.system_tool.psutil.swap_memory", return_value=sw),
        ):
            mem = tool_inst.get_memory_usage()
            assert mem.total_gb == 16.0
            assert mem.percent_used == 50.0
            assert mem.swap_percent == 25.0

        with patch("tools.system_tool.psutil.virtual_memory", side_effect=OSError("fail")):
            mem_err = tool_inst.get_memory_usage()
            assert mem_err.total_gb == 0.0

    def test_get_cpu_usage_and_get_system_info(self):
        tool_inst = SystemTool()
        with (
            patch("tools.system_tool.psutil.cpu_percent", side_effect=[33.5, [30.0, 37.0]]),
            patch("tools.system_tool.psutil.cpu_count", side_effect=[2, 1]),
            patch("tools.system_tool.psutil.getloadavg", create=True, return_value=(1.1, 0.9, 0.7)),
        ):
            cpu = tool_inst.get_cpu_usage(interval=0.0)
            assert cpu.percent_total == 33.5
            assert cpu.per_cpu_percent == [30.0, 37.0]
            assert cpu.load_avg_1min == 1.1
            assert cpu.cpu_count_logical == 2

        with patch("tools.system_tool.psutil.cpu_percent", side_effect=RuntimeError("err")):
            cpu_err = tool_inst.get_cpu_usage(interval=0.0)
            assert cpu_err.percent_total == 0.0

        # Test SystemInfo snapshot
        vm = SimpleNamespace(total=8 * 1024**3, available=4 * 1024**3, used=4 * 1024**3, percent=50.0)
        part = SimpleNamespace(mountpoint="/")
        usage = SimpleNamespace(total=100 * 1024**3, used=25 * 1024**3, free=75 * 1024**3, percent=25.0)
        net = SimpleNamespace(bytes_sent=1000, bytes_recv=2000)
        with (
            patch("tools.system_tool.psutil.cpu_percent", side_effect=[22.0, [22.0]]),
            patch("tools.system_tool.psutil.cpu_count", side_effect=[1, 1]),
            patch("tools.system_tool.psutil.virtual_memory", return_value=vm),
            patch("tools.system_tool.psutil.disk_partitions", return_value=[part]),
            patch("tools.system_tool.psutil.disk_usage", return_value=usage),
            patch("tools.system_tool.psutil.net_io_counters", return_value=net),
            patch("tools.system_tool.psutil.boot_time", return_value=1000.0),
        ):
            info = tool_inst.get_system_info(cpu_interval=0.0)
            assert info.is_reachable is True
            assert info.metrics is not None
            assert info.metrics.cpu_percent == 22.0
            assert info.metrics.disk_percent == 25.0

    def test_list_and_kill_processes(self):
        p1 = MagicMock()
        p1.info = {
            "pid": 101,
            "name": "nginx",
            "status": "running",
            "cpu_percent": 5.0,
            "memory_info": SimpleNamespace(rss=200 * 1024 * 1024),
            "username": "www-data",
            "cmdline": ["nginx", "-g", "daemon off;"],
        }
        p2 = MagicMock()
        p2.info = {
            "pid": 202,
            "name": "python",
            "status": "running",
            "cpu_percent": 40.0,
            "memory_info": SimpleNamespace(rss=50 * 1024 * 1024),
            "username": "root",
            "cmdline": ["python", "app.py"],
        }

        tool_inst = SystemTool()
        with patch("tools.system_tool.psutil.process_iter", return_value=[p1, p2]):
            all_procs = tool_inst.list_processes(sort_by="memory")
            assert [p.pid for p in all_procs] == [101, 202]
            filtered = tool_inst.list_processes(filter_name="pyt")
            assert len(filtered) == 1 and filtered[0].name == "python"

        proc_mock = MagicMock()
        proc_mock.name.return_value = "python"
        with patch("tools.system_tool.psutil.Process", return_value=proc_mock):
            res = tool_inst.kill_process(202, force=False)
            assert res["killed"] is True
            proc_mock.terminate.assert_called_once()

            res_force = tool_inst.kill_process(202, force=True)
            assert res_force["killed"] is True
            proc_mock.kill.assert_called_once()

        assert tool_inst.kill_process(0)["killed"] is False

        with patch("tools.system_tool.psutil.Process", side_effect=psutil.NoSuchProcess(999)):
            res_missing = tool_inst.kill_process(999)
            assert res_missing["killed"] is False
            assert res_missing["error"] == "Process not found"

        with patch("tools.system_tool.psutil.Process", side_effect=psutil.AccessDenied(1)):
            res_denied = tool_inst.kill_process(1)
            assert res_denied["killed"] is False
            assert res_denied["error"] == "Access denied"

    def test_check_and_restart_service_linux_and_windows(self):
        tool_inst = SystemTool()

        with patch("tools.system_tool.sys.platform", "linux"):
            with patch(
                "tools.system_tool.subprocess.run",
                side_effect=[
                    subprocess.CompletedProcess(["systemctl"], 0, stdout="active\n", stderr=""),
                    subprocess.CompletedProcess(["systemctl"], 0, stdout="enabled\n", stderr=""),
                ],
            ):
                st = tool_inst.check_service_status("nginx")
                assert st.active is True
                assert st.enabled is True
                assert st.status == SchemaServiceStatus.RUNNING

            with patch(
                "tools.system_tool.subprocess.run",
                return_value=subprocess.CompletedProcess(["systemctl"], 0, stdout="restarted", stderr=""),
            ):
                r = tool_inst.restart_service("nginx")
                assert r["success"] is True

            with patch(
                "tools.system_tool.subprocess.run",
                side_effect=subprocess.TimeoutExpired("systemctl", 10),
            ):
                st_to = tool_inst.check_service_status("nginx")
                assert st_to.status == SchemaServiceStatus.UNKNOWN
                assert st_to.active is False
                assert "timed out" in (st_to.error or "").lower()

            with patch(
                "tools.system_tool.subprocess.run",
                side_effect=FileNotFoundError("systemctl not found"),
            ):
                st_fnf = tool_inst.check_service_status("nginx")
                assert st_fnf.status == SchemaServiceStatus.UNKNOWN

        with patch("tools.system_tool.sys.platform", "win32"):
            with patch(
                "tools.system_tool.subprocess.run",
                return_value=subprocess.CompletedProcess(["sc"], 0, stdout="STATE : 4 RUNNING\n", stderr=""),
            ):
                st_win = tool_inst.check_service_status("Spooler")
                assert st_win.active is True
                assert st_win.status == SchemaServiceStatus.RUNNING

    def test_run_script_success_and_errors(self):
        tool_inst = SystemTool()
        with patch(
            "tools.system_tool.subprocess.run",
            return_value=subprocess.CompletedProcess(["/opt/fix.sh"], 0, stdout="done\n", stderr=""),
        ):
            res = tool_inst.run_script("/opt/fix.sh", args=["--dry-run"])
            assert res.success is True
            assert res.exit_code == 0
            assert "done" in res.stdout

        with patch(
            "tools.system_tool.subprocess.run",
            side_effect=subprocess.TimeoutExpired("/opt/fix.sh", 5),
        ):
            res_to = tool_inst.run_script("/opt/fix.sh", timeout=5)
            assert res_to.success is False
            assert res_to.exit_code == -1
            assert "timed out" in res_to.stderr.lower()

        with patch("tools.system_tool.subprocess.run", side_effect=FileNotFoundError("no script")):
            res_err = tool_inst.run_script("/missing.sh")
            assert res_err.success is False
            assert res_err.exit_code == -1

        assert tool_inst.run_script("").success is False

    def test_langchain_system_tool_wrappers(self):
        with (
            patch("tools.system_tool.psutil.disk_partitions", return_value=[]),
            patch(
                "tools.system_tool.psutil.virtual_memory",
                return_value=SimpleNamespace(total=8 * 1024**3, available=4 * 1024**3, used=4 * 1024**3, percent=50.0),
            ),
            patch(
                "tools.system_tool.psutil.swap_memory",
                return_value=SimpleNamespace(total=2 * 1024**3, used=0, percent=0.0),
            ),
            patch("tools.system_tool.psutil.cpu_percent", side_effect=[10.0, [10.0]]),
            patch("tools.system_tool.psutil.cpu_count", side_effect=[1, 1]),
            patch("tools.system_tool.psutil.process_iter", return_value=[]),
            patch("tools.system_tool.psutil.Process", side_effect=psutil.NoSuchProcess(999)),
            patch(
                "tools.system_tool.subprocess.run",
                return_value=subprocess.CompletedProcess(["cmd"], 0, stdout="active", stderr=""),
            ),
        ):
            assert isinstance(system_get_disk_usage.invoke({}), list)
            assert system_get_memory_usage.invoke({})["percent_used"] == 50.0
            assert system_get_cpu_usage.invoke({"interval": 0.0})["percent_total"] == 10.0
            assert system_list_processes.invoke({}) == []
            assert system_kill_process.invoke({"pid": 999})["killed"] is False
            assert isinstance(system_check_service_status.invoke({"service_name": "nginx"}), dict)
            assert isinstance(system_restart_service.invoke({"service_name": "nginx"}), dict)
            assert system_run_script.invoke({"script_path": "/bin/true"})["success"] is True


# ===========================================================================
# SNMPTool Tests
# ===========================================================================


class TestSNMPTool:
    def test_get_system_info_success(self):
        raw = {
            OID_SYSNAME: "core-sw-01",
            OID_SYSDESCR: "Cisco IOS Software",
            OID_SYSUPTIME: "123456",
            OID_SYSLOCATION: "DC1-Rack4",
            OID_SYSCONTACT: "noc@example.com",
        }
        with patch("tools.snmp_tool._snmp_get", return_value=raw):
            snmp = SNMPTool(host="10.0.0.1", community="public")
            info = snmp.get_system_info()

        assert info.hostname == "core-sw-01"
        assert info.ip_address == "10.0.0.1"
        assert info.is_reachable is True
        assert info.sys_name == "core-sw-01"
        assert info.sys_uptime_ticks == 123456
        assert info.error is None

    def test_get_system_info_no_data_and_missing_host(self):
        snmp_empty = SNMPTool(host="")
        err_empty = snmp_empty.get_system_info()
        assert err_empty.is_reachable is False
        assert err_empty.error is not None

        with patch("tools.snmp_tool._snmp_get", return_value={}):
            snmp = SNMPTool(host="10.0.0.1")
            info = snmp.get_system_info()

        assert info.is_reachable is False
        assert info.error == "SNMP GET returned no data."

    def test_get_cpu_memory_and_v3(self):
        raw = {
            f"{OID_CPU_LOAD}.1": "1.25",
            f"{OID_CPU_LOAD}.2": "0.95",
            f"{OID_CPU_LOAD}.3": "0.75",
            OID_MEM_TOTAL: "1000000",
            OID_MEM_FREE: "250000",
        }
        v3 = SNMPv3Params(username="netmon", auth_password="authpw", priv_password="privpw")
        with patch("tools.snmp_tool._snmp_get", return_value=raw) as mock_get:
            snmp = SNMPTool(host="10.0.0.1", version="v3", v3_params=v3)
            info = snmp.get_cpu_memory()

        assert info.is_reachable is True
        assert info.cpu_load_1min == 1.25
        assert info.mem_total_kb == 1000000
        assert info.mem_used_pct == 75.0
        assert info.metrics is not None
        assert info.metrics.memory_percent == 75.0
        assert mock_get.call_args.kwargs["version"] == "v3"

    def test_get_interface_stats(self):
        walk_data = {
            "1.3.6.1.2.1.2.2.1.2.1": "eth0",
            "1.3.6.1.2.1.2.2.1.7.1": "1",
            "1.3.6.1.2.1.2.2.1.8.1": "1",
            "1.3.6.1.2.1.2.2.1.10.1": "500000",
            "1.3.6.1.2.1.2.2.1.16.1": "250000",
            "1.3.6.1.2.1.2.2.1.14.1": "0",
            "1.3.6.1.2.1.2.2.1.20.1": "2",
            "bad.oid": "ignored",
        }
        with patch("tools.snmp_tool._snmp_walk", return_value=walk_data):
            snmp = SNMPTool(host="10.0.0.1")
            ifaces = snmp.get_interface_stats()

        assert len(ifaces) == 1
        assert ifaces[0].description == "eth0"
        assert ifaces[0].in_octets == 500000
        assert ifaces[0].out_errors == 2

    def test_langchain_snmp_tools(self):
        with (
            patch(
                "tools.snmp_tool._snmp_get",
                return_value={OID_SYSNAME: "sw01", OID_MEM_TOTAL: "100", OID_MEM_FREE: "50"},
            ),
            patch("tools.snmp_tool._snmp_walk", return_value={"1.3.6.1.2.1.2.2.1.2.1": "eth0"}),
        ):
            r1 = snmp_get_system_info.invoke({"host": "10.0.0.1"})
            r2 = snmp_get_cpu_memory.invoke({"host": "10.0.0.1"})
            r3 = snmp_get_interface_stats.invoke({"host": "10.0.0.1"})

        assert r1["sys_name"] == "sw01"
        assert r2["mem_used_pct"] == 50.0
        assert len(r3) == 1 and r3[0]["description"] == "eth0"


# ===========================================================================
# ComplianceTool Tests
# ===========================================================================


class TestComplianceTool:
    def test_check_password_policy_linux(self):
        ct = ComplianceTool()
        login_defs = "PASS_MIN_LEN 14\nPASS_MAX_DAYS 60\n"
        with patch("tools.compliance_tool.sys.platform", "linux"):
            with patch("builtins.open", mock_open(read_data=login_defs)):
                findings = ct.check_password_policy()
            assert len(findings) == 2
            assert all(f.status == "PASS" for f in findings)

            with patch("builtins.open", side_effect=FileNotFoundError()):
                err_findings = ct.check_password_policy()
                assert len(err_findings) == 1
                assert err_findings[0].status == "ERROR"

    def test_check_password_policy_windows(self):
        ct = ComplianceTool()
        net_out = "Minimum password length: 8\nMaximum password age (days): Unlimited\n"
        with patch("tools.compliance_tool.sys.platform", "win32"):
            with patch("tools.compliance_tool._run_cmd", return_value=(net_out, "", 0)):
                findings = ct.check_password_policy()
            assert len(findings) == 2
            assert all(f.status == "FAIL" for f in findings)

            with patch("tools.compliance_tool._run_cmd", return_value=("", "access denied", 5)):
                err_findings = ct.check_password_policy()
                assert err_findings[0].status == "ERROR"

    def test_check_firewall_rules_linux_and_windows(self):
        ct = ComplianceTool()
        with patch("tools.compliance_tool.sys.platform", "linux"):
            with patch("tools.compliance_tool._run_cmd", return_value=("Status: active\n", "", 0)):
                findings = ct.check_firewall_rules()
                assert findings[0].status == "PASS"

        with patch("tools.compliance_tool.sys.platform", "win32"):
            with patch("tools.compliance_tool._run_cmd", return_value=("State ON\nState ON\nState ON\n", "", 0)):
                findings_win = ct.check_firewall_rules()
                assert findings_win[0].status == "PASS"

    def test_check_patch_level(self):
        ct = ComplianceTool()
        with (
            patch("tools.compliance_tool.sys.platform", "linux"),
            patch("tools.compliance_tool._run_cmd", return_value=("Inst pkg1\nInst pkg2\n", "", 0)),
        ):
            findings = ct.check_patch_level()
            assert findings[0].status == "WARN"
            assert findings[0].details["pending_packages"] == 2

    def test_audit_user_accounts_linux(self):
        ct = ComplianceTool()
        passwd_data = "root:x:0:0:root:/root:/bin/bash\nbackdoor:x:0:0::/tmp:/bin/sh\n"
        shadow_data = "root:$6$hash:19000:0:99999:7:::\nguest::19000:0:99999:7:::\n"

        def open_side_effect(path, *args, **kwargs):
            if "passwd" in path:
                return io.StringIO(passwd_data)
            if "shadow" in path:
                return io.StringIO(shadow_data)
            raise FileNotFoundError(path)

        with (
            patch("tools.compliance_tool.sys.platform", "linux"),
            patch("builtins.open", side_effect=open_side_effect),
        ):
            findings = ct.audit_user_accounts()

        assert len(findings) == 2
        assert findings[0].status == "FAIL"
        assert "backdoor" in findings[0].details["uid0_accounts"]
        assert findings[1].status == "FAIL"
        assert "guest" in findings[1].details["accounts_without_password"]

    def test_check_ssl_certificates_valid_and_errors(self):
        ct = ComplianceTool()
        assert ct.check_ssl_certificates("")[0].status == "ERROR"

        future = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=90)).strftime("%b %d %H:%M:%S %Y GMT")
        fake_cert = {
            "notAfter": future,
            "subject": ((("commonName", "api.example.com"),),),
            "issuer": ((("commonName", "DigiCert"),),),
        }

        ssock_mock = MagicMock()
        ssock_mock.getpeercert.return_value = fake_cert
        ssock_ctx = MagicMock()
        ssock_ctx.__enter__.return_value = ssock_mock

        sock_ctx = MagicMock()
        sock_ctx.__enter__.return_value = MagicMock()

        ctx_mock = MagicMock()
        ctx_mock.wrap_socket.return_value = ssock_ctx

        with (
            patch("tools.compliance_tool.ssl.create_default_context", return_value=ctx_mock),
            patch("tools.compliance_tool.socket.create_connection", return_value=sock_ctx),
        ):
            findings = ct.check_ssl_certificates("api.example.com")
            assert len(findings) == 1
            assert findings[0].status == "PASS"

        with (
            patch("tools.compliance_tool.ssl.create_default_context", return_value=ctx_mock),
            patch("tools.compliance_tool.socket.create_connection", side_effect=socket.timeout()),
        ):
            findings_to = ct.check_ssl_certificates("api.example.com")
            assert findings_to[0].status == "ERROR"

        with (
            patch("tools.compliance_tool.ssl.create_default_context", return_value=ctx_mock),
            patch(
                "tools.compliance_tool.socket.create_connection",
                side_effect=ssl.SSLCertVerificationError("expired"),
            ),
        ):
            findings_ssl = ct.check_ssl_certificates("api.example.com")
            assert findings_ssl[0].status == "FAIL"

    def test_generate_compliance_report_and_langchain_tools(self):
        ct = ComplianceTool()
        with (
            patch.object(ComplianceTool, "check_password_policy", return_value=[]),
            patch.object(ComplianceTool, "check_firewall_rules", return_value=[]),
            patch.object(ComplianceTool, "check_patch_level", return_value=[]),
            patch.object(ComplianceTool, "audit_user_accounts", return_value=[]),
        ):
            report = ct.generate_compliance_report(target="web01")
            assert report.target == "web01"
            assert report.total_checks == 0
            assert report.compliance_score == 0.0
            assert report.to_task_result().outcome.value == "success"

        with (
            patch.object(ComplianceTool, "check_password_policy", return_value=[]),
            patch.object(ComplianceTool, "check_firewall_rules", return_value=[]),
            patch.object(ComplianceTool, "check_patch_level", return_value=[]),
            patch.object(ComplianceTool, "audit_user_accounts", return_value=[]),
            patch.object(ComplianceTool, "check_ssl_certificates", return_value=[]),
        ):
            assert compliance_check_password_policy.invoke({}) == []
            assert compliance_check_firewall_rules.invoke({}) == []
            assert compliance_check_patch_level.invoke({}) == []
            assert compliance_audit_user_accounts.invoke({}) == []
            assert compliance_check_ssl_certificates.invoke({"host": "example.com"}) == []
            rep = compliance_generate_report.invoke({"target": "web01", "checks": "password,firewall"})
            assert rep["target"] == "web01"


# ===========================================================================
# NotificationTool Tests
# ===========================================================================


class TestNotificationTool:
    def test_send_email_validation_success_and_error(self):
        nt = NotificationTool(smtp_host="", slack_webhook_url="", pagerduty_routing_key="")
        assert nt.send_email("", "Sub", "Body").success is False
        assert nt.send_email("ops@example.com", "Sub", "Body").success is False

        nt_smtp = NotificationTool(
            smtp_host="smtp.example.com",
            smtp_port=587,
            smtp_username="bot",
            smtp_password="pw",
            slack_webhook_url="",
            pagerduty_routing_key="",
        )
        smtp_inst = MagicMock()
        smtp_ctx = MagicMock()
        smtp_ctx.__enter__.return_value = smtp_inst

        with patch("tools.notification_tool.smtplib.SMTP", return_value=smtp_ctx):
            res = nt_smtp.send_email("oncall@example.com", "Alert", "Service down")
            assert res.success is True
            smtp_inst.starttls.assert_called_once()
            smtp_inst.login.assert_called_once_with("bot", "pw")
            smtp_inst.send_message.assert_called_once()

        with patch("tools.notification_tool.smtplib.SMTP", side_effect=OSError("SMTP unreachable")):
            res_err = nt_smtp.send_email("oncall@example.com", "Alert", "Body")
            assert res_err.success is False
            assert "SMTP unreachable" in (res_err.error or "")

    def test_send_slack_and_teams_and_pagerduty(self, sample_alert):
        nt = NotificationTool(
            smtp_host="smtp.example.com",
            slack_webhook_url="https://hooks.slack.com/services/T/B/X",
            teams_webhook_url="https://outlook.office.com/webhook/abc",
            pagerduty_routing_key="pd-routing-key-1234",
        )

        ok_resp = MagicMock()
        ok_resp.status_code = 202
        ok_resp.is_success = True
        ok_resp.json.return_value = {"dedup_key": "pd-dedup-001"}
        ok_resp.text = "ok"

        http_client = MagicMock()
        http_client.__enter__.return_value = http_client
        http_client.post.return_value = ok_resp

        with patch("tools.notification_tool.httpx.Client", return_value=http_client):
            r_slack = nt.send_slack_message("#incidents", "DB down")
            r_teams = nt.send_teams_message("", "DB down")
            r_pd = nt.create_pagerduty_alert("", "DB down", severity="P1")
            assert r_slack.success is True
            assert r_teams.success is True
            assert r_pd.success is True
            assert r_pd.message_id == "pd-dedup-001"

            # Verify notify_from_alert dispatches across channels
            smtp_ctx = MagicMock()
            smtp_ctx.__enter__.return_value = MagicMock()
            with patch("tools.notification_tool.smtplib.SMTP", return_value=smtp_ctx):
                all_res = nt.notify_from_alert(sample_alert, email_to="ops@example.com")
                assert len(all_res) == 4
                assert all(r.success for r in all_res)

        # Missing webhook / key error paths
        nt_empty = NotificationTool(slack_webhook_url="", pagerduty_routing_key="")
        assert nt_empty.send_slack_message("#ops", "hi").success is False
        assert nt_empty.send_teams_message("", "hi").success is False
        assert nt_empty.create_pagerduty_alert("", "hi").success is False

    @pytest.mark.asyncio
    async def test_notification_async_and_langchain_tools(self):
        nt = NotificationTool(
            slack_webhook_url="https://hooks.slack.com/services/T/B/X",
            teams_webhook_url="https://outlook.office.com/webhook/abc",
            pagerduty_routing_key="pd-key-9999",
        )
        ok_resp = MagicMock()
        ok_resp.status_code = 200
        ok_resp.is_success = True
        ok_resp.json.return_value = {"dedup_key": "k1"}

        async_client = MagicMock()
        async_client.__aenter__ = AsyncMock(return_value=async_client)
        async_client.__aexit__ = AsyncMock(return_value=None)
        async_client.post = AsyncMock(return_value=ok_resp)

        with patch("tools.notification_tool.httpx.AsyncClient", return_value=async_client):
            assert (await nt.send_slack_message_async("#ops", "msg")).success is True
            assert (await nt.send_teams_message_async("", "msg")).success is True
            assert (await nt.create_pagerduty_alert_async("", "desc", severity="P1")).success is True

        sync_client = MagicMock()
        sync_client.__enter__.return_value = sync_client
        sync_client.post.return_value = ok_resp
        with (
            patch("tools.notification_tool.httpx.Client", return_value=sync_client),
            patch("tools.notification_tool.smtplib.SMTP", side_effect=OSError("no smtp")),
        ):
            assert notify_send_email.invoke({"to": "a@b.com", "subject": "S", "body": "B"})["success"] is False
            assert notify_send_slack_message.invoke({"channel": "#ops", "message": "hi", "webhook_url": "https://x"})["success"] is True
            assert notify_send_teams_message.invoke({"webhook_url": "https://y", "message": "hi"})["success"] is True
            assert notify_create_pagerduty_alert.invoke({"service_key": "k", "description": "down"})["success"] is True
