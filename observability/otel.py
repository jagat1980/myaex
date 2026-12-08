"""Zero-secret OpenTelemetry SDK bootstrap and 6-layer metric/trace recorders for Azure Monitor.

Hard Safety Rule 2:
- Connection strings are read strictly from APPLICATIONINSIGHTS_CONNECTION_STRING or
  APPLICATIONINSIGHTS_CONNECTION_STRING_FILE (Key Vault CSI mount).
- Connection strings are NEVER printed, logged, or attached to span attributes.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any, Mapping
from opentelemetry import metrics, propagate, trace
from opentelemetry.context import Context
from opentelemetry.trace import Tracer

logger = logging.getLogger("observability.otel")

_INITIALIZED = False
_TRACER_PROVIDER: Any = None
_METER_PROVIDER: Any = None


def resolve_connection_string() -> str | None:
    """Resolve Application Insights connection string from env var or CSI secret file."""
    direct = (os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING") or "").strip()
    if direct and not direct.startswith("PLACEHOLDER"):
        return direct

    file_path = os.getenv(
        "APPLICATIONINSIGHTS_CONNECTION_STRING_FILE",
        "/mnt/secrets-store/appinsights-connection-string",
    ).strip()
    if file_path:
        path = Path(file_path)
        if path.is_file():
            try:
                content = path.read_text(encoding="utf-8").strip()
                if content and not content.startswith("PLACEHOLDER"):
                    return content
            except OSError:
                logger.warning("Unable to read Application Insights secret file at %s", file_path)
    return None


def init_telemetry(service_name: str | None = None, force: bool = False) -> bool:
    """Initialize Azure Monitor OpenTelemetry trace + metric exporters idempotently.

    Returns True when Azure Monitor exporters are active, False when running in no-op mode.
    """
    global _INITIALIZED, _TRACER_PROVIDER, _METER_PROVIDER
    if _INITIALIZED and not force:
        return _TRACER_PROVIDER is not None

    svc = (service_name or os.getenv("OTEL_SERVICE_NAME") or "context-graph").strip()
    env_name = os.getenv("ENVIRONMENT", "nonprod").strip()
    conn_str = resolve_connection_string()
    _INITIALIZED = True

    if not conn_str:
        logger.info("Observability running in local no-op mode for service=%s", svc)
        return False

    try:
        from azure.monitor.opentelemetry.exporter import (
            AzureMonitorMetricExporter,
            AzureMonitorTraceExporter,
        )
        from opentelemetry.sdk.metrics import MeterProvider
        from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor

        resource = Resource.create(
            {
                "service.name": svc,
                "service.namespace": "context-graph",
                "deployment.environment": env_name,
            }
        )

        trace_exporter = AzureMonitorTraceExporter(connection_string=conn_str)
        tracer_provider = TracerProvider(resource=resource)
        tracer_provider.add_span_processor(BatchSpanProcessor(trace_exporter))
        trace.set_tracer_provider(tracer_provider)
        _TRACER_PROVIDER = tracer_provider

        metric_exporter = AzureMonitorMetricExporter(connection_string=conn_str)
        export_ms = int(os.getenv("OTEL_METRIC_EXPORT_INTERVAL_MS", "30000"))
        reader = PeriodicExportingMetricReader(metric_exporter, export_interval_millis=export_ms)
        meter_provider = MeterProvider(resource=resource, metric_readers=[reader])
        metrics.set_meter_provider(meter_provider)
        _METER_PROVIDER = meter_provider

        logger.info("Initialized Azure Monitor OpenTelemetry exporters for service=%s", svc)
        return True
    except Exception as exc:
        logger.warning(
            "Azure Monitor OpenTelemetry initialization skipped (%s); continuing in no-op mode.",
            type(exc).__name__,
        )
        return False


def flush_telemetry(timeout_millis: int = 5000) -> None:
    """Flush buffered spans and metrics cleanly (required for CronJobs and CLI exits)."""
    if _TRACER_PROVIDER is not None:
        try:
            _TRACER_PROVIDER.force_flush(timeout_millis=timeout_millis)
        except Exception:
            pass
    if _METER_PROVIDER is not None:
        try:
            _METER_PROVIDER.force_flush(timeout_millis=timeout_millis)
        except Exception:
            pass


def get_tracer(name: str | None = None) -> Tracer:
    """Return an OpenTelemetry tracer bound to the active global TracerProvider."""
    tracer_name = name if name else (os.getenv("OTEL_SERVICE_NAME") or "context-graph")
    return trace.get_tracer(tracer_name)


def inject_trace_headers(headers: dict[str, str]) -> dict[str, str]:
    """Inject W3C traceparent/tracestate headers into an outbound HTTP header dict."""
    propagate.inject(headers)
    return headers


def extract_trace_context(headers: Mapping[str, str]) -> Context:
    """Extract W3C traceparent/tracestate context from inbound HTTP headers."""
    carrier = {k.lower(): v for k, v in headers.items()}
    return propagate.extract(carrier)


def _meter() -> metrics.Meter:
    return metrics.get_meter("context-graph.observability", version="1.0.0")


def record_mcp_tool_metrics(
    tool_name: str,
    tenant_id: str,
    duration_ms: float,
    success: bool,
    result_count: int = 0,
) -> None:
    """Emit Layer 3 MCP tool latency, call count, and error metrics."""
    meter = _meter()
    attrs = {
        "mcp.tool.name": tool_name,
        "context_graph.tenant_id": tenant_id,
        "status": "ok" if success else "error",
    }
    meter.create_histogram("cg.mcp.tool.duration_ms", unit="ms").record(round(duration_ms, 2), attrs)
    meter.create_counter("cg.mcp.tool.calls").add(1, attrs)
    if not success:
        meter.create_counter("cg.mcp.tool.errors").add(1, attrs)
    meter.create_histogram("cg.mcp.tool.result_count").record(max(0, result_count), attrs)


def record_llm_metrics(
    model: str,
    mode: str,
    prompt_tokens: int,
    completion_tokens: int,
    cached_tokens: int,
    latency_ms: float,
    success: bool,
) -> None:
    """Emit Layer 1/2 Azure OpenAI / Foundry token and latency metrics."""
    meter = _meter()
    attrs = {"llm.model": model, "llm.mode": mode, "status": "ok" if success else "error"}
    meter.create_histogram("cg.llm.latency_ms", unit="ms").record(round(latency_ms, 2), attrs)
    if prompt_tokens > 0:
        meter.create_counter("cg.llm.tokens.prompt").add(prompt_tokens, attrs)
    if completion_tokens > 0:
        meter.create_counter("cg.llm.tokens.completion").add(completion_tokens, attrs)
    if cached_tokens > 0:
        meter.create_counter("cg.llm.tokens.cached").add(cached_tokens, attrs)
    if not success:
        meter.create_counter("cg.llm.errors").add(1, attrs)


def record_policy_decision(
    autonomy_tier: str,
    action_risk: str,
    anti_flapping: bool,
    fail_closed: bool,
) -> None:
    """Emit Layer 2 deterministic AgenticOps autonomy tier and guardrail metrics."""
    meter = _meter()
    attrs = {
        "autonomy_tier": autonomy_tier,
        "action_risk": action_risk,
        "anti_flapping": str(anti_flapping).lower(),
        "fail_closed": str(fail_closed).lower(),
    }
    meter.create_counter("cg.policy.decisions").add(1, attrs)
    if fail_closed:
        meter.create_counter("cg.policy.fail_closed").add(1, attrs)


def record_ingest_metrics(
    source_system: str,
    tenant_id: str,
    duration_ms: float,
    records_read: int,
    records_new: int,
    errors: int,
    freshness_lag_seconds: float = 0.0,
) -> None:
    """Emit Layer 4 connector and graph-writer ingestion performance & freshness metrics."""
    meter = _meter()
    attrs = {
        "source_system": source_system,
        "context_graph.tenant_id": tenant_id,
        "status": "error" if errors > 0 else "ok",
    }
    meter.create_histogram("cg.ingest.duration_ms", unit="ms").record(round(duration_ms, 2), attrs)
    meter.create_counter("cg.ingest.records_read").add(max(0, records_read), attrs)
    meter.create_counter("cg.ingest.records_new").add(max(0, records_new), attrs)
    if errors > 0:
        meter.create_counter("cg.ingest.errors").add(errors, attrs)
    meter.create_histogram("cg.ingest.freshness_lag_seconds", unit="s").record(
        max(0.0, round(freshness_lag_seconds, 2)), attrs
    )


def record_remediation_metrics(
    runbook_id: str,
    adapter: str,
    autonomy_tier: str,
    outcome: str,
    mttr_seconds: float,
    dry_run: bool,
) -> None:
    """Emit Layer 6 zero-trust remediation outcome and MTTR metrics."""
    meter = _meter()
    attrs = {
        "runbook_id": runbook_id,
        "adapter": adapter,
        "autonomy_tier": autonomy_tier,
        "outcome": outcome,
        "dry_run": str(dry_run).lower(),
    }
    meter.create_counter("cg.remediation.runs").add(1, attrs)
    meter.create_histogram("cg.remediation.mttr_seconds", unit="s").record(
        max(0.0, round(mttr_seconds, 2)), attrs
    )
