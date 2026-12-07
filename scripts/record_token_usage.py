"""Track Azure OpenAI / Foundry token usage and sync docs/TOKEN_USAGE_AND_CAPACITY.md.

Hard Safety Rules:
- Strictly read-only GET requests against Azure Monitor Metrics API.
- Never prints, logs, or writes credentials or secrets.

Usage examples:
  # Re-render the ledger table & FinOps summary in docs/TOKEN_USAGE_AND_CAPACITY.md
  python scripts/record_token_usage.py --sync-md

  # Record token usage from a saved DecisionAuditRecord / realtime_stress_audit.json
  python scripts/record_token_usage.py --from-audit path/to/audit.json --sync-md

  # Pull recent Azure Monitor token totals from myaifoundryus (read-only) and record
  python scripts/record_token_usage.py --from-azure-monitor --hours 1 --sync-md
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = REPO_ROOT / "docs" / "token_usage_ledger.csv"
DEFAULT_MD = REPO_ROOT / "docs" / "TOKEN_USAGE_AND_CAPACITY.md"
START_MARKER = "<!-- TOKEN_LEDGER_START -->"
END_MARKER = "<!-- TOKEN_LEDGER_END -->"

# Global Standard Azure OpenAI retail pricing (USD per 1M tokens)
MODEL_PRICING_PER_1M: dict[str, dict[str, float]] = {
    "gpt-5.1": {"input": 1.25, "cached_input": 0.125, "output": 10.00},
    "gpt-5-mini": {"input": 0.25, "cached_input": 0.025, "output": 2.00},
    "gpt-4.1": {"input": 2.00, "cached_input": 0.50, "output": 8.00},
    "gpt-4.1-mini": {"input": 0.40, "cached_input": 0.10, "output": 1.60},
    "text-embedding-3-small": {"input": 0.02, "cached_input": 0.02, "output": 0.00},
}

# FinOps Guardrails
MONTHLY_SOFT_BUDGET_USD = 25.0
MONTHLY_HARD_BUDGET_USD = 50.0
SINGLE_SHOT_ANOMALY_TOKENS = 5_000
MULTI_TURN_ANOMALY_TOKENS = 25_000
TPM_QUOTA_GPT51 = 125_000
TPM_WARNING_PCT = 80.0

CSV_COLUMNS = [
    "timestamp_utc",
    "run_type",
    "alert_or_job",
    "target_ci",
    "mode",
    "deployment",
    "requests",
    "prompt_tokens",
    "cached_tokens",
    "completion_tokens",
    "total_tokens",
    "estimated_cost_usd",
    "guardrail_status",
    "notes",
]


@dataclass(frozen=True)
class LedgerEntry:
    """One recorded token-consumption entry in docs/token_usage_ledger.csv."""

    timestamp_utc: str
    run_type: str
    alert_or_job: str
    target_ci: str
    mode: str
    deployment: str
    requests: int
    prompt_tokens: int
    cached_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    guardrail_status: str
    notes: str = ""

    def dedup_key(self) -> tuple[str, str, str, int]:
        return (self.timestamp_utc, self.run_type, self.deployment, self.total_tokens)

    def to_row(self) -> dict[str, str]:
        return {
            "timestamp_utc": self.timestamp_utc,
            "run_type": self.run_type,
            "alert_or_job": self.alert_or_job,
            "target_ci": self.target_ci,
            "mode": self.mode,
            "deployment": self.deployment,
            "requests": str(self.requests),
            "prompt_tokens": str(self.prompt_tokens),
            "cached_tokens": str(self.cached_tokens),
            "completion_tokens": str(self.completion_tokens),
            "total_tokens": str(self.total_tokens),
            "estimated_cost_usd": f"{self.estimated_cost_usd:.6f}",
            "guardrail_status": self.guardrail_status,
            "notes": self.notes,
        }


def estimate_cost_usd(
    deployment: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int = 0,
) -> float:
    """Calculate estimated USD cost using Global Standard per-1M token rates."""
    key = deployment.strip().lower()
    rates = MODEL_PRICING_PER_1M.get(key)
    if rates is None:
        # Match by prefix (e.g. gpt-5.1-eastus -> gpt-5.1)
        for model_key, model_rates in MODEL_PRICING_PER_1M.items():
            if key.startswith(model_key):
                rates = model_rates
                break
    if rates is None:
        rates = MODEL_PRICING_PER_1M["gpt-5.1"]

    billable_cached = max(0, min(cached_tokens, prompt_tokens))
    uncached_prompt = max(0, prompt_tokens - billable_cached)
    cost = (
        (uncached_prompt / 1_000_000.0) * rates["input"]
        + (billable_cached / 1_000_000.0) * rates["cached_input"]
        + (max(0, completion_tokens) / 1_000_000.0) * rates["output"]
    )
    return round(cost, 6)


def evaluate_entry_guardrail(
    mode: str,
    total_tokens: int,
    peak_tpm: int | None = None,
) -> str:
    """Evaluate FinOps anomaly & TPM quota flags for a single run."""
    flags: list[str] = []
    mode_norm = mode.strip().lower()
    if mode_norm == "single-shot" and total_tokens > SINGLE_SHOT_ANOMALY_TOKENS:
        flags.append(f"ANOMALY_GT_{SINGLE_SHOT_ANOMALY_TOKENS}_TOK")
    elif mode_norm == "multi-turn" and total_tokens > MULTI_TURN_ANOMALY_TOKENS:
        flags.append(f"ANOMALY_GT_{MULTI_TURN_ANOMALY_TOKENS}_TOK")

    if peak_tpm is not None and peak_tpm > int(TPM_QUOTA_GPT51 * (TPM_WARNING_PCT / 100.0)):
        flags.append("WARN_TPM_GT_80PCT")

    return " | ".join(flags) if flags else "OK"


def evaluate_monthly_budget_status(monthly_cost_usd: float) -> str:
    """Return FinOps budget status badge for a monthly USD total."""
    if monthly_cost_usd >= MONTHLY_HARD_BUDGET_USD:
        return f"HARD_ALERT (>= ${MONTHLY_HARD_BUDGET_USD:.0f}/mo)"
    if monthly_cost_usd >= MONTHLY_SOFT_BUDGET_USD:
        return f"SOFT_WARNING (>= ${MONTHLY_SOFT_BUDGET_USD:.0f}/mo)"
    return f"WITHIN_BUDGET (< ${MONTHLY_SOFT_BUDGET_USD:.0f}/mo soft limit)"


def load_ledger(csv_path: Path = DEFAULT_CSV) -> list[LedgerEntry]:
    """Read existing rows from docs/token_usage_ledger.csv."""
    if not csv_path.exists():
        return []
    entries: list[LedgerEntry] = []
    with csv_path.open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            if not row.get("timestamp_utc"):
                continue
            entries.append(
                LedgerEntry(
                    timestamp_utc=row["timestamp_utc"],
                    run_type=row["run_type"],
                    alert_or_job=row["alert_or_job"],
                    target_ci=row["target_ci"],
                    mode=row["mode"],
                    deployment=row["deployment"],
                    requests=int(row.get("requests") or 1),
                    prompt_tokens=int(row.get("prompt_tokens") or 0),
                    cached_tokens=int(row.get("cached_tokens") or 0),
                    completion_tokens=int(row.get("completion_tokens") or 0),
                    total_tokens=int(row.get("total_tokens") or 0),
                    estimated_cost_usd=float(row.get("estimated_cost_usd") or 0.0),
                    guardrail_status=row.get("guardrail_status") or "OK",
                    notes=row.get("notes") or "",
                )
            )
    return entries


def append_entries(new_entries: list[LedgerEntry], csv_path: Path = DEFAULT_CSV) -> int:
    """Idempotently append new entries to the CSV ledger, skipping exact duplicates."""
    existing = load_ledger(csv_path)
    seen = {e.dedup_key() for e in existing}
    to_add = [e for e in new_entries if e.dedup_key() not in seen]
    if not to_add and csv_path.exists():
        return 0

    all_entries = existing + to_add
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_COLUMNS)
        writer.writeheader()
        for entry in all_entries:
            writer.writerow(entry.to_row())
    return len(to_add)


def parse_audit_json(audit_path: Path, mode: str = "single-shot") -> list[LedgerEntry]:
    """Extract a LedgerEntry from a DecisionAuditRecord or closed-loop audit JSON."""
    raw: dict[str, Any] = json.loads(audit_path.read_text(encoding="utf-8"))
    full_audit = raw.get("full_audit")
    record: dict[str, Any] = full_audit if isinstance(full_audit, dict) else raw
    llm = record.get("llm_reasoning") or {}
    usage = llm.get("token_usage")
    if not isinstance(usage, dict):
        raise ValueError(
            f"No llm_reasoning.token_usage found in {audit_path}. "
            "Use --from-azure-monitor for older runs captured before usage instrumentation."
        )

    deployment = str(llm.get("model_or_deployment") or "gpt-5.1")
    prompt_tok = int(usage.get("prompt_tokens") or 0)
    cached_tok = int(usage.get("cached_tokens") or 0)
    comp_tok = int(usage.get("completion_tokens") or 0)
    total_tok = int(usage.get("total_tokens") or (prompt_tok + comp_tok))
    cost = estimate_cost_usd(deployment, prompt_tok, comp_tok, cached_tok)
    status = evaluate_entry_guardrail(mode, total_tok)
    ts = str(record.get("evaluated_at") or datetime.now(timezone.utc).isoformat())
    return [
        LedgerEntry(
            timestamp_utc=ts,
            run_type="realtime-alert",
            alert_or_job=str(record.get("scenario_title") or record.get("scenario_id") or "live-alert"),
            target_ci=str(record.get("target_ci") or "unknown"),
            mode=mode,
            deployment=deployment,
            requests=1,
            prompt_tokens=prompt_tok,
            cached_tokens=cached_tok,
            completion_tokens=comp_tok,
            total_tokens=total_tok,
            estimated_cost_usd=cost,
            guardrail_status=status,
            notes=f"Tier={record.get('autonomy_tier', 'N/A')} Risk={record.get('action_risk', 'N/A')}",
        )
    ]


def fetch_azure_monitor_entries(
    subscription_id: str,
    resource_group: str,
    account_name: str,
    hours: int = 1,
) -> list[LedgerEntry]:
    """Read-only GET against Azure Monitor Metrics for Azure AI Foundry token totals."""
    import httpx
    from azure.identity import (
        AzureCliCredential,
        ChainedTokenCredential,
        DefaultAzureCredential,
    )

    cred = ChainedTokenCredential(
        AzureCliCredential(process_timeout=90),
        DefaultAzureCredential(),
    )
    token = cred.get_token("https://management.azure.com/.default").token
    headers = {"Authorization": f"Bearer {token}"}
    now = datetime.now(timezone.utc)
    start = now - timedelta(hours=hours)
    timespan = f"{start.strftime('%Y-%m-%dT%H:%M:%SZ')}/{now.strftime('%Y-%m-%dT%H:%M:%SZ')}"
    url = (
        f"https://management.azure.com/subscriptions/{subscription_id}"
        f"/resourceGroups/{resource_group}/providers/Microsoft.CognitiveServices"
        f"/accounts/{account_name}/providers/Microsoft.Insights/metrics"
    )

    by_dep: dict[str, dict[str, int]] = {}
    with httpx.Client(timeout=30.0) as client:
        for metric_name, field in [
            ("ProcessedPromptTokens", "prompt"),
            ("GeneratedTokens", "completion"),
            ("AzureOpenAIRequests", "requests"),
        ]:
            resp = client.get(
                url,
                headers=headers,
                params={
                    "api-version": "2023-10-01",
                    "metricnames": metric_name,
                    "timespan": timespan,
                    "interval": "PT1H" if hours > 1 else "PT5M",
                    "aggregation": "Total",
                    "$filter": "ModelDeploymentName eq '*'",
                },
            )
            resp.raise_for_status()
            payload = resp.json()
            for metric in payload.get("value") or []:
                for ts in metric.get("timeseries") or []:
                    dep = next(
                        (
                            str(mv.get("value"))
                            for mv in (ts.get("metadatavalues") or [])
                            if str(mv.get("name", {}).get("value", "")).lower()
                            == "modeldeploymentname"
                        ),
                        "unknown",
                    )
                    total = int(sum(p.get("total") or 0 for p in (ts.get("data") or [])))
                    if total > 0:
                        by_dep.setdefault(dep, {"prompt": 0, "completion": 0, "requests": 0})
                        by_dep[dep][field] += total

    entries: list[LedgerEntry] = []
    ts_str = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    for dep, counts in sorted(by_dep.items()):
        prompt_tok = counts["prompt"]
        comp_tok = counts["completion"]
        total_tok = prompt_tok + comp_tok
        cost = estimate_cost_usd(dep, prompt_tok, comp_tok)
        mode = "batch-embed" if "embed" in dep.lower() else "single-shot"
        entries.append(
            LedgerEntry(
                timestamp_utc=ts_str,
                run_type="azure-monitor-rollup",
                alert_or_job=f"{account_name}-last-{hours}h",
                target_ci="all-monitored-cis",
                mode=mode,
                deployment=dep,
                requests=max(1, counts["requests"]),
                prompt_tokens=prompt_tok,
                cached_tokens=0,
                completion_tokens=comp_tok,
                total_tokens=total_tok,
                estimated_cost_usd=cost,
                guardrail_status=evaluate_entry_guardrail(mode, total_tok),
                notes=f"Azure Monitor {hours}h rollup ({account_name})",
            )
        )
    return entries


def render_ledger_markdown(entries: list[LedgerEntry]) -> str:
    """Render cumulative summary + Markdown table block for docs/TOKEN_USAGE_AND_CAPACITY.md."""
    total_prompt = sum(e.prompt_tokens for e in entries)
    total_cached = sum(e.cached_tokens for e in entries)
    total_completion = sum(e.completion_tokens for e in entries)
    total_tokens = sum(e.total_tokens for e in entries)
    total_cost = sum(e.estimated_cost_usd for e in entries)
    anomalies = sum(1 for e in entries if e.guardrail_status != "OK")

    # Current calendar month spend (YYYY-MM prefix of latest entry or UTC now)
    month_prefix = (
        entries[-1].timestamp_utc[:7]
        if entries
        else datetime.now(timezone.utc).strftime("%Y-%m")
    )
    month_cost = sum(
        e.estimated_cost_usd for e in entries if e.timestamp_utc.startswith(month_prefix)
    )
    budget_status = evaluate_monthly_budget_status(month_cost)

    lines = [
        START_MARKER,
        f"- **Ledger Source:** [`docs/token_usage_ledger.csv`](token_usage_ledger.csv) ({len(entries)} recorded entries)",
        f"- **Cumulative Recorded Tokens:** **`{total_tokens:,}`** (`{total_prompt:,}` prompt, `{total_cached:,}` cached, `{total_completion:,}` completion)",
        f"- **Cumulative Recorded Cost:** **`${total_cost:.6f}`** | **Current Month (`{month_prefix}`):** **`${month_cost:.4f}`** -> **`{budget_status}`**",
        f"- **Anomaly Flags Triggered:** `{anomalies}`",
        "",
        "| Timestamp (UTC) | Run Type | Alert / Job | Target CI | Mode | Deployment | Reqs | Prompt | Cached | Completion | Total | Est. Cost (USD) | Status |",
        "|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|",
    ]
    for e in entries:
        lines.append(
            f"| `{e.timestamp_utc}` | `{e.run_type}` | {e.alert_or_job} | `{e.target_ci}` | "
            f"`{e.mode}` | `{e.deployment}` | {e.requests} | {e.prompt_tokens:,} | "
            f"{e.cached_tokens:,} | {e.completion_tokens:,} | **{e.total_tokens:,}** | "
            f"${e.estimated_cost_usd:.6f} | `{e.guardrail_status}` |"
        )
    lines.append(END_MARKER)
    return "\n".join(lines)


def sync_markdown_document(
    csv_path: Path = DEFAULT_CSV,
    md_path: Path = DEFAULT_MD,
) -> None:
    """Replace the auto-managed ledger block inside docs/TOKEN_USAGE_AND_CAPACITY.md."""
    entries = load_ledger(csv_path)
    rendered = render_ledger_markdown(entries)
    content = md_path.read_text(encoding="utf-8")
    if START_MARKER not in content or END_MARKER not in content:
        raise ValueError(f"Markers {START_MARKER} / {END_MARKER} not found in {md_path}")
    before = content.split(START_MARKER, 1)[0]
    after = content.split(END_MARKER, 1)[1]
    md_path.write_text(f"{before}{rendered}{after}", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Record Azure OpenAI token usage and sync docs/TOKEN_USAGE_AND_CAPACITY.md."
    )
    parser.add_argument("--csv", type=Path, default=DEFAULT_CSV)
    parser.add_argument("--md", type=Path, default=DEFAULT_MD)
    parser.add_argument("--from-audit", type=Path, default=None)
    parser.add_argument("--mode", choices=["single-shot", "multi-turn", "batch-embed"], default="single-shot")
    parser.add_argument("--from-azure-monitor", action="store_true")
    parser.add_argument("--subscription-id", default="d78af5f4-5d2d-4141-a725-2088437da0ca")
    parser.add_argument("--resource-group", default="asmrg")
    parser.add_argument("--account-name", default="myaifoundryus")
    parser.add_argument("--hours", type=int, default=1)
    parser.add_argument("--sync-md", action="store_true")
    args = parser.parse_args()

    added = 0
    if args.from_audit is not None:
        added += append_entries(parse_audit_json(args.from_audit, mode=args.mode), args.csv)
    if args.from_azure_monitor:
        az_entries = fetch_azure_monitor_entries(
            subscription_id=args.subscription_id,
            resource_group=args.resource_group,
            account_name=args.account_name,
            hours=args.hours,
        )
        added += append_entries(az_entries, args.csv)
    if args.sync_md:
        sync_markdown_document(args.csv, args.md)
        print(f"Synced {args.md} from {args.csv} (added {added} new entries).")
    else:
        print(f"Added {added} new entries to {args.csv}.")


if __name__ == "__main__":
    main()
