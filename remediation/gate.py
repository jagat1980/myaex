"""Zero-Trust Server-Side Policy Gate.

Never trusts an LLM's claim that a CI is safe: independently re-queries the
Context Graph MCP server, runs deterministic evaluate_autonomy_tier + anti-flapping,
and emits a deterministic PolicyReceipt (or raises PolicyBlockedError on L0 / unapproved L1).
"""

import hashlib
import json

from evals.agentic_ops.mcp_client import MCPContextProvider
from evals.agentic_ops.orchestrator import _build_risk_facts_from_mcp
from remediation.catalog import validate_runbook_request
from remediation.models import (
    PolicyBlockedError,
    PolicyReceipt,
    RunbookDefinition,
    RunbookExecutionRequest,
)
from risk.facts import evaluate_autonomy_tier
from risk.models import AutonomyTier


def _compute_receipt_hash(payload: dict[str, object]) -> str:
    canonical = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()[:24]


class ZeroTrustRemediationGate:
    """Server-side policy enforcement point sitting in front of all runbook adapters."""

    def __init__(self, mcp_provider: MCPContextProvider) -> None:
        self.mcp_provider = mcp_provider

    async def authorize(
        self,
        request: RunbookExecutionRequest,
    ) -> tuple[RunbookDefinition, dict[str, object], PolicyReceipt]:
        """Re-verify Context Graph facts and authorize (or reject) a RunbookExecutionRequest."""
        # 1. Strict catalog & parameter allowlist validation (blocks prompt injection)
        defn, validated_params = validate_runbook_request(
            request.runbook_id, request.parameters
        )

        # 2. Independently re-query Context Graph MCP (zero trust of caller)
        bundle = await self.mcp_provider.gather_context(
            request.target_ci,
            f"Verify remediation {defn.runbook_id} on {request.target_ci}",
        )

        anti_flapping = False
        if bundle.mcp_failed:
            tier = AutonomyTier.L0
            reasons = [f"Fail-closed L0: Context Graph MCP unavailable ({bundle.failure_reason})."]
        elif bundle.ci_context.get("found") is not True:
            tier = AutonomyTier.L0
            reasons = [
                f"Fail-closed L0: CI '{request.target_ci}' not found in authenticated tenant graph."
            ]
        else:
            facts, anti_flapping = _build_risk_facts_from_mcp(bundle)
            tier, reasons = evaluate_autonomy_tier(facts=facts, action_risk=defn.risk_class)
            if anti_flapping:
                reasons.append(
                    "Anti-flapping guardrail: recent change/remediation within 24h (L2 -> L1)."
                )

        owner_ctx = bundle.owner_and_route
        assignment_group = owner_ctx.get("assignment_group")
        escalation_channel = owner_ctx.get("escalation_channel")
        permitted_executor = owner_ctx.get("permitted_executor")

        approved = False
        if tier == AutonomyTier.L2:
            approved = True
        elif tier == AutonomyTier.L1 and request.human_approval_id:
            approved = True
            reasons.append(f"Approved for L1 execution via human_approval_id={request.human_approval_id}.")

        receipt = PolicyReceipt(
            execution_id=request.execution_id,
            target_ci=request.target_ci,
            runbook_id=defn.runbook_id,
            action_risk=defn.risk_class,
            autonomy_tier=tier,
            approved_for_execution=approved,
            anti_flapping_triggered=anti_flapping,
            reasons=reasons,
            assignment_group=str(assignment_group) if assignment_group else None,
            escalation_channel=str(escalation_channel) if escalation_channel else None,
            permitted_executor=str(permitted_executor) if permitted_executor else None,
            receipt_hash=_compute_receipt_hash(
                {
                    "execution_id": request.execution_id,
                    "target_ci": request.target_ci,
                    "runbook_id": defn.runbook_id,
                    "tier": tier.value,
                    "approved": approved,
                    "reasons": reasons,
                }
            ),
        )

        if not approved:
            raise PolicyBlockedError(
                f"Remediation blocked by Zero-Trust Policy Gate ({tier.value}): {'; '.join(reasons)}",
                tier=tier,
                reasons=reasons,
            )

        return defn, validated_params, receipt
