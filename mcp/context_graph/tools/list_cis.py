"""Tool: list_cis

Returns a compact, paginated, read-only list of Configuration Items registered in the
estate context graph for the authenticated tenant, optionally filtered by source_system
(e.g. 'itsm', 'azure', 'solarwinds') or ci_type (e.g. 'VM', 'Host', 'Database').
"""

import logging
from typing import Any, Dict, List, Optional
from neo4j import AsyncDriver

logger = logging.getLogger(__name__)

CYPHER_LIST_CIS = """
MATCH (c:CI {tenant_id: $tenant_id})
WHERE ($source_system IS NULL OR toLower(coalesce(c.source_system, '')) = toLower($source_system))
  AND ($ci_type IS NULL OR toLower(coalesce(c.type, '')) = toLower($ci_type) OR $ci_type IN labels(c))
OPTIONAL MATCH (c)-[:SUPPORTS]->(s:BusinessService)
OPTIONAL MATCH (c)-[:OWNED_BY]->(g:AssignmentGroup)
RETURN c.uid AS uid,
       c.name AS name,
       coalesce(c.type, head([lbl IN labels(c) WHERE lbl <> 'CI']), 'CI') AS ci_type,
       coalesce(c.tier, 'Standard') AS tier,
       c.os AS os,
       c.ip AS ip,
       c.source_system AS source_system,
       c.itsm_sys_id AS itsm_sys_id,
       coalesce(c.stale, false) AS is_stale,
       c.last_seen AS last_seen,
       head(collect(DISTINCT s.name)) AS business_service,
       head(collect(DISTINCT g.name)) AS owner_group
ORDER BY c.name ASC
LIMIT $limit
"""


async def execute_list_cis(
    driver: AsyncDriver,
    tenant_id: str,
    source_system: Optional[str] = None,
    ci_type: Optional[str] = None,
    limit: int = 50,
) -> Dict[str, Any]:
    """Execute parameterized read-only CI inventory query bounded to <= 100 items."""
    bounded_limit = max(1, min(100, limit))
    clean_source = source_system.strip() if (source_system and source_system.strip()) else None
    clean_type = ci_type.strip() if (ci_type and ci_type.strip()) else None

    async with driver.session() as session:
        return await session.execute_read(
            _read_ci_list,
            tenant_id=tenant_id,
            source_system=clean_source,
            ci_type=clean_type,
            limit=bounded_limit,
        )


async def _read_ci_list(
    tx: Any,
    tenant_id: str,
    source_system: Optional[str],
    ci_type: Optional[str],
    limit: int,
) -> Dict[str, Any]:
    cursor = await tx.run(
        CYPHER_LIST_CIS,
        tenant_id=tenant_id,
        source_system=source_system,
        ci_type=ci_type,
        limit=limit,
    )
    rows = await cursor.data()

    items: List[Dict[str, Any]] = []
    for row in rows:
        items.append(
            {
                "ci_id": row["uid"],
                "name": row["name"],
                "type": row["ci_type"],
                "tier": row["tier"],
                "os": row.get("os"),
                "ip": row.get("ip"),
                "business_service": row.get("business_service"),
                "owner_group": row.get("owner_group"),
                "itsm_sys_id": row.get("itsm_sys_id"),
                "is_stale": bool(row.get("is_stale", False)),
                "source_system": row.get("source_system"),
                "last_seen": str(row["last_seen"]) if row.get("last_seen") else None,
            }
        )

    return {
        "tenant_id": tenant_id,
        "filter_source_system": source_system,
        "filter_ci_type": ci_type,
        "limit": limit,
        "total_returned": len(items),
        "cis": items,
    }
