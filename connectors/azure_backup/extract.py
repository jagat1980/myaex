"""Normalization logic for Azure Backup protected items and RPO compliance."""

from datetime import datetime, timezone
from typing import Any

from connectors.azure_backup.models import AzureBackupProtectedVM
from connectors.common.models import NormalisedRecord, NormalisedRelation


def compute_restore_point_age_hours(
    timestamp_iso: str | None,
    now: datetime | None = None,
) -> float | None:
    """Return elapsed hours since the latest recovery point timestamp (UTC)."""
    if not timestamp_iso:
        return None
    ref_now = now or datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    cleaned = timestamp_iso.strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(cleaned)
    except ValueError:
        # Handle fractional seconds > 6 digits from Azure ARM timestamps
        if "." in cleaned and "+" in cleaned:
            head, tz = cleaned.split("+", 1)
            sec, frac = head.split(".", 1)
            dt = datetime.fromisoformat(f"{sec}.{frac[:6]}+{tz}")
        else:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return max(0.0, round((ref_now - dt).total_seconds() / 3600.0, 2))


def map_protected_vm_to_record(
    item: AzureBackupProtectedVM,
    tenant_id: str = "t1",
    rpo_hours: float = 24.0,
    observed_at: datetime | None = None,
) -> tuple[NormalisedRecord, dict[str, Any]]:
    """Map an AzureBackupProtectedVM into a NormalisedRecord(kind='BackupJob') and raw payload."""
    obs = observed_at or datetime.now(timezone.utc)
    age_hours = compute_restore_point_age_hours(item.latest_recovery_point, now=obs)
    within_rpo = age_hours is not None and age_hours <= rpo_hours
    status_ok = (item.last_backup_status or "").lower() in ("completed", "succeeded") and (
        (item.protection_status or "").lower() in ("healthy", "protected", "")
    )
    backup_healthy = bool(status_ok and within_rpo)

    job_name = f"AzureBackup:{item.vault_name}:{item.policy_name or 'DefaultPolicy'}"
    relations: list[NormalisedRelation] = []
    if item.virtual_machine_id or item.friendly_name:
        relations.append(
            NormalisedRelation(
                type="PROTECTED_BY",
                target_source_system="azure",
                target_source_id=item.virtual_machine_id or item.friendly_name,
                target_kind="VM",
                attributes={"friendly_name": item.friendly_name},
            )
        )

    record = NormalisedRecord(
        tenant_id=tenant_id,
        source_system="azure_backup",
        source_id=item.item_id or f"{item.vault_name}:{item.item_name}",
        kind="BackupJob",
        name=job_name,
        cloud_id=item.virtual_machine_id,
        attributes={
            "vault_name": item.vault_name,
            "vault_resource_group": item.vault_resource_group,
            "target_vm_name": item.friendly_name,
            "target_vm_id": item.virtual_machine_id,
            "policy_name": item.policy_name,
            "protection_status": item.protection_status,
            "last_backup_status": item.last_backup_status,
            "last_backup_time": item.last_backup_time,
            "latest_recovery_point": item.latest_recovery_point,
            "restore_point_age_hours": age_hours,
            "within_rpo": within_rpo,
            "backup_healthy": backup_healthy,
        },
        relations=relations,
        observed_at=obs,
    )
    return record, item.model_dump()
