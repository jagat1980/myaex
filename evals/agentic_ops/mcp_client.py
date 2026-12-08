"""Async FastMCP Streamable HTTP client with Key Vault Bearer auth and fail-closed safety.

Hard Safety Rule 2: Never log or print secret values.
Hard Safety Rule 5 & 6: Parameterised MCP tools only; tenant_id comes strictly from Bearer token.
"""

import json
import logging
import os
import subprocess
import time
from typing import Any, Protocol

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

from evals.agentic_ops.models import AgentContextBundle, MCPToolCallRecord
from observability.otel import inject_trace_headers

logger = logging.getLogger("evals.agentic_ops.mcp_client")


class MCPContextProvider(Protocol):
    """Protocol for gathering read-only Context Graph facts (enables clean unit test mocking)."""

    async def gather_context(self, ci: str, symptom_text: str) -> AgentContextBundle:
        """Retrieve all 6 estate context tool payloads for a CI."""
        ...


def resolve_mcp_bearer_token(vault_name: str = "kv-cg-nonprod-hf3i3") -> str | None:
    """Resolve MCP Bearer token from env var or Azure Key Vault without logging its value."""
    env_token = os.getenv("MCP_AUTH_TOKEN")
    if env_token and env_token.strip():
        return env_token.strip()

    # 1. Preferred: Azure Key Vault REST API via AzureCliCredential (avoids VM IMDS shadowing)
    try:
        from azure.identity import AzureCliCredential, ChainedTokenCredential, DefaultAzureCredential

        credential = ChainedTokenCredential(
            AzureCliCredential(process_timeout=90),
            DefaultAzureCredential(exclude_managed_identity_credential=False),
        )
        kv_token = credential.get_token("https://vault.azure.net/.default").token
        resp = httpx.get(
            f"https://{vault_name}.vault.azure.net/secrets/mcp-auth-token?api-version=7.4",
            headers={"Authorization": f"Bearer {kv_token}"},
            timeout=15.0,
        )
        if resp.status_code == 200:
            secret_val = str(resp.json().get("value", "")).strip()
            if secret_val:
                return secret_val
        else:
            logger.warning(
                "Key Vault REST secret lookup returned HTTP %s", resp.status_code
            )
    except Exception as exc:
        logger.warning(
            "Key Vault REST token lookup failed (%s); falling back to az CLI.",
            type(exc).__name__,
        )

    # 2. Fallback: az keyvault CLI
    try:
        proc = subprocess.run(
            [
                "az",
                "keyvault",
                "secret",
                "show",
                "--vault-name",
                vault_name,
                "--name",
                "mcp-auth-token",
                "--query",
                "value",
                "-o",
                "tsv",
            ],
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
            shell=(os.name == "nt"),
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    except Exception as exc:
        logger.warning("Could not retrieve MCP token from Azure Key Vault: %s", type(exc).__name__)

    return None


def _extract_provenance(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    """Extract source_system and last_seen provenance fields from a compact MCP JSON response."""
    source = payload.get("source_system")
    last_seen = payload.get("last_seen")

    if isinstance(source, str) or isinstance(last_seen, str):
        return (
            source if isinstance(source, str) else None,
            last_seen if isinstance(last_seen, str) else None,
        )

    # get_ci_context nests provenance under attribute objects (e.g. type.source_system)
    for key in ("type", "owner", "business_service", "env"):
        nested = payload.get(key)
        if isinstance(nested, dict):
            n_src = nested.get("source_system")
            n_seen = nested.get("last_seen")
            if isinstance(n_src, str) or isinstance(n_seen, str):
                return (
                    n_src if isinstance(n_src, str) else None,
                    n_seen if isinstance(n_seen, str) else None,
                )

    # blast_radius / similar_incidents nest provenance inside list items
    for list_key in ("downstream_cis", "results"):
        items = payload.get(list_key)
        if isinstance(items, list) and items and isinstance(items[0], dict):
            first = items[0]
            return (
                str(first["source_system"]) if first.get("source_system") else None,
                str(first["last_seen"]) if first.get("last_seen") else None,
            )

    return None, None


class ContextGraphMCPClient:
    """Live FastMCP Streamable HTTP client targeting the non-prod Context Graph MCP server."""

    def __init__(
        self,
        mcp_url: str = "http://127.0.0.1:3001/mcp",
        bearer_token: str | None = None,
        timeout_seconds: float = 20.0,
    ) -> None:
        self.mcp_url = mcp_url
        self._bearer_token = bearer_token
        self.timeout_seconds = timeout_seconds

    async def _invoke_tool(
        self,
        session: ClientSession,
        tool_name: str,
        arguments: dict[str, Any],
    ) -> MCPToolCallRecord:
        t0 = time.perf_counter()
        try:
            result = await session.call_tool(tool_name, arguments)
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            raw_text = ""
            if result.content:
                first_block = result.content[0]
                raw_text = str(getattr(first_block, "text", "") or "")
            parsed: dict[str, Any] = json.loads(raw_text) if raw_text else {}
            source_system, last_seen = _extract_provenance(parsed)
            return MCPToolCallRecord(
                tool_name=tool_name,
                arguments=arguments,
                latency_ms=latency_ms,
                success=True,
                source_system=source_system,
                last_seen=last_seen,
                payload=parsed,
            )
        except Exception as exc:
            latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return MCPToolCallRecord(
                tool_name=tool_name,
                arguments=arguments,
                latency_ms=latency_ms,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
            )

    async def gather_context(self, ci: str, symptom_text: str) -> AgentContextBundle:
        """Query all 6 read-only MCP tools for the given CI; fail-closed on any connection error."""
        if not self._bearer_token:
            self._bearer_token = resolve_mcp_bearer_token()
        token = self._bearer_token
        if not token:
            return AgentContextBundle(
                target_ci=ci,
                mcp_failed=True,
                failure_reason="Missing MCP Bearer token (set MCP_AUTH_TOKEN or Azure CLI login).",
            )

        headers = inject_trace_headers({"Authorization": f"Bearer {token}"})
        bundle = AgentContextBundle(target_ci=ci)

        try:
            async with httpx.AsyncClient(
                headers=headers,
                timeout=self.timeout_seconds,
            ) as http_client:
                async with streamable_http_client(
                    self.mcp_url,
                    http_client=http_client,  # type: ignore[arg-type]
                ) as streams:
                    read_stream, write_stream, *_ = streams
                    async with ClientSession(read_stream, write_stream) as session:
                        await session.initialize()

                        tool_plan: list[tuple[str, dict[str, Any], str]] = [
                            ("get_ci_context", {"ci": ci}, "ci_context"),
                            ("blast_radius", {"ci": ci, "hops": 2}, "blast_radius"),
                            ("recent_changes", {"ci": ci, "hours": 24}, "recent_changes"),
                            ("backup_status", {"ci": ci}, "backup_status"),
                            (
                                "similar_incidents",
                                {"text": symptom_text[:450], "ci": ci, "k": 3},
                                "similar_incidents",
                            ),
                            ("owner_and_route", {"ci": ci}, "owner_and_route"),
                        ]

                        for tool_name, args, attr_name in tool_plan:
                            record = await self._invoke_tool(session, tool_name, args)
                            bundle.tool_calls.append(record)
                            if record.success:
                                setattr(bundle, attr_name, record.payload)
                            else:
                                bundle.mcp_failed = True
                                bundle.failure_reason = (
                                    f"MCP tool '{tool_name}' failed: {record.error}"
                                )
        except Exception as exc:
            bundle.mcp_failed = True
            bundle.failure_reason = (
                f"MCP connection/authentication failed ({type(exc).__name__}): {exc}"
            )

        return bundle
