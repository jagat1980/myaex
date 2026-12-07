"""Unit tests for read-only ServiceNow ITSM connector (recorded fixtures, zero live calls)."""

from datetime import datetime, timezone
import pytest

from connectors.itsm.client import ServiceNowReadOnlyClient
from connectors.itsm.extract import (
    extract_assignment_group,
    extract_business_service,
    extract_change_request,
    extract_ci_relation,
    extract_incident_and_vector,
    extract_problem_or_kb_vector,
    extract_server_ci,
)
from connectors.itsm.models import ServiceNowCredentials

FIXTURE_NOW = datetime(2026, 12, 7, 14, 0, 0, tzinfo=timezone.utc)


@pytest.mark.asyncio
async def test_servicenow_client_blocks_non_get_methods() -> None:
    creds = ServiceNowCredentials(
        url="https://dev503536.service-now.com",
        username="ro_user",
        password="dummy-test-password",
    )
    async with ServiceNowReadOnlyClient(credentials=creds) as client:
        for method in ("POST", "PUT", "PATCH", "DELETE"):
            with pytest.raises(PermissionError, match="Hard Safety Rule 3"):
                await client._request(method, "/api/now/table/incident", {})


def test_extract_server_ci_and_relations() -> None:
    row = {
        "sys_id": {"value": "srv-001", "display_value": "srv-001"},
        "name": {"value": "mypcpoc", "display_value": "mypcpoc"},
        "fqdn": {"value": "mypcpoc.internal", "display_value": "mypcpoc.internal"},
        "ip_address": {"value": "10.240.0.15", "display_value": "10.240.0.15"},
        "environment": {"value": "non-production", "display_value": "non-production"},
        "u_tier": {"value": "Tier-2", "display_value": "Tier-2"},
        "support_group": {"value": "grp-win", "display_value": "CloudOps-Windows"},
    }
    rec = extract_server_ci(row, tenant_id="t1", observed_at=FIXTURE_NOW)
    assert rec is not None
    assert rec.source_system == "itsm"
    assert rec.source_id == "server:srv-001"
    assert rec.name == "mypcpoc"
    assert rec.ip == "10.240.0.15"
    assert rec.attributes["tier"] == "Tier-2"
    assert rec.attributes["owner_group"] == "CloudOps-Windows"
    assert len(rec.relations) == 1
    assert rec.relations[0].type == "OWNED_BY"


def test_extract_business_service_and_group() -> None:
    svc_row = {
        "sys_id": {"value": "svc-001"},
        "name": {"display_value": "E-Commerce"},
        "busines_criticality": {"display_value": "1 - most critical"},
        "support_group": {"value": "grp-app", "display_value": "AppDev-TeamA"},
    }
    svc = extract_business_service(svc_row, tenant_id="t1", observed_at=FIXTURE_NOW)
    assert svc is not None
    assert svc.kind == "BusinessService"
    assert svc.attributes["tier"] == "Tier-1"

    grp_row = {
        "sys_id": {"value": "grp-app"},
        "name": {"display_value": "AppDev-TeamA"},
        "email": {"display_value": "appdev@internal.net"},
    }
    grp = extract_assignment_group(grp_row, tenant_id="t1", observed_at=FIXTURE_NOW)
    assert grp is not None
    assert grp.kind == "AssignmentGroup"
    assert grp.attributes["escalation_channel"] == "mailto:appdev@internal.net"


def test_extract_ci_relation_and_change_freeze() -> None:
    rel = extract_ci_relation(
        {
            "sys_id": {"value": "rel-1"},
            "parent": {"value": "svc-001", "display_value": "POC-Portal"},
            "child": {"value": "srv-001", "display_value": "mypcpoc"},
            "type": {"display_value": "Supported by::Supports"},
        }
    )
    assert rel is not None
    assert rel["rel_type"] == "SUPPORTS"

    chg = extract_change_request(
        {
            "sys_id": {"value": "chg-1"},
            "number": {"display_value": "CHG001001"},
            "short_description": {"display_value": "Year-End Change Freeze Window"},
            "state": {"display_value": "Implement"},
            "type": {"display_value": "Standard"},
            "cmdb_ci": {"value": "srv-001", "display_value": "mypcpoc"},
        },
        observed_at=FIXTURE_NOW,
    )
    assert chg is not None
    assert chg.attributes["is_active"] is True
    assert chg.attributes["is_freeze"] is True


def test_extract_incident_problem_and_kb_vectors() -> None:
    inc_rec, inc_vec = extract_incident_and_vector(
        {
            "sys_id": {"value": "inc-1"},
            "number": {"display_value": "INC0010001"},
            "short_description": {"display_value": "wuauserv hung 100% CPU on mypcpoc"},
            "description": {"display_value": "Windows Update service locked CPU core."},
            "close_notes": {"display_value": "Restarted wuauserv via runbook."},
            "priority": {"display_value": "2 - High"},
            "state": {"display_value": "Resolved"},
            "cmdb_ci": {"value": "srv-001", "display_value": "mypcpoc"},
        },
        observed_at=FIXTURE_NOW,
    )
    assert inc_rec is not None and inc_vec is not None
    assert inc_vec.doc_id == "INC0010001"
    assert inc_vec.doc_type == "incident"

    kb_vec = extract_problem_or_kb_vector(
        {
            "sys_id": {"value": "kb-1"},
            "number": {"display_value": "KB0010005"},
            "short_description": {"display_value": "Runbook: Restart hung wuauserv"},
            "text": {"display_value": "Stop and restart wuauserv safely."},
        },
        doc_type="runbook",
    )
    assert kb_vec is not None
    assert kb_vec.doc_type == "runbook"
    assert kb_vec.metadata["runbook_id"] == "KB0010005"
