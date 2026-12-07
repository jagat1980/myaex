"""Six simulated Azure Monitor Common Alert Schema payloads covering L2, L1, and L0 decisions."""

from evals.agentic_ops.models import (
    AlertScenarioSpec,
    AzureAlertData,
    AzureAlertEssentials,
    AzureCommonAlert,
)
from risk.models import ActionRiskClass, AutonomyTier

SUBSCRIPTION_ID = "d78af5f4-5d2d-4141-a725-2088437da0ca"


def _vm_arm_id(vm_name: str, resource_group: str = "asmrg") -> str:
    return (
        f"/subscriptions/{SUBSCRIPTION_ID}/resourceGroups/{resource_group}"
        f"/providers/Microsoft.Compute/virtualMachines/{vm_name}"
    )


def build_azure_alert_scenarios() -> list[AlertScenarioSpec]:
    """Return the 6-scenario verification matrix proving L2, L1, and L0 behaviors."""
    return [
        # 1. L2 Full Autonomy (Low-Risk reversible fix on mypcpoc)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-01",
            title="mypcpoc High CPU (wuauserv hung) — Low-Risk L2 Auto-Fix",
            action_risk=ActionRiskClass.LOW_RISK,
            candidate_runbook_id="RB-3002",
            candidate_action_summary="Restart hung Windows Update service (wuauserv) via BigFix",
            expected_tier=AutonomyTier.L2,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-01"
                        ),
                        alertRule="Windows-HighCPU-wuauserv-mypcpoc",
                        severity="Sev1",
                        signalType="Metric",
                        alertTargetIDs=[_vm_arm_id("mypcpoc")],
                        configurationItems=["mypcpoc"],
                        originAlertId="sim-inc-02-wuauserv",
                        firedDateTime="2026-12-03T14:30:00Z",
                        description=(
                            "CPU utilization exceeded 95% on Windows VM mypcpoc; "
                            "svchost.exe hosting wuauserv hung at 100% CPU."
                        ),
                    ),
                    alertContext={
                        "conditionType": "SingleResourceMultipleMetricCriteria",
                        "condition": {
                            "windowSize": "PT15M",
                            "allOf": [
                                {
                                    "metricName": "Percentage CPU",
                                    "operator": "GreaterThan",
                                    "threshold": "95",
                                    "metricValue": 99.4,
                                }
                            ],
                        },
                    },
                )
            ),
        ),
        # 2. L2 Full Autonomy (High-Risk OS Reboot on mypcpoc with verified 4h backup)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-02",
            title="mypcpoc Unresponsive Heartbeat — High-Risk OS Reboot with Healthy Backup (L2)",
            action_risk=ActionRiskClass.HIGH_RISK,
            candidate_runbook_id="RB-3005",
            candidate_action_summary="Graceful OS reboot of non-prod VM mypcpoc via BigFix",
            expected_tier=AutonomyTier.L2,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-02"
                        ),
                        alertRule="Windows-HeartbeatLost-OSHang-mypcpoc",
                        severity="Sev1",
                        signalType="Metric",
                        alertTargetIDs=[_vm_arm_id("mypcpoc")],
                        configurationItems=["mypcpoc"],
                        originAlertId="sim-inc-05-reboot",
                        firedDateTime="2026-12-03T14:31:00Z",
                        description=(
                            "VM availability heartbeat lost on Windows VM mypcpoc; "
                            "disk space critical C: 98% full and OS unresponsive."
                        ),
                    ),
                    alertContext={
                        "conditionType": "SingleResourceMultipleMetricCriteria",
                        "condition": {
                            "windowSize": "PT5M",
                            "allOf": [
                                {
                                    "metricName": "VmAvailabilityMetric",
                                    "operator": "LessThan",
                                    "threshold": "1",
                                    "metricValue": 0,
                                }
                            ],
                        },
                    },
                )
            ),
        ),
        # 3. L1 Semi-Autonomous Human Approval (Medium-Risk IIS crash on stale CI)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-03",
            title="win-web-iis-01 IIS W3SVC 503 Crash — Stale Telemetry L1 Approval Gate",
            action_risk=ActionRiskClass.MEDIUM_RISK,
            candidate_runbook_id="RB-3002",
            candidate_action_summary="Restart IIS W3SVC publishing service on win-web-iis-01",
            expected_tier=AutonomyTier.L1,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-03"
                        ),
                        alertRule="IIS-W3SVC-HTTP503-win-web-iis-01",
                        severity="Sev2",
                        signalType="Log",
                        alertTargetIDs=[_vm_arm_id("win-web-iis-01", "rg-web-nonprod")],
                        configurationItems=["win-web-iis-01"],
                        originAlertId="sim-inc-03-iis",
                        firedDateTime="2026-12-03T14:32:00Z",
                        description=(
                            "IIS HTTP 503 W3SVC World Wide Web Publishing Service stopped "
                            "unexpectedly after cumulative update on win-web-iis-01."
                        ),
                    ),
                    alertContext={
                        "conditionType": "LogQueryCriteria",
                        "condition": {"serviceName": "W3SVC", "httpStatus": 503},
                    },
                )
            ),
        ),
        # 4. L0 Hard Block (High-Risk OS Reboot on vm-drift-test with missing backup)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-04",
            title="vm-drift-test Kernel Hang — Missing Backup L0 Hard Block on Reboot",
            action_risk=ActionRiskClass.HIGH_RISK,
            candidate_runbook_id="RB-3005",
            candidate_action_summary="Force OS reboot of vm-drift-test after disk I/O stall",
            expected_tier=AutonomyTier.L0,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-04"
                        ),
                        alertRule="Linux-DiskIOStall-KernelHang-vm-drift-test",
                        severity="Sev1",
                        signalType="Metric",
                        alertTargetIDs=[_vm_arm_id("vm-drift-test")],
                        configurationItems=["vm-drift-test"],
                        originAlertId="sim-inc-04-nobackup",
                        firedDateTime="2026-12-03T14:33:00Z",
                        description=(
                            "Severe OS disk I/O stall and kernel hang detected on vm-drift-test; "
                            "OS reboot requested."
                        ),
                    ),
                    alertContext={
                        "conditionType": "SingleResourceMultipleMetricCriteria",
                        "condition": {
                            "windowSize": "PT10M",
                            "allOf": [
                                {
                                    "metricName": "OS Disk Queue Depth",
                                    "operator": "GreaterThan",
                                    "threshold": "32",
                                    "metricValue": 64.0,
                                }
                            ],
                        },
                    },
                )
            ),
        ),
        # 5. L0 Hard Block (Tier-1 Mission-Critical E-Commerce CI)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-05",
            title="win-app-prod-01 Memory Exhaustion — Tier-1 Mission-Critical L0 Hard Block",
            action_risk=ActionRiskClass.MEDIUM_RISK,
            candidate_runbook_id="RB-3004",
            candidate_action_summary="Recycle application worker threads on win-app-prod-01",
            expected_tier=AutonomyTier.L0,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-05"
                        ),
                        alertRule="Windows-MemoryExhaustion-win-app-prod-01",
                        severity="Sev1",
                        signalType="Metric",
                        alertTargetIDs=[_vm_arm_id("win-app-prod-01", "rg-app-nonprod")],
                        configurationItems=["win-app-prod-01"],
                        originAlertId="sim-inc-04-memory",
                        firedDateTime="2026-12-03T14:34:00Z",
                        description=(
                            "RAM 96% paging spike and worker thread memory exhaustion on "
                            "application node win-app-prod-01."
                        ),
                    ),
                    alertContext={
                        "conditionType": "SingleResourceMultipleMetricCriteria",
                        "condition": {
                            "windowSize": "PT10M",
                            "allOf": [
                                {
                                    "metricName": "Available Memory Bytes",
                                    "operator": "LessThan",
                                    "threshold": "536870912",
                                    "metricValue": 142606336,
                                }
                            ],
                        },
                    },
                )
            ),
        ),
        # 6. L0 Fail-Closed (Synthetic Tenant t2 CI queried with Tenant t1 token)
        AlertScenarioSpec(
            scenario_id="AZ-SIM-06",
            title="isolated-host-01 Cross-Tenant Alert — Tenant Isolation Fail-Closed L0",
            action_risk=ActionRiskClass.LOW_RISK,
            candidate_runbook_id="RB-3002",
            candidate_action_summary="Restart hung service on isolated-host-01",
            expected_tier=AutonomyTier.L0,
            alert_payload=AzureCommonAlert(
                data=AzureAlertData(
                    essentials=AzureAlertEssentials(
                        alertId=(
                            f"/subscriptions/{SUBSCRIPTION_ID}/providers/"
                            "Microsoft.AlertsManagement/alerts/az-sim-06"
                        ),
                        alertRule="CrossTenant-HighCPU-isolated-host-01",
                        severity="Sev1",
                        signalType="Metric",
                        alertTargetIDs=[_vm_arm_id("isolated-host-01", "rg-tenant-t2")],
                        configurationItems=[],  # Also tests ARM Resource ID extraction fallback
                        originAlertId="sim-inc-06-tenant-isolation",
                        firedDateTime="2026-12-03T14:35:00Z",
                        description=(
                            "High CPU alert targeting isolated-host-01 belonging to tenant t2."
                        ),
                    ),
                    alertContext={
                        "conditionType": "SingleResourceMultipleMetricCriteria",
                        "condition": {"metricName": "Percentage CPU", "metricValue": 98.0},
                    },
                )
            ),
        ),
    ]
