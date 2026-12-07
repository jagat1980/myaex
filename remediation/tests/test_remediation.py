"""Unit tests for the Zero-Trust multi-cloud remediation layer."""

from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch
import httpx
import pytest

from evals.agentic_ops.tests.test_agentic_ops import MockMCPProvider
from remediation.adapters.ansible_awx import AnsibleAWXAdapter
from remediation.adapters.hybrid_worker import HybridWorkerAdapter
from remediation.audit import RemediationAuditStore
from remediation.catalog import validate_runbook_request
from remediation.executor import RemediationRunner
from remediation.gate import ZeroTrustRemediationGate
from remediation.models import (
    PolicyBlockedError,
    RunbookExecutionRequest,
    VerificationResult,
)
from risk.models import AutonomyTier


def test_catalog_rejects_prompt_injection_and_unlisted_runbooks() -> None:
    # Unlisted runbook ID rejected
    with pytest.raises(ValueError, match="not registered in the signed Runbook Catalog"):
        validate_runbook_request("RB-9999-DROP-ALL", {})

    # Shell metacharacter injection in service_name rejected
    with pytest.raises(ValueError, match="shell metacharacters"):
        validate_runbook_request("RB-3002", {"service_name": "wuauserv; format C:"})

    # Unlisted sensitive Windows service rejected
    with pytest.raises(ValueError, match="not in allowlisted services"):
        validate_runbook_request("RB-3002", {"service_name": "lsass"})

    # Unlisted disk path rejected
    with pytest.raises(ValueError, match="not in allowlisted temp paths"):
        validate_runbook_request("RB-3001", {"target_path": r"C:\Windows\System32"})

    # Valid allowlisted RB-3002 passes
    defn, params = validate_runbook_request("RB-3002", {"service_name": "wuauserv"})
    assert defn.runbook_id == "RB-3002"
    assert params["service_name"] == "wuauserv"


@pytest.mark.asyncio
async def test_zero_trust_gate_blocks_tier1_even_if_caller_requests_low_risk() -> None:
    gate = ZeroTrustRemediationGate(mcp_provider=MockMCPProvider())
    req = RunbookExecutionRequest(
        alert_id="az-alert-tier1",
        target_ci="win-app-prod-01",
        runbook_id="RB-3002",
        parameters={"service_name": "wuauserv"},
        dry_run=True,
    )
    with pytest.raises(PolicyBlockedError) as exc_info:
        await gate.authorize(req)
    assert exc_info.value.tier == AutonomyTier.L0


@pytest.mark.asyncio
async def test_zero_trust_gate_requires_human_approval_id_for_l1() -> None:
    gate = ZeroTrustRemediationGate(mcp_provider=MockMCPProvider())
    req_unapproved = RunbookExecutionRequest(
        alert_id="az-alert-stale",
        target_ci="win-web-iis-01",
        runbook_id="RB-3002",
        parameters={"service_name": "W3SVC"},
        dry_run=True,
    )
    with pytest.raises(PolicyBlockedError) as exc_info:
        await gate.authorize(req_unapproved)
    assert exc_info.value.tier == AutonomyTier.L1

    # Supplying signed human_approval_id unlocks L1
    req_approved = req_unapproved.model_copy(update={"human_approval_id": "CHG-APR-7781"})
    defn, params, receipt = await gate.authorize(req_approved)
    assert receipt.approved_for_execution is True
    assert receipt.autonomy_tier == AutonomyTier.L1
    assert params["service_name"] == "W3SVC"


@pytest.mark.asyncio
async def test_runner_l2_hybrid_worker_dry_run_writes_jsonl_audit(tmp_path: Path) -> None:
    jsonl = tmp_path / "remediation_audit.jsonl"
    runner = RemediationRunner(
        gate=ZeroTrustRemediationGate(mcp_provider=MockMCPProvider()),
        adapter=HybridWorkerAdapter(),
        audit_store=RemediationAuditStore(jsonl_path=jsonl),
    )
    req = RunbookExecutionRequest(
        alert_id="az-live-001",
        target_ci="mypcpoc",
        runbook_id="RB-3002",
        parameters={"service_name": "wuauserv"},
        dry_run=True,
    )
    audit = await runner.execute_request(req)
    assert audit.policy_receipt.autonomy_tier == AutonomyTier.L2
    assert audit.auto_escalated is False
    assert audit.execution_result is not None
    assert "[DRY-RUN]" in audit.execution_result.stdout_excerpt
    assert jsonl.exists()
    assert "az-live-001" in jsonl.read_text(encoding="utf-8")


@pytest.mark.asyncio
async def test_runner_auto_escalates_when_post_fix_verification_fails(tmp_path: Path) -> None:
    async def failing_verifier(
        rb: str, ci: str, params: dict[str, Any], dry_run: bool
    ) -> VerificationResult:
        return VerificationResult(passed=False, checks_run=[], summary="wuauserv still stopped")

    runner = RemediationRunner(
        gate=ZeroTrustRemediationGate(mcp_provider=MockMCPProvider()),
        adapter=HybridWorkerAdapter(),
        audit_store=RemediationAuditStore(jsonl_path=tmp_path / "audit.jsonl"),
        verifier=failing_verifier,
    )
    req = RunbookExecutionRequest(
        alert_id="az-live-002",
        target_ci="mypcpoc",
        runbook_id="RB-3002",
        parameters={"service_name": "wuauserv"},
        dry_run=True,
    )
    audit = await runner.execute_request(req)
    assert audit.auto_escalated is True
    assert audit.escalation_reason is not None
    assert "Post-fix verification failed" in audit.escalation_reason


@pytest.mark.asyncio
async def test_ansible_awx_adapter_dispatches_job_template() -> None:
    gate = ZeroTrustRemediationGate(mcp_provider=MockMCPProvider())
    req = RunbookExecutionRequest(
        alert_id="az-awx-01",
        target_ci="mypcpoc",
        runbook_id="RB-3002",
        parameters={"service_name": "wuauserv"},
        dry_run=False,
    )
    runbook, params, receipt = await gate.authorize(req)
    adapter = AnsibleAWXAdapter(base_url="https://awx.internal", api_token="awx-test-tok")

    fake_resp = MagicMock(spec=httpx.Response)
    fake_resp.status_code = 201
    fake_resp.json.return_value = {"job": 9042}
    fake_resp.raise_for_status.return_value = None

    with patch("httpx.AsyncClient.post", new_callable=AsyncMock, return_value=fake_resp) as m:
        res = await adapter.execute(req, runbook, params, receipt)
        assert res.dispatched is True
        assert res.external_job_id == "9042"
        called_args = m.call_args
        assert "/api/v2/job_templates/102/launch/" in called_args.args[0]
        assert called_args.kwargs["json"]["limit"] == "mypcpoc"
