"""Unit tests for Stage 6 Validation Components."""

import csv
import os
import pytest
from evals.scenarios import REPLAY_SCENARIOS
from evals.seed_sample_cis import EMBEDDED_SAMPLE_CIS


def test_replay_scenarios_completeness():
    """Verify that exactly 20 incident replay scenarios are defined with full metadata."""
    assert len(REPLAY_SCENARIOS) == 20
    seen_ids = set()
    for s in REPLAY_SCENARIOS:
        assert s.scenario_id.startswith("INC-")
        assert s.scenario_id not in seen_ids
        seen_ids.add(s.scenario_id)
        assert len(s.title) > 0
        assert len(s.alert_query) > 0
        assert len(s.affected_ci) > 0
        assert len(s.expected_root_cause_ci) > 0
        assert len(s.expected_service) > 0
        assert len(s.expected_owner) > 0
        assert len(s.expected_runbook_id) > 0
        assert len(s.expected_rca_id) > 0


def test_sample_csv_has_50_cis():
    """Verify that evals/sample_cis.csv has exactly 50 rows matching expected schema."""
    csv_path = "evals/sample_cis.csv"
    assert os.path.exists(csv_path), f"File {csv_path} does not exist"
    with open(csv_path, mode="r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 50
    for r in rows:
        assert "ci_name" in r and len(r["ci_name"].strip()) > 0
        assert "service" in r and len(r["service"].strip()) > 0
        assert "owner" in r and len(r["owner"].strip()) > 0
        assert "tier" in r and r["tier"].strip() in ["Tier-1", "Tier-2", "Standard"]


def test_embedded_sample_cis_matches_csv():
    """Verify that the embedded sample list matches the CSV."""
    assert len(EMBEDDED_SAMPLE_CIS) == 50
    csv_path = "evals/sample_cis.csv"
    with open(csv_path, mode="r", encoding="utf-8") as f:
        csv_rows = list(csv.DictReader(f))
    for i in range(50):
        assert EMBEDDED_SAMPLE_CIS[i]["ci_name"] == csv_rows[i]["ci_name"]
        assert EMBEDDED_SAMPLE_CIS[i]["service"] == csv_rows[i]["service"]
        assert EMBEDDED_SAMPLE_CIS[i]["owner"] == csv_rows[i]["owner"]
        assert EMBEDDED_SAMPLE_CIS[i]["tier"] == csv_rows[i]["tier"]


def test_percentile_calculation():
    """Verify percentile calculation math."""
    data = list(range(1, 101))  # 1 to 100
    sorted_data = sorted(data)
    idx_p50 = int(len(sorted_data) * 0.50) - 1
    idx_p90 = int(len(sorted_data) * 0.90) - 1
    idx_p95 = int(len(sorted_data) * 0.95) - 1
    assert sorted_data[idx_p50] == 50
    assert sorted_data[idx_p90] == 90
    assert sorted_data[idx_p95] == 95


def test_accuracy_calculation():
    """Verify accuracy pass threshold logic."""
    total = 50
    matches_passing = 48
    matches_failing = 47
    assert (matches_passing / total) * 100.0 >= 95.0
    assert (matches_failing / total) * 100.0 < 95.0
