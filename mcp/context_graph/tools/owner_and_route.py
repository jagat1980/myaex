"""Tool: owner_and_route

Resolves operational ownership, assignment groups, escalation contacts,
and permitted automation execution engines for a given Configuration Item.

Production Hardening: Strictly fail-closed when CI or assignment ownership is missing.
"""

from datetime import datetime, timezone
import logging
from typing import Any, Dict
from neo4j import AsyncDriver

logger = logging.getLogger(__name__)

PERMITTED_EXECUTORS = frozenset({"bigfix", "ansible-awx", "azure-automation"})

CYPHER_OWNER_AND_ROUTE = """
MATCH (c:CI)
WHERE (c.uid = $uid OR c.name = $ci) AND c.tenant_id = $tenant_id
OPTIONAL MATCH (c)-[:OWNED_BY]->(g:AssignmentGroup)
OPTIONAL MATCH (c)-[:SUPPORTS]->(s:BusinessService)-[:OWNED_BY]->(sg:AssignmentGroup)
RETURN c.name AS name,
       c.tier AS ci_tier,
       coalesce(g.name, sg.name) AS assignment_group,
       coalesce(g.escalation_channel, sg.escalation_channel) AS escalation_channel,
       c.permitted_executor AS permitted_executor,
       c.source_system AS source_system,
       c.last_seen AS last_seen
LIMIT 1
"""


async def execute_owner_and_route(
    driver: AsyncDriver,
    tenant_id: str,
    ci: str,
) -> Dict[str, Any]:
    """Execute parameterized owner and routing read transaction."""
    uid = f"{tenant_id}:{ci}" if ":" not in ci else ci

    async with driver.session() as session:
        result = await session.execute_read(
            _read_owner_and_route,
            tenant_id=tenant_id,
            ci=ci,
            uid=uid,
        )
        return result


async def _read_owner_and_route(
    tx: Any,
    tenant_id: str,
    ci: str,
    uid: str,
) -> Dict[str, Any]:
    cursor = await tx.run(CYPHER_OWNER_AND_ROUTE, tenant_id=tenant_id, ci=ci, uid=uid)
    record = await cursor.single()

    if not record:
        return {
            "found": False,
            "root_ci": ci,
            "ci_name": None,
            "assignment_group": None,
            "escalation_channel": None,
            "permitted_executor": None,
            "auto_remediation_permitted": False,
            "source_system": None,
            "last_seen": None,
            "message": f"CI '{ci}' not found in estate graph for tenant '{tenant_id}'; failing closed.",
        }

    last_seen_str = (
        str(record["last_seen"]) if record["last_seen"] else datetime.now(timezone.utc).isoformat()
    )
    source_sys = record["source_system"] or "itsm"
    assignment_group = record["assignment_group"]
    escalation_channel = record["escalation_channel"]
    permitted_executor = record["permitted_executor"]

    # Fail closed: require explicit assignment_group AND an allowlisted executor
    auto_permitted = bool(
        assignment_group
        and isinstance(permitted_executor, str)
        and permitted_executor.strip().lower() in PERMITTED_EXECUTORS
    )

    return {
        "found": True,
        "root_ci": ci,
        "ci_name": record["name"],
        "assignment_group": assignment_group,
        "escalation_channel": escalation_channel,
        "permitted_executor": permitted_executor,
        "auto_remediation_permitted": auto_permitted,
        "source_system": source_sys,
        "last_seen": last_seen_str,
    }
