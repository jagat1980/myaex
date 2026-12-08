"""ServiceNow ITSM read-only connector entrypoint.

Pulls incremental updates from ServiceNow Table API, persists raw payloads into
PostgreSQL raw_records, embeds real incidents/RCAs/KB runbooks into pgvector using
Azure AI Foundry text-embedding-3-small, and records ingest_runs telemetry.
"""

import asyncio
from datetime import datetime, timezone
import logging
import os
import sys

from connectors.common.db import (
    create_db_pool,
    finish_ingest_run,
    start_ingest_run,
    upsert_raw_record,
)
from connectors.common.models import IngestRunResult
from connectors.common.watermark import format_iso_watermark
from connectors.itsm.client import ServiceNowReadOnlyClient, load_servicenow_credentials
from connectors.itsm.extract import (
    extract_assignment_group,
    extract_business_service,
    extract_change_request,
    extract_ci_relation,
    extract_incident_and_vector,
    extract_problem_or_kb_vector,
    extract_server_ci,
)
from observability.otel import flush_telemetry, get_tracer, init_telemetry
from risk.models import VectorDocument
from risk.vectors import VectorStore

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("connector.itsm")

DEFAULT_TABLES = [
    "cmdb_ci_server",
    "cmdb_ci_service",
    "cmdb_rel_ci",
    "sys_user_group",
    "change_request",
    "incident",
    "problem",
    "kb_knowledge",
]


async def run_itsm_sync(max_per_table: int = 200) -> IngestRunResult:
    """Execute one read-only ServiceNow ingestion cycle."""
    tenant_id = os.getenv("TENANT_ID", "t1")
    embed_enabled = os.getenv("AZURE_OPENAI_ENDPOINT", "").strip() != ""
    creds = load_servicenow_credentials()

    pool = await create_db_pool()
    started_at = datetime.now(timezone.utc)
    result = IngestRunResult(
        tenant_id=tenant_id,
        source_system="itsm",
        started_at=started_at,
        status="RUNNING",
    )

    async with pool.acquire() as conn:
        run_id = await start_ingest_run(conn, tenant_id, "itsm")
        logger.info("Started ServiceNow ITSM ingestion run %s against %s", run_id, creds.url)

        # Fetch last successful watermark if any
        wm_row = await conn.fetchrow(
            """
            SELECT watermark FROM ingest_runs
            WHERE tenant_id = $1 AND source_system = 'itsm' AND status = 'SUCCESS'
            ORDER BY finished_at DESC LIMIT 1;
            """,
            tenant_id,
        )
        watermark = str(wm_row["watermark"]) if (wm_row and wm_row["watermark"]) else None
        vector_docs: list[VectorDocument] = []

        try:
            async with ServiceNowReadOnlyClient(credentials=creds) as client:
                for table in DEFAULT_TABLES:
                    rows = await client.fetch_table(
                        table, watermark=watermark, max_records=max_per_table
                    )
                    logger.info("Fetched %d rows from ServiceNow table '%s'", len(rows), table)

                    for row in rows:
                        result.records_read += 1
                        source_id: str | None = None
                        kind = table

                        if table == "cmdb_ci_server":
                            rec = extract_server_ci(row, tenant_id, started_at)
                            if rec:
                                source_id, kind = rec.source_id, rec.kind
                        elif table == "cmdb_ci_service":
                            rec = extract_business_service(row, tenant_id, started_at)
                            if rec:
                                source_id, kind = rec.source_id, rec.kind
                        elif table == "sys_user_group":
                            rec = extract_assignment_group(row, tenant_id, started_at)
                            if rec:
                                source_id, kind = rec.source_id, rec.kind
                        elif table == "cmdb_rel_ci":
                            rel = extract_ci_relation(row)
                            if rel:
                                source_id, kind = f"rel:{rel['sys_id']}", "CIRelation"
                        elif table == "change_request":
                            rec = extract_change_request(row, tenant_id, started_at)
                            if rec:
                                source_id, kind = rec.source_id, rec.kind
                        elif table == "incident":
                            rec, vdoc = extract_incident_and_vector(row, tenant_id, started_at)
                            if rec:
                                source_id, kind = rec.source_id, rec.kind
                            if vdoc:
                                vector_docs.append(vdoc)
                        elif table == "problem":
                            vdoc = extract_problem_or_kb_vector(row, "rca", tenant_id)
                            if vdoc:
                                source_id, kind = f"problem:{vdoc.doc_id}", "RCA"
                                vector_docs.append(vdoc)
                        elif table == "kb_knowledge":
                            vdoc = extract_problem_or_kb_vector(row, "runbook", tenant_id)
                            if vdoc:
                                source_id, kind = f"kb:{vdoc.doc_id}", "Runbook"
                                vector_docs.append(vdoc)

                        if not source_id:
                            continue

                        envelope = {"table": table, "record": row}
                        is_new = await upsert_raw_record(
                            conn=conn,
                            tenant_id=tenant_id,
                            source_system="itsm",
                            source_id=source_id,
                            kind=kind,
                            payload=envelope,
                            observed_at=started_at,
                        )
                        if is_new:
                            result.records_new += 1

            # Sync real ITSM incidents/RCAs/KB articles into pgvector using text-embedding-3-small
            if embed_enabled and vector_docs:
                store = VectorStore(conn=conn)
                for doc in vector_docs:
                    await store.upsert_document(doc)
                logger.info("Embedded %d real ITSM documents into pgvector", len(vector_docs))

            result.watermark = format_iso_watermark(started_at)
            result.status = "SUCCESS"
        except Exception as exc:
            result.status = "FAILED"
            result.errors += 1
            logger.exception("ServiceNow ITSM ingestion failed: %s", exc)
        finally:
            await finish_ingest_run(conn, run_id, result)

    await pool.close()
    return result


def main() -> None:
    init_telemetry("connector-itsm")
    try:
        with get_tracer("connector-itsm").start_as_current_span("connector.sync.itsm"):
            res = asyncio.run(run_itsm_sync())
    finally:
        flush_telemetry()
    if res.status != "SUCCESS":
        sys.exit(1)


if __name__ == "__main__":
    main()
