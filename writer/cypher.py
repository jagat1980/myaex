"""Fixed, parameterized Cypher templates for the temporal graph writer.

Hard Safety Rule 5: Zero dynamic/LLM-generated Cypher. Only fixed parameterized queries.
Data Model Invariants:
- uid = "<tenant_id>:<ci_id>"
- Every infrastructure node has :CI plus subtype (:VM, :Host)
- Every node and edge carries: tenant_id, source_system, source_id, valid_from, valid_to, last_seen, confidence
- Never hard-delete history: close edges by setting valid_to.
"""

UPSERT_NODES_BATCH = """
UNWIND $batch AS item
MERGE (c:CI {uid: item.uid})
ON CREATE SET
  c.tenant_id = item.tenant_id,
  c.ci_id = item.ci_id,
  c.name = item.name,
  c.fqdn = item.fqdn,
  c.ip = item.ip,
  c.mac = item.mac,
  c.cloud_id = item.cloud_id,
  c.source_system = item.source_system,
  c.source_id = item.source_id,
  c.confidence = item.confidence,
  c.last_seen = datetime(item.last_seen),
  c.valid_from = datetime(item.observed_at),
  c.valid_to = null,
  c.stale = false
ON MATCH SET
  c.name = coalesce(item.name, c.name),
  c.fqdn = coalesce(item.fqdn, c.fqdn),
  c.ip = coalesce(item.ip, c.ip),
  c.mac = coalesce(item.mac, c.mac),
  c.cloud_id = coalesce(item.cloud_id, c.cloud_id),
  c.confidence = CASE WHEN item.confidence > c.confidence THEN item.confidence ELSE c.confidence END,
  c.last_seen = datetime(item.last_seen),
  c.stale = false
SET c += item.attributes
"""

SET_VM_LABELS = """
UNWIND $uids AS uid
MATCH (c:CI {uid: uid})
SET c:VM
"""

SET_HOST_LABELS = """
UNWIND $uids AS uid
MATCH (c:CI {uid: uid})
SET c:Host
"""

UPSERT_RELATIONS_CONNECTS_TO = """
UNWIND $rel_batch AS rel
MATCH (source:CI {uid: rel.source_uid})
MERGE (target:CI {uid: rel.target_uid})
ON CREATE SET
  target.tenant_id = rel.tenant_id,
  target.ci_id = rel.target_ci_id,
  target.name = rel.target_name,
  target.source_system = rel.source_system,
  target.source_id = rel.target_source_id,
  target.last_seen = datetime(rel.last_seen),
  target.valid_from = datetime(rel.observed_at),
  target.valid_to = null,
  target.stale = false
MERGE (source)-[r:CONNECTS_TO]->(target)
ON CREATE SET
  r.valid_from = datetime(rel.observed_at),
  r.valid_to = null,
  r.last_seen = datetime(rel.last_seen),
  r.source_system = rel.source_system,
  r.confidence = rel.confidence
ON MATCH SET
  r.last_seen = datetime(rel.last_seen),
  r.valid_to = null
SET r += rel.attributes
"""

UPSERT_RELATIONS_DEPENDS_ON = """
UNWIND $rel_batch AS rel
MATCH (source:CI {uid: rel.source_uid})
MERGE (target:CI {uid: rel.target_uid})
ON CREATE SET
  target.tenant_id = rel.tenant_id,
  target.ci_id = rel.target_ci_id,
  target.name = rel.target_name,
  target.source_system = rel.source_system,
  target.source_id = rel.target_source_id,
  target.last_seen = datetime(rel.last_seen),
  target.valid_from = datetime(rel.observed_at),
  target.valid_to = null,
  target.stale = false
MERGE (source)-[r:DEPENDS_ON]->(target)
ON CREATE SET
  r.valid_from = datetime(rel.observed_at),
  r.valid_to = null,
  r.last_seen = datetime(rel.last_seen),
  r.source_system = rel.source_system,
  r.confidence = rel.confidence
ON MATCH SET
  r.last_seen = datetime(rel.last_seen),
  r.valid_to = null
SET r += rel.attributes
"""

CLOSE_STALE_EDGES = """
MATCH (source:CI {uid: $source_uid})-[r]->(target:CI)
WHERE r.source_system = $source_system
  AND r.last_seen < datetime($sync_started_at)
  AND r.valid_to IS NULL
SET r.valid_to = datetime($sync_started_at)
RETURN count(r) AS closed_count
"""

MARK_STALE_CIS = """
MATCH (c:CI {tenant_id: $tenant_id})
WHERE c.last_seen < datetime($stale_threshold) AND c.stale = false
SET c.stale = true
RETURN count(c) AS stale_count
"""

COUNT_NODES_AND_EDGES = """
MATCH (c:CI {tenant_id: $tenant_id})
OPTIONAL MATCH (c)-[r]->()
RETURN count(DISTINCT c) AS node_count, count(r) AS edge_count
"""

UPSERT_BUSINESS_SERVICES_BATCH = """
UNWIND $batch AS item
MERGE (s:BusinessService {uid: item.uid})
ON CREATE SET
  s.tenant_id = item.tenant_id,
  s.name = item.name,
  s.tier = item.tier,
  s.itsm_sys_id = item.itsm_sys_id,
  s.owner_group = item.owner_group,
  s.source_system = item.source_system,
  s.source_id = item.source_id,
  s.valid_from = datetime(item.observed_at),
  s.valid_to = null,
  s.last_seen = datetime(item.last_seen),
  s.confidence = item.confidence
ON MATCH SET
  s.name = coalesce(item.name, s.name),
  s.tier = coalesce(item.tier, s.tier),
  s.itsm_sys_id = coalesce(item.itsm_sys_id, s.itsm_sys_id),
  s.owner_group = coalesce(item.owner_group, s.owner_group),
  s.last_seen = datetime(item.last_seen)
WITH s, item
OPTIONAL MATCH (g:AssignmentGroup {tenant_id: item.tenant_id, name: item.owner_group})
FOREACH (_ IN CASE WHEN g IS NOT NULL THEN [1] ELSE [] END |
  MERGE (s)-[r:OWNED_BY]->(g)
  SET r.last_seen = datetime(item.last_seen),
      r.source_system = item.source_system
)
"""

UPSERT_ASSIGNMENT_GROUPS_BATCH = """
UNWIND $batch AS item
MERGE (g:AssignmentGroup {uid: item.uid})
ON CREATE SET
  g.tenant_id = item.tenant_id,
  g.name = item.name,
  g.itsm_sys_id = item.itsm_sys_id,
  g.escalation_channel = item.escalation_channel,
  g.source_system = item.source_system,
  g.source_id = item.source_id,
  g.valid_from = datetime(item.observed_at),
  g.valid_to = null,
  g.last_seen = datetime(item.last_seen),
  g.confidence = item.confidence
ON MATCH SET
  g.name = coalesce(item.name, g.name),
  g.itsm_sys_id = coalesce(item.itsm_sys_id, g.itsm_sys_id),
  g.escalation_channel = coalesce(item.escalation_channel, g.escalation_channel),
  g.last_seen = datetime(item.last_seen)
"""

LINK_CI_OWNED_BY_BATCH = """
UNWIND $batch AS item
MATCH (c:CI {uid: item.uid})
MATCH (g:AssignmentGroup {tenant_id: item.tenant_id})
WHERE toLower(g.name) = toLower(item.owner_group)
MERGE (c)-[r:OWNED_BY]->(g)
SET r.last_seen = datetime(item.last_seen),
    r.source_system = item.source_system,
    r.valid_to = null
"""

UPSERT_CMDB_RELATIONS_BATCH = """
UNWIND $batch AS rel
OPTIONAL MATCH (svc:BusinessService {tenant_id: rel.tenant_id})
WHERE (rel.parent_sys_id IS NOT NULL AND svc.itsm_sys_id = rel.parent_sys_id)
   OR (rel.parent_name IS NOT NULL AND toLower(svc.name) = toLower(rel.parent_name))
OPTIONAL MATCH (child_ci:CI {tenant_id: rel.tenant_id})
WHERE (rel.child_sys_id IS NOT NULL AND child_ci.itsm_sys_id = rel.child_sys_id)
   OR (rel.child_name IS NOT NULL AND toLower(child_ci.name) = toLower(rel.child_name))
FOREACH (_ IN CASE WHEN svc IS NOT NULL AND child_ci IS NOT NULL THEN [1] ELSE [] END |
  MERGE (child_ci)-[srel:SUPPORTS]->(svc)
  SET srel.last_seen = datetime(rel.last_seen),
      srel.source_system = rel.source_system,
      srel.valid_to = null
)
WITH rel, child_ci
OPTIONAL MATCH (parent_ci:CI {tenant_id: rel.tenant_id})
WHERE (rel.parent_sys_id IS NOT NULL AND parent_ci.itsm_sys_id = rel.parent_sys_id)
   OR (rel.parent_name IS NOT NULL AND toLower(parent_ci.name) = toLower(rel.parent_name))
FOREACH (_ IN CASE WHEN parent_ci IS NOT NULL AND child_ci IS NOT NULL AND parent_ci.uid <> child_ci.uid THEN [1] ELSE [] END |
  MERGE (parent_ci)-[drel:DEPENDS_ON]->(child_ci)
  SET drel.last_seen = datetime(rel.last_seen),
      drel.source_system = rel.source_system,
      drel.valid_to = null
)
"""

UPSERT_CHANGES_BATCH = """
UNWIND $batch AS item
MERGE (ch:Change {uid: item.uid})
ON CREATE SET
  ch.tenant_id = item.tenant_id,
  ch.name = item.name,
  ch.title = item.title,
  ch.type = item.type,
  ch.state = item.state,
  ch.start_time = item.start_time,
  ch.source_system = item.source_system,
  ch.source_id = item.source_id,
  ch.valid_from = datetime(item.observed_at),
  ch.valid_to = null,
  ch.last_seen = datetime(item.last_seen),
  ch.confidence = item.confidence
ON MATCH SET
  ch.state = coalesce(item.state, ch.state),
  ch.last_seen = datetime(item.last_seen)
WITH ch, item
OPTIONAL MATCH (c:CI {tenant_id: item.tenant_id})
WHERE (item.ci_name IS NOT NULL AND c.name = item.ci_name)
   OR (item.ci_sys_id IS NOT NULL AND c.itsm_sys_id = item.ci_sys_id)
FOREACH (_ IN CASE WHEN c IS NOT NULL THEN [1] ELSE [] END |
  MERGE (c)-[r:CHANGED_BY]->(ch)
  SET r.last_seen = datetime(item.last_seen),
      r.source_system = item.source_system,
      c.has_active_change = CASE WHEN item.is_active THEN true ELSE coalesce(c.has_active_change, false) END,
      c.has_active_freeze = CASE WHEN item.is_freeze THEN true ELSE coalesce(c.has_active_freeze, false) END
)
"""

UPSERT_INCIDENTS_BATCH = """
UNWIND $batch AS item
MERGE (inc:Incident {uid: item.uid})
ON CREATE SET
  inc.tenant_id = item.tenant_id,
  inc.name = item.name,
  inc.title = item.title,
  inc.severity = item.severity,
  inc.state = item.state,
  inc.created_at = item.created_at,
  inc.source_system = item.source_system,
  inc.source_id = item.source_id,
  inc.valid_from = datetime(item.observed_at),
  inc.valid_to = null,
  inc.last_seen = datetime(item.last_seen),
  inc.confidence = item.confidence
ON MATCH SET
  inc.state = coalesce(item.state, inc.state),
  inc.last_seen = datetime(item.last_seen)
WITH inc, item
OPTIONAL MATCH (c:CI {tenant_id: item.tenant_id})
WHERE (item.ci_name IS NOT NULL AND c.name = item.ci_name)
   OR (item.ci_sys_id IS NOT NULL AND c.itsm_sys_id = item.ci_sys_id)
FOREACH (_ IN CASE WHEN c IS NOT NULL THEN [1] ELSE [] END |
  MERGE (inc)-[r:RAISED_ON]->(c)
  SET r.last_seen = datetime(item.last_seen),
      r.source_system = item.source_system
)
"""

UPSERT_BACKUP_JOBS_BATCH = """
UNWIND $batch AS item
MERGE (b:BackupJob {uid: item.uid})
ON CREATE SET
  b.tenant_id = item.tenant_id,
  b.name = item.name,
  b.vault_name = item.vault_name,
  b.last_backup_status = item.last_backup_status,
  b.last_success = item.last_backup_time,
  b.source_system = item.source_system,
  b.source_id = item.source_id,
  b.valid_from = datetime(item.observed_at),
  b.valid_to = null,
  b.last_seen = datetime(item.last_seen),
  b.confidence = item.confidence
ON MATCH SET
  b.last_backup_status = item.last_backup_status,
  b.last_success = item.last_backup_time,
  b.last_seen = datetime(item.last_seen)
WITH b, item
FOREACH (_ IN CASE WHEN item.latest_recovery_point IS NOT NULL THEN [1] ELSE [] END |
  MERGE (rp:RestorePoint {uid: item.uid + ':' + item.latest_recovery_point})
  SET rp.tenant_id = item.tenant_id,
      rp.timestamp = item.latest_recovery_point,
      rp.source_system = item.source_system,
      rp.last_seen = datetime(item.last_seen)
  MERGE (b)-[hrp:HAS_RESTORE_POINT]->(rp)
  SET hrp.last_seen = datetime(item.last_seen),
      hrp.source_system = item.source_system
)
WITH b, item
OPTIONAL MATCH (c:CI {tenant_id: item.tenant_id})
WHERE (item.target_vm_name IS NOT NULL AND toLower(c.name) = toLower(item.target_vm_name))
   OR (item.target_vm_id IS NOT NULL AND toLower(c.cloud_id) = toLower(item.target_vm_id))
FOREACH (_ IN CASE WHEN c IS NOT NULL THEN [1] ELSE [] END |
  MERGE (c)-[pb:PROTECTED_BY]->(b)
  SET pb.last_seen = datetime(item.last_seen),
      pb.source_system = item.source_system,
      c.backup_healthy = item.backup_healthy,
      c.restore_point_age_hours = item.restore_point_age_hours
)
"""
