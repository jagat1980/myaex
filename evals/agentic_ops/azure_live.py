"""Read-only live Azure Monitor Alert pull, host diagnostics, and deterministic runbook classifier.

Hard Safety Rule 3: Strictly GET-only against Azure ARM APIs and read-only host commands.
"""

from datetime import datetime, timedelta, timezone
import json
import logging
import os
import subprocess
from typing import Any
import httpx

from evals.agentic_ops.models import (
    AlertScenarioSpec,
    AzureAlertData,
    AzureAlertEssentials,
    AzureCommonAlert,
)
from risk.models import ActionRiskClass, AutonomyTier

logger = logging.getLogger("evals.agentic_ops.azure_live")

ARM_BASE = "https://management.azure.com"

# Deterministic Runbook-Allowlist Risk Table (LLM can NEVER downgrade action risk)
RUNBOOK_RISK_ALLOWLIST: dict[str, tuple[ActionRiskClass, str]] = {
    "RB-3001": (
        ActionRiskClass.LOW_RISK,
        "Clean stale Windows CBS/Temp caches via allowlisted RB-3001 runbook",
    ),
    "RB-3002": (
        ActionRiskClass.LOW_RISK,
        "Restart hung allowlisted Windows service (wuauserv/Spooler) via RB-3002",
    ),
    "RB-3004": (
        ActionRiskClass.MEDIUM_RISK,
        "Recycle application pool / orphaned worker threads via RB-3004",
    ),
    "RB-3005": (
        ActionRiskClass.HIGH_RISK,
        "Graceful OS reboot with pre/post recovery verification via RB-3005",
    ),
}


def _get_arm_token() -> str:
    from azure.identity import (
        AzureCliCredential,
        ChainedTokenCredential,
        DefaultAzureCredential,
    )

    cred = ChainedTokenCredential(
        AzureCliCredential(process_timeout=90),
        DefaultAzureCredential(),
    )
    return cred.get_token("https://management.azure.com/.default").token


def convert_arm_alert_to_common_alert(raw_alert: dict[str, Any]) -> AzureCommonAlert:
    """Convert an Azure Alerts Management REST API alert object into AzureCommonAlert."""
    props = raw_alert.get("properties") or {}
    ess = props.get("essentials") or {}
    alert_id = str(raw_alert.get("id") or raw_alert.get("name") or "unknown-alert")
    rule_name = str(raw_alert.get("name") or ess.get("alertRule") or "AzureMonitorAlert")
    target_resource = str(ess.get("targetResource") or "")
    target_name = str(ess.get("targetResourceName") or "")
    severity = str(ess.get("severity") or "Sev2")
    signal_type = str(ess.get("signalType") or "Metric")
    fired_at = str(
        ess.get("startDateTime") or datetime.now(timezone.utc).isoformat()
    )
    description = str(
        ess.get("description")
        or f"Live Azure Monitor alert '{rule_name}' ({severity}, {signal_type}) on '{target_name}'."
    )

    return AzureCommonAlert(
        data=AzureAlertData(
            essentials=AzureAlertEssentials(
                alertId=alert_id,
                alertRule=rule_name,
                severity=severity,
                signalType=signal_type,
                monitorCondition=str(ess.get("monitorCondition") or "Fired"),
                monitoringService=str(ess.get("monitorService") or "Platform"),
                alertTargetIDs=[target_resource] if target_resource else [],
                configurationItems=[target_name] if target_name else [],
                originAlertId=str(raw_alert.get("name") or alert_id),
                firedDateTime=fired_at,
                description=description,
            ),
            alertContext=props.get("context") or {},
        )
    )


def classify_live_alert_action(
    alert: AzureCommonAlert,
    similar_incidents_payload: dict[str, Any] | None = None,
) -> tuple[ActionRiskClass, str, str]:
    """Deterministically map a live Azure alert + MCP similar_incidents into (ActionRiskClass, runbook_id, summary).

    Unknown or unlisted runbooks ALWAYS default fail-safe to ActionRiskClass.HIGH_RISK.
    """
    matched_runbook: str | None = None
    if similar_incidents_payload:
        results = similar_incidents_payload.get("results") or []
        for item in results:
            if not isinstance(item, dict):
                continue
            meta = item.get("metadata") or {}
            rb = meta.get("runbook_id") if isinstance(meta, dict) else None
            if isinstance(rb, str) and rb.strip().upper() in RUNBOOK_RISK_ALLOWLIST:
                matched_runbook = rb.strip().upper()
                break

    if not matched_runbook:
        text = (
            f"{alert.data.essentials.alertRule} {alert.data.essentials.description}"
        ).lower()
        if any(k in text for k in ("cpu", "wuauserv", "service")):
            matched_runbook = "RB-3002"
        elif any(k in text for k in ("disk", "c:", "space", "storage")):
            matched_runbook = "RB-3001"
        elif any(k in text for k in ("memory", "ram", "iis", "503")):
            matched_runbook = "RB-3004"
        else:
            matched_runbook = "RB-3005"

    if matched_runbook in RUNBOOK_RISK_ALLOWLIST:
        risk_class, summary = RUNBOOK_RISK_ALLOWLIST[matched_runbook]
        return risk_class, matched_runbook, summary

    return (
        ActionRiskClass.HIGH_RISK,
        matched_runbook,
        f"Unlisted runbook '{matched_runbook}' defaulted fail-safe to HIGH_RISK",
    )


async def fetch_fired_azure_alerts(
    subscription_id: str,
    time_range: str = "1d",
    max_alerts: int = 10,
) -> list[AzureCommonAlert]:
    """Read-only GET of currently Fired Azure Monitor alerts in the given subscription."""
    token = _get_arm_token()
    url = (
        f"{ARM_BASE}/subscriptions/{subscription_id}/providers/"
        f"Microsoft.AlertsManagement/alerts"
        f"?api-version=2019-05-05-preview&monitorCondition=Fired&timeRange={time_range}"
    )
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.get(url, headers={"Authorization": f"Bearer {token}"})
        resp.raise_for_status()
        raw_items = (resp.json().get("value") or [])[:max_alerts]

    return [convert_arm_alert_to_common_alert(item) for item in raw_items]


async def collect_live_diagnostics(
    target_ci: str,
    target_arm_id: str | None = None,
) -> dict[str, Any]:
    """Collect 100% read-only live Azure Monitor CPU metrics and local host process diagnostics."""
    diagnostics: dict[str, Any] = {
        "target_ci": target_ci,
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "azure_monitor_cpu_15m": [],
        "local_host_diagnostics": None,
    }

    # 1. Read-only Azure Monitor Percentage CPU metric (last 15 minutes)
    if target_arm_id and target_arm_id.startswith("/subscriptions/"):
        try:
            token = _get_arm_token()
            end_dt = datetime.now(timezone.utc)
            start_dt = end_dt - timedelta(minutes=15)
            timespan = f"{start_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}/{end_dt.strftime('%Y-%m-%dT%H:%M:%SZ')}"
            metric_url = (
                f"{ARM_BASE}{target_arm_id}/providers/Microsoft.Insights/metrics"
                f"?api-version=2023-10-01&metricnames=Percentage%20CPU"
                f"&timespan={timespan}&interval=PT1M&aggregation=Average"
            )
            async with httpx.AsyncClient(timeout=15.0) as client:
                r = await client.get(metric_url, headers={"Authorization": f"Bearer {token}"})
                if r.status_code == 200:
                    series = (
                        r.json().get("value", [{}])[0]
                        .get("timeseries", [{}])[0]
                        .get("data", [])
                    )
                    diagnostics["azure_monitor_cpu_15m"] = [
                        {"timestamp": pt.get("timeStamp"), "avg_cpu": round(float(pt["average"]), 2)}
                        for pt in series
                        if pt.get("average") is not None
                    ][-5:]
        except Exception as exc:
            diagnostics["azure_monitor_cpu_error"] = type(exc).__name__

    # 2. Read-only local Windows process & wuauserv check when targeting this host
    local_host = os.getenv("COMPUTERNAME", "").strip().lower()
    if os.name == "nt" and local_host and target_ci.strip().lower() == local_host:
        try:
            ps_cmd = (
                "$procs = Get-Process | Sort-Object CPU -Descending | Select-Object -First 5 "
                "Name, Id, @{N='CPU_Sec';E={[math]::Round($_.CPU,1)}}, @{N='RAM_MB';E={[math]::Round($_.WorkingSet64/1MB,1)}}; "
                "$svc = Get-Service -Name wuauserv -ErrorAction SilentlyContinue | Select-Object Name, Status, StartType; "
                "@{ top_processes = $procs; wuauserv = $svc } | ConvertTo-Json -Compress"
            )
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                diagnostics["local_host_diagnostics"] = json.loads(proc.stdout.strip())
        except Exception as exc:
            diagnostics["local_host_diagnostics_error"] = type(exc).__name__

    return diagnostics


def build_live_scenario_spec(
    alert: AzureCommonAlert,
    action_risk: ActionRiskClass,
    runbook_id: str,
    summary: str,
) -> AlertScenarioSpec:
    """Wrap a live Azure Monitor alert into an AlertScenarioSpec for orchestrator evaluation."""
    return AlertScenarioSpec(
        scenario_id=f"LIVE-{alert.data.essentials.originAlertId[:16]}",
        title=f"Live Azure Alert: {alert.data.essentials.alertRule} ({alert.data.essentials.severity})",
        action_risk=action_risk,
        candidate_runbook_id=runbook_id,
        candidate_action_summary=summary,
        expected_tier=AutonomyTier.L2,  # Informational only for live alerts
        alert_payload=alert,
    )
