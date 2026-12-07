"""Closed-loop audit persistence (append-only JSONL, PostgreSQL remediation_runs, optional Neo4j :Change)."""

import json
import logging
from pathlib import Path
from typing import Any

from remediation.models import RemediationAuditRecord

logger = logging.getLogger("remediation.audit")

POSTGRES_REMEDIATION_RUNS_DDL = """
CREATE TABLE IF NOT EXISTS remediation_runs (
    execution_id TEXT PRIMARY KEY,
    alert_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    target_ci TEXT NOT NULL,
    runbook_id TEXT NOT NULL,
    adapter_name TEXT NOT NULL,
    dry_run BOOLEAN NOT NULL,
    autonomy_tier TEXT NOT NULL,
    policy_receipt_hash TEXT NOT NULL,
    verification_passed BOOLEAN,
    auto_escalated BOOLEAN NOT NULL DEFAULT FALSE,
    payload JSONB NOT NULL,
    recorded_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
"""

CYPHER_RECORD_REMEDIATION_CHANGE = """
MATCH (c:CI {tenant_id: $tenant_id})
WHERE toLower(c.name) = toLower($target_ci) OR c.uid = $tenant_id + ':' + $target_ci
MERGE (ch:Change {uid: $tenant_id + ':rem:' + $execution_id})
SET ch.tenant_id = $tenant_id,
    ch.name = 'AUTO-REM-' + $runbook_id,
    ch.title = 'AgenticOps Remediation (' + $runbook_id + ') via ' + $adapter_name,
    ch.type = 'AutomatedRemediation',
    ch.state = CASE WHEN $auto_escalated THEN 'Escalated' ELSE 'Completed' END,
    ch.start_time = $recorded_at,
    ch.source_system = 'agentic-ops',
    ch.last_seen = datetime($recorded_at)
MERGE (c)-[r:CHANGED_BY]->(ch)
SET r.last_seen = datetime($recorded_at),
    r.source_system = 'agentic-ops',
    c.has_active_change = true
"""


class RemediationAuditStore:
    """Writes immutable audit records to local JSONL and optional PostgreSQL / Neo4j stores."""

    def __init__(
        self,
        jsonl_path: Path | None = None,
        pg_conn: Any | None = None,
        neo4j_driver: Any | None = None,
    ) -> None:
        self.jsonl_path = jsonl_path
        self.pg_conn = pg_conn
        self.neo4j_driver = neo4j_driver

    async def record(self, audit: RemediationAuditRecord) -> None:
        """Persist audit record to JSONL and (when configured) Postgres & Neo4j."""
        serialized = audit.model_dump(mode="json")

        if self.jsonl_path is not None:
            self.jsonl_path.parent.mkdir(parents=True, exist_ok=True)
            with self.jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(serialized, sort_keys=True) + "\n")

        if self.pg_conn is not None:
            await self.pg_conn.execute(POSTGRES_REMEDIATION_RUNS_DDL)
            await self.pg_conn.execute(
                """
                INSERT INTO remediation_runs (
                    execution_id, alert_id, tenant_id, target_ci, runbook_id,
                    adapter_name, dry_run, autonomy_tier, policy_receipt_hash,
                    verification_passed, auto_escalated, payload, recorded_at
                ) VALUES ($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12::jsonb,$13)
                ON CONFLICT (execution_id) DO NOTHING;
                """,
                audit.execution_id,
                audit.alert_id,
                audit.tenant_id,
                audit.target_ci,
                audit.runbook_id,
                audit.adapter_name,
                audit.dry_run,
                audit.policy_receipt.autonomy_tier.value,
                audit.policy_receipt.receipt_hash,
                audit.verification_result.passed if audit.verification_result else None,
                audit.auto_escalated,
                json.dumps(serialized),
                audit.recorded_at,
            )

        # Write :Change event to Neo4j only on real (non-dry-run) executions to activate 24h anti-flapping
        if self.neo4j_driver is not None and not audit.dry_run:
            with self.neo4j_driver.session() as session:
                session.execute_write(
                    lambda tx: tx.run(
                        CYPHER_RECORD_REMEDIATION_CHANGE,
                        tenant_id=audit.tenant_id,
                        target_ci=audit.target_ci,
                        execution_id=audit.execution_id,
                        runbook_id=audit.runbook_id,
                        adapter_name=audit.adapter_name,
                        auto_escalated=audit.auto_escalated,
                        recorded_at=audit.recorded_at.isoformat(),
                    )
                )
