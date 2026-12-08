"""OpenTelemetry span, W3C traceparent middleware, and metric helpers for Context Graph MCP."""

from contextlib import contextmanager
import time
from typing import Any, Iterator
from opentelemetry import context as otel_context
from opentelemetry.trace import Span, SpanKind, Status, StatusCode
from starlette.types import ASGIApp, Receive, Scope, Send

from observability.otel import (
    extract_trace_context,
    get_tracer,
    init_telemetry,
    record_mcp_tool_metrics,
)


def init_mcp_telemetry() -> bool:
    """Bootstrap Azure Monitor OpenTelemetry exporters for context-graph-mcp."""
    return init_telemetry(service_name="context-graph-mcp")


class TraceContextMiddleware:
    """Starlette ASGI middleware extracting W3C traceparent headers for distributed tracing."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        raw_headers = scope.get("headers") or []
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in raw_headers
        }
        parent_ctx = extract_trace_context(headers)
        token = otel_context.attach(parent_ctx)
        path = str(scope.get("path", "/"))
        method = str(scope.get("method", "GET"))
        tracer = get_tracer("context-graph-mcp")
        try:
            with tracer.start_as_current_span(
                f"http.{method} {path}",
                kind=SpanKind.SERVER,
            ) as span:
                span.set_attribute("http.method", method)
                span.set_attribute("http.route", path)
                await self.app(scope, receive, send)
        finally:
            otel_context.detach(token)


@contextmanager
def trace_mcp_tool(
    tool_name: str,
    tenant_id: str,
    actor: str,
    target_ci: str | None = None,
) -> Iterator[Span]:
    """Trace an MCP tool call and automatically emit latency, call, and error metrics."""
    tracer = get_tracer("context-graph-mcp")
    t0 = time.perf_counter()
    success = True
    result_count: dict[str, int] = {"value": 0}
    with tracer.start_as_current_span(f"mcp.tool.{tool_name}") as span:
        span.set_attribute("mcp.tool.name", tool_name)
        span.set_attribute("context_graph.tenant_id", tenant_id)
        span.set_attribute("context_graph.actor", actor)
        if target_ci:
            span.set_attribute("context_graph.target_ci", target_ci)
        try:
            yield span
        except Exception as exc:
            success = False
            span.record_exception(exc)
            span.set_status(Status(StatusCode.ERROR, type(exc).__name__))
            raise
        finally:
            duration_ms = (time.perf_counter() - t0) * 1000.0
            span.set_attribute("mcp.tool.latency_ms", round(duration_ms, 2))
            span.set_attribute("mcp.tool.success", success)
            attrs: Any = getattr(span, "attributes", None)
            if isinstance(attrs, dict) and isinstance(attrs.get("context_graph.result_count"), int):
                result_count["value"] = int(attrs["context_graph.result_count"])
            record_mcp_tool_metrics(
                tool_name=tool_name,
                tenant_id=tenant_id,
                duration_ms=duration_ms,
                success=success,
                result_count=result_count["value"],
            )
