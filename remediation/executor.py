"""End-to-end Zero-Trust Remediation Runner with post-fix verification and auto-escalation."""

from typing import Any, Awaitable, Callable

from remediation.adapters.base import RemediationAdapter
from remediation.audit import RemediationAuditStore
from remediation.gate import ZeroTrustRemediationGate
from remediation.models import (
    PolicyBlockedError,
    PolicyReceipt,
    RemediationAuditRecord,
    RunbookExecutionRequest,
    VerificationResult,
)
from remediation.verifier import run_post_fix_verification
from risk.models import ActionRiskClass

VerifierFn = Callable[[str, str, dict[str, Any], bool], Awaitable[VerificationResult]]


async def _default_verifier(
    runbook_id: str,
    target_ci: str,
    parameters: dict[str, Any],
    dry_run: bool,
) -> VerificationResult:
    return await run_post_fix_verification(runbook_id, target_ci, parameters, dry_run=dry_run)


class RemediationRunner:
    """Coordinates Zero-Trust gate -> adapter execution -> verification -> closed-loop audit."""

    def __init__(
        self,
        gate: ZeroTrustRemediationGate,
        adapter: RemediationAdapter,
        audit_store: RemediationAuditStore | None = None,
        verifier: VerifierFn | None = None,
    ) -> None:
        self.gate = gate
        self.adapter = adapter
        self.audit_store = audit_store or RemediationAuditStore()
        self.verifier = verifier or _default_verifier

    async def execute_request(self, request: RunbookExecutionRequest) -> RemediationAuditRecord:
        """Authorize, execute, verify, and audit a runbook request; auto-escalate on failure."""
        try:
            runbook, validated_params, receipt = await self.gate.authorize(request)
        except PolicyBlockedError as exc:
            blocked_receipt = PolicyReceipt(
                execution_id=request.execution_id,
                target_ci=request.target_ci,
                runbook_id=request.runbook_id,
                action_risk=ActionRiskClass.HIGH_RISK,
                autonomy_tier=exc.tier,
                approved_for_execution=False,
                reasons=exc.reasons,
                receipt_hash="blocked",
            )
            audit = RemediationAuditRecord(
                execution_id=request.execution_id,
                alert_id=request.alert_id,
                tenant_id=request.tenant_id,
                target_ci=request.target_ci,
                runbook_id=request.runbook_id,
                adapter_name=self.adapter.name,
                dry_run=request.dry_run,
                policy_receipt=blocked_receipt,
                auto_escalated=True,
                escalation_reason=str(exc),
            )
            await self.audit_store.record(audit)
            return audit

        exec_res = await self.adapter.execute(request, runbook, validated_params, receipt)
        ver_res: VerificationResult | None = None
        auto_escalated = False
        escalation_reason: str | None = None

        if exec_res.exit_code != 0 or exec_res.error:
            auto_escalated = True
            escalation_reason = (
                f"Adapter '{self.adapter.name}' failed (exit={exec_res.exit_code}): {exec_res.error}"
            )
        else:
            ver_res = await self.verifier(
                runbook.runbook_id,
                request.target_ci,
                validated_params,
                request.dry_run,
            )
            if not ver_res.passed:
                auto_escalated = True
                escalation_reason = f"Post-fix verification failed: {ver_res.summary}"

        audit = RemediationAuditRecord(
            execution_id=request.execution_id,
            alert_id=request.alert_id,
            tenant_id=request.tenant_id,
            target_ci=request.target_ci,
            runbook_id=runbook.runbook_id,
            adapter_name=self.adapter.name,
            dry_run=request.dry_run,
            policy_receipt=receipt,
            execution_result=exec_res,
            verification_result=ver_res,
            auto_escalated=auto_escalated,
            escalation_reason=escalation_reason,
        )
        await self.audit_store.record(audit)
        return audit
