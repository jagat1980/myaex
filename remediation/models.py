"""Pydantic v2 models for the Zero-Trust multi-cloud remediation layer."""

from datetime import datetime, timezone
from typing import Any, Literal
import uuid
from pydantic import BaseModel, Field

from risk.models import ActionRiskClass, AutonomyTier


class PolicyBlockedError(PermissionError):
    """Raised when the Zero-Trust server-side Policy Gate blocks a runbook execution."""

    def __init__(self, message: str, tier: AutonomyTier, reasons: list[str]) -> None:
        super().__init__(message)
        self.tier = tier
        self.reasons = reasons


class RunbookDefinition(BaseModel):
    """Pre-approved, version-controlled runbook specification."""

    runbook_id: str
    title: str
    risk_class: ActionRiskClass
    supported_os: list[Literal["windows", "linux"]]
    awx_job_template_id: int | None = None
    bigfix_fixlet_id: int | None = None
    allowed_params_schema: dict[str, Any] = Field(default_factory=dict)


class RunbookExecutionRequest(BaseModel):
    """Typed request submitted by an agent or orchestrator (never accepts raw shell)."""

    execution_id: str = Field(default_factory=lambda: str(uuid.uuid4()))
    alert_id: str
    tenant_id: str = "t1"
    target_ci: str
    runbook_id: str
    parameters: dict[str, Any] = Field(default_factory=dict)
    human_approval_id: str | None = None
    dry_run: bool = True


class PolicyReceipt(BaseModel):
    """Server-side deterministic policy verdict and HMAC-like digest."""

    execution_id: str
    target_ci: str
    runbook_id: str
    action_risk: ActionRiskClass
    autonomy_tier: AutonomyTier
    approved_for_execution: bool
    anti_flapping_triggered: bool = False
    reasons: list[str] = Field(default_factory=list)
    assignment_group: str | None = None
    escalation_channel: str | None = None
    permitted_executor: str | None = None
    receipt_hash: str
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class ExecutionResult(BaseModel):
    """Outcome of dispatching a pre-approved runbook through a multi-cloud adapter."""

    execution_id: str
    adapter_name: str
    dry_run: bool
    dispatched: bool
    exit_code: int = 0
    external_job_id: str | None = None
    stdout_excerpt: str = ""
    error: str | None = None
    duration_ms: float = 0.0


class VerificationResult(BaseModel):
    """Result of live post-fix health verification checks."""

    passed: bool
    checks_run: list[dict[str, Any]] = Field(default_factory=list)
    summary: str


class RemediationAuditRecord(BaseModel):
    """Immutable closed-loop audit event written to JSONL / PostgreSQL / Neo4j."""

    execution_id: str
    alert_id: str
    tenant_id: str
    target_ci: str
    runbook_id: str
    adapter_name: str
    dry_run: bool
    policy_receipt: PolicyReceipt
    execution_result: ExecutionResult | None = None
    verification_result: VerificationResult | None = None
    auto_escalated: bool = False
    escalation_reason: str | None = None
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
