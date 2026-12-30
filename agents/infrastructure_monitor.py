"""
Infrastructure Monitor Agent for the Enterprise IT-Automation system.

Collects metrics, detects anomalies, forecasts capacity, and generates
health reports across the entire infrastructure estate.
"""

from __future__ import annotations

from typing import Any, List, Optional

from crewai import Task

from agents.base_agent import BaseITAgent


class InfrastructureMonitorAgent(BaseITAgent):
    """Infrastructure Monitoring Specialist agent.

    Responsibilities
    ----------------
    * Collect real-time metrics from servers, network devices, and services.
    * Apply statistical and ML-based anomaly detection to spot issues early.
    * Forecast capacity trends to prevent resource exhaustion.
    * Generate regular and on-demand infrastructure health reports.

    Default tools
    -------------
    SNMPTool, SystemTool, APITool
    """

    role = "Infrastructure Monitoring Specialist"

    goal = (
        "Monitor infrastructure health continuously, detect anomalies before "
        "they become incidents, and proactively prevent outages through "
        "data-driven capacity planning and trend analysis."
    )

    backstory = (
        "You are an expert in observability engineering, AIOps, and capacity "
        "planning with 12 years of experience managing large-scale hybrid "
        "cloud and on-premises infrastructures. You have implemented "
        "monitoring stacks using Prometheus, Grafana, Datadog, and IBM "
        "Instana, and you understand how to translate raw telemetry into "
        "actionable insights. You are passionate about SLO/SLA management "
        "and have a track record of reducing infrastructure incidents by 40% "
        "through proactive monitoring and predictive analytics."
    )

    @classmethod
    def _get_default_tools(cls) -> List[Any]:
        """Lazily import and instantiate default monitoring tools."""
        from tools.api_tool import APITool
        from tools.snmp_tool import SNMPTool
        from tools.system_tool import SystemTool

        return [SNMPTool(), SystemTool(), APITool()]

    # ------------------------------------------------------------------ #
    # Named task factories                                                 #
    # ------------------------------------------------------------------ #

    def collect_metrics(
        self,
        target_systems: str,
        metric_types: str = "cpu,memory,disk,network,latency",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Collect telemetry metrics from infrastructure components.

        Parameters
        ----------
        target_systems:
            Comma-separated hostnames or IP ranges to poll.
        metric_types:
            Comma-separated metric categories to gather.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Collect infrastructure metrics from: {target_systems}\n"
                f"Metric types: {metric_types}\n\n"
                "Use SNMPTool for network devices and SystemTool for servers. "
                "Retrieve current values and 24-hour historical trends where "
                "available. Record each metric with its timestamp, source host, "
                "metric name, value, and unit. Flag any metric that exceeds "
                "configured WARNING or CRITICAL thresholds."
            ),
            expected_output=(
                "A structured metrics dataset with: per-system metric table "
                "(host, metric, value, unit, timestamp, threshold_status), "
                "summary counts of OK / WARNING / CRITICAL metrics, and "
                "highlighted threshold breaches requiring attention."
            ),
            context=context,
        )

    def detect_anomalies(
        self,
        metrics_data: str,
        baseline_period: str = "7 days",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Identify anomalous patterns in collected metrics.

        Parameters
        ----------
        metrics_data:
            Output from :meth:`collect_metrics`.
        baseline_period:
            Historical window to use as normal baseline.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Analyze the following metrics data for anomalies:\n\n"
                f"{metrics_data}\n\n"
                f"Baseline period: {baseline_period}\n\n"
                "Apply statistical analysis (z-score, IQR) and trend comparison "
                "to detect: sudden spikes, gradual drift, missing data (gaps), "
                "and correlated anomalies across systems. For each anomaly, "
                "assess potential impact and probable cause."
            ),
            expected_output=(
                "Anomaly detection report with: list of anomalies (system, metric, "
                "observed value, expected range, deviation score, timestamp), "
                "severity classification per anomaly, probable cause hypothesis, "
                "and recommended investigation actions."
            ),
            context=context,
        )

    def forecast_capacity(
        self,
        metrics_data: str,
        forecast_horizon: str = "30 days",
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Forecast resource usage and identify capacity risks.

        Parameters
        ----------
        metrics_data:
            Historical metrics dataset (at least 30 days recommended).
        forecast_horizon:
            How far ahead to project capacity (e.g., "30 days", "90 days").
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Perform capacity forecasting for the next {forecast_horizon} "
                f"based on the collected metrics.\n\n"
                f"Metrics Data:\n{metrics_data}\n\n"
                "Analyse usage trends for CPU, memory, disk, and network bandwidth. "
                "Project when each resource will reach 70%, 85%, and 100% capacity. "
                "Identify the top 5 systems at greatest risk of capacity exhaustion. "
                "Recommend scaling actions (vertical, horizontal, or cleanup) with "
                "estimated lead times."
            ),
            expected_output=(
                "Capacity forecast report with: per-resource trend analysis, "
                "projected capacity exhaustion dates, top-5 at-risk systems, "
                "recommended actions (with priority and estimated effort), "
                "and a capacity runway summary table."
            ),
            context=context,
        )

    def generate_health_report(
        self,
        report_period: str,
        metrics_summary: str,
        anomalies_summary: str,
        capacity_summary: str,
        context: Optional[List[Task]] = None,
    ) -> Task:
        """Produce a consolidated infrastructure health report.

        Parameters
        ----------
        report_period:
            Time period covered (e.g., "2024-11-01 to 2024-11-07").
        metrics_summary:
            Summary output from :meth:`collect_metrics`.
        anomalies_summary:
            Summary output from :meth:`detect_anomalies`.
        capacity_summary:
            Summary output from :meth:`forecast_capacity`.
        context:
            Upstream tasks.
        """
        return self.get_task(
            description=(
                f"Generate a consolidated infrastructure health report for the "
                f"period: {report_period}\n\n"
                f"Metrics Summary:\n{metrics_summary}\n\n"
                f"Anomalies Summary:\n{anomalies_summary}\n\n"
                f"Capacity Summary:\n{capacity_summary}\n\n"
                "Combine all data into an executive-friendly report with an "
                "overall infrastructure health score (0–100), service-level "
                "compliance status, top incidents and anomalies, capacity "
                "outlook, and recommended priority actions for the next period."
            ),
            expected_output=(
                "Infrastructure health report with: overall health score and "
                "trend, SLO/SLA compliance table, incident/anomaly summary, "
                "capacity outlook (green/amber/red per resource), top 3 "
                "recommended actions with priority, and appendix of raw metric "
                "highlights."
            ),
            context=context,
        )
