"""Unit tests for scripts/record_token_usage.py FinOps token ledger and Markdown sync."""

import json
from pathlib import Path

from scripts.record_token_usage import (
    END_MARKER,
    START_MARKER,
    LedgerEntry,
    append_entries,
    estimate_cost_usd,
    evaluate_entry_guardrail,
    evaluate_monthly_budget_status,
    load_ledger,
    parse_audit_json,
    sync_markdown_document,
)


def test_estimate_cost_usd_gpt51_and_cached_tokens() -> None:
    # Matches exact live mypcpoc alert: 2,276 input + 128 output on gpt-5.1
    assert estimate_cost_usd("gpt-5.1", 2276, 128) == 0.004125
    # With 1,000 cached prompt tokens ($0.125/1M vs $1.25/1M)
    cached_cost = estimate_cost_usd("gpt-5.1", 2276, 128, cached_tokens=1000)
    assert cached_cost < 0.004125
    # Embedding model rate ($0.02/1M)
    assert estimate_cost_usd("text-embedding-3-small", 5750, 0) == 0.000115


def test_finops_guardrails_and_budget_thresholds() -> None:
    assert evaluate_entry_guardrail("single-shot", 2404) == "OK"
    assert "ANOMALY_GT_5000_TOK" in evaluate_entry_guardrail("single-shot", 6500)
    assert evaluate_entry_guardrail("multi-turn", 14482) == "OK"
    assert "ANOMALY_GT_25000_TOK" in evaluate_entry_guardrail("multi-turn", 28000)
    assert "WARN_TPM_GT_80PCT" in evaluate_entry_guardrail("multi-turn", 14000, peak_tpm=110_000)

    assert evaluate_monthly_budget_status(14.19).startswith("WITHIN_BUDGET")
    assert evaluate_monthly_budget_status(26.50).startswith("SOFT_WARNING")
    assert evaluate_monthly_budget_status(52.00).startswith("HARD_ALERT")


def test_parse_audit_dedup_and_markdown_sync(tmp_path: Path) -> None:
    audit_file = tmp_path / "audit.json"
    audit_file.write_text(
        json.dumps(
            {
                "scenario_id": "LIVE-test",
                "scenario_title": "Live Azure Alert: cpu-high",
                "target_ci": "mypcpoc",
                "autonomy_tier": "L2",
                "action_risk": "LOW_RISK",
                "evaluated_at": "2026-12-07T18:00:00Z",
                "llm_reasoning": {
                    "model_or_deployment": "gpt-5.1",
                    "token_usage": {
                        "prompt_tokens": 2276,
                        "cached_tokens": 276,
                        "completion_tokens": 128,
                        "total_tokens": 2404,
                    },
                },
            }
        ),
        encoding="utf-8",
    )

    entries = parse_audit_json(audit_file, mode="single-shot")
    assert len(entries) == 1
    assert entries[0].total_tokens == 2404
    assert entries[0].guardrail_status == "OK"

    csv_path = tmp_path / "ledger.csv"
    assert append_entries(entries, csv_path) == 1
    # Re-appending the same entry is idempotent
    assert append_entries(entries, csv_path) == 0
    loaded = load_ledger(csv_path)
    assert len(loaded) == 1
    assert isinstance(loaded[0], LedgerEntry)

    md_path = tmp_path / "tracker.md"
    md_path.write_text(f"# Header\n{START_MARKER}\nold\n{END_MARKER}\nFooter\n", encoding="utf-8")
    sync_markdown_document(csv_path, md_path)
    updated = md_path.read_text(encoding="utf-8")
    assert "Live Azure Alert: cpu-high" in updated
    assert "2,404" in updated
    assert "WITHIN_BUDGET" in updated
    assert "Footer" in updated
