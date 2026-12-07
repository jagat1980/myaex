"""Normalization and vector document mapping for ServiceNow ITSM records."""

from datetime import datetime, timezone
from typing import Any

from connectors.common.models import NormalisedRecord, NormalisedRelation
from connectors.itsm.models import extract_sn_display, extract_sn_value
from risk.models import VectorDocument


def _map_criticality_to_tier(raw_crit: str | None) -> str:
    if not raw_crit:
        return "Standard"
    lowered = raw_crit.lower()
    if any(k in lowered for k in ("1", "most critical", "tier 1", "tier-1", "mission")):
        return "Tier-1"
    if any(k in lowered for k in ("2", "somewhat critical", "tier 2", "tier-2", "high")):
        return "Tier-2"
    return "Standard"


def extract_server_ci(
    row: dict[str, Any],
    tenant_id: str = "t1",
    observed_at: datetime | None = None,
) -> NormalisedRecord | None:
    """Map ServiceNow cmdb_ci_server row to NormalisedRecord."""
    obs = observed_at or datetime.now(timezone.utc)
    sys_id = extract_sn_value(row.get("sys_id"))
    name = extract_sn_display(row.get("name"))
    if not sys_id or not name:
        return None

    fqdn = extract_sn_display(row.get("fqdn"))
    ip_addr = extract_sn_display(row.get("ip_address"))
    mac_addr = extract_sn_display(row.get("mac_address"))
    cloud_id = extract_sn_value(row.get("object_id")) or extract_sn_value(row.get("correlation_id"))
    env = extract_sn_display(row.get("environment")) or "non-production"
    os_name = extract_sn_display(row.get("os"))
    support_group_id = extract_sn_value(row.get("support_group")) or extract_sn_value(
        row.get("assignment_group")
    )
    support_group_name = extract_sn_display(row.get("support_group")) or extract_sn_display(
        row.get("assignment_group")
    )
    tier = _map_criticality_to_tier(extract_sn_display(row.get("u_tier") or row.get("classification")))

    relations: list[NormalisedRelation] = []
    if support_group_id:
        relations.append(
            NormalisedRelation(
                type="OWNED_BY",
                target_source_system="itsm",
                target_source_id=f"group:{support_group_id}",
                target_kind="AssignmentGroup",
                attributes={"group_name": support_group_name or support_group_id},
            )
        )

    return NormalisedRecord(
        tenant_id=tenant_id,
        source_system="itsm",
        source_id=f"server:{sys_id}",
        kind="VM",
        name=name,
        fqdn=fqdn,
        ip=ip_addr,
        mac=mac_addr,
        cloud_id=cloud_id,
        attributes={
            "env": env,
            "tier": tier,
            "os": os_name,
            "itsm_sys_id": sys_id,
            "owner_group": support_group_name,
            "operational_status": extract_sn_display(row.get("operational_status")),
            "sys_updated_on": extract_sn_value(row.get("sys_updated_on")),
        },
        relations=relations,
        observed_at=obs,
    )


def extract_business_service(
    row: dict[str, Any],
    tenant_id: str = "t1",
    observed_at: datetime | None = None,
) -> NormalisedRecord | None:
    """Map ServiceNow cmdb_ci_service row to NormalisedRecord(kind='BusinessService')."""
    obs = observed_at or datetime.now(timezone.utc)
    sys_id = extract_sn_value(row.get("sys_id"))
    name = extract_sn_display(row.get("name"))
    if not sys_id or not name:
        return None

    tier = _map_criticality_to_tier(extract_sn_display(row.get("busines_criticality")))
    owner_id = extract_sn_value(row.get("support_group")) or extract_sn_value(row.get("owned_by"))
    owner_name = extract_sn_display(row.get("support_group")) or extract_sn_display(
        row.get("owned_by")
    )

    relations: list[NormalisedRelation] = []
    if owner_id:
        relations.append(
            NormalisedRelation(
                type="OWNED_BY",
                target_source_system="itsm",
                target_source_id=f"group:{owner_id}",
                target_kind="AssignmentGroup",
                attributes={"group_name": owner_name or owner_id},
            )
        )

    return NormalisedRecord(
        tenant_id=tenant_id,
        source_system="itsm",
        source_id=f"service:{sys_id}",
        kind="BusinessService",
        name=name,
        attributes={
            "tier": tier,
            "itsm_sys_id": sys_id,
            "owner_group": owner_name,
            "operational_status": extract_sn_display(row.get("operational_status")),
        },
        relations=relations,
        observed_at=obs,
    )


def extract_assignment_group(
    row: dict[str, Any],
    tenant_id: str = "t1",
    observed_at: datetime | None = None,
) -> NormalisedRecord | None:
    """Map ServiceNow sys_user_group row to NormalisedRecord(kind='AssignmentGroup')."""
    obs = observed_at or datetime.now(timezone.utc)
    sys_id = extract_sn_value(row.get("sys_id"))
    name = extract_sn_display(row.get("name"))
    if not sys_id or not name:
        return None

    email = extract_sn_display(row.get("email"))
    return NormalisedRecord(
        tenant_id=tenant_id,
        source_system="itsm",
        source_id=f"group:{sys_id}",
        kind="AssignmentGroup",
        name=name,
        attributes={
            "itsm_sys_id": sys_id,
            "escalation_channel": f"mailto:{email}" if email else None,
            "description": extract_sn_display(row.get("description")),
        },
        observed_at=obs,
    )


def extract_ci_relation(row: dict[str, Any]) -> dict[str, str] | None:
    """Extract normalized CI-to-CI relationship tuple from ServiceNow cmdb_rel_ci."""
    parent_id = extract_sn_value(row.get("parent"))
    child_id = extract_sn_value(row.get("child"))
    rel_type_raw = (extract_sn_display(row.get("type")) or "DEPENDS_ON").lower()
    if not parent_id or not child_id:
        return None

    if "support" in rel_type_raw or "used by" in rel_type_raw:
        rel_type = "SUPPORTS"
    elif "runs on" in rel_type_raw or "hosted" in rel_type_raw:
        rel_type = "RUNS_ON"
    else:
        rel_type = "DEPENDS_ON"

    return {
        "sys_id": extract_sn_value(row.get("sys_id")) or f"{parent_id}:{child_id}",
        "parent_sys_id": parent_id,
        "parent_name": extract_sn_display(row.get("parent")) or parent_id,
        "child_sys_id": child_id,
        "child_name": extract_sn_display(row.get("child")) or child_id,
        "rel_type": rel_type,
    }


def extract_change_request(
    row: dict[str, Any],
    tenant_id: str = "t1",
    observed_at: datetime | None = None,
) -> NormalisedRecord | None:
    """Map ServiceNow change_request row to NormalisedRecord(kind='Change')."""
    obs = observed_at or datetime.now(timezone.utc)
    sys_id = extract_sn_value(row.get("sys_id"))
    number = extract_sn_display(row.get("number")) or sys_id
    if not sys_id or not number:
        return None

    state = extract_sn_display(row.get("state")) or "New"
    chg_type = extract_sn_display(row.get("type")) or "Normal"
    short_desc = extract_sn_display(row.get("short_description")) or number
    ci_sys_id = extract_sn_value(row.get("cmdb_ci"))
    ci_name = extract_sn_display(row.get("cmdb_ci"))

    is_active = state.lower() in ("implement", "scheduled", "authorize", "assess", "in progress")
    is_freeze = "freeze" in short_desc.lower() or "blackout" in short_desc.lower()

    relations: list[NormalisedRelation] = []
    if ci_sys_id:
        relations.append(
            NormalisedRelation(
                type="CHANGED_BY",
                target_source_system="itsm",
                target_source_id=f"server:{ci_sys_id}",
                target_kind="VM",
                attributes={"ci_name": ci_name or ci_sys_id},
            )
        )

    return NormalisedRecord(
        tenant_id=tenant_id,
        source_system="itsm",
        source_id=f"change:{sys_id}",
        kind="Change",
        name=number,
        attributes={
            "title": short_desc,
            "type": chg_type,
            "state": state,
            "start_time": extract_sn_value(row.get("start_date")),
            "end_time": extract_sn_value(row.get("end_date")),
            "is_active": is_active,
            "is_freeze": is_freeze,
            "ci_name": ci_name,
            "ci_sys_id": ci_sys_id,
        },
        relations=relations,
        observed_at=obs,
    )


def extract_incident_and_vector(
    row: dict[str, Any],
    tenant_id: str = "t1",
    observed_at: datetime | None = None,
) -> tuple[NormalisedRecord | None, VectorDocument | None]:
    """Map ServiceNow incident row to both NormalisedRecord and pgvector VectorDocument."""
    obs = observed_at or datetime.now(timezone.utc)
    sys_id = extract_sn_value(row.get("sys_id"))
    number = extract_sn_display(row.get("number")) or sys_id
    if not sys_id or not number:
        return None, None

    short_desc = extract_sn_display(row.get("short_description")) or number
    description = extract_sn_display(row.get("description")) or ""
    close_notes = extract_sn_display(row.get("close_notes")) or ""
    severity = extract_sn_display(row.get("priority")) or extract_sn_display(row.get("severity")) or "P3"
    state = extract_sn_display(row.get("state")) or "Open"
    ci_sys_id = extract_sn_value(row.get("cmdb_ci"))
    ci_name = extract_sn_display(row.get("cmdb_ci"))
    service_name = extract_sn_display(row.get("business_service"))

    relations: list[NormalisedRelation] = []
    if ci_sys_id:
        relations.append(
            NormalisedRelation(
                type="RAISED_ON",
                target_source_system="itsm",
                target_source_id=f"server:{ci_sys_id}",
                target_kind="VM",
                attributes={"ci_name": ci_name or ci_sys_id},
            )
        )

    rec = NormalisedRecord(
        tenant_id=tenant_id,
        source_system="itsm",
        source_id=f"incident:{sys_id}",
        kind="Incident",
        name=number,
        attributes={
            "title": short_desc,
            "severity": severity,
            "state": state,
            "created_at": extract_sn_value(row.get("sys_created_on")),
            "ci_name": ci_name,
            "ci_sys_id": ci_sys_id,
        },
        relations=relations,
        observed_at=obs,
    )

    content_parts = [p for p in (short_desc, description, close_notes) if p]
    vec_doc = VectorDocument(
        tenant_id=tenant_id,
        doc_id=number,
        doc_type="incident",
        title=short_desc,
        content="\n".join(content_parts),
        service_name=service_name,
        metadata={
            "source_system": "itsm",
            "severity": severity,
            "state": state,
            "affected_ci": ci_name,
            "itsm_sys_id": sys_id,
        },
    )
    return rec, vec_doc


def extract_problem_or_kb_vector(
    row: dict[str, Any],
    doc_type: str,
    tenant_id: str = "t1",
) -> VectorDocument | None:
    """Map ServiceNow problem (RCA) or kb_knowledge (runbook) row to VectorDocument."""
    sys_id = extract_sn_value(row.get("sys_id"))
    number = extract_sn_display(row.get("number")) or sys_id
    title = extract_sn_display(row.get("short_description")) or number
    if not sys_id or not number or not title:
        return None

    if doc_type == "rca":
        body = "\n".join(
            p
            for p in (
                extract_sn_display(row.get("description")),
                extract_sn_display(row.get("cause_notes")),
                extract_sn_display(row.get("fix_notes")),
                extract_sn_display(row.get("workaround")),
            )
            if p
        )
    else:
        body = extract_sn_display(row.get("text")) or title

    return VectorDocument(
        tenant_id=tenant_id,
        doc_id=number,
        doc_type=doc_type,
        title=title,
        content=body or title,
        service_name=extract_sn_display(row.get("business_service")),
        metadata={
            "source_system": "itsm",
            "itsm_sys_id": sys_id,
            "runbook_id": number if doc_type == "runbook" else None,
        },
    )
