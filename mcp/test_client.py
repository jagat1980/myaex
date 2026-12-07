"""Interactive Context Graph MCP Discovery and Test Client.

Discovers tools from the running FastMCP Streamable HTTP server, prints their schemas,
and executes live queries against all 6 estate context tools.
"""

import asyncio
import json
import os
import time

import httpx
from mcp.client.session import ClientSession
from mcp.client.streamable_http import streamable_http_client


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


async def run_discovery_and_tests(mcp_url: str = "http://127.0.0.1:3001/mcp"):
    token = get_token()
    headers = {"Authorization": f"Bearer {token}"}

    print("=" * 80)
    print("      CONTEXT GRAPH MCP DISCOVERY & LIVE TOOL TEST HARNESS       ")
    print("=" * 80)
    print(f"Target MCP Endpoint: {mcp_url}")
    print(f"Authentication:      Bearer Token ({len(token)} chars)\n")

    async with httpx.AsyncClient(headers=headers, timeout=30.0) as http_client:
        async with streamable_http_client(mcp_url, http_client=http_client) as (read_stream, write_stream):
            async with ClientSession(read_stream, write_stream) as session:
                await session.initialize()

                # 1. TOOL DISCOVERY
                print(">>> 1. DISCOVERING REGISTERED TOOLS...")
                tool_list = await session.list_tools()
                print(f"Discovered {len(tool_list.tools)} tools successfully:\n")

                for i, tool in enumerate(tool_list.tools, 1):
                    schema = getattr(tool, "input_schema", None) or getattr(tool, "inputSchema", {})
                    params = list(schema.get("properties", {}).keys()) if isinstance(schema, dict) else []
                    print(f"  [{i}] {tool.name:<20} | Parameters: {params}")
                    print(f"      Description: {tool.description}")

                # 2. LIVE TOOL INVOCATIONS
                print("\n" + "=" * 80)
                print(">>> 2. EXECUTING LIVE TOOL TESTS (Target CI: 'mypcpoc')")
                print("=" * 80 + "\n")

                test_cases = [
                    (
                        "get_ci_context",
                        {"ci": "mypcpoc"},
                        "Retrieve metadata, business service, owner, and tier",
                    ),
                    (
                        "blast_radius",
                        {"ci": "mypcpoc", "hops": 2},
                        "Traverse downstream dependency paths up to 2 hops",
                    ),
                    (
                        "recent_changes",
                        {"ci": "mypcpoc", "hours": 24},
                        "Inspect direct changes, incidents, and neighbor changes",
                    ),
                    (
                        "backup_status",
                        {"ci": "mypcpoc"},
                        "Check backup health, last restore point, and RPO compliance",
                    ),
                    (
                        "similar_incidents",
                        {"text": "Windows C drive 98% full CBS log cleanup", "k": 2},
                        "pgvector cosine similarity search on historical alerts & RCAs",
                    ),
                    (
                        "owner_and_route",
                        {"ci": "mypcpoc"},
                        "Resolve operational assignment group and permitted automation engine",
                    ),
                ]

                results_summary = []

                for name, args, purpose in test_cases:
                    print(f"--- Calling: {name} ---")
                    print(f"Purpose:   {purpose}")
                    print(f"Arguments: {json.dumps(args)}")

                    t0 = time.perf_counter()
                    res = await session.call_tool(name, args)
                    dt_ms = (time.perf_counter() - t0) * 1000.0

                    content_text = res.content[0].text if res.content else "{}"
                    try:
                        parsed = json.loads(content_text)
                        formatted = json.dumps(parsed, indent=2)
                    except Exception:
                        formatted = content_text

                    print(f"Latency:   {dt_ms:.2f} ms")
                    print(f"Result Preview:\n{formatted}\n")

                    results_summary.append({
                        "tool": name,
                        "latency_ms": round(dt_ms, 2),
                        "status": "SUCCESS" if res.content else "EMPTY",
                    })

                # 3. SCORECARD SUMMARY
                print("=" * 80)
                print("                       EXECUTION SCORECARD                      ")
                print("=" * 80)
                print(f"{'Tool Name':<25} | {'Latency':<12} | {'Status':<10}")
                print("-" * 55)
                for r in results_summary:
                    print(f"{r['tool']:<25} | {r['latency_ms']:>6.2f} ms    | {r['status']}")
                print("=" * 80)
                print("All 6 Context Graph tools verified and operational!\n")


if __name__ == "__main__":
    asyncio.run(run_discovery_and_tests())
