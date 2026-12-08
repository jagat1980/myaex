"""Stage 3 execution entrypoint: Entity Resolution and Temporal Graph Writing."""

import asyncio
from datetime import datetime, timezone
import logging
import os
import sys
import time
from connectors.common.db import create_db_pool
from observability.otel import flush_telemetry, get_tracer, init_telemetry, record_ingest_metrics
from resolver.engine import ResolutionEngine
from writer.client import Neo4jWriterClient
from writer.graph_writer import TemporalGraphWriter
from writer.reconcile import reconcile_stale_cis

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("writer.main")


async def run_pipeline() -> bool:
    """Execute the full Stage 3 pipeline: Resolve identities -> Upsert graph -> Reconcile."""
    tenant_id = os.getenv("TENANT_ID", "t1")
    staleness_minutes = int(os.getenv("STALENESS_MINUTES", "60"))
    sync_started_at = datetime.now(timezone.utc)

    logger.info("Starting Stage 3 sync cycle for tenant: %s", tenant_id)

    t0 = time.perf_counter()
    with get_tracer("graph-writer").start_as_current_span("graph_writer.sync") as span:
        span.set_attribute("context_graph.tenant_id", tenant_id)
        # 1. Entity Resolution
        pg_pool = await create_db_pool()
        try:
            async with pg_pool.acquire() as conn:
                engine = ResolutionEngine(conn=conn, tenant_id=tenant_id)
                resolved_entities = await engine.run()
        finally:
            await pg_pool.close()

        logger.info("Resolved %d configuration items", len(resolved_entities))
        span.set_attribute("graph_writer.entities_resolved", len(resolved_entities))

        # 2. Temporal Graph Writing
        with Neo4jWriterClient() as neo4j_client:
            driver = neo4j_client.get_driver()
            writer = TemporalGraphWriter(driver=driver)

            metrics = writer.write_entities(
                entities=resolved_entities,
                sync_started_at=sync_started_at,
            )
            logger.info(
                "Graph ingestion metrics: nodes=%d, edges=%d, closed_edges=%d",
                metrics["nodes"],
                metrics["edges"],
                metrics["edges_closed"],
            )

            # 3. Freshness Reconciliation
            stale_count = reconcile_stale_cis(
                driver=driver,
                tenant_id=tenant_id,
                staleness_minutes=staleness_minutes,
            )
            logger.info("Marked %d stale CIs beyond %dm SLA", stale_count, staleness_minutes)

            # 4. Final Graph Census
            census = writer.get_graph_counts(tenant_id=tenant_id)
            logger.info(
                "Final Estate Context Graph state: %d total CIs, %d total edges in Neo4j",
                census["nodes"],
                census["edges"],
            )
            span.set_attribute("graph_writer.nodes_written", int(metrics["nodes"]))
            span.set_attribute("graph_writer.stale_marked", int(stale_count))

        record_ingest_metrics(
            source_system="graph_writer",
            tenant_id=tenant_id,
            duration_ms=(time.perf_counter() - t0) * 1000.0,
            records_read=len(resolved_entities),
            records_new=int(metrics["nodes"]),
            errors=0,
            freshness_lag_seconds=0.0,
        )

    return True


def main() -> None:
    """CLI / Container Entrypoint."""
    init_telemetry("graph-writer")
    try:
        success = asyncio.run(run_pipeline())
        if not success:
            sys.exit(1)
    except Exception as exc:
        logger.exception("Stage 3 pipeline execution failed: %s", exc)
        sys.exit(1)
    finally:
        flush_telemetry()


if __name__ == "__main__":
    main()
