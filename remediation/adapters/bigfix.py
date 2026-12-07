"""Optional Wave-2 HCL BigFix Adapter (kept optional until real BigFix server is connected)."""

import json
import time
from typing import Any

from remediation.models import (
    ExecutionResult,
    PolicyReceipt,
    RunbookDefinition,
    RunbookExecutionRequest,
)


class BigFixAdapter:
    """Optional HCL BigFix Fixlet adapter implementing RemediationAdapter."""

    name = "bigfix"

    def __init__(self, rest_url: str = "") -> None:
        self.rest_url = rest_url.strip().rstrip("/")

    async def execute(
        self,
        request: RunbookExecutionRequest,
        runbook: RunbookDefinition,
        validated_params: dict[str, Any],
        receipt: PolicyReceipt,
    ) -> ExecutionResult:
        t0 = time.perf_counter()
        if not receipt.approved_for_execution:
            raise PermissionError("Refusing BigFix dispatch without an approved PolicyReceipt.")

        payload = {
            "fixlet_id": runbook.bigfix_fixlet_id,
            "target_computer": request.target_ci,
            "parameters": validated_params,
            "policy_receipt": receipt.receipt_hash,
        }
        if request.dry_run:
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=True,
                dispatched=False,
                exit_code=0,
                stdout_excerpt=f"[DRY-RUN] BigFix Fixlet payload={json.dumps(payload, sort_keys=True)}",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        return ExecutionResult(
            execution_id=request.execution_id,
            adapter_name=self.name,
            dry_run=False,
            dispatched=False,
            exit_code=1,
            error="BigFixAdapter live execution is optional (Wave 2); configure real BigFix REST server.",
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
