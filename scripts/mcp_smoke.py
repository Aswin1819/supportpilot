"""Connect to the running MCP server with the official MCP Python client and exercise it.

python scripts/mcp_smoke.py [--url http://localhost:8204/mcp] [--token dev-mcp-token]
"""

from __future__ import annotations

import argparse
import json

import anyio
from mcp import Client
from mcp.client.oauth._bearer import BearerAuth


async def main(url: str, token: str | None) -> None:
    async with Client(url, auth=BearerAuth(token) if token else None) as c:
        tools = (await c.list_tools()).tools
        print("tools:", ", ".join(t.name for t in tools))

        async def call(name, args):
            r = await c.call_tool(name, args)
            out = json.loads(r.content[0].text)
            print(f"\n> {name}({json.dumps(args)})\n{json.dumps(out, indent=2)[:700]}")
            return out

        await call("track_shipment", {"order_number": "#1001", "email": "jane.doe@example.com"})
        await call("search_policy", {"query": "return window"})
        await call(
            "issue_refund",
            {
                "order_number": "#1003",
                "email": "raj.patel@example.com",
                "amount": 250,
                "reason": "MCP smoke test",
            },
        )
        out = await call(
            "issue_refund",
            {
                "order_number": "#1003",
                "email": "raj.patel@example.com",
                "amount": 250,
                "reason": "MCP smoke test",
                "confirm": True,
            },
        )
        assert out.get("status") in {"pending_approval", None} or "error" in out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8204/mcp")
    ap.add_argument("--token", default="dev-mcp-token")
    a = ap.parse_args()
    anyio.run(main, a.url, a.token)
