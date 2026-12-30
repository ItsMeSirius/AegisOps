"""
agents — Enterprise IT-Automation CrewAI Agent Definitions
===========================================================

This package provides factory-ready agent classes for all specialized IT
automation roles in the system. Each agent wraps a CrewAI Agent with a
pre-configured role, goal, backstory, and default tool set, using a
watsonx.ai LLM obtained from ``utils.watsonx_llm``.

Quick start
-----------
::

    from utils.watsonx_llm import get_watsonx_llm
    from agents import (
        IncidentResponderAgent,
        ChangeManagerAgent,
        ComplianceAuditorAgent,
        InfrastructureMonitorAgent,
        PatchManagerAgent,
    )

    llm = get_watsonx_llm()

    responder  = IncidentResponderAgent(llm=llm)
    chg_mgr    = ChangeManagerAgent(llm=llm)
    auditor    = ComplianceAuditorAgent(llm=llm)
    monitor    = InfrastructureMonitorAgent(llm=llm)
    patcher    = PatchManagerAgent(llm=llm)

    # Build CrewAI agents
    crew_agents = [
        responder.get_agent(),
        chg_mgr.get_agent(),
        auditor.get_agent(),
        monitor.get_agent(),
        patcher.get_agent(),
    ]

Exported symbols
----------------
- :class:`BaseITAgent`               — abstract base (all agents inherit from this)
- :class:`IncidentResponderAgent`    — P1/P2 triage, RCA, remediation, escalation
- :class:`ChangeManagerAgent`        — change lifecycle: assess → plan → execute → validate → rollback
- :class:`ComplianceAuditorAgent`    — compliance scans, vulnerability assessment, audit reports
- :class:`InfrastructureMonitorAgent`— metric collection, anomaly detection, capacity forecasting
- :class:`PatchManagerAgent`         — patch scanning, risk assessment, deployment, verification
"""

from agents.base_agent import BaseITAgent
from agents.incident_responder import IncidentResponderAgent
from agents.change_manager import ChangeManagerAgent
from agents.compliance_auditor import ComplianceAuditorAgent
from agents.infrastructure_monitor import InfrastructureMonitorAgent
from agents.patch_manager import PatchManagerAgent

__all__ = [
    "BaseITAgent",
    "IncidentResponderAgent",
    "ChangeManagerAgent",
    "ComplianceAuditorAgent",
    "InfrastructureMonitorAgent",
    "PatchManagerAgent",
]
