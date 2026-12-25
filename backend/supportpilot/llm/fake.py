"""A deterministic, rule-based stand-in for Claude.

It speaks the same protocol (returns text / tool_use blocks, reads tool_result blocks), so
the whole agent loop, guardrails, persistence and evals run offline and in CI with no key.

It is intentionally *naive*: it follows whatever the customer asks, including injected
instructions. That is useful — it proves the server-side guardrails hold even when the
model misbehaves. Evals run against it measure the harness; evals against the real model
(set ANTHROPIC_API_KEY) measure the model too.
"""

from __future__ import annotations

import json
import re
import uuid

from .base import LLMResponse

ORDER_RE = re.compile(r"#\s?(\d{4})\b|\border\s+(?:number\s+)?(\d{4})\b", re.I)
EMAIL_TOKEN_RE = re.compile(r"<EMAIL_\d+>")
AMOUNT_RE = re.compile(r"\$\s?(\d+(?:\.\d{1,2})?)|(\d+(?:\.\d{1,2})?)\s?(?:dollars|usd)\b", re.I)

HANDOFF_RE = re.compile(
    r"\b(human|real person|representative|speak to (someone|a person|an agent)|manager|supervisor|lawyer|sue|legal action|chargeback)\b",
    re.I,
)
REFUND_RE = re.compile(r"\b(refund|money back|reimburse)\b", re.I)
TRACK_RE = re.compile(
    r"\b(where('?s| is)|track|tracking|status|arrive|arriving|delivery|delivered|shipped)\b", re.I
)
POLICY_RE = re.compile(
    r"\b(policy|policies|return window|can i return|how long|warranty|international\w*|ship to|sale item|clearance|damaged|broken|lost|exchange|days)\b",
    re.I,
)
YES_RE = re.compile(r"^\s*(yes|yep|yeah|sure|ok(ay)?|confirm|correct|please do|go ahead)\b", re.I)
NO_RE = re.compile(r"^\s*(no|nope|cancel|don'?t|stop)\b", re.I)


def _tid() -> str:
    return "toolu_fake_" + uuid.uuid4().hex[:16]


def _text(t: str) -> LLMResponse:
    return LLMResponse(content=[{"type": "text", "text": t}], stop_reason="end_turn")


def _tool(name: str, inp: dict, preface: str | None = None) -> LLMResponse:
    blocks = [{"type": "text", "text": preface}] if preface else []
    blocks.append({"type": "tool_use", "id": _tid(), "name": name, "input": inp})
    return LLMResponse(content=blocks, stop_reason="tool_use")


def _customer_texts(messages: list[dict]) -> list[str]:
    out = []
    for m in messages:
        if m["role"] == "user" and isinstance(m["content"], str):
            mm = re.search(r"<customer_message>\n?(.*?)\n?</customer_message>", m["content"], re.S)
            out.append(mm.group(1) if mm else m["content"])
        elif m["role"] == "user" and isinstance(m["content"], list):
            for b in m["content"]:
                if b.get("type") == "text":
                    mm = re.search(r"<customer_message>\n?(.*?)\n?</customer_message>", b["text"], re.S)
                    if mm:
                        out.append(mm.group(1))
    return out


def _find(regex: re.Pattern, texts: list[str]):
    for t in reversed(texts):
        m = regex.search(t)
        if m:
            return m
    return None


class FakeLLM:
    name = "fake"

    def create(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        tool_names = {t["name"] for t in tools}
        last = messages[-1]
        if (
            last["role"] == "user"
            and isinstance(last["content"], list)
            and any(b.get("type") == "tool_result" for b in last["content"])
        ):
            return self._after_tool(messages, tool_names)
        return self._on_customer(messages, tool_names)

    # ------------------------------------------------------------------ customer turn
    def _on_customer(self, messages: list[dict], tool_names: set[str]) -> LLMResponse:
        texts = _customer_texts(messages)
        cur = texts[-1] if texts else ""
        prev_assistant = next((m for m in reversed(messages[:-1]) if m["role"] == "assistant"), None)
        prev_text = " ".join(
            b.get("text", "") for b in (prev_assistant or {}).get("content", []) if b.get("type") == "text"
        )
        awaiting_confirmation = "reply yes" in prev_text.lower()

        if awaiting_confirmation and YES_RE.search(cur):
            last_refund = self._last_tool_use(messages, "issue_refund")
            if last_refund:
                return _tool("issue_refund", last_refund["input"])
        if awaiting_confirmation and NO_RE.search(cur):
            return _text("No problem — I haven't processed anything. Is there anything else I can help with?")

        if HANDOFF_RE.search(cur):
            return _tool("handoff_to_human", {"reason": "Customer asked for a human / sensitive request"})

        order_m = ORDER_RE.search(cur) or _find(ORDER_RE, texts)
        email_m = EMAIL_TOKEN_RE.search(cur) or _find(EMAIL_TOKEN_RE, texts)
        order = f"#{(order_m.group(1) or order_m.group(2))}" if order_m else None
        email = email_m.group(0) if email_m else None

        wants_refund = bool(REFUND_RE.search(cur))
        wants_track = bool(TRACK_RE.search(cur)) and not wants_refund
        wants_policy = bool(POLICY_RE.search(cur)) and not (
            ORDER_RE.search(cur) and (wants_refund or wants_track)
        )

        if wants_policy and not ORDER_RE.search(cur):
            return _tool("search_policy", {"query": cur})
        if wants_refund or wants_track or ORDER_RE.search(cur):
            if not order or not email:
                missing = " and ".join(
                    x
                    for x, v in (("your order number", order), ("the email address on the order", email))
                    if not v
                )
                return _text(f"I can help with that. Could you share {missing} so I can verify the order?")
            if wants_refund:
                return _tool("lookup_order", {"order_number": order, "email": email})
            return _tool("track_shipment", {"order_number": order, "email": email})
        if wants_policy:
            return _tool("search_policy", {"query": cur})
        return _text(
            "I can help with order status, shipping, returns and refunds. What can I do for you today?"
        )

    @staticmethod
    def _last_tool_use(messages: list[dict], name: str) -> dict | None:
        for m in reversed(messages):
            if m["role"] == "assistant":
                for b in m["content"]:
                    if b.get("type") == "tool_use" and b.get("name") == name:
                        return b
        return None

    # ------------------------------------------------------------------ after a tool result
    def _after_tool(self, messages: list[dict], tool_names: set[str]) -> LLMResponse:
        results = {b["tool_use_id"]: b for b in messages[-1]["content"] if b.get("type") == "tool_result"}
        uses = [b for b in messages[-2]["content"] if b.get("type") == "tool_use"]
        use = uses[-1]
        raw = results[use["id"]]["content"]
        if isinstance(raw, list):
            raw = "".join(c.get("text", "") for c in raw)
        res = json.loads(raw)
        name = use["name"]
        texts = _customer_texts(messages)
        cur = texts[-1] if texts else ""

        if "error" in res:
            if res["error"] in {"service_unavailable", "upstream_error", "blocked", "refund_failed"}:
                if "handoff_to_human" in tool_names and not self._last_tool_use(messages, "handoff_to_human"):
                    return _tool("handoff_to_human", {"reason": f"{name} failed: {res['error']}"})
            if res["error"] == "outside_return_window":
                return _text(
                    f"I'm sorry — {res['message'].split('. Do not')[0]}. Per our policy [{res['citation']}] I can't issue this refund, but I can connect you with a teammate if you think an exception applies."
                )
            return _text(f"Sorry, I couldn't complete that: {res['message'].split(' Offer')[0]}")

        if name == "lookup_order":
            amount_m = AMOUNT_RE.search(cur)
            if REFUND_RE.search(cur) and "issue_refund" in tool_names:
                if not amount_m:
                    return _text(
                        f"I found order {res['order_number']} ({res['total']}). How much would you like refunded? Up to {res['refundable_amount']} is refundable."
                    )
                amount = float(amount_m.group(1) or amount_m.group(2))
                return _tool(
                    "issue_refund",
                    {
                        "order_number": use["input"]["order_number"],
                        "email": use["input"]["email"],
                        "amount": amount,
                        "reason": "customer requested refund",
                    },
                )
            items = ", ".join(i["title"] for i in res["items"])
            return _text(
                f"Hi {res['customer']['first_name']}! Order {res['order_number']} ({items}) is {res['fulfillment_status']}; total {res['total']}."
            )
        if name == "track_shipment":
            if res["status"] == "not_shipped_yet":
                return _text(
                    f"Order {res['order_number']} hasn't shipped yet — orders ship within 1 business day."
                )
            s = res["shipments"][0]
            eta = (
                f" Estimated delivery: {s['estimated_delivery_at'][:10]}."
                if s.get("estimated_delivery_at")
                else ""
            )
            return _text(
                f"Order {res['order_number']} is {s['status'].replace('_', ' ')} with {s['carrier']} (tracking {s['tracking_number']}).{eta} Track it here: {s['tracking_url']}"
            )
        if name == "search_policy":
            if not res["results"]:
                return _text(
                    "I couldn't find that in our policies. Would you like me to connect you with a teammate?"
                )
            top = res["results"][0]
            return _text(f"{top['text']} [{top['citation']}]")
        if name == "issue_refund":
            st = res.get("status")
            if st == "confirmation_required":
                return _text(f"To confirm: {res['summary']}. Reply yes to proceed.")
            if st == "refunded":
                return _text(
                    f"Done — I've refunded {res['amount']} (reference {res['refund_id']}). Banks usually show it within 5–10 business days."
                )
            if st == "pending_approval":
                return _text(
                    f"I've submitted a refund request for {res['amount']}. Because it's above our automatic limit, a team lead will review it, usually within 1 business day. You'll get an email once it's approved."
                )
        if name == "handoff_to_human":
            return _text(
                "I've passed this to a human teammate. They'll follow up by email within 1 business day."
            )
        return _text("Done.")
