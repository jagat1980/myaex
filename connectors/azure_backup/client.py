"""Read-only Azure Backup (Recovery Services Vault) ARM REST API client.

Hard Safety Rule 3: Strictly GET-only; any non-GET HTTP method raises PermissionError.
"""

import asyncio
import logging
from typing import Any
import httpx

from connectors.azure_backup.models import AzureBackupProtectedVM, AzureRecoveryVault

logger = logging.getLogger("connector.azure_backup.client")

ARM_BASE_URL = "https://management.azure.com"
RSV_API_VERSION = "2023-06-01"


class AzureBackupReadOnlyClient:
    """Async GET-only client for discovering Azure Recovery Services Vaults & VM backups."""

    def __init__(
        self,
        subscription_id: str,
        bearer_token: str | None = None,
        timeout_seconds: float = 30.0,
        max_retries: int = 3,
    ) -> None:
        self.subscription_id = subscription_id
        self._bearer_token = bearer_token
        self.timeout_seconds = timeout_seconds
        self.max_retries = max_retries
        self._client: httpx.AsyncClient | None = None

    def _resolve_arm_token(self) -> str:
        if self._bearer_token:
            return self._bearer_token
        from azure.identity import (
            AzureCliCredential,
            ChainedTokenCredential,
            DefaultAzureCredential,
        )

        credential = ChainedTokenCredential(
            AzureCliCredential(process_timeout=90),
            DefaultAzureCredential(),
        )
        self._bearer_token = credential.get_token("https://management.azure.com/.default").token
        return self._bearer_token

    async def __aenter__(self) -> "AzureBackupReadOnlyClient":
        token = self._resolve_arm_token()
        self._client = httpx.AsyncClient(
            base_url=ARM_BASE_URL,
            headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
            timeout=self.timeout_seconds,
        )
        return self

    async def __aexit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _request(self, method: str, url: str) -> dict[str, Any]:
        """Execute a strictly GET-only ARM request with exponential backoff on 429/5xx."""
        if method.upper() != "GET":
            raise PermissionError(
                f"Hard Safety Rule 3 violation: Azure Backup connector is strictly read-only "
                f"(attempted {method.upper()})."
            )
        if self._client is None:
            raise RuntimeError("AzureBackupReadOnlyClient must be used as an async context manager.")

        for attempt in range(self.max_retries + 1):
            resp = await self._client.get(url)
            if resp.status_code in (429, 500, 502, 503, 504) and attempt < self.max_retries:
                await asyncio.sleep(float(2**attempt))
                continue
            resp.raise_for_status()
            return dict(resp.json())

        raise RuntimeError(f"ARM GET {url} exhausted retries.")

    async def list_vaults(self) -> list[AzureRecoveryVault]:
        """List all Azure Recovery Services Vaults in the subscription."""
        path = (
            f"/subscriptions/{self.subscription_id}"
            f"/providers/Microsoft.RecoveryServices/vaults?api-version={RSV_API_VERSION}"
        )
        data = await self._request("GET", path)
        vaults: list[AzureRecoveryVault] = []
        for raw in data.get("value") or []:
            arm_id = str(raw.get("id", ""))
            parts = arm_id.split("/")
            rg = parts[4] if len(parts) > 4 else ""
            vaults.append(
                AzureRecoveryVault(
                    id=arm_id,
                    name=str(raw.get("name", "")),
                    resource_group=rg,
                    location=str(raw.get("location", "")),
                )
            )
        return vaults

    async def list_protected_items(self, vault: AzureRecoveryVault) -> list[AzureBackupProtectedVM]:
        """List all backup protected items inside a Recovery Services Vault."""
        path = (
            f"/subscriptions/{self.subscription_id}/resourceGroups/{vault.resource_group}"
            f"/providers/Microsoft.RecoveryServices/vaults/{vault.name}"
            f"/backupProtectedItems?api-version={RSV_API_VERSION}"
        )
        data = await self._request("GET", path)
        items: list[AzureBackupProtectedVM] = []
        for raw in data.get("value") or []:
            props = raw.get("properties") or {}
            items.append(
                AzureBackupProtectedVM(
                    vault_name=vault.name,
                    vault_resource_group=vault.resource_group,
                    item_id=str(raw.get("id", "")),
                    item_name=str(raw.get("name", "")),
                    friendly_name=str(props.get("friendlyName") or raw.get("name") or ""),
                    virtual_machine_id=props.get("virtualMachineId"),
                    policy_name=props.get("policyName"),
                    protection_status=props.get("protectionStatus"),
                    last_backup_status=props.get("lastBackupStatus"),
                    last_backup_time=props.get("lastBackupTime"),
                    latest_recovery_point=props.get("lastRecoveryPoint")
                    or props.get("lastBackupTime"),
                )
            )
        return items
