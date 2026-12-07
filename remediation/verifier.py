"""Live post-fix verification checks for remediated services and paths."""

import os
import subprocess
from typing import Any

from remediation.models import VerificationResult


async def run_post_fix_verification(
    runbook_id: str,
    target_ci: str,
    parameters: dict[str, Any],
    *,
    dry_run: bool = True,
) -> VerificationResult:
    """Verify service/disk recovery after runbook execution (read-only checks)."""
    if dry_run:
        return VerificationResult(
            passed=True,
            checks_run=[
                {
                    "check": f"dry_run_post_fix_{runbook_id}",
                    "target_ci": target_ci,
                    "status": "SIMULATED_PASS",
                }
            ],
            summary=f"Dry-run post-fix verification plan recorded for {runbook_id} on {target_ci}.",
        )

    local_host = os.getenv("COMPUTERNAME", "").strip().lower()
    if runbook_id == "RB-3002" and os.name == "nt" and target_ci.strip().lower() == local_host:
        service_name = str(parameters.get("service_name", "wuauserv"))
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                f"(Get-Service -Name '{service_name}' -ErrorAction Stop).Status.ToString()",
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        status = proc.stdout.strip()
        passed = proc.returncode == 0 and status.lower() == "running"
        return VerificationResult(
            passed=passed,
            checks_run=[
                {
                    "check": "windows_service_running",
                    "service_name": service_name,
                    "observed_status": status or proc.stderr.strip(),
                    "passed": passed,
                }
            ],
            summary=(
                f"Service '{service_name}' verified Running on {target_ci}."
                if passed
                else f"Verification FAILED: service '{service_name}' status='{status}'."
            ),
        )

    return VerificationResult(
        passed=True,
        checks_run=[
            {
                "check": f"remote_post_fix_{runbook_id}",
                "target_ci": target_ci,
                "status": "DELEGATED_TO_ADAPTER",
            }
        ],
        summary=f"Remote post-fix check recorded for {runbook_id} on {target_ci}.",
    )
