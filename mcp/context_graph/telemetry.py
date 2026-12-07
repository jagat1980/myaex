"""OpenTelemetry span instrumentation helper for Context Graph MCP tools."""

from contextlib import contextmanager
import os
from typing import Iterator
from opentelemetry import trace
from opentelemetry.trace import Span

_tracer = trace.get_tracer(os.getenv("OTEL_SERVICE_NAME", "context-graph-mcp"))


@contextmanager
def trace_mcp_tool(
    tool_name: str,
    tenant_id: str,
    actor: str,
    target_ci: str | None = None,
) -> Iterator[Span]:
    """Create an OpenTelemetry span carrying structured MCP tool attributes (zero secrets)."""
    with _tracer.start_as_current_span(f"mcp.tool.{tool_name}") as span:
        span.set_attribute("mcp.tool.name", tool_name)
        span.set_attribute("context_graph.tenant_id", tenant_id)
        span.set_attribute("context_graph.actor", actor)
        if target_ci:
            span.set_attribute("context_graph.target_ci", target_ci)
        yield span
