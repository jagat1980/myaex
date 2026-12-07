"""Unit tests for read-only Azure Backup connector using recorded Recovery Services Vault fixtures."""

from datetime import datetime, timezone
import pytest

from connectors.azure_backup.client import AzureBackupReadOnlyClient
from connectors.azure_backup.extract import (
    compute_restore_point_age_hours,
    map_protected_vm_to_record,
)
from connectors.azure_backup.models import AzureBackupProtectedVM

FIXTURE_NOW = datetime(2026, 12, 7, 14, 0, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_azure_backup_client_blocks_non_get_methods() -> None:
    async with AzureBackupReadOnlyClient(
        subscription_id="d78af5f4-5d2d-4141-a725-2088437da0ca",
        bearer_token="dummy-test-token",
    ) as client:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with pytest.raises(PermissionError, match="Hard Safety Rule 3"):
                await client._request(method, "/subscriptions/sub/providers/Microsoft.RecoveryServices/vaults")


def test_unhealthy_stale_vault_item_fixture() -> None:
    """Recorded OricaBakTest / testdemovm fixture must evaluate unhealthy and outside RPO."""
    item = AzureBackupProtectedVM(
        vault_name="OricaBakTest",
        vault_resource_group="testdemorg",
        item_id="/subscriptions/d78af5f4/resourceGroups/testdemorg/providers/Microsoft.RecoveryServices/vaults/OricaBakTest/backupFabrics/Azure/protectionContainers/iaasvmcontainerv2/protectedItems/testdemovm",
        item_name="VM;iaasvmcontainerv2;testdemorg;testdemovm",
        friendly_name="testdemovm",
        virtual_machine_id="/subscriptions/d78af5f4/resourceGroups/testdemorg/providers/Microsoft.Compute/virtualMachines/testdemovm",
        policy_name="DefaultPolicy",
        protection_status="Unhealthy",
        last_backup_status="Failed",
        last_backup_time="2018-11-30T13:23:04.5934576Z",
        latest_recovery_point="2018-11-30T13:23:04.5934576Z",
    )
    rec, _ = map_protected_vm_to_record(item, rpo_hours=24.0, observed_at=FIXTURE_NOW)
    assert rec.kind == "BackupJob"
    assert rec.attributes["backup_healthy"] is False
    assert rec.attributes["within_rpo"] is False
    assert rec.attributes["restore_point_age_hours"] > 24.0


def test_healthy_within_rpo_vault_item() -> None:
    item = AzureBackupProtectedVM(
        vault_name="OricaBakTest",
        vault_resource_group="testdemorg",
        item_id="item-mypcpoc",
        item_name="VM;iaasvmcontainerv2;asmrg;mypcpoc",
        friendly_name="mypcpoc",
        virtual_machine_id="/subscriptions/d78af5f4/resourceGroups/asmrg/providers/Microsoft.Compute/virtualMachines/mypcpoc",
        policy_name="DailyVMBackup",
        protection_status="Healthy",
        last_backup_status="Completed",
        last_backup_time="2026-12-07T10:00:00Z",
        latest_recovery_point="2026-12-07T10:00:00Z",
    )
    rec, _ = map_protected_vm_to_record(item, rpo_hours=24.0, observed_at=FIXTURE_NOW)
    assert rec.attributes["backup_healthy"] is True
    assert rec.attributes["within_rpo"] is True
    assert rec.attributes["restore_point_age_hours"] == 4.0
    assert compute_restore_point_age_hours("2026-12-07T10:00:00Z", now=FIXTURE_NOW) == 4.0
