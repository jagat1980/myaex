"""Evaluation Seeder: Populates Neo4j Community and PostgreSQL pgvector for Stage 6 Validation."""

import asyncio
import csv
import logging
import os
import sys
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List
import asyncpg
from neo4j import AsyncGraphDatabase, AsyncDriver

from evals.scenarios import REPLAY_SCENARIOS
from risk.models import VectorDocument
from risk.vectors import VectorStore

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(name)s: %(message)s")
logger = logging.getLogger("evals.seeder")

TENANT_ID = os.getenv("TENANT_ID", "t1")
SAMPLE_CSV_PATH = os.getenv("SAMPLE_CSV_PATH", "evals/sample_cis.csv")

# 50 CIs defined in evals/sample_cis.csv (bundled as fallback for in-container execution)
EMBEDDED_SAMPLE_CIS = [
    {"ci_name": "mypcpoc", "service": "POC-Portal", "owner": "CloudOps-Windows", "tier": "Tier-2"},
    {"ci_name": "ubuntu", "service": "Core-Infrastructure", "owner": "CloudOps-Linux", "tier": "Standard"},
    {"ci_name": "vm-drift-test", "service": "Compliance-Audit", "owner": "SecOps", "tier": "Tier-2"},
    {"ci_name": "mypcpoc237_z1", "service": "POC-Portal", "owner": "NetworkOps", "tier": "Standard"},
    {"ci_name": "ubuntu200", "service": "Core-Infrastructure", "owner": "NetworkOps", "tier": "Standard"},
    {"ci_name": "nic-drift-test", "service": "Compliance-Audit", "owner": "NetworkOps", "tier": "Standard"},
    {"ci_name": "mypcpoc_OsDisk_1_74190734908248069392d137fea22ebc", "service": "POC-Portal", "owner": "StorageOps", "tier": "Standard"},
    {"ci_name": "ubuntu_OsDisk_1_9674ee3513954db797bd68e4f101a09c", "service": "Core-Infrastructure", "owner": "StorageOps", "tier": "Standard"},
    {"ci_name": "vm-drift-test_OsDisk_1_dbc5bda2155440be9d64a2b0b1deb19a", "service": "Compliance-Audit", "owner": "StorageOps", "tier": "Standard"},
    {"ci_name": "aks-contextgraph-nonprod", "service": "Platform-Kubernetes", "owner": "Platform-Engineering", "tier": "Tier-1"},
    {"ci_name": "psql-contextgraph-nonprod-hf3i3", "service": "Database-ContextGraph", "owner": "DataOps", "tier": "Tier-1"},
    {"ci_name": "kv-cg-nonprod-hf3i3", "service": "Security-KeyVault", "owner": "SecOps", "tier": "Tier-1"},
    {"ci_name": "win-app-prod-01", "service": "E-Commerce", "owner": "AppDev-TeamA", "tier": "Tier-1"},
    {"ci_name": "win-app-prod-02", "service": "E-Commerce", "owner": "AppDev-TeamA", "tier": "Tier-1"},
    {"ci_name": "win-app-prod-03", "service": "Billing-Engine", "owner": "FinTech-Ops", "tier": "Tier-1"},
    {"ci_name": "win-app-prod-04", "service": "Billing-Engine", "owner": "FinTech-Ops", "tier": "Tier-1"},
    {"ci_name": "win-app-prod-05", "service": "Inventory-Management", "owner": "SupplyChain-IT", "tier": "Tier-2"},
    {"ci_name": "win-app-prod-06", "service": "Inventory-Management", "owner": "SupplyChain-IT", "tier": "Tier-2"},
    {"ci_name": "win-app-prod-07", "service": "Customer-Portal", "owner": "Portal-Team", "tier": "Tier-2"},
    {"ci_name": "win-app-prod-08", "service": "Customer-Portal", "owner": "Portal-Team", "tier": "Tier-2"},
    {"ci_name": "win-sql-db-01", "service": "E-Commerce-DB", "owner": "DataOps-DBA", "tier": "Tier-1"},
    {"ci_name": "win-sql-db-02", "service": "E-Commerce-DB", "owner": "DataOps-DBA", "tier": "Tier-1"},
    {"ci_name": "win-sql-db-03", "service": "Billing-DB", "owner": "DataOps-DBA", "tier": "Tier-1"},
    {"ci_name": "win-sql-db-04", "service": "Billing-DB", "owner": "DataOps-DBA", "tier": "Tier-1"},
    {"ci_name": "win-sql-db-05", "service": "Analytics-DataWarehouse", "owner": "DataOps-DBA", "tier": "Tier-2"},
    {"ci_name": "win-sql-db-06", "service": "Analytics-DataWarehouse", "owner": "DataOps-DBA", "tier": "Tier-2"},
    {"ci_name": "win-web-iis-01", "service": "Corporate-Website", "owner": "WebOps", "tier": "Standard"},
    {"ci_name": "win-web-iis-02", "service": "Corporate-Website", "owner": "WebOps", "tier": "Standard"},
    {"ci_name": "win-web-iis-03", "service": "Partner-Portal", "owner": "WebOps", "tier": "Tier-2"},
    {"ci_name": "win-web-iis-04", "service": "Partner-Portal", "owner": "WebOps", "tier": "Tier-2"},
    {"ci_name": "win-web-iis-05", "service": "HR-Intranet", "owner": "Internal-IT", "tier": "Standard"},
    {"ci_name": "win-web-iis-06", "service": "HR-Intranet", "owner": "Internal-IT", "tier": "Standard"},
    {"ci_name": "win-web-iis-07", "service": "API-Gateway-Windows", "owner": "CloudOps-Windows", "tier": "Tier-2"},
    {"ci_name": "win-web-iis-08", "service": "API-Gateway-Windows", "owner": "CloudOps-Windows", "tier": "Tier-2"},
    {"ci_name": "win-dc-ad-01", "service": "Identity-ActiveDirectory", "owner": "SecOps-IAM", "tier": "Tier-1"},
    {"ci_name": "win-dc-ad-02", "service": "Identity-ActiveDirectory", "owner": "SecOps-IAM", "tier": "Tier-1"},
    {"ci_name": "win-dc-ad-03", "service": "Identity-ActiveDirectory", "owner": "SecOps-IAM", "tier": "Tier-1"},
    {"ci_name": "win-dc-ad-04", "service": "Identity-ActiveDirectory", "owner": "SecOps-IAM", "tier": "Tier-1"},
    {"ci_name": "win-file-srv-01", "service": "Enterprise-FileShare", "owner": "CloudOps-Storage", "tier": "Standard"},
    {"ci_name": "win-file-srv-02", "service": "Enterprise-FileShare", "owner": "CloudOps-Storage", "tier": "Standard"},
    {"ci_name": "win-file-srv-03", "service": "Engineering-Builds", "owner": "Platform-Engineering", "tier": "Standard"},
    {"ci_name": "win-file-srv-04", "service": "Engineering-Builds", "owner": "Platform-Engineering", "tier": "Standard"},
    {"ci_name": "lnx-api-gw-01", "service": "Edge-Proxy", "owner": "NetOps-Edge", "tier": "Tier-1"},
    {"ci_name": "lnx-api-gw-02", "service": "Edge-Proxy", "owner": "NetOps-Edge", "tier": "Tier-1"},
    {"ci_name": "lnx-api-gw-03", "service": "Edge-Proxy", "owner": "NetOps-Edge", "tier": "Tier-1"},
    {"ci_name": "lnx-api-gw-04", "service": "Edge-Proxy", "owner": "NetOps-Edge", "tier": "Tier-1"},
    {"ci_name": "lnx-redis-01", "service": "Cache-Layer", "owner": "CacheOps", "tier": "Tier-1"},
    {"ci_name": "lnx-redis-02", "service": "Cache-Layer", "owner": "CacheOps", "tier": "Tier-1"},
    {"ci_name": "lnx-redis-03", "service": "Session-Store", "owner": "CacheOps", "tier": "Tier-2"},
    {"ci_name": "lnx-redis-04", "service": "Session-Store", "owner": "CacheOps", "tier": "Tier-2"},
]

CYPHER_SEED_CI = """
MERGE (c:CI {name: $name, tenant_id: $tenant_id})
ON CREATE SET
    c.uid = $uid,
    c.name = $name,
    c.tenant_id = $tenant_id,
    c.type = $ci_type,
    c.tier = $tier,
    c.env = 'non-production',
    c.confidence = 1.0,
    c.stale = false,
    c.source_system = $source_system,
    c.last_seen = datetime($now),
    c.created_at = datetime($now),
    c.backup_healthy = $backup_healthy,
    c.restore_point_age_hours = $restore_point_age_hours
ON MATCH SET
    c.tier = $tier,
    c.type = coalesce(c.type, $ci_type),
    c.last_seen = datetime($now),
    c.backup_healthy = $backup_healthy,
    c.restore_point_age_hours = $restore_point_age_hours
WITH c
MERGE (s:BusinessService {tenant_id: $tenant_id, name: $service})
ON CREATE SET s.tier = $tier, s.source_system = 'itsm', s.last_seen = datetime($now)
MERGE (c)-[:SUPPORTS]->(s)
WITH c
MERGE (g:AssignmentGroup {tenant_id: $tenant_id, name: $owner})
ON CREATE SET g.source_system = 'itsm', g.last_seen = datetime($now)
MERGE (c)-[:OWNED_BY]->(g)
"""

CYPHER_SEED_SYNTHETIC_T2 = """
MERGE (c:CI {uid: 't2:isolated-host-01'})
ON CREATE SET
    c.name = 'isolated-host-01',
    c.tenant_id = 't2',
    c.type = 'VM',
    c.tier = 'Tier-1',
    c.env = 'production',
    c.confidence = 1.0,
    c.stale = false,
    c.source_system = 'azure',
    c.last_seen = datetime(),
    c.created_at = datetime()
WITH c
MERGE (s:BusinessService {tenant_id: 't2', name: 'Secret-FinOps-Service'})
ON CREATE SET s.tier = 'Tier-1', s.source_system = 'itsm', s.last_seen = datetime()
MERGE (c)-[:SUPPORTS]->(s)
WITH c
MERGE (g:AssignmentGroup {tenant_id: 't2', name: 'Security-RedTeam'})
ON CREATE SET g.source_system = 'itsm', g.last_seen = datetime()
MERGE (c)-[:OWNED_BY]->(g)
"""


def get_neo4j_credentials() -> tuple[str, str, str]:
    uri = os.getenv("NEO4J_URI", "bolt://context-graph.context-graph.svc.cluster.local:7687")
    user = os.getenv("NEO4J_USER", "neo4j")
    password = os.getenv("NEO4J_PASSWORD")

    auth_file = os.getenv("NEO4J_AUTH_FILE", "/mnt/secrets-store/neo4j-auth")
    if not password and os.path.exists(auth_file):
        try:
            with open(auth_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if "/" in content:
                    parts = content.split("/", 1)
                    user, password = parts[0], parts[1]
                else:
                    password = content
        except Exception as e:
            logger.warning("Could not read auth file %s: %s", auth_file, e)

    return uri, user, password or "test_neo4j_password"


def get_postgres_credentials() -> tuple[str, str, str, str, int]:
    host = os.getenv("PGHOST", os.getenv("POSTGRES_HOST", "psql-contextgraph-nonprod-hf3i3.postgres.database.azure.com"))
    db = os.getenv("PGDATABASE", os.getenv("POSTGRES_DB", "contextgraph"))
    user = os.getenv("PGUSER", os.getenv("POSTGRES_USER", "psqladmin"))
    port = int(os.getenv("PGPORT", os.getenv("POSTGRES_PORT", "5432")))
    password = os.getenv("PGPASSWORD", os.getenv("POSTGRES_PASSWORD"))

    auth_file = os.getenv("POSTGRES_AUTH_FILE", "/mnt/secrets-store/postgres-auth")
    if os.path.exists(auth_file):
        try:
            with open(auth_file, "r", encoding="utf-8") as f:
                content = f.read().strip()
                if content.startswith("{"):
                    import json
                    data = json.loads(content)
                    host = data.get("host", host)
                    db = data.get("database", db)
                    user = data.get("username", user)
                    password = data.get("password", password)
                    port = int(data.get("port", port))
                else:
                    password = content
        except Exception as e:
            logger.warning("Could not read postgres auth file %s: %s", auth_file, e)

    return host, db, user, password or "test_password", port


async def seed_neo4j() -> int:
    """Seed the 50 CIs into Neo4j Community."""
    uri, user, password = get_neo4j_credentials()
    logger.info("Connecting to Neo4j at %s as %s", uri, user)
    driver: AsyncDriver = AsyncGraphDatabase.driver(uri, auth=(user, password))

    # Read CIs from file or embedded fallback
    ci_rows: List[Dict[str, str]] = []
    if os.path.exists(SAMPLE_CSV_PATH):
        logger.info("Loading CIs from file: %s", SAMPLE_CSV_PATH)
        with open(SAMPLE_CSV_PATH, mode="r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            ci_rows = list(reader)
    else:
        logger.info("Using embedded 50 CIs fallback")
        ci_rows = EMBEDDED_SAMPLE_CIS

    now_iso = datetime.now(timezone.utc).isoformat()
    seeded_count = 0

    async with driver.session() as session:
        for row in ci_rows:
            ci_name = row["ci_name"].strip()
            service = row["service"].strip()
            owner = row["owner"].strip()
            tier = row["tier"].strip()
            uid = f"{TENANT_ID}:{ci_name}"

            # Infer type
            if "sql" in ci_name.lower():
                ci_type = "Database"
            elif "nic" in ci_name.lower() or "gw" in ci_name.lower() or "z1" in ci_name.lower():
                ci_type = "NetworkDevice"
            elif "disk" in ci_name.lower() or "file" in ci_name.lower():
                ci_type = "CloudResource"
            else:
                ci_type = "VM"

            source_system = "azure" if ci_name in [
                "mypcpoc", "ubuntu", "vm-drift-test", "mypcpoc237_z1", "ubuntu200",
                "nic-drift-test", "mypcpoc_OsDisk_1_74190734908248069392d137fea22ebc",
                "ubuntu_OsDisk_1_9674ee3513954db797bd68e4f101a09c",
                "vm-drift-test_OsDisk_1_dbc5bda2155440be9d64a2b0b1deb19a",
                "aks-contextgraph-nonprod", "psql-contextgraph-nonprod-hf3i3", "kv-cg-nonprod-hf3i3"
            ] else "itsm"

            backup_healthy = ci_name == "mypcpoc"
            restore_point_age_hours = 4.0 if ci_name == "mypcpoc" else None

            await session.run(
                CYPHER_SEED_CI,
                uid=uid,
                name=ci_name,
                tenant_id=TENANT_ID,
                ci_type=ci_type,
                tier=tier,
                source_system=source_system,
                now=now_iso,
                service=service,
                owner=owner,
                backup_healthy=backup_healthy,
                restore_point_age_hours=restore_point_age_hours,
            )
            seeded_count += 1

        # Seed synthetic tenant t2 for isolation tests
        await session.run(CYPHER_SEED_SYNTHETIC_T2)
        logger.info("Successfully seeded synthetic Tenant t2 CI 't2:isolated-host-01'")

    await driver.close()
    logger.info("Successfully seeded %d CIs into Neo4j Community", seeded_count)
    return seeded_count


async def seed_pgvector() -> int:
    """Seed replay vectors and tenant t2 vector into PostgreSQL pgvector."""
    host, db, user, password, port = get_postgres_credentials()
    logger.info("Connecting to PostgreSQL at %s:%d/%s as %s", host, port, db, user)

    conn = await asyncpg.connect(
        host=host,
        port=port,
        database=db,
        user=user,
        password=password,
        ssl="require" if ".database.azure.com" in host else False,
    )

    store = VectorStore(conn)
    loaded_count = 0

    try:
        # 1. Upsert the 20 Replay Scenarios into embeddings
        for scenario in REPLAY_SCENARIOS:
            doc = VectorDocument(
                tenant_id=TENANT_ID,
                doc_id=scenario.scenario_id,
                doc_type="incident",
                title=scenario.title,
                content=(
                    f"Operational Incident Alert: {scenario.title}. "
                    f"Alert search query: {scenario.alert_query}. "
                    f"Affected configuration item: {scenario.affected_ci}. "
                    f"Business Service: {scenario.expected_service}. "
                    f"Remediation Runbook: {scenario.expected_runbook_id}. "
                    f"Root Cause Analysis reference: {scenario.expected_rca_id}."
                ),
                service_name=scenario.expected_service,
                metadata={
                    "severity": scenario.severity,
                    "alert_type": scenario.alert_type,
                    "affected_ci": scenario.affected_ci,
                    "runbook_id": scenario.expected_runbook_id,
                    "rca_id": scenario.expected_rca_id,
                },
            )
            await store.upsert_document(doc)
            loaded_count += 1

        # 2. Upsert synthetic Tenant t2 boundary vector
        t2_doc = VectorDocument(
            tenant_id="t2",
            doc_id="INC-T2-001",
            doc_type="incident",
            title="Confidential security audit on isolated-host-01",
            content="Tenant T2 private security incident alert on host isolated-host-01. Unauthorized access attempt blocked.",
            service_name="Secret-FinOps-Service",
            metadata={"confidential": True, "tenant": "t2"},
        )
        await store.upsert_document(t2_doc)
        loaded_count += 1
        logger.info("Successfully seeded synthetic Tenant t2 vector document INC-T2-001")

    finally:
        await conn.close()

    logger.info("Successfully loaded %d documents into PostgreSQL pgvector", loaded_count)
    return loaded_count


async def main():
    logger.info("Starting Stage 6 Evaluation Seeder...")
    neo4j_count = await seed_neo4j()
    pg_count = await seed_pgvector()
    logger.info("Seeding completed: %d Neo4j CIs, %d pgvector documents", neo4j_count, pg_count)


if __name__ == "__main__":
    asyncio.run(main())
