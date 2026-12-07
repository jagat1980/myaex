"""Tool: backup_status

Verifies the backup health, last restore point timestamp, and Recovery Point Objective (RPO)
compliance (threshold <= 24 hours) for a given Configuration Item.

Production Hardening: Zero synthetic fallback jobs or timestamps; missing backup telemetry
strictly fails closed (backup_found=False, backup_healthy=False, within_rpo=False).
"""

from datetime import datetime, timezone
import logging
from typing import Any, Dict, Optional
from neo4j import AsyncDriver

logger = logging.getLogger(__name__)

CYPHER_BACKUP_STATUS = """
MATCH (c:CI)
WHERE (c.uid = $uid OR c.name = $ci) AND c.tenant_id = $tenant_id
OPTIONAL MATCH (c)-[:PROTECTED_BY]->(b:BackupJob)
OPTIONAL MATCH (b)-[:HAS_RESTORE_POINT]->(rp:RestorePoint)
RETURN c.name AS name,
       c.restore_point_age_hours AS backup_age_hours,
       c.backup_healthy AS backup_healthy,
       b.name AS job_name,
       b.last_success AS last_success,
       b.source_system AS backup_source_system,
       rp.timestamp AS restore_point_time,
       c.source_system AS source_system,
       c.last_seen AS last_seen
ORDER BY rp.timestamp DESC
LIMIT 1
"""


def _compute_age_hours(timestamp_val: Any) -> Optional[float]:
    """Compute elapsed hours from an ISO timestamp or Neo4j DateTime to now (UTC)."""
    if timestamp_val is None:
        return None
    try:
        if hasattr(timestamp_val, "to_native"):
            dt = timestamp_val.to_native()
        elif isinstance(timestamp_val, datetime):
            dt = timestamp_val
        else:
            raw = str(timestamp_val).strip().replace("Z", "+00:00")
            dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta_hours = float((datetime.now(timezone.utc) - dt).total_seconds()) / 3600.0
        return float(max(0.0, round(delta_hours, 2)))
    except Exception:
        return None


async def execute_backup_status(
    driver: AsyncDriver,
    tenant_id: str,
    ci: str,
    rpo_hours: float = 24.0,
) -> Dict[str, Any]:
    """Execute parameterized backup status read transaction."""
    uid = f"{tenant_id}:{ci}" if ":" not in ci else ci

    async with driver.session() as session:
        result = await session.execute_read(
            _read_backup_status,
            tenant_id=tenant_id,
            ci=ci,
            uid=uid,
            rpo_hours=rpo_hours,
        )
        return result


async def _read_backup_status(
    tx: Any,
    tenant_id: str,
    ci: str,
    uid: str,
    rpo_hours: float,
) -> Dict[str, Any]:
    cursor = await tx.run(CYPHER_BACKUP_STATUS, tenant_id=tenant_id, ci=ci, uid=uid)
    record = await cursor.single()

    if not record:
        return {
            "root_ci": ci,
            "backup_found": False,
            "backup_healthy": False,
            "within_rpo": False,
            "rpo_threshold_hours": rpo_hours,
            "restore_point_age_hours": None,
            "last_backup_job": None,
            "last_backup_success": None,
            "source_system": None,
            "last_seen": None,
            "message": f"CI '{ci}' not found in estate graph for tenant '{tenant_id}'.",
        }

    job_name = record["job_name"]
    restore_point_time = record["restore_point_time"]
    last_success = record["last_success"]
    raw_age = record["backup_age_hours"]
    last_seen_str = str(record["last_seen"]) if record["last_seen"] else None

    backup_age: Optional[float] = (
        round(float(raw_age), 2) if raw_age is not None else _compute_age_hours(restore_point_time or last_success)
    )

    has_backup_evidence = any(
        val is not None for val in (job_name, restore_point_time, last_success, raw_age)
    )
    if not has_backup_evidence:
        return {
            "root_ci": ci,
            "backup_found": False,
            "backup_healthy": False,
            "within_rpo": False,
            "rpo_threshold_hours": rpo_hours,
            "restore_point_age_hours": None,
            "last_backup_job": None,
            "last_backup_success": None,
            "source_system": record["source_system"],
            "last_seen": last_seen_str,
            "message": f"No verified backup job or restore point recorded for CI '{ci}'.",
        }

    within_rpo = backup_age is not None and backup_age <= rpo_hours
    explicit_healthy = record["backup_healthy"]
    backup_healthy = within_rpo if explicit_healthy is None else bool(explicit_healthy and within_rpo)
    source_sys = record.get("backup_source_system") or record["source_system"]

    return {
        "root_ci": ci,
        "backup_found": True,
        "backup_healthy": backup_healthy,
        "within_rpo": within_rpo,
        "rpo_threshold_hours": rpo_hours,
        "restore_point_age_hours": round(backup_age, 1) if backup_age is not None else None,
        "last_backup_job": job_name,
        "last_backup_success": str(last_success or restore_point_time) if (last_success or restore_point_time) else None,
        "source_system": source_sys,
        "last_seen": last_seen_str,
    }
