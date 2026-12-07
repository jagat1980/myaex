"""Pydantic v2 models for simulated Azure Monitor alerts, MCP context, and dry-run audit trails."""

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field

from risk.models import ActionRiskClass, AutonomyTier


class AzureAlertEssentials(BaseModel):
    """Azure Monitor Common Alert Schema `data.essentials` block."""

    alertId: str
    alertRule: str
    severity: str
    signalType: str
    monitorCondition: str = "Fired"
    monitoringService: str = "Platform"
    alertTargetIDs: list[str] = Field(default_factory=list)
    configurationItems: list[str] = Field(default_factory=list)
    originAlertId: str
    firedDateTime: str
    description: str


class AzureAlertData(BaseModel):
    """Azure Monitor Common Alert Schema `data` container."""

    essentials: AzureAlertEssentials
    alertContext: dict[str, Any] = Field(default_factory=dict)


class AzureCommonAlert(BaseModel):
    """Official Azure Monitor Common Alert Schema payload."""

    schemaId: str = "azureMonitorCommonAlertSchema"
    data: AzureAlertData

    def extract_target_ci(self) -> str | None:
        """Resolve the target CI name from configurationItems or ARM Resource ID."""
        for item in self.data.essentials.configurationItems:
            cleaned = item.strip()
            if cleaned:
                return cleaned

        for target_id in self.data.essentials.alertTargetIDs:
            parts = [part for part in target_id.strip().split("/") if part]
            if parts:
                return parts[-1]

        return None


class AlertScenarioSpec(BaseModel):
    """Definition of a single end-to-end AgenticOps test scenario."""

    scenario_id: str
    title: str
    action_risk: ActionRiskClass
    candidate_runbook_id: str
    candidate_action_summary: str
    expected_tier: AutonomyTier
    alert_payload: AzureCommonAlert


class MCPToolCallRecord(BaseModel):
    """Telemetry and provenance record for a single MCP tool invocation."""

    tool_name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    latency_ms: float = 0.0
    success: bool = True
    error: str | None = None
    source_system: str | None = None
    last_seen: str | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class AgentContextBundle(BaseModel):
    """Aggregated read-only estate facts returned by all 6 Context Graph MCP tools."""

    target_ci: str
    ci_context: dict[str, Any] = Field(default_factory=dict)
    blast_radius: dict[str, Any] = Field(default_factory=dict)
    recent_changes: dict[str, Any] = Field(default_factory=dict)
    backup_status: dict[str, Any] = Field(default_factory=dict)
    similar_incidents: dict[str, Any] = Field(default_factory=dict)
    owner_and_route: dict[str, Any] = Field(default_factory=dict)
    tool_calls: list[MCPToolCallRecord] = Field(default_factory=list)
    live_diagnostics: dict[str, Any] = Field(default_factory=dict)
    mcp_failed: bool = False
    failure_reason: str | None = None


class PostFixCheck(BaseModel):
    """Post-remediation verification contract emitted for L2 and L1 actions."""

    check_name: str
    metric_or_command: str
    expected_condition: str
    timeout_seconds: int = 300


class DryRunAction(BaseModel):
    """100% read-only simulated remediation or escalation payload (Hard Safety Rule 3)."""

    mode: Literal["DRY_RUN_ONLY"] = "DRY_RUN_ONLY"
    action_type: Literal[
        "AUTO_FIX_BIGFIX",
        "APPROVAL_REQUEST_BIGFIX",
        "ESCALATE_ITSM_MANUAL",
    ]
    executor: str
    assignment_group: str
    escalation_channel: str
    runbook_id: str
    payload: dict[str, Any] = Field(default_factory=dict)
    post_fix_checks: list[PostFixCheck] = Field(default_factory=list)


class TokenUsage(BaseModel):
    """Exact Azure OpenAI / Foundry token consumption returned in the response `usage` block."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0


class LLMReasoningResult(BaseModel):
    """Result from Azure OpenAI / Foundry reasoning or deterministic fallback."""

    mode: Literal["azure_openai", "deterministic_fallback"] = "deterministic_fallback"
    model_or_deployment: str = "deterministic-policy-engine"
    triage_summary: str
    recommended_runbook_id: str
    proposed_action: str
    llm_overridden_by_policy: bool = False
    token_usage: TokenUsage | None = None


class DecisionAuditRecord(BaseModel):
    """Full structured audit record for a single AgenticOps alert evaluation."""

    scenario_id: str
    scenario_title: str
    target_ci: str | None
    action_risk: ActionRiskClass
    autonomy_tier: AutonomyTier
    expected_tier: AutonomyTier
    tier_matched: bool
    policy_reasons: list[str] = Field(default_factory=list)
    anti_flapping_triggered: bool = False
    fail_closed_triggered: bool = False
    mcp_tool_calls: list[MCPToolCallRecord] = Field(default_factory=list)
    live_diagnostics: dict[str, Any] = Field(default_factory=dict)
    llm_reasoning: LLMReasoningResult
    dry_run_action: DryRunAction
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
