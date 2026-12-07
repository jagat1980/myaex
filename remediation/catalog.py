"""Pre-approved Runbook Catalog with strict Pydantic parameter allowlists.

Blocks prompt-injection attempts by rejecting any unlisted runbook ID,
unlisted service/path, or shell metacharacters at validation time.
"""

import re
from typing import Any
from pydantic import BaseModel, Field, field_validator

from remediation.models import RunbookDefinition
from risk.models import ActionRiskClass

SHELL_METACHAR_RE = re.compile(r"[;&|`$<>()\{\}\[\]\\\n\r]")

ALLOWED_SERVICES = frozenset({"wuauserv", "Spooler", "W3SVC"})
ALLOWED_TEMP_PATHS = frozenset(
    {
        r"C:\Windows\Temp",
        r"C:\Temp\aex-cache",
        "/tmp/aex-cache",
    }
)


class RB3001Params(BaseModel):
    """Strict parameters for RB-3001 (Safe Temp/Cache Cleanup)."""

    target_path: str = Field(default=r"C:\Temp\aex-cache")
    older_than_days: int = Field(default=14, ge=7, le=90)

    @field_validator("target_path")
    @classmethod
    def validate_allowed_path(cls, value: str) -> str:
        if value not in ALLOWED_TEMP_PATHS:
            raise ValueError(
                f"Path '{value}' is not in allowlisted temp paths: {sorted(ALLOWED_TEMP_PATHS)}"
            )
        return value


class RB3002Params(BaseModel):
    """Strict parameters for RB-3002 (Allowlisted Service Restart)."""

    service_name: str = Field(default="wuauserv")

    @field_validator("service_name")
    @classmethod
    def validate_allowed_service(cls, value: str) -> str:
        cleaned = value.strip()
        if SHELL_METACHAR_RE.search(cleaned):
            raise ValueError("Rejected service_name containing shell metacharacters.")
        if cleaned not in ALLOWED_SERVICES:
            raise ValueError(
                f"Service '{cleaned}' is not in allowlisted services: {sorted(ALLOWED_SERVICES)}"
            )
        return cleaned


RUNBOOK_CATALOG: dict[str, RunbookDefinition] = {
    "RB-3001": RunbookDefinition(
        runbook_id="RB-3001",
        title="Safe OS Temp/Cache Cleanup (Allowlisted Paths Only)",
        risk_class=ActionRiskClass.LOW_RISK,
        supported_os=["windows", "linux"],
        awx_job_template_id=101,
        bigfix_fixlet_id=3001,
    ),
    "RB-3002": RunbookDefinition(
        runbook_id="RB-3002",
        title="Restart Allowlisted Service with Pre/Post Health Verification",
        risk_class=ActionRiskClass.LOW_RISK,
        supported_os=["windows", "linux"],
        awx_job_template_id=102,
        bigfix_fixlet_id=3002,
    ),
}


def validate_runbook_request(
    runbook_id: str,
    parameters: dict[str, Any],
) -> tuple[RunbookDefinition, dict[str, Any]]:
    """Validate runbook ID and parameters against the static signed catalog.

    Raises ValueError on any unknown runbook or disallowed/injected parameter.
    """
    rb_key = runbook_id.strip().upper()
    if rb_key not in RUNBOOK_CATALOG:
        raise ValueError(
            f"Runbook '{runbook_id}' is not registered in the signed Runbook Catalog "
            f"(allowed: {sorted(RUNBOOK_CATALOG.keys())})."
        )

    defn = RUNBOOK_CATALOG[rb_key]
    if rb_key == "RB-3001":
        validated = RB3001Params.model_validate(parameters).model_dump()
    elif rb_key == "RB-3002":
        validated = RB3002Params.model_validate(parameters).model_dump()
        # Elevate W3SVC web publishing service restarts to MEDIUM_RISK dynamically
        if validated["service_name"] == "W3SVC":
            defn = defn.model_copy(update={"risk_class": ActionRiskClass.MEDIUM_RISK})
    else:
        raise ValueError(f"No parameter validator registered for '{rb_key}'.")

    return defn, validated
