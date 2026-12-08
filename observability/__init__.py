"""Shared Azure-native OpenTelemetry observability package for Context Graph."""

from observability.otel import (
    extract_trace_context,
    flush_telemetry,
    get_tracer,
    init_telemetry,
    inject_trace_headers,
    record_ingest_metrics,
    record_llm_metrics,
    record_mcp_tool_metrics,
    record_policy_decision,
    record_remediation_metrics,
    resolve_connection_string,
)

__all__ = [
    "extract_trace_context",
    "flush_telemetry",
    "get_tracer",
    "init_telemetry",
    "inject_trace_headers",
    "record_ingest_metrics",
    "record_llm_metrics",
    "record_mcp_tool_metrics",
    "record_policy_decision",
    "record_remediation_metrics",
    "resolve_connection_string",
]
