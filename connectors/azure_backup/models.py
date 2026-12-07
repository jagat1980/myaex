"""Pydantic v2 models for Azure Recovery Services Vault and Backup Protected Items."""

from pydantic import BaseModel


class AzureRecoveryVault(BaseModel):
    """Azure Recovery Services Vault metadata."""

    id: str
    name: str
    resource_group: str
    location: str


class AzureBackupProtectedVM(BaseModel):
    """Normalized Azure Backup protected VM telemetry."""

    vault_name: str
    vault_resource_group: str
    item_id: str
    item_name: str
    friendly_name: str
    virtual_machine_id: str | None = None
    policy_name: str | None = None
    protection_status: str | None = None
    last_backup_status: str | None = None
    last_backup_time: str | None = None
    latest_recovery_point: str | None = None
