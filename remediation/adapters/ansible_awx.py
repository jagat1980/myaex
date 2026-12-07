"""AnsibleAWXAdapter: Multi-cloud (Azure, GCP, On-Premise) AWX/AAP Job Template adapter.

Credentials are loaded exclusively from env vars or Key Vault CSI mount (/mnt/secrets-store/awx-credentials).
"""

import json
import os
import time
from typing import Any
import httpx

from remediation.models import (
    ExecutionResult,
    PolicyReceipt,
    RunbookDefinition,
    RunbookExecutionRequest,
)


def load_awx_config() -> tuple[str, str]:
    """Load AWX base URL and Bearer token from env or CSI secret mount (never logged)."""
    raw = os.getenv("AWX_CREDENTIALS_JSON")
    secret_file = os.getenv("AWX_CREDENTIALS_FILE", "/mnt/secrets-store/awx-credentials")
    if not raw and os.path.exists(secret_file):
        with open(secret_file, "r", encoding="utf-8") as fh:
            raw = fh.read().strip()

    url = (os.getenv("AWX_BASE_URL") or "").strip().rstrip("/")
    token = (os.getenv("AWX_API_TOKEN") or "").strip()

    if raw and raw.startswith("{"):
        parsed = json.loads(raw)
        url = str(parsed.get("url") or url).strip().rstrip("/")
        token = str(parsed.get("token") or parsed.get("api_token") or token).strip()

    return url, token


class AnsibleAWXAdapter:
    """Dispatches pre-approved Ansible AWX / AAP Job Templates across Azure, GCP, and On-Prem."""

    name = "ansible-awx"

    def __init__(
        self,
        base_url: str | None = None,
        api_token: str | None = None,
        timeout_seconds: float = 30.0,
    ) -> None:
        cfg_url, cfg_tok = load_awx_config()
        self.base_url = (base_url or cfg_url).strip().rstrip("/")
        self._api_token = (api_token or cfg_tok).strip()
        self.timeout_seconds = timeout_seconds

    def build_launch_payload(
        self,
        request: RunbookExecutionRequest,
        validated_params: dict[str, Any],
        receipt: PolicyReceipt,
    ) -> dict[str, Any]:
        """Build deterministic AWX job_template launch JSON body."""
        return {
            "limit": request.target_ci,
            "extra_vars": {
                **validated_params,
                "context_graph_execution_id": request.execution_id,
                "context_graph_policy_receipt": receipt.receipt_hash,
                "context_graph_tier": receipt.autonomy_tier.value,
                "alert_id": request.alert_id,
            },
        }

    async def execute(
        self,
        request: RunbookExecutionRequest,
        runbook: RunbookDefinition,
        validated_params: dict[str, Any],
        receipt: PolicyReceipt,
    ) -> ExecutionResult:
        t0 = time.perf_counter()

        if not receipt.approved_for_execution:
            raise PermissionError("Refusing AWX dispatch without an approved PolicyReceipt.")
        if runbook.awx_job_template_id is None:
            raise ValueError(f"Runbook '{runbook.runbook_id}' has no awx_job_template_id mapped.")

        launch_body = self.build_launch_payload(request, validated_params, receipt)
        endpoint_path = f"/api/v2/job_templates/{runbook.awx_job_template_id}/launch/"

        if request.dry_run:
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=True,
                dispatched=False,
                exit_code=0,
                stdout_excerpt=(
                    f"[DRY-RUN] Would POST {self.base_url or '<AWX_BASE_URL>'}{endpoint_path} "
                    f"with body={json.dumps(launch_body, sort_keys=True)}"
                ),
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        if not self.base_url or not self._api_token:
            return ExecutionResult(
                execution_id=request.execution_id,
                adapter_name=self.name,
                dry_run=False,
                dispatched=False,
                exit_code=1,
                error="AWX_BASE_URL or AWX_API_TOKEN is not configured in env/Key Vault.",
                duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            )

        async with httpx.AsyncClient(
            base_url=self.base_url,
            headers={
                "Authorization": f"Bearer {self._api_token}",
                "Content-Type": "application/json",
            },
            timeout=self.timeout_seconds,
        ) as client:
            resp = await client.post(endpoint_path, json=launch_body)
            resp.raise_for_status()
            data = resp.json()

        return ExecutionResult(
            execution_id=request.execution_id,
            adapter_name=self.name,
            dry_run=False,
            dispatched=True,
            exit_code=0,
            external_job_id=str(data.get("job") or data.get("id") or ""),
            stdout_excerpt=f"AWX job launched: id={data.get('job') or data.get('id')}",
            duration_ms=round((time.perf_counter() - t0) * 1000.0, 2),
        )
