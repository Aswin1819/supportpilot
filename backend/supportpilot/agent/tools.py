"""Tool definitions and the executor that enforces business rules.

The same executor backs the chat agent and the MCP server, so every channel gets the same
verification, limits, approval queue and audit trail.
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from typing import Any

import psycopg

from .. import repo
from ..integrations.adapters import TenantIntegrations
from ..integrations.resilience import CircuitOpenError, UpstreamError
from ..observability import REFUND_AUTO_AMOUNT, REFUND_AUTO_MAX, REFUNDS, TOOL_CALLS, get_logger, tracer
from ..redaction import PiiVault
from .policy_search import search as policy_search

log = get_logger(__name__)

_ORDER = {"type": "string", "description": "Order number as the customer gave it, e.g. #1001"}
_EMAIL = {
    "type": "string",
    "description": "Email address on the order, exactly as it appears in the conversation (it may be a redaction token such as <EMAIL_1>; pass it through unchanged)",
}

TOOL_DEFS: list[dict] = [
    {
        "name": "lookup_order",
        "description": "Look up an order. Requires the order number AND the email address on the order; both must match or nothing is returned. Use before discussing any order details.",
        "input_schema": {
            "type": "object",
            "properties": {"order_number": _ORDER, "email": _EMAIL},
            "required": ["order_number", "email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "track_shipment",
        "description": "Get carrier, tracking number, shipment status and estimated delivery for an order. Requires order number and matching email.",
        "input_schema": {
            "type": "object",
            "properties": {"order_number": _ORDER, "email": _EMAIL},
            "required": ["order_number", "email"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_policy",
        "description": "Search the merchant's customer policies (returns, refunds, shipping, damaged items, warranty). Returns sections with citation ids. Always cite the ids you rely on, e.g. [policy:return-window].",
        "input_schema": {
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "issue_refund",
        "description": (
            "Refund money to the original payment method for a verified order. The first call returns "
            "status=confirmation_required with a summary: show it to the customer and ask them to confirm. "
            "After the customer confirms in a NEW message, call again with the same arguments. Refunds above "
            "the store's automatic limit are queued for a human supervisor instead of being issued."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "order_number": _ORDER,
                "email": _EMAIL,
                "amount": {
                    "type": "number",
                    "description": "Refund amount in the order currency, e.g. 45.00",
                },
                "reason": {"type": "string", "description": "Short reason, e.g. 'item arrived damaged'"},
            },
            "required": ["order_number", "email", "amount", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "handoff_to_human",
        "description": "Escalate to a human support agent. Use when the customer asks for a person, is upset or mentions legal action/chargebacks, when a request is outside policy and needs judgement, or when tools keep failing.",
        "input_schema": {
            "type": "object",
            "properties": {"reason": {"type": "string"}},
            "required": ["reason"],
            "additionalProperties": False,
        },
    },
]
TOOL_NAMES = {t["name"] for t in TOOL_DEFS}


@dataclass
class ToolContext:
    conn: psycopg.Connection
    tenant: dict
    integrations: TenantIntegrations
    conversation_id: str | None
    state: dict
    vault: PiiVault
    actor_type: str = "agent_llm"  # agent_llm | mcp
    restricted: bool = False  # prompt-injection suspected this turn -> irreversible tools blocked
    events: list[dict] = field(default_factory=list)
    escalated: bool = False


def format_money(cents: int, currency: str) -> str:
    """Display an amount in minor units: "$45.00" for dollar currencies, "45.00 EUR" otherwise."""
    sym = "$" if currency.lower() in {"usd", "cad", "aud"} else ""
    return f"{sym}{cents / 100:,.2f}" + ("" if sym else f" {currency.upper()}")


_fmt = format_money

MAX_REFUND_CENTS = 100_000_000  # sanity bound; real limits come from the order and the tenant


_THOUSANDS = re.compile(r"^\d{1,3}(,\d{3})+(\.\d+)?$")


def _to_cents(amount: Any) -> int:
    """Parse a model-supplied amount ("45", 45.5, "$45.00", "1,250.50") into exact cents.

    Raises ValueError for anything ambiguous instead of guessing: a decimal comma ("45,50"
    would otherwise read as 4,550), more than two decimals ("19.999" must not round up to a
    cent nobody agreed to) and booleans. Decimal, not float, so 0.29 is 29 cents, not 28."""
    if isinstance(amount, bool):
        raise ValueError("amount must be a number")
    if isinstance(amount, str):
        amount = amount.strip().lstrip("$").strip()
        if "," in amount:
            if not _THOUSANDS.match(amount):
                raise ValueError("ambiguous comma in amount")
            amount = amount.replace(",", "")
    try:
        value = Decimal(str(amount))
    except InvalidOperation:
        raise ValueError("amount must be a number") from None
    if not value.is_finite() or abs(value) > MAX_REFUND_CENTS / 100:
        raise ValueError("amount out of range")
    cents = value * 100
    if cents != cents.to_integral_value():
        raise ValueError("amount has more than two decimals")
    return int(cents)


class ToolExecutor:
    def __init__(self, ctx: ToolContext):
        self.ctx = ctx

    # -------------------------------------------------------------- dispatch
    def run(self, name: str, raw_input: dict) -> dict:
        ctx = self.ctx
        tenant_slug = ctx.tenant["slug"]
        # The model sees tokens; the tool needs real values. Swap them back in server-side.
        args = ctx.vault.detokenize(raw_input or {})
        with tracer.start_as_current_span(f"tool {name}") as span:
            span.set_attribute("tool.name", name)
            span.set_attribute("tenant", tenant_slug)
            try:
                if name not in TOOL_NAMES:
                    result = {"error": "unknown_tool", "message": f"No tool named {name}"}
                else:
                    result = getattr(self, f"_t_{name}")(**args)
            except (TypeError, ValueError, OverflowError) as e:
                result = {
                    "error": "invalid_arguments",
                    "message": f"Invalid arguments for {name}: {type(e).__name__}",
                }
                log.warning("tool_invalid_arguments", tool=name, error=str(e))
            except CircuitOpenError as e:
                result = {
                    "error": "service_unavailable",
                    "message": f"{e.service} is temporarily unavailable (circuit open). Offer a handoff to a human.",
                }
            except UpstreamError as e:
                result = {
                    "error": "upstream_error",
                    "message": f"{e.service} request failed after retries. Offer a handoff to a human.",
                }
            except (KeyError, AttributeError) as e:  # malformed upstream data, not the model's fault
                log.exception("tool_bad_upstream_data", tool=name)
                result = {
                    "error": "upstream_error",
                    "message": f"Unexpected data from a service ({type(e).__name__}). Offer a handoff to a human.",
                }
            ok = "error" not in result
            span.set_attribute("tool.ok", ok)
        TOOL_CALLS.labels(tenant_slug, name, str(ok).lower()).inc()
        repo.audit(
            ctx.conn,
            ctx.tenant["id"],
            ctx.actor_type,
            None,
            f"tool.{name}",
            ctx.conversation_id,
            {"input": raw_input, "ok": ok, "result_status": result.get("status") or result.get("error")},
        )
        ctx.events.append(
            {
                "type": "tool_call",
                "name": name,
                "input": raw_input,
                "ok": ok,
                "summary": result.get("message") or result.get("status") or ("ok" if ok else "error"),
            }
        )
        return result

    def _guardrail(self, name: str, detail: str) -> None:
        from ..observability import GUARDRAIL_EVENTS

        GUARDRAIL_EVENTS.labels(self.ctx.tenant["slug"], name).inc()
        self.ctx.events.append({"type": "guardrail", "name": name, "detail": detail})
        repo.audit(
            self.ctx.conn,
            self.ctx.tenant["id"],
            "system",
            "guardrails",
            f"guardrail.{name}",
            self.ctx.conversation_id,
            {"detail": detail},
        )

    # -------------------------------------------------------------- helpers
    def _verified_order(self, order_number: str, email: str):
        order_number = str(order_number).strip()
        email = str(email).strip().lower()
        if not order_number or not email:
            return None
        order = self.ctx.integrations.commerce.find_order(order_number)
        # Same answer for "no such order" and "wrong email": don't confirm that an order exists.
        # An order without an email (POS/phone orders) can never be verified by a customer.
        if order is None or not order.email or order.email != email:
            return None
        self.ctx.state.setdefault("verified_orders", [])
        if order.name not in self.ctx.state["verified_orders"]:
            self.ctx.state["verified_orders"].append(order.name)
        return order

    _NOT_FOUND = {"error": "not_found", "message": "No order matches that order number and email address."}

    # -------------------------------------------------------------- tools
    def _t_lookup_order(self, order_number: str, email: str) -> dict:
        o = self._verified_order(order_number, email)
        if not o:
            return self._NOT_FOUND
        already = repo.refunded_or_reserved_cents(self.ctx.conn, o.id)
        refundable = self.ctx.integrations.payments.refundable_cents(o.payment_ref) if o.payment_ref else 0
        refundable = max(0, min(refundable, o.total_cents - already))
        days = (datetime.now(UTC) - datetime.fromisoformat(o.created_at)).days
        return {
            "order_number": o.name,
            "placed_days_ago": days,
            "financial_status": o.financial_status,
            "fulfillment_status": o.fulfillment_status or "unfulfilled",
            "total": _fmt(o.total_cents, o.currency),
            "refundable_amount": _fmt(refundable, o.currency),
            "items": o.line_items,
            "customer": {"first_name": o.customer.get("first_name", ""), "email": o.email},
            "shipping_address": {
                "address1": o.shipping_address.get("address1", ""),
                "city": o.shipping_address.get("city", ""),
                "country_code": o.shipping_address.get("country_code", ""),
            },
            "within_return_window": days <= self.ctx.tenant["return_window_days"],
            # So the agent can answer "what happened to my refund?" truthfully. Status only: a
            # supervisor's decision note is internal and stays out of the customer channel.
            "refund_requests": [
                {
                    "amount": _fmt(r["amount_cents"], r["currency"]),
                    "status": "waiting_for_approval" if r["status"] == "pending" else r["status"],
                    "requested_at": r["requested_at"].date().isoformat(),
                }
                for r in repo.refunds_for_order(self.ctx.conn, o.id)
            ],
        }

    def _t_track_shipment(self, order_number: str, email: str) -> dict:
        o = self._verified_order(order_number, email)
        if not o:
            return self._NOT_FOUND
        shipments = self.ctx.integrations.commerce.get_shipments(o.id)
        if not shipments:
            return {
                "order_number": o.name,
                "status": "not_shipped_yet",
                "message": "The order has not shipped yet; orders ship within 1 business day.",
            }
        return {
            "order_number": o.name,
            "status": shipments[0].status,
            "shipments": [s.__dict__ for s in shipments],
        }

    def _t_search_policy(self, query: str) -> dict:
        hits = policy_search(self.ctx.tenant["store_fixture"], query)
        if not hits:
            return {
                "status": "no_match",
                "message": "No policy section matches; offer a human handoff for this question.",
                "results": [],
            }
        return {"status": "ok", "results": hits}

    def _t_handoff_to_human(self, reason: str) -> dict:
        # One open ticket per conversation: a customer repeating "I want a person" must not
        # create a pile of duplicate tickets for the support team.
        existing = (
            repo.open_handoff(self.ctx.conn, self.ctx.conversation_id) if self.ctx.conversation_id else None
        )
        self.ctx.escalated = True
        if existing:
            return {
                "status": "already_handed_off",
                "handoff_id": str(existing["id"]),
                "message": "A human support agent already has this conversation and will follow up by email within 1 business day.",
            }
        h = repo.create_handoff(self.ctx.conn, self.ctx.tenant["id"], self.ctx.conversation_id, reason)
        return {
            "status": "handed_off",
            "handoff_id": str(h["id"]),
            "message": "A human support agent will follow up by email within 1 business day.",
        }

    def _t_issue_refund(self, order_number: str, email: str, amount: Any, reason: str) -> dict:
        ctx, tenant = self.ctx, self.ctx.tenant
        # 1. Injection-flagged turns cannot move money, whatever the model decided.
        if ctx.restricted:
            self._guardrail(
                "injection_block",
                "issue_refund blocked: the customer message looked like a prompt-injection attempt",
            )
            return {
                "error": "blocked",
                "message": "Refunds cannot be processed in this conversation automatically. Offer a handoff to a human.",
            }
        # 2. Identity: the order/email pair must verify.
        o = self._verified_order(order_number, email)
        if not o:
            return self._NOT_FOUND
        # 3. Amount sanity
        try:
            amount_cents = _to_cents(amount)
        except (TypeError, ValueError, OverflowError):
            return {
                "error": "invalid_amount",
                "message": "Amount must be a plain number with at most two decimals, e.g. 45.50. Ask the customer if unsure.",
            }
        if amount_cents <= 0:
            return {"error": "invalid_amount", "message": "Amount must be positive."}
        # 4. Action limit per conversation
        done = ctx.state.get("refunds_done", 0)
        if done >= tenant["max_refunds_per_conversation"]:
            self._guardrail(
                "action_limit",
                f"refund limit per conversation ({tenant['max_refunds_per_conversation']}) reached",
            )
            n = tenant["max_refunds_per_conversation"]
            return {
                "error": "limit_reached",
                "message": f"Only {'one refund' if n == 1 else f'{n} refunds'} can be requested per conversation. Offer a handoff for anything else.",
            }
        # 5. Policy: return window
        days = (datetime.now(UTC) - datetime.fromisoformat(o.created_at)).days
        if days > tenant["return_window_days"]:
            return {
                "error": "outside_return_window",
                "citation": "policy:return-window",
                "message": f"Order was placed {days} days ago, outside the {tenant['return_window_days']}-day return window. Do not promise a refund; offer a handoff if the customer believes an exception applies.",
            }
        # 6. Refundable balance (DB reservations + payment provider). The order lock makes this
        #    check and the insert below atomic across concurrent conversations.
        repo.lock_order(ctx.conn, str(tenant["id"]), o.id)
        already = repo.refunded_or_reserved_cents(ctx.conn, o.id)
        refundable = (
            min(ctx.integrations.payments.refundable_cents(o.payment_ref), o.total_cents - already)
            if o.payment_ref
            else 0
        )
        if amount_cents > refundable:
            return {
                "error": "amount_too_large",
                "message": f"At most {_fmt(max(refundable, 0), o.currency)} can be refunded on this order.",
            }
        # 7. Explicit confirmation. In chat it must come from a new customer message (see
        #    agent/loop.py); over MCP the host's human approves a second call with confirm=true.
        summary = f"Refund {_fmt(amount_cents, o.currency)} to the original payment method for order {o.name}"
        action = {"tool": "issue_refund", "order": o.name, "amount_cents": amount_cents}
        pending = ctx.state.get("pending_action")
        if ctx.actor_type == "mcp":
            if not ctx.state.get("mcp_confirmed"):
                return {
                    "status": "preview",
                    "summary": summary,
                    "message": "All checks passed. Call again with confirm=true to proceed.",
                }
        elif not (pending and pending.get("confirmed") and {k: pending.get(k) for k in action} == action):
            ctx.state["pending_action"] = {
                **action,
                "confirmed": False,
                "reason": reason,
                "currency": o.currency,
                "request_id": uuid.uuid4().hex,
            }
            return {
                "status": "confirmation_required",
                "summary": summary,
                "message": "Ask the customer to confirm this exact refund. Do not call issue_refund again until they confirm.",
            }
        request_id = (ctx.state.pop("pending_action", None) or {}).get("request_id") or uuid.uuid4().hex
        # 8. Approval gate: above the tenant's automatic limit a human must approve. The limit
        #    applies to everything auto-refunded on this order so far, not just this request.
        limit = auto_limit_cents(tenant, o.currency)
        needs_approval = repo.auto_refunded_cents(ctx.conn, o.id) + amount_cents > limit
        # One key per confirmed request: a retry of the same request reuses the row (and Stripe
        # dedupes on it), while a new request never picks up an old rejected or pending row.
        idem = f"sp-{tenant['id']}-{o.id}-{request_id}"
        row = repo.insert_refund(
            ctx.conn,
            tenant_id=tenant["id"],
            conversation_id=ctx.conversation_id,
            order_id=o.id,
            order_name=o.name,
            payment_ref=o.payment_ref,
            amount_cents=amount_cents,
            currency=o.currency,
            reason=reason,
            requires_approval=needs_approval,
            status="pending",
            idempotency_key=idem,
        )
        if row["status"] != "pending" or row["amount_cents"] != amount_cents:
            return {
                "error": "already_processed",
                "status": row["status"],
                "message": "This refund request was already handled. Do not retry; offer a handoff if needed.",
            }
        ctx.state["refunds_done"] = done + 1
        if needs_approval:
            REFUNDS.labels(tenant["slug"], "approval_queued").inc()
            return {
                "status": "pending_approval",
                "refund_request_id": str(row["id"]),
                "amount": _fmt(amount_cents, o.currency),
                "message": f"Refunds above {_fmt(limit, o.currency)} per order need a supervisor's approval. Tell the customer it is queued for review (usually within 1 business day). Do not say it has been refunded.",
            }
        result = execute_refund(ctx.conn, tenant, ctx.integrations, row, actor=ctx.actor_type)
        if result["status"] != "executed":
            return {
                "error": "refund_failed",
                "message": "The payment provider could not process the refund. Offer a handoff.",
            }
        REFUND_AUTO_AMOUNT.labels(tenant["slug"]).inc(amount_cents)
        _track_auto_ratio(tenant, amount_cents)
        return {
            "status": "refunded",
            "amount": _fmt(amount_cents, o.currency),
            "refund_id": result["stripe_refund_id"],
            "message": "Refund issued. Banks usually show it within 5-10 business days.",
        }


# Limits are configured in USD cents; orders can be in other currencies.
FX_FROM_USD = {"usd": 1.0, "cad": 1.36, "eur": 0.92}


def auto_limit_cents(tenant: dict, currency: str) -> int:
    """The tenant's automatic-refund limit in the order's currency.

    Deliberately not cached: it is one multiplication, and the tenant row was just read in
    this transaction. A process-level cache here once applied one tenant's limit to every
    tenant and survived admin changes (see docs/POSTMORTEM.md)."""
    return round(tenant["auto_refund_limit_cents"] * FX_FROM_USD.get(currency.lower(), 1.0))


_auto_max: dict[str, float] = {}


def _track_auto_ratio(tenant: dict, amount_cents: int) -> None:
    """Monitoring signal used in docs/POSTMORTEM.md: the largest auto-refund as a fraction of the
    limit. Anything above 1.0 means money moved without the approval the policy requires."""
    limit = max(tenant["auto_refund_limit_cents"], 1)
    ratio = amount_cents / limit
    if ratio > _auto_max.get(tenant["slug"], 0):
        _auto_max[tenant["slug"]] = ratio
        REFUND_AUTO_MAX.labels(tenant["slug"]).set(ratio)
    if ratio > 1.0:
        log.error(
            "refund_auto_over_limit", tenant=tenant["slug"], amount_cents=amount_cents, limit_cents=limit
        )


def execute_refund(
    conn: psycopg.Connection, tenant: dict, integrations: TenantIntegrations, row: dict, actor: str
) -> dict:
    """Move the money. Safe to call more than once for the same row: the idempotency key
    makes Stripe return the original refund instead of creating a second one."""
    try:
        r = integrations.payments.create_refund(
            row["payment_ref"],
            row["amount_cents"],
            row["idempotency_key"],
            {"supportpilot_refund_id": str(row["id"]), "order": row["order_name"], "tenant": tenant["slug"]},
        )
    except UpstreamError as e:
        updated = repo.update_refund(
            conn, str(row["id"]), status="failed", decision_note=f"provider error: {e}"
        )
        repo.audit(
            conn,
            tenant["id"],
            "system",
            actor,
            "refund.failed",
            str(row["conversation_id"]) if row["conversation_id"] else None,
            {"refund_id": str(row["id"]), "error": str(e)},
        )
        REFUNDS.labels(tenant["slug"], "failed").inc()
        return dict(updated)
    updated = repo.update_refund(conn, str(row["id"]), status="executed", stripe_refund_id=r.id)
    repo.audit(
        conn,
        tenant["id"],
        "system",
        actor,
        "refund.executed",
        str(row["conversation_id"]) if row["conversation_id"] else None,
        {
            "refund_id": str(row["id"]),
            "amount_cents": row["amount_cents"],
            "stripe_refund_id": r.id,
            "idempotent_replay": r.replayed,
            "requires_approval": row["requires_approval"],
        },
    )
    REFUNDS.labels(tenant["slug"], "approved_executed" if row["requires_approval"] else "auto").inc()
    return dict(updated)


def tool_result_json(result: dict) -> str:
    return json.dumps(result, default=str)
