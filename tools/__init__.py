"""
Enterprise IT-Automation AI Agent — Tools package.

Exports all CrewAI BaseTool-compatible tool classes, LangChain @tool wrappers,
and structured I/O models.
"""

from __future__ import annotations

from typing import List

from tools.api_tool import (
    APIResponse,
    APITool,
    APIToolInput,
    ChangeRequestPayload,
    IncidentPayload,
    api_request,
    itsm_create_change_request,
    itsm_create_incident,
    itsm_get_cmdb_item,
    itsm_update_incident,
)
from tools.compliance_tool import (
    ComplianceFinding,
    ComplianceReport,
    ComplianceTool,
    ComplianceToolInput,
    compliance_audit_user_accounts,
    compliance_check_firewall_rules,
    compliance_check_password_policy,
    compliance_check_patch_level,
    compliance_check_ssl_certificates,
    compliance_generate_report,
)
from tools.notification_tool import (
    NotificationResult,
    NotificationTool,
    NotificationToolInput,
    notify_create_pagerduty_alert,
    notify_send_email,
    notify_send_slack_message,
    notify_send_teams_message,
)
from tools.snmp_tool import (
    InterfaceStats,
    SNMPSystemInfo,
    SNMPTool,
    SNMPToolInput,
    SNMPv3Params,
    snmp_get_cpu_memory,
    snmp_get_interface_stats,
    snmp_get_system_info,
)
from tools.ssh_tool import (
    SSHCommandResult,
    SSHConnectionConfig,
    SSHTool,
    SSHToolInput,
    ssh_download_file,
    ssh_execute_command,
    ssh_upload_file,
)
from tools.system_tool import (
    CPUUsage,
    DiskUsage,
    MemoryUsage,
    ProcessInfo,
    ScriptResult,
    ServiceStatusResult,
    SystemTool,
    SystemToolInput,
    system_check_service_status,
    system_get_cpu_usage,
    system_get_disk_usage,
    system_get_memory_usage,
    system_kill_process,
    system_list_processes,
    system_restart_service,
    system_run_script,
)


def get_all_crewai_tools() -> List[object]:
    """Instantiate and return all CrewAI BaseTool-compatible IT tool classes."""
    return [
        SSHTool(),
        SNMPTool(),
        APITool(),
        SystemTool(),
        ComplianceTool(),
        NotificationTool(),
    ]


def get_all_langchain_tools() -> List[object]:
    """Return all LangChain @tool-decorated IT automation functions."""
    return [
        ssh_execute_command,
        ssh_upload_file,
        ssh_download_file,
        snmp_get_system_info,
        snmp_get_cpu_memory,
        snmp_get_interface_stats,
        api_request,
        itsm_create_incident,
        itsm_update_incident,
        itsm_get_cmdb_item,
        itsm_create_change_request,
        system_get_disk_usage,
        system_get_memory_usage,
        system_get_cpu_usage,
        system_list_processes,
        system_kill_process,
        system_check_service_status,
        system_restart_service,
        system_run_script,
        compliance_check_password_policy,
        compliance_check_firewall_rules,
        compliance_check_patch_level,
        compliance_audit_user_accounts,
        compliance_check_ssl_certificates,
        compliance_generate_report,
        notify_send_email,
        notify_send_slack_message,
        notify_send_teams_message,
        notify_create_pagerduty_alert,
    ]


__all__ = [
    # Core CrewAI BaseTool classes
    "SSHTool",
    "SNMPTool",
    "APITool",
    "SystemTool",
    "ComplianceTool",
    "NotificationTool",
    # Input schemas
    "SSHToolInput",
    "SNMPToolInput",
    "APIToolInput",
    "SystemToolInput",
    "ComplianceToolInput",
    "NotificationToolInput",
    # Result & payload models
    "SSHCommandResult",
    "SSHConnectionConfig",
    "SNMPSystemInfo",
    "SNMPv3Params",
    "InterfaceStats",
    "APIResponse",
    "IncidentPayload",
    "ChangeRequestPayload",
    "DiskUsage",
    "MemoryUsage",
    "CPUUsage",
    "ProcessInfo",
    "ServiceStatusResult",
    "ScriptResult",
    "ComplianceFinding",
    "ComplianceReport",
    "NotificationResult",
    # LangChain @tool functions — SSH
    "ssh_execute_command",
    "ssh_upload_file",
    "ssh_download_file",
    # LangChain @tool functions — SNMP
    "snmp_get_system_info",
    "snmp_get_cpu_memory",
    "snmp_get_interface_stats",
    # LangChain @tool functions — API / ITSM
    "api_request",
    "itsm_create_incident",
    "itsm_update_incident",
    "itsm_get_cmdb_item",
    "itsm_create_change_request",
    # LangChain @tool functions — System
    "system_get_disk_usage",
    "system_get_memory_usage",
    "system_get_cpu_usage",
    "system_list_processes",
    "system_kill_process",
    "system_check_service_status",
    "system_restart_service",
    "system_run_script",
    # LangChain @tool functions — Compliance
    "compliance_check_password_policy",
    "compliance_check_firewall_rules",
    "compliance_check_patch_level",
    "compliance_audit_user_accounts",
    "compliance_check_ssl_certificates",
    "compliance_generate_report",
    # LangChain @tool functions — Notification
    "notify_send_email",
    "notify_send_slack_message",
    "notify_send_teams_message",
    "notify_create_pagerduty_alert",
    # Convenience factories
    "get_all_crewai_tools",
    "get_all_langchain_tools",
]
