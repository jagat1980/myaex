"""Protocol contract for all cloud-agnostic remediation execution adapters."""

from typing import Any, Protocol

from remediation.models import (
    ExecutionResult,
    PolicyReceipt,
    RunbookDefinition,
    RunbookExecutionRequest,
)


class RemediationAdapter(Protocol):
    """Unified execution interface across HybridWorker, Ansible AWX, and optional BigFix."""

    name: str

    async def execute(
        self,
        request: RunbookExecutionRequest,
        runbook: RunbookDefinition,
        validated_params: dict[str, Any],
        receipt: PolicyReceipt,
    ) -> ExecutionResult:
        """Dispatch (or dry-run) an authorized runbook execution."""
        ...
