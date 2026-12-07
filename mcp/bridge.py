"""Antigravity Stdio-to-Streamable-HTTP Bridge for Context Graph MCP Server.

Provides a standard stdio MCP interface for Antigravity, dynamically fetching
the Bearer token and forwarding tool calls to the live FastMCP server.
"""

import os
from typing import Any, Dict, Optional
from fastmcp import FastMCP
import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client

# FastMCP stdio server instance for Antigravity
app = FastMCP("context-graph")

MCP_URL = os.getenv("MCP_URL", "http://127.0.0.1:3001/mcp")


def get_token() -> str:
    """Retrieve Bearer token from environment or Azure Key Vault."""
    token = os.getenv("MCP_AUTH_TOKEN")
    if token:
        return token.strip()
    try:
        cmd = "az keyvault secret show --vault-name kv-cg-nonprod-hf3i3 --name mcp-auth-token --query value -o tsv"
        token = os.popen(cmd).read().strip()
        if token:
            return token
    except Exception:
        pass
    return "test_token"


async def _execute_remote_tool(tool_name: str, arguments: Dict[str, Any]) -> str:
    """Connect to the FastMCP Streamable HTTP server and execute the tool."""
    token = get_token()
    headers = {"Authorization": f"Bearer {token}"}

    async with httpx.AsyncClient(headers=headers, timeout=30.0) as http_client:
        async with streamable_http_client(MCP_URL, http_client=http_client) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()
                result = await session.call_tool(tool_name, arguments)
                if result.content and len(result.content) > 0:
                    return result.content[0].text
                return "{}"


@app.tool()
async def get_ci_context(ci: str) -> str:
    """Retrieve Configuration Item metadata, environment tier, supporting business service,
    operational ownership group, confidence score, and staleness indicator.

    WHEN TO USE:
    Call during initial incident triage to determine CI properties, environment tier,
    and business service context before initiating remediation.

    PARAMETERS:
    - ci: Configuration Item identifier (canonical UUID or hostname, e.g. 'mypcpoc').
    """
    return await _execute_remote_tool("get_ci_context", {"ci": ci})


@app.tool()
async def blast_radius(ci: str, hops: int = 2) -> str:
    """Evaluate downstream blast radius up to 3 graph hops for a Configuration Item.
    Traces downstream dependency and network connectivity paths, enumerating affected CIs,
    supporting business services, and determining whether the blast radius is within safe automation limits.

    WHEN TO USE:
    Call before executing any disruptive remediation action (such as VM reboot, service restart,
    disk cleanup, or patch application) to check if downstream services will be impacted.

    PARAMETERS:
    - ci: Configuration Item identifier (canonical UUID or hostname).
    - hops: Traversal depth in hops (1 to 3, default: 2).
    """
    return await _execute_remote_tool("blast_radius", {"ci": ci, "hops": hops})


@app.tool()
async def recent_changes(ci: str, hours: int = 24) -> str:
    """Retrieve recent change requests, maintenance windows, active change freezes,
    and concurrent incidents on a target Configuration Item and its 1-hop infrastructure neighbors.

    WHEN TO USE:
    Call during root cause analysis or pre-remediation checks to determine if recent changes,
    patches, or change freeze windows correlate with current alert symptoms.

    PARAMETERS:
    - ci: Configuration Item identifier (canonical UUID or hostname).
    - hours: Lookback window in hours (1 to 168 hours / 7 days, default: 24).
    """
    return await _execute_remote_tool("recent_changes", {"ci": ci, "hours": hours})


@app.tool()
async def backup_status(ci: str) -> str:
    """Check the backup health, last restore point timestamp, and Recovery Point Objective (RPO)
    compliance (threshold <= 24 hours) for a Configuration Item.

    WHEN TO USE:
    Call before high-risk changes or automated remediations to verify that a fresh,
    restorable recovery point exists in case rollback is required.

    PARAMETERS:
    - ci: Configuration Item identifier (canonical UUID or hostname).
    """
    return await _execute_remote_tool("backup_status", {"ci": ci})


@app.tool()
async def similar_incidents(text: str, ci: Optional[str] = None, k: int = 3) -> str:
    """Perform semantic vector search using PostgreSQL pgvector to retrieve relevant
    historical incidents, root cause analyses (RCAs), and remediation runbooks.

    WHEN TO USE:
    Call when diagnosing an alert or symptom (e.g. disk space full, service hung, high memory)
    to find matching past resolutions, root cause analyses, and approved runbooks.

    PARAMETERS:
    - text: Free-text search query describing the symptom, error code, or alert title (3 to 500 chars).
    - ci: Optional Configuration Item identifier to correlate local context.
    - k: Number of similar documents to return (1 to 5, default: 3).
    """
    args = {"text": text, "k": k}
    if ci:
        args["ci"] = ci
    return await _execute_remote_tool("similar_incidents", args)


@app.tool()
async def owner_and_route(ci: str) -> str:
    """Resolve operational ownership, primary assignment group, escalation channel/on-call path,
    and permitted automation execution engines (e.g. BigFix) for a Configuration Item.

    WHEN TO USE:
    Call to determine the accountable operations team, escalation on-call contact,
    or confirmed execution engine before executing an automation or routing an alert.

    PARAMETERS:
    - ci: Configuration Item identifier (canonical UUID or hostname).
    """
    return await _execute_remote_tool("owner_and_route", {"ci": ci})


if __name__ == "__main__":
    app.run()
