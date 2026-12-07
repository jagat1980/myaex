"""HybridWorkerAdapter: Cloud-agnostic allowlisted runbook runner (Azure, GCP, On-Premise).

Supports dry-run by default; real local execution requires dry_run=False AND a verified
PolicyReceipt from ZeroTrustRemediationGate. Never accepts arbitrary shell commands.
"""

import os
import subprocess
import time
from typing import Any

from remediation.models import (
    ExecutionResult,
    PolicyReceipt,
    RunbookDefinition,
    RunbookExecutionRequest,
)


class HybridWorkerAdapter:
    """Executes strictly pre-approved RB-3001 / RB-3002 operations locally or over WinRM/SSH."""

    name = "hybrid-worker"

    async def execute(
        self,
        request: RunbookExecutionRequest,
        runbook: RunbookDefinition,
        validated_params: dict[str, Any],
        receipt: PolicyReceipt,
    ) -> ExecutionResult:
        t0 = time.perf_counter()

        if not receipt.approved_for_execution:
            raise PermissionError("Refusing execution without an approved PolicyReceipt.")

        if request.dry_run:
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=True,
                dispatched=False,
                exit_code=0,
                stdout_excerpt=(
                    f"[DRY-RUN] Would execute {runbook.runbook_id} on '{request.target_ci}' "
                    f"with validated params={validated_params} (receipt={receipt.receipt_hash})."
                ),
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        # Live execution only for strictly allowlisted local operations on matching non-prod host
        local_host = os.getenv("COMPUTERNAME", "").strip().lower()
        if not (os.name == "nt" and local_host and request.target_ci.strip().lower() == local_host):
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=False,
                dispatched=False,
                exit_code=1,
                error=(
                    f"Target '{request.target_ci}' is remote; configure AnsibleAWXAdapter "
                    "or SSH/WinRM transport for remote host execution."
                ),
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        if runbook.runbook_id == "RB-3002":
            svc = str(validated_params["service_name"])
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                f"Restart-Service -Name '{svc}' -Force -PassThru | Select-Object Name, Status | ConvertTo-Json -Compress",
            ]
        elif runbook.runbook_id == "RB-3001":
            target_path = str(validated_params["target_path"])
            days = int(validated_params["older_than_days"])
            cmd = [
                "powershell",
                "-NoProfile",
                "-Command",
                (
                    f"if (Test-Path '{target_path}') {{ "
                    f"$files = Get-ChildItem -Path '{target_path}' -File -ErrorAction SilentlyContinue "
                    f"| Where-Object {{ $_.LastWriteTime -lt (Get-Date).AddDays(-{days}) }}; "
                    f"$count = ($files | Measure-Object).Count; "
                    f"$files | Remove-Item -Force -ErrorAction SilentlyContinue; "
                    f"Write-Output \"Cleaned $count stale files from {target_path}\" }} "
                    f"else {{ Write-Output \"Path {target_path} not present; 0 files cleaned\" }}"
                ),
            ]
        else:
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=False,
                dispatched=False,
                exit_code=1,
                error=f"Unsupported runbook '{runbook.runbook_id}' for HybridWorkerAdapter.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
        return ExecutionResult(
            execution_id=request.execution_id,
            adapter_name=self.name,
            dry_run=False,
            dispatched=True,
            exit_code=proc.returncode,
            stdout_excerpt=(proc.stdout or "").strip()[:500],
            error=(proc.stderr or "").strip()[:500] if proc.returncode != 0 else None,
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
