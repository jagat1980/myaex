"""Azure Backup (Recovery Services Vault) read-only connector entrypoint."""

import asyncio
from datetime import datetime, timezone
import logging
import os
import sys

from connectors.azure_backup.client import AzureBackupReadOnlyClient
from connectors.azure_backup.extract import map_protected_vm_to_record
from connectors.common.db import (
    create_db_pool,
    finish_ingest_run,
    start_ingest_run,
    upsert_raw_record,
)
from connectors.common.models import IngestRunResult
from connectors.common.watermark import format_iso_watermark
from observability.otel import flush_telemetry, get_tracer, init_telemetry

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("connector.azure_backup")


async def run_azure_backup_sync() -> IngestRunResult:
    """Discover Recovery Services Vaults and ingest protected VM backup states."""
    tenant_id = os.getenv("TENANT_ID", "t1")
    subscription_id = os.getenv(
        "AZURE_SUBSCRIPTION_ID", "d78af5f4-5d2d-4141-a725-2088437da0ca"
    )
    rpo_hours = float(os.getenv("BACKUP_RPO_HOURS", "24.0"))

    pool = await create_db_pool()
    started_at = datetime.now(timezone.utc)
    result = IngestRunResult(
        tenant_id=tenant_id,
        source_system="azure_backup",
        started_at=started_at,
        status="RUNNING",
    )

    async with pool.acquire() as conn:
        run_id = await start_ingest_run(conn, tenant_id, "azure_backup")
        logger.info(
            "Started Azure Backup ingestion run %s for subscription %s",
            run_id,
            subscription_id,
        )

        try:
            async with AzureBackupReadOnlyClient(subscription_id=subscription_id) as client:
                vaults = await client.list_vaults()
                logger.info("Discovered %d Recovery Services Vault(s)", len(vaults))

                for vault in vaults:
                    items = await client.list_protected_items(vault)
                    logger.info(
                        "Vault '%s' (%s): %d protected item(s)",
                        vault.name,
                        vault.resource_group,
                        len(items),
                    )
                    for item in items:
                        result.records_read += 1
                        rec, raw_payload = map_protected_vm_to_record(
                            item=item,
                            tenant_id=tenant_id,
                            rpo_hours=rpo_hours,
                            observed_at=started_at,
                        )
                        is_new = await upsert_raw_record(
                            conn=conn,
                            tenant_id=tenant_id,
                            source_system="azure_backup",
                            source_id=rec.source_id,
                            kind=rec.kind,
                            payload=raw_payload,
                            observed_at=started_at,
                        )
                        if is_new:
                            result.records_new += 1

            result.watermark = format_iso_watermark(started_at)
            result.status = "SUCCESS"
        except Exception as exc:
            result.status = "FAILED"
            result.errors += 1
            logger.exception("Azure Backup ingestion failed: %s", exc)
        finally:
            await finish_ingest_run(conn, run_id, result)

    await pool.close()
    return result


def main() -> None:
    init_telemetry("connector-azure-backup")
    try:
        with get_tracer("connector-azure-backup").start_as_current_span(
            "connector.sync.azure_backup"
        ):
            res = asyncio.run(run_azure_backup_sync())
    finally:
        flush_telemetry()
    if res.status != "SUCCESS":
        sys.exit(1)


if __name__ == "__main__":
    main()
