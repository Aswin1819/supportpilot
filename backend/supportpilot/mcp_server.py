"""SupportPilot tools as an MCP server (Streamable HTTP on port 8204, path /mcp).

Use case: a merchant's support team uses an MCP host (Claude Desktop, an internal agent,
another vendor's copilot) and wants the *same* governed actions the chat agent has. The
tools here call the same ToolExecutor, so verification, refund limits, the approval queue
and the audit trail are identical; only the channel differs (actor_type="mcp").

Differences from the chat channel, on purpose:
- Tenant is fixed per server deployment (MCP_TENANT); one MCP endpoint per merchant.
- issue_refund needs `confirm=true`: MCP hosts show tool calls to their human before
  running them, so the explicit flag is the confirmation step. Without it you get a preview.
- Results are PII-minimised: emails/names/addresses come back as tokens, because the MCP
  host may forward them to its own LLM.
- Optional static bearer token (MCP_BEARER_TOKEN). Production would use OAuth 2.1 against the
  same IdP (the MCP SDK supports a TokenVerifier); a shared secret keeps the demo simple.

Run:  python -m supportpilot.mcp_server
"""

from __future__ import annotations

import json
import os
import secrets

import uvicorn
from mcp.server.mcpserver import MCPServer
from starlette.applications import Starlette
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from . import db, observability
from .agent.tools import ToolContext, ToolExecutor
from .config import get_settings
from .integrations.adapters import get_integrations
from .redaction import PiiVault

server = MCPServer(
    name="supportpilot",
    instructions="Governed e-commerce support actions for one merchant: order lookup, tracking, policy search, refunds (limit + approval queue enforced server-side), human handoff.",
)


def _run(tool: str, args: dict) -> str:
    s = get_settings()
    tenant_id = db.resolve_tenant(s.mcp_tenant)
    if not tenant_id:
        return json.dumps({"error": "tenant_not_configured"})
    tenant = db.get_tenant(tenant_id)
    with db.tenant_tx(tenant_id) as conn:
        ctx = ToolContext(conn=conn, tenant=tenant, integrations=get_integrations(tenant["store_fixture"]),
                          conversation_id=None, state={}, vault=PiiVault(), actor_type="mcp")
        result = ToolExecutor(ctx).run(tool, args)
    # Tokenize PII in the output; the mapping is discarded (MCP calls are stateless).
    return json.dumps(PiiVault().tokenize_obj(result), default=str)


@server.tool(description="Look up an order by order number and the email address on the order (both must match).")
def lookup_order(order_number: str, email: str) -> str:
    return _run("lookup_order", {"order_number": order_number, "email": email})


@server.tool(description="Carrier, tracking number and shipment status for an order (order number + matching email).")
def track_shipment(order_number: str, email: str) -> str:
    return _run("track_shipment", {"order_number": order_number, "email": email})


@server.tool(description="Search the merchant's return/refund/shipping policies. Returns sections with citation ids.")
def search_policy(query: str) -> str:
    return _run("search_policy", {"query": query})


@server.tool(description=(
    "Refund an order to the original payment method. Without confirm=true returns a preview only. "
    "Amounts above the merchant's automatic limit are queued for supervisor approval, not issued."))
def issue_refund(order_number: str, email: str, amount: float, reason: str, confirm: bool = False) -> str:
    if not confirm:
        return json.dumps({"status": "preview", "message": f"Would refund {amount:.2f} on order {order_number}. Call again with confirm=true to proceed."})
    return _run("issue_refund", {"order_number": order_number, "email": email, "amount": amount, "reason": reason})


@server.tool(description="Create a handoff ticket for a human support agent.")
def handoff_to_human(reason: str) -> str:
    return _run("handoff_to_human", {"reason": reason})


class StaticBearer(BaseHTTPMiddleware):
    """Serves /healthz and, when a token is configured, requires `Authorization: Bearer <token>`."""

    def __init__(self, app, token: str | None):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request, call_next):
        if request.url.path == "/healthz":
            return JSONResponse({"ok": True})
        if self.token and not secrets.compare_digest(request.headers.get("Authorization", ""), f"Bearer {self.token}"):
            return JSONResponse({"error": "unauthorized"}, status_code=401)
        return await call_next(request)


def build_app() -> Starlette:
    s = get_settings()
    s.check_production_safety(mcp=True)  # no token outside local -> refuse to start
    # `host` feeds the SDK's DNS-rebinding protection (allowed Host headers).
    app = server.streamable_http_app(streamable_http_path="/mcp", host=os.getenv("MCP_HOST", "127.0.0.1"))
    app.add_middleware(StaticBearer, token=s.mcp_bearer_token)
    return app


def main() -> None:
    observability.configure("supportpilot-mcp")
    uvicorn.run(build_app(), host=os.getenv("MCP_HOST", "127.0.0.1"), port=int(os.getenv("MCP_PORT") or os.getenv("PORT") or "8204"))


if __name__ == "__main__":
    main()
