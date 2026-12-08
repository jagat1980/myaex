"""Unit tests for shared OpenTelemetry observability SDK & W3C trace propagation."""

from pathlib import Path
import pytest

from observability import otel


def test_resolve_connection_string_env_and_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    secret_file = tmp_path / "appinsights-connection-string"
    secret_file.write_text("InstrumentationKey=00000000-0000-0000-0000-000000000000", encoding="utf-8")
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING_FILE", str(secret_file))
    assert otel.resolve_connection_string() == "InstrumentationKey=00000000-0000-0000-0000-000000000000"

    # Placeholder value must be ignored
    secret_file.write_text("PLACEHOLDER_SET_IN_KEYVAULT", encoding="utf-8")
    assert otel.resolve_connection_string() is None


def test_init_telemetry_noop_when_no_connection_string(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delenv("APPLICATIONINSIGHTS_CONNECTION_STRING", raising=False)
    monkeypatch.setenv("APPLICATIONINSIGHTS_CONNECTION_STRING_FILE", str(tmp_path / "missing"))
    active = otel.init_telemetry(service_name="unit-test-svc", force=True)
    assert active is False
    otel.flush_telemetry()


def test_trace_context_round_trip_and_metric_recorders() -> None:
    headers: dict[str, str] = {}
    otel.inject_trace_headers(headers)
    ctx = otel.extract_trace_context(
        {"TraceParent": "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"}
    )
    assert ctx is not None

    # All 6-layer metric recorders must execute cleanly in no-op or SDK mode
    otel.record_mcp_tool_metrics("get_ci_context", "t1", 42.5, True, result_count=1)
    otel.record_mcp_tool_metrics("blast_radius", "t1", 120.0, False, result_count=0)
    otel.record_llm_metrics("gpt-5.1", "azure_openai", 2276, 128, 0, 1850.0, True)
    otel.record_policy_decision("L2", "LOW_RISK", anti_flapping=False, fail_closed=False)
    otel.record_ingest_metrics("itsm", "t1", 3100.0, 40, 2, 0, freshness_lag_seconds=15.0)
    otel.record_remediation_metrics("RB-3002", "hybrid_worker", "L2", "succeeded", 18.4, True)
