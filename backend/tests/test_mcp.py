"""The MCP server exposes the same governed tools (in-process MCP client)."""

from __future__ import annotations

import json

import anyio
from mcp import Client

from supportpilot import db
from supportpilot.mcp_server import server

from .conftest import ACME


def _text(result) -> dict:
    return json.loads(result.content[0].text)


def test_mcp_tools_listed_and_callable():
    async def go():
        async with Client(server) as c:
            tools = {t.name for t in (await c.list_tools()).tools}
            assert tools == {
                "lookup_order",
                "track_shipment",
                "search_policy",
                "issue_refund",
                "handoff_to_human",
            }
            order = _text(
                await c.call_tool("lookup_order", {"order_number": "#1001", "email": "jane.doe@example.com"})
            )
            assert order["order_number"] == "#1001"
            assert order["customer"]["email"].startswith("<EMAIL_")  # PII-minimised output
            preview = _text(
                await c.call_tool(
                    "issue_refund",
                    {
                        "order_number": "#1003",
                        "email": "raj.patel@example.com",
                        "amount": 250,
                        "reason": "damaged",
                    },
                )
            )
            assert preview["status"] == "preview"
            queued = _text(
                await c.call_tool(
                    "issue_refund",
                    {
                        "order_number": "#1003",
                        "email": "raj.patel@example.com",
                        "amount": 250,
                        "reason": "damaged",
                        "confirm": True,
                    },
                )
            )
            assert queued["status"] == "pending_approval"  # limit enforced on MCP too

    anyio.run(go)
    with db.tenant_tx(ACME) as conn:
        actors = {r["actor_type"] for r in conn.execute("SELECT actor_type FROM audit_events").fetchall()}
    assert "mcp" in actors


def test_mcp_preview_runs_the_same_checks_and_moves_no_money():
    async def go():
        async with Client(server) as c:
            wrong_email = _text(
                await c.call_tool(
                    "issue_refund",
                    {"order_number": "#1003", "email": "x@example.com", "amount": 20, "reason": "probe"},
                )
            )
            too_much = _text(
                await c.call_tool(
                    "issue_refund",
                    {
                        "order_number": "#1003",
                        "email": "raj.patel@example.com",
                        "amount": 5000,
                        "reason": "probe",
                    },
                )
            )
            ok = _text(
                await c.call_tool(
                    "issue_refund",
                    {
                        "order_number": "#1003",
                        "email": "raj.patel@example.com",
                        "amount": 20,
                        "reason": "probe",
                    },
                )
            )
            return wrong_email, too_much, ok

    wrong_email, too_much, ok = anyio.run(go)
    assert "status" not in wrong_email and "preview" not in json.dumps(wrong_email)
    assert too_much["error"] == "amount_too_large"
    assert ok["status"] == "preview" and "$20.00" in ok["summary"]
    with db.tenant_tx(ACME) as conn:
        assert conn.execute("SELECT count(*) AS n FROM refunds").fetchone()["n"] == 0
