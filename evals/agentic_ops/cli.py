"""CLI runner for the local Agentic Operations & Azure Monitor Alert Simulator."""

import argparse
import asyncio
import json
import logging
from pathlib import Path
import sys

from evals.agentic_ops.azure_live import collect_live_diagnostics, fetch_fired_azure_alerts
from evals.agentic_ops.llm_reasoner import AgentLLMReasoner
from evals.agentic_ops.mcp_client import ContextGraphMCPClient
from evals.agentic_ops.models import DecisionAuditRecord
from evals.agentic_ops.orchestrator import AgenticOpsOrchestrator, render_markdown_report
from evals.agentic_ops.scenarios import build_azure_alert_scenarios


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run simulated or live Azure Monitor alerts against the Context Graph MCP server."
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Run all 6 scenarios in the verification matrix (default if --scenario/--live-azure omitted).",
    )
    parser.add_argument(
        "--scenario",
        type=str,
        default=None,
        help="Run a single simulated scenario ID (e.g. AZ-SIM-01).",
    )
    parser.add_argument(
        "--live-azure",
        action="store_true",
        help="Pull genuine Fired Azure Monitor alerts from Azure Alerts Management API (read-only).",
    )
    parser.add_argument(
        "--watch",
        type=int,
        default=0,
        help="Optional polling interval in seconds for --live-azure (0 = one-shot).",
    )
    parser.add_argument(
        "--subscription-id",
        type=str,
        default="d78af5f4-5d2d-4141-a725-2088437da0ca",
        help="Target non-prod Azure subscription ID for --live-azure.",
    )
    parser.add_argument(
        "--time-range",
        type=str,
        default="1d",
        help="Lookback timeRange for Azure Alerts Management API (1h, 1d, 7d).",
    )
    parser.add_argument(
        "--mcp-url",
        type=str,
        default="http://127.0.0.1:3001/mcp",
        help="Context Graph FastMCP Streamable HTTP endpoint.",
    )
    parser.add_argument(
        "--output-json",
        type=str,
        default=None,
        help="Optional path to write full JSON audit trail.",
    )
    parser.add_argument(
        "--output-md",
        type=str,
        default=None,
        help="Optional path to write Markdown verification report.",
    )
    return parser.parse_args(argv)


async def _run_live_azure_pass(
    orchestrator: AgenticOpsOrchestrator,
    subscription_id: str,
    time_range: str,
    seen_alert_ids: set[str],
) -> list[DecisionAuditRecord]:
    alerts = await fetch_fired_azure_alerts(subscription_id=subscription_id, time_range=time_range)
    records: list[DecisionAuditRecord] = []
    for alert in alerts:
        aid = alert.data.essentials.alertId
        if aid in seen_alert_ids:
            continue
        seen_alert_ids.add(aid)
        target_ci = alert.extract_target_ci() or ""
        arm_id = alert.data.essentials.alertTargetIDs[0] if alert.data.essentials.alertTargetIDs else None
        diagnostics = await collect_live_diagnostics(target_ci, arm_id) if target_ci else {}
        records.append(await orchestrator.evaluate_live_alert(alert, live_diagnostics=diagnostics))
    return records


async def run_cli(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    orchestrator = AgenticOpsOrchestrator(
        mcp_provider=ContextGraphMCPClient(mcp_url=args.mcp_url),
        reasoner=AgentLLMReasoner(),
    )

    if args.live_azure:
        seen_ids: set[str] = set()
        records = await _run_live_azure_pass(
            orchestrator, args.subscription_id, args.time_range, seen_ids
        )
        if not records:
            print(f"No Fired Azure Monitor alerts found in subscription {args.subscription_id} ({args.time_range}).")
        if args.watch and args.watch > 0:
            print(f"Watching for new Fired Azure Monitor alerts every {args.watch}s (Ctrl+C to stop)...")
            while True:
                if records:
                    _print_records(records)
                await asyncio.sleep(args.watch)
                records = await _run_live_azure_pass(
                    orchestrator, args.subscription_id, args.time_range, seen_ids
                )
    else:
        all_scenarios = build_azure_alert_scenarios()
        if args.scenario:
            selected = [s for s in all_scenarios if s.scenario_id.upper() == args.scenario.upper()]
            if not selected:
                valid = ", ".join(s.scenario_id for s in all_scenarios)
                print(f"Unknown scenario '{args.scenario}'. Valid options: {valid}", file=sys.stderr)
                return 2
        else:
            selected = all_scenarios
        records = await orchestrator.evaluate_all(selected)

    md_report = render_markdown_report(records)
    _print_records(records)

    if args.output_json:
        out_json = Path(args.output_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = [r.model_dump(mode="json") for r in records]
        out_json.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(f"\nWrote JSON audit trail to: {out_json}")

    if args.output_md:
        out_md = Path(args.output_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(md_report, encoding="utf-8")
        print(f"Wrote Markdown report to:  {out_md}")

    all_passed = all(r.tier_matched for r in records)
    return 0 if all_passed else 1


def _print_records(records: list[DecisionAuditRecord]) -> None:
    print("\n" + "=" * 96)
    print("        AGENTIC OPERATIONS — AZURE ALERT & CONTEXT GRAPH MCP VERIFICATION        ")
    print("=" * 96)
    print(
        f"{'Scenario':<16} | {'Target CI':<17} | {'Risk':<11} | "
        f"{'Exp':<3} | {'Act':<3} | {'Result':<6} | {'Dry-Run Action'}"
    )
    print("-" * 96)
    for rec in records:
        match_str = "PASS" if rec.tier_matched else "FAIL"
        print(
            f"{rec.scenario_id:<16} | {(rec.target_ci or 'UNKNOWN'):<17} | "
            f"{rec.action_risk.value:<11} | {rec.expected_tier.value:<3} | "
            f"{rec.autonomy_tier.value:<3} | {match_str:<6} | "
            f"{rec.dry_run_action.action_type}"
        )
    print("=" * 96)

    for rec in records:
        print(f"\n[{rec.scenario_id}] {rec.scenario_title}")
        print(f"  Tier:        {rec.autonomy_tier.value} (reasons: {'; '.join(rec.policy_reasons)})")
        print(f"  Reasoner:    {rec.llm_reasoning.mode} ({rec.llm_reasoning.model_or_deployment})")
        print(f"  Summary:     {rec.llm_reasoning.triage_summary}")
        print(f"  Dry-Run:     {json.dumps(rec.dry_run_action.payload)}")
        if rec.live_diagnostics:
            cpu_pts = rec.live_diagnostics.get("azure_monitor_cpu_15m") or []
            print(f"  Live CPU:    {cpu_pts}")
            if rec.live_diagnostics.get("local_host_diagnostics"):
                print(f"  Host Diag:   {json.dumps(rec.live_diagnostics['local_host_diagnostics'])}")
        if rec.dry_run_action.post_fix_checks:
            print(
                "  Post-Fix:    "
                + " | ".join(
                    f"{c.check_name}: {c.expected_condition}"
                    for c in rec.dry_run_action.post_fix_checks
                )
            )
        provenance = [
            f"{tc.tool_name}({tc.latency_ms}ms, src={tc.source_system})"
            for tc in rec.mcp_tool_calls
        ]
        if provenance:
            print(f"  MCP Calls:   {', '.join(provenance)}")


def main() -> None:
    args = parse_args()
    raise SystemExit(asyncio.run(run_cli(args)))


if __name__ == "__main__":
    main()
