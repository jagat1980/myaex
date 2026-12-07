"""Pydantic v2 models for ServiceNow Table API records."""

from typing import Any
from pydantic import BaseModel, Field


def extract_sn_value(raw: Any) -> str | None:
    """Extract string value from ServiceNow plain string or {'value': ..., 'display_value': ...}."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        val = raw.get("value") or raw.get("display_value")
        return str(val).strip() if val is not None and str(val).strip() else None
    text = str(raw).strip()
    return text if text else None


def extract_sn_display(raw: Any) -> str | None:
    """Extract display_value (falling back to value) from ServiceNow reference fields."""
    if raw is None:
        return None
    if isinstance(raw, dict):
        val = raw.get("display_value") or raw.get("value")
        return str(val).strip() if val is not None and str(val).strip() else None
    text = str(raw).strip()
    return text if text else None


class ServiceNowCredentials(BaseModel):
    """Parsed credentials loaded strictly from env var or Key Vault CSI mount."""

    url: str
    username: str
    password: str


class ServiceNowSyncSummary(BaseModel):
    """Per-table record counts captured during an ITSM ingestion cycle."""

    table_counts: dict[str, int] = Field(default_factory=dict)
    vectors_embedded: int = 0
