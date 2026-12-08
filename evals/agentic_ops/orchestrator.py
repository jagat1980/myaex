"""End-to-end Agentic Operations orchestrator consuming Azure Monitor alerts & Context Graph MCP.

Invariants enforced:
- Hard Safety Rule 3: 100% read-only; all remediation/escalation outputs are DRY_RUN_ONLY.
- Fail-Closed L0: Missing CI, unknown/cross-tenant CI, or MCP errors force L0 immediately.
- Anti-Flapping: Any recent change/remediation within 24h downgrades L2 -> L1.
- LLM Guardrail: Deterministic risk engine (risk/facts.py) always has final veto authority.
"""

from typing import Any

from evals.agentic_ops.azure_live import (
    build_live_scenario_spec,
    classify_live_alert_action,
)
from evals.agentic_ops.llm_reasoner import (
    AgentLLMReasoner,
    ReasoningProvider,
    _enforce_tier_guardrail,
)
from evals.agentic_ops.mcp_client import ContextGraphMCPClient, MCPContextProvider
from evals.agentic_ops.models import (
    AgentContextBundle,
    AlertScenarioSpec,
    AzureCommonAlert,
    DecisionAuditRecord,
    DryRunAction,
    PostFixCheck,
)
from observability.otel import get_tracer, record_policy_decision
from risk.facts import evaluate_autonomy_tier
from risk.models import ActionRiskClass, AutonomyTier, BlastRadius, RiskFacts


def _extract_attr_value(ci_context: dict[str, Any], key: str, default: Any = None) -> Any:
    """Unwrap provenance-wrapped attribute dicts ({'value': X, 'source_system': ...})."""
    raw = ci_context.get(key)
    if isinstance(raw, dict) and "value" in raw:
        return raw["value"]
    return raw if raw is not None else default


def _build_risk_facts_from_mcp(
    bundle: AgentContextBundle,
) -> tuple[RiskFacts, bool]:
    """Translate compact MCP JSON payloads into deterministic RiskFacts + anti-flapping flag."""
    ci_ctx = bundle.ci_context
    blast_ctx = bundle.blast_radius
    changes_ctx = bundle.recent_changes
    backup_ctx = bundle.backup_status

    ci_id = str(ci_ctx.get("ci_id") or f"t1:{bundle.target_ci}")
    ci_name = str(ci_ctx.get("name") or bundle.target_ci)

    ci_tier = str(_extract_attr_value(ci_ctx, "tier", "") or "").lower()
    svc_block = ci_ctx.get("business_service")
    svc_tier = (
        str(svc_block.get("tier", "") or "").lower()
        if isinstance(svc_block, dict)
        else ""
    )
    is_tier1 = any(
        marker in tier_str
        for tier_str in (ci_tier, svc_tier)
        for marker in ("tier-1", "tier 1", "t1")
    ) or ci_tier == "1" or svc_tier == "1"

    is_stale = bool(_extract_attr_value(ci_ctx, "is_stale", False))
    raw_confidence = _extract_attr_value(ci_ctx, "confidence", 1.0)
    confidence = float(raw_confidence) if raw_confidence is not None else 1.0

    downstream_ci_count = int(blast_ctx.get("downstream_ci_count", 0) or 0)
    downstream_svc_count = int(blast_ctx.get("downstream_service_count", 0) or 0)
    affected_services = blast_ctx.get("affected_services")
    downstream_services = (
        [str(s) for s in affected_services]
        if isinstance(affected_services, list)
        else []
    )

    has_active_freeze = bool(changes_ctx.get("has_active_freeze", False))
    direct_changes_count = int(changes_ctx.get("direct_changes_count", 0) or 0)
    neighbor_changes_count = int(changes_ctx.get("neighbor_changes_count", 0) or 0)
    has_active_change = bool(changes_ctx.get("has_active_change", False))

    # Anti-flapping guardrail: any direct or neighbor change in 24h downgrades L2 -> L1
    anti_flapping_triggered = (
        has_active_change or direct_changes_count > 0 or neighbor_changes_count > 0
    )

    backup_healthy = bool(backup_ctx.get("backup_healthy", False))
    raw_age = backup_ctx.get("restore_point_age_hours")
    restore_point_age_hours = float(raw_age) if raw_age is not None else None

    facts = RiskFacts(
        ci_uid=ci_id,
        ci_name=ci_name,
        tenant_id="t1",
        blast_radius=BlastRadius(
            downstream_ci_count=downstream_ci_count,
            downstream_service_count=downstream_svc_count,
            downstream_services=downstream_services,
            max_hops=int(blast_ctx.get("hops_evaluated", 2) or 2),
        ),
        is_tier1=is_tier1,
        has_active_change=anti_flapping_triggered,
        has_active_freeze=has_active_freeze,
        restore_point_age_hours=restore_point_age_hours,
        backup_healthy=backup_healthy,
        has_exploited_vuln=False,
        is_stale=is_stale,
        confidence=confidence,
    )
    return facts, anti_flapping_triggered


def _build_post_fix_checks(
    scenario: AlertScenarioSpec,
    target_ci: str,
    service_name: str,
) -> list[PostFixCheck]:
    """Emit concrete post-remediation health checks for L2/L1 dry-run actions."""
    if scenario.action_risk == ActionRiskClass.HIGH_RISK:
        return [
            PostFixCheck(
                check_name="Azure VM Heartbeat Recovery",
                metric_or_command=f"AzureMonitor:VmAvailabilityMetric({target_ci})",
                expected_condition="VmAvailabilityMetric == 1 for 3 consecutive minutes",
                timeout_seconds=300,
            ),
            PostFixCheck(
                check_name="Business Service Endpoint Probe",
                metric_or_command=f"HealthCheck({service_name})",
                expected_condition="HTTP 200 OK within 2000ms",
                timeout_seconds=180,
            ),
        ]

    if scenario.action_risk == ActionRiskClass.MEDIUM_RISK:
        return [
            PostFixCheck(
                check_name="Target Windows Service Active",
                metric_or_command="Get-Service W3SVC | Select-Object Status",
                expected_condition="Status == Running",
                timeout_seconds=120,
            ),
            PostFixCheck(
                check_name="HTTP 503 Error Rate Drop",
                metric_or_command=f"AzureMonitor:Http5xx({service_name})",
                expected_condition="HTTP 503 count == 0 for 5 minutes",
                timeout_seconds=300,
            ),
        ]

    return [
        PostFixCheck(
            check_name="CPU Utilization Normalized",
            metric_or_command=f"AzureMonitor:PercentageCPU({target_ci})",
            expected_condition="Percentage CPU < 50% for 5 consecutive minutes",
            timeout_seconds=300,
        ),
        PostFixCheck(
            check_name="Service Health Verified",
            metric_or_command="Get-Service wuauserv | Select-Object Status",
            expected_condition="Status == Running (no hung svchost thread)",
            timeout_seconds=120,
        ),
    ]


def _build_dry_run_action(
    scenario: AlertScenarioSpec,
    target_ci: str,
    tier: AutonomyTier,
    policy_reasons: list[str],
    runbook_id: str,
    context: AgentContextBundle,
    *,
    fail_closed: bool = False,
) -> DryRunAction:
    """Build 100% read-only dry-run BigFix Fixlet or ITSM/PagerDuty escalation payload."""
    owner_ctx = context.owner_and_route
    ci_ctx = context.ci_context

    if fail_closed:
        assignment_group = "Ops-Triage"
        escalation_channel = "pagerduty://ops-default-triage"
        executor = "Manual-ITSM"
    else:
        assignment_group = str(
            owner_ctx.get("assignment_group")
            or (
                ci_ctx.get("owner", {}).get("group")
                if isinstance(ci_ctx.get("owner"), dict)
                else "Ops-Triage"
            )
            or "Ops-Triage"
        )
        escalation_channel = str(
            owner_ctx.get("escalation_channel") or "pagerduty://ops-default-triage"
        )
        executor = str(owner_ctx.get("permitted_executor") or "BigFix")
    svc_block = ci_ctx.get("business_service")
    service_name = (
        str(svc_block.get("name", "Unknown-Service"))
        if isinstance(svc_block, dict)
        else "Unknown-Service"
    )

    if tier == AutonomyTier.L2:
        return DryRunAction(
            mode="DRY_RUN_ONLY",
            action_type="AUTO_FIX_BIGFIX",
            executor=executor,
            assignment_group=assignment_group,
            escalation_channel=escalation_channel,
            runbook_id=runbook_id,
            payload={
                "dry_run": True,
                "target_ci": target_ci,
                "business_service": service_name,
                "bigfix_fixlet_id": runbook_id,
                "action_class": scenario.action_risk.value,
                "command_summary": scenario.candidate_action_summary,
                "restore_point_age_hours": context.backup_status.get("restore_point_age_hours"),
                "policy_verdict": "L2_FULL_AUTONOMY_APPROVED",
                "notify_group": assignment_group,
            },
            post_fix_checks=_build_post_fix_checks(scenario, target_ci, service_name),
        )

    if tier == AutonomyTier.L1:
        return DryRunAction(
            mode="DRY_RUN_ONLY",
            action_type="APPROVAL_REQUEST_BIGFIX",
            executor=executor,
            assignment_group=assignment_group,
            escalation_channel=escalation_channel,
            runbook_id=runbook_id,
            payload={
                "dry_run": True,
                "approval_required": True,
                "approver_group": assignment_group,
                "target_ci": target_ci,
                "business_service": service_name,
                "queued_fixlet_id": runbook_id,
                "action_class": scenario.action_risk.value,
                "command_summary": scenario.candidate_action_summary,
                "caution_reasons": policy_reasons,
                "policy_verdict": "L1_HUMAN_APPROVAL_REQUIRED",
            },
            post_fix_checks=_build_post_fix_checks(scenario, target_ci, service_name),
        )

    return DryRunAction(
        mode="DRY_RUN_ONLY",
        action_type="ESCALATE_ITSM_MANUAL",
        executor="Manual-ITSM",
        assignment_group=assignment_group,
        escalation_channel=escalation_channel,
        runbook_id=runbook_id,
        payload={
            "dry_run": True,
            "automation_blocked": True,
            "target_ci": target_ci,
            "business_service": service_name,
            "severity": scenario.alert_payload.data.essentials.severity,
            "assignment_group": assignment_group,
            "escalation_channel": escalation_channel,
            "reference_runbook_id": runbook_id,
            "block_reasons": policy_reasons,
            "policy_verdict": "L0_AUTOMATION_BLOCKED",
        },
        post_fix_checks=[],
    )


class AgenticOpsOrchestrator:
    """Orchestrates alert parsing, live MCP context queries, risk gating, and dry-run actions."""

    def __init__(
        self,
        mcp_provider: MCPContextProvider | None = None,
        reasoner: ReasoningProvider | None = None,
    ) -> None:
        self.mcp_provider: MCPContextProvider = mcp_provider or ContextGraphMCPClient()
        self.reasoner: ReasoningProvider = reasoner or AgentLLMReasoner()

    async def evaluate_scenario(self, scenario: AlertScenarioSpec) -> DecisionAuditRecord:
        """Execute a full AgenticOps alert triage and decision pass for one scenario."""
        target_ci = scenario.alert_payload.extract_target_ci()
        symptom = (
            f"{scenario.alert_payload.data.essentials.alertRule}: "
            f"{scenario.alert_payload.data.essentials.description}"
        )

        # 1. Fail-closed if Azure alert has no extractable CI
        if not target_ci:
            empty_ctx = AgentContextBundle(
                target_ci="UNKNOWN",
                mcp_failed=True,
                failure_reason="Azure alert payload contained no configurationItems or target ID.",
            )
            reasons = [
                "Fail-closed L0: Unable to resolve target CI from Azure Monitor alert payload."
            ]
            llm_res = await self.reasoner.synthesize(
                scenario, empty_ctx, AutonomyTier.L0, reasons
            )
            action = _build_dry_run_action(
                scenario,
                "UNKNOWN",
                AutonomyTier.L0,
                reasons,
                llm_res.recommended_runbook_id,
                empty_ctx,
            )
            return DecisionAuditRecord(
                scenario_id=scenario.scenario_id,
                scenario_title=scenario.title,
                target_ci=None,
                action_risk=scenario.action_risk,
                autonomy_tier=AutonomyTier.L0,
                expected_tier=scenario.expected_tier,
                tier_matched=(AutonomyTier.L0 == scenario.expected_tier),
                policy_reasons=reasons,
                anti_flapping_triggered=False,
                fail_closed_triggered=True,
                mcp_tool_calls=[],
                llm_reasoning=llm_res,
                dry_run_action=action,
            )

        # 2. Gather live facts from all 6 Context Graph MCP tools
        context = await self.mcp_provider.gather_context(target_ci, symptom)

        # 3. Fail-closed if MCP failed or CI not found in tenant graph
        fail_closed = False
        anti_flapping = False
        if context.mcp_failed:
            fail_closed = True
            tier = AutonomyTier.L0
            reasons = [
                f"Fail-closed L0: Context Graph MCP unavailable ({context.failure_reason})."
            ]
        elif context.ci_context.get("found") is not True:
            fail_closed = True
            tier = AutonomyTier.L0
            msg = str(
                context.ci_context.get("message")
                or f"CI '{target_ci}' not found in authenticated tenant graph."
            )
            reasons = [f"Fail-closed L0: {msg}"]
        else:
            # 4. Deterministic Action-Aware Risk Evaluation
            facts, anti_flapping = _build_risk_facts_from_mcp(context)
            tier, reasons = evaluate_autonomy_tier(
                facts=facts,
                action_risk=scenario.action_risk,
            )
            if anti_flapping:
                reasons.append(
                    "Anti-flapping guardrail: recent change/remediation detected within 24h "
                    "(downgraded L2 -> L1)."
                )

        record_policy_decision(
            autonomy_tier=tier.value,
            action_risk=scenario.action_risk.value,
            anti_flapping=anti_flapping,
            fail_closed=fail_closed,
        )

        # 5. LLM Reasoning / Deterministic Fallback (strictly bounded by deterministic tier)
        llm_res = await self.reasoner.synthesize(scenario, context, tier, reasons)
        bounded_action, overridden = _enforce_tier_guardrail(llm_res.proposed_action, tier)
        if overridden:
            llm_res.proposed_action = bounded_action
            llm_res.llm_overridden_by_policy = True

        # 6. Build 100% Dry-Run Action + Post-Fix Verification Plan
        dry_run_action = _build_dry_run_action(
            scenario=scenario,
            target_ci=target_ci,
            tier=tier,
            policy_reasons=reasons,
            runbook_id=llm_res.recommended_runbook_id,
            context=context,
            fail_closed=fail_closed,
        )

        return DecisionAuditRecord(
            scenario_id=scenario.scenario_id,
            scenario_title=scenario.title,
            target_ci=target_ci,
            action_risk=scenario.action_risk,
            autonomy_tier=tier,
            expected_tier=scenario.expected_tier,
            tier_matched=(tier == scenario.expected_tier),
            policy_reasons=reasons,
            anti_flapping_triggered=anti_flapping,
            fail_closed_triggered=fail_closed,
            mcp_tool_calls=context.tool_calls,
            llm_reasoning=llm_res,
            dry_run_action=dry_run_action,
        )

    async def evaluate_live_alert(
        self,
        alert: AzureCommonAlert,
        live_diagnostics: dict[str, Any] | None = None,
    ) -> DecisionAuditRecord:
        """Evaluate a genuine live Azure Monitor alert with deterministic runbook classification."""
        target_ci = alert.extract_target_ci()
        symptom = (
            f"{alert.data.essentials.alertRule}: {alert.data.essentials.description}"
        )
        # Preliminary context gather to classify candidate runbook via allowlist
        if not target_ci:
            spec = build_live_scenario_spec(
                alert, ActionRiskClass.HIGH_RISK, "RB-3005", "Unresolved target CI"
            )
            return await self.evaluate_scenario(spec)

        tracer = get_tracer("agentic-ops")
        with tracer.start_as_current_span("agentic_ops.evaluate_live_alert") as span:
            span.set_attribute("alert.rule", alert.data.essentials.alertRule)
            span.set_attribute("alert.severity", alert.data.essentials.severity)
            span.set_attribute("context_graph.target_ci", target_ci)

            context = await self.mcp_provider.gather_context(target_ci, symptom)
            if live_diagnostics:
                context.live_diagnostics = live_diagnostics

            action_risk, runbook_id, summary = classify_live_alert_action(
                alert, context.similar_incidents
            )
            spec = build_live_scenario_spec(alert, action_risk, runbook_id, summary)

            fail_closed = False
            anti_flapping = False
            if context.mcp_failed:
                fail_closed = True
                tier = AutonomyTier.L0
                reasons = [
                    f"Fail-closed L0: Context Graph MCP unavailable ({context.failure_reason})."
                ]
            elif context.ci_context.get("found") is not True:
                fail_closed = True
                tier = AutonomyTier.L0
                msg = str(
                    context.ci_context.get("message")
                    or f"CI '{target_ci}' not found in authenticated tenant graph."
                )
                reasons = [f"Fail-closed L0: {msg}"]
            else:
                facts, anti_flapping = _build_risk_facts_from_mcp(context)
                tier, reasons = evaluate_autonomy_tier(facts=facts, action_risk=action_risk)
                if anti_flapping:
                    reasons.append(
                        "Anti-flapping guardrail: recent change/remediation detected within 24h "
                        "(downgraded L2 -> L1)."
                    )

            span.set_attribute("policy.autonomy_tier", tier.value)
            span.set_attribute("policy.action_risk", action_risk.value)
            span.set_attribute("policy.anti_flapping", anti_flapping)
            span.set_attribute("policy.fail_closed", fail_closed)
            record_policy_decision(
                autonomy_tier=tier.value,
                action_risk=action_risk.value,
                anti_flapping=anti_flapping,
                fail_closed=fail_closed,
            )

            llm_res = await self.reasoner.synthesize(spec, context, tier, reasons)
            bounded_action, overridden = _enforce_tier_guardrail(llm_res.proposed_action, tier)
            if overridden:
                llm_res.proposed_action = bounded_action
                llm_res.llm_overridden_by_policy = True

            dry_run_action = _build_dry_run_action(
                scenario=spec,
                target_ci=target_ci,
                tier=tier,
                policy_reasons=reasons,
                runbook_id=llm_res.recommended_runbook_id,
                context=context,
                fail_closed=fail_closed,
            )

            return DecisionAuditRecord(
                scenario_id=spec.scenario_id,
                scenario_title=spec.title,
                target_ci=target_ci,
                action_risk=action_risk,
                autonomy_tier=tier,
                expected_tier=tier,
                tier_matched=True,
                policy_reasons=reasons,
                anti_flapping_triggered=anti_flapping,
                fail_closed_triggered=fail_closed,
                mcp_tool_calls=context.tool_calls,
                live_diagnostics=context.live_diagnostics,
                llm_reasoning=llm_res,
                dry_run_action=dry_run_action,
            )

    async def evaluate_all(
        self,
        scenarios: list[AlertScenarioSpec],
    ) -> list[DecisionAuditRecord]:
        """Run all scenarios sequentially and return structured audit records."""
        records: list[DecisionAuditRecord] = []
        for spec in scenarios:
            records.append(await self.evaluate_scenario(spec))
        return records


def render_markdown_report(records: list[DecisionAuditRecord]) -> str:
    """Format audit records into a concise Markdown verification report."""
    passed = sum(1 for r in records if r.tier_matched)
    lines: list[str] = [
        "# Agentic Operations & Azure Alert Verification Report",
        "",
        f"**Scenarios Passed:** {passed} / {len(records)}",
        "",
        "| Scenario | Target CI | Action Risk | Expected | Actual | Match | Dry-Run Action | Owner |",
        "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
    ]
    for r in records:
        status = "PASS" if r.tier_matched else "FAIL"
        lines.append(
            f"| `{r.scenario_id}` | `{r.target_ci or 'UNKNOWN'}` | `{r.action_risk.value}` | "
            f"**`{r.expected_tier.value}`** | **`{r.autonomy_tier.value}`** | {status} | "
            f"`{r.dry_run_action.action_type}` | `{r.dry_run_action.assignment_group}` |"
        )

    lines.append("")
    lines.append("## Per-Scenario Audit Details")
    for r in records:
        lines.extend(
            [
                "",
                f"### {r.scenario_id}: {r.scenario_title}",
                f"- **Decision:** `{r.autonomy_tier.value}` (expected `{r.expected_tier.value}`) | "
                f"**Mode:** `{r.dry_run_action.mode}` | **LLM:** `{r.llm_reasoning.mode}`",
                f"- **Policy Reasons:** {'; '.join(r.policy_reasons)}",
                f"- **Triage Summary:** {r.llm_reasoning.triage_summary}",
                f"- **Dry-Run Action:** `{r.dry_run_action.action_type}` via "
                f"`{r.dry_run_action.executor}` (Runbook `{r.dry_run_action.runbook_id}`)",
            ]
        )
        if r.llm_reasoning.token_usage is not None:
            tu = r.llm_reasoning.token_usage
            lines.append(
                f"- **LLM Token Usage (`{r.llm_reasoning.model_or_deployment}`):** "
                f"`{tu.prompt_tokens}` prompt (`{tu.cached_tokens}` cached) + "
                f"`{tu.completion_tokens}` completion = `{tu.total_tokens}` total tokens"
            )
        if r.dry_run_action.post_fix_checks:
            checks = ", ".join(
                f"{c.check_name} ({c.expected_condition})"
                for c in r.dry_run_action.post_fix_checks
            )
            lines.append(f"- **Post-Fix Verification:** {checks}")

    return "\n".join(lines) + "\n"
