"""Automated DR Rebuild Verification Harness for Neo4j Community Edition.

Rebuilds the Neo4j estate graph idempotently from PostgreSQL raw_records via
writer.main.run_pipeline() and validates that full rebuild completes within
the Cost-Optimized Prod v1 RTO target (<= 15 minutes).
"""

import asyncio
import logging
import sys
import time

from writer.main import run_pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("dr.rebuild_neo4j")

TARGET_RTO_SECONDS = 900.0  # 15 minutes


async def verify_dr_rebuild() -> int:
    t0 = time.perf_counter()
    logger.info("Starting Neo4j Community DR rebuild drill from PostgreSQL raw_records...")
    ok = await run_pipeline()
    elapsed = time.perf_counter() - t0

    if not ok:
        logger.error("DR rebuild pipeline failed after %.2fs", elapsed)
        return 1

    within_rto = elapsed <= TARGET_RTO_SECONDS
    logger.info(
        "DR rebuild complete in %.2fs (Target RTO: %.0fs) -> %s",
        elapsed,
        TARGET_RTO_SECONDS,
        "PASS" if within_rto else "RTO_BREACHED",
    )
    return 0 if within_rto else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(verify_dr_rebuild()))
