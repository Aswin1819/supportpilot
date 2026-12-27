"""HTTP-level emulators for Shopify Admin REST and Stripe, plus a chaos layer.

Why HTTP-level and not a `FakeShopifyAdapter` class? Because then the *real* adapter code
(URL building, auth headers, JSON parsing, retries, idempotency keys) runs unchanged in
local mode. Switching to the real APIs only changes the base URL and the transport.

The emulators are `httpx` transports: no server, no ports, deterministic in tests.
"""

from __future__ import annotations

import json
import random
import re
import threading
import time
import uuid
from datetime import UTC, datetime, timedelta
from importlib import resources
from urllib.parse import parse_qs

import httpx

from ..money import from_decimal_string


def load_store_fixtures() -> dict:
    return json.loads(resources.files("supportpilot.data").joinpath("stores.json").read_text("utf-8"))


def _json(status: int, body: dict, headers: dict | None = None) -> httpx.Response:
    return httpx.Response(status, json=body, headers=headers or {})


class ShopifyEmulator:
    """Implements the slice of Shopify Admin REST we use:
    GET /admin/api/{version}/orders.json?name=%231001&status=any
    GET /admin/api/{version}/orders/{id}/fulfillments.json
    """

    def __init__(self, store_key: str, fixtures: dict | None = None, now: datetime | None = None):
        fixtures = fixtures or load_store_fixtures()
        store = fixtures[store_key]
        self.shop = store["shop"]
        now = now or datetime.now(UTC)
        self.orders: list[dict] = []
        for o in store["orders"]:
            o = json.loads(json.dumps(o))
            created = now - timedelta(days=o.pop("days_ago"))
            o["created_at"] = created.isoformat()
            o["currency"] = self.shop["currency"]
            o["admin_graphql_api_id"] = f"gid://shopify/Order/{o['id']}"
            o["note_attributes"] = [{"name": "stripe_payment_intent", "value": o.pop("payment_intent")}]
            o["refunded_cents"] = o.get("refunded_cents", 0)
            for f in o["fulfillments"]:
                f["order_id"] = o["id"]
                f["created_at"] = (created + timedelta(days=1)).isoformat()
                if "estimated_delivery_days" in f:
                    f["estimated_delivery_at"] = (
                        now + timedelta(days=f.pop("estimated_delivery_days"))
                    ).isoformat()
                if f.get("shipment_status") == "delivered":
                    f["delivered_at"] = (created + timedelta(days=3)).isoformat()
            self.orders.append(o)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if not request.headers.get("X-Shopify-Access-Token"):
            return _json(
                401,
                {"errors": "[API] Invalid API key or access token (unrecognized login or wrong password)"},
            )
        path = request.url.path
        headers = {"X-Shopify-Shop-Api-Call-Limit": "1/40"}
        if m := re.fullmatch(r"/admin/api/[\d-]+/orders\.json", path):
            name = request.url.params.get("name")
            orders = [o for o in self.orders if name is None or o["name"] == name or o["name"] == f"#{name}"]
            public = [
                {k: v for k, v in o.items() if k not in {"fulfillments", "refunded_cents"}} for o in orders
            ]
            return _json(200, {"orders": public}, headers)
        if m := re.fullmatch(r"/admin/api/[\d-]+/orders/(\d+)/fulfillments\.json", path):
            oid = int(m.group(1))
            for o in self.orders:
                if o["id"] == oid:
                    return _json(200, {"fulfillments": o["fulfillments"]}, headers)
            return _json(404, {"errors": "Not Found"})
        return _json(404, {"errors": "Not Found"})


class StripeEmulator:
    """Implements:
    GET  /v1/payment_intents/{id}
    POST /v1/refunds   (form-encoded; honours Idempotency-Key exactly like Stripe:
                        same key + same params -> same response; same key + different
                        params -> 400 idempotency_error)
    """

    def __init__(self, store_key: str, fixtures: dict | None = None):
        fixtures = fixtures or load_store_fixtures()
        self.payment_intents: dict[str, dict] = {}
        currency = fixtures[store_key]["shop"].get("currency", "USD").lower()
        for o in fixtures[store_key]["orders"]:
            amount = from_decimal_string(o["total_price"], currency)
            self.payment_intents[o["payment_intent"]] = {
                "id": o["payment_intent"],
                "object": "payment_intent",
                "amount": amount,
                "amount_received": amount,
                "currency": currency,
                "status": "succeeded",
                "latest_charge": "ch_" + o["payment_intent"][3:],
                "amount_refunded": o.get("refunded_cents", 0),
            }
        self.refunds: dict[str, dict] = {}
        self._idempotency: dict[str, tuple[str, httpx.Response]] = {}
        self._lock = threading.Lock()
        self.refund_create_calls = 0  # for tests: how many refunds were *actually* created

    def __call__(self, request: httpx.Request) -> httpx.Response:
        auth = request.headers.get("Authorization", "")
        if not auth.startswith("Bearer sk_test_"):
            return _json(
                401, {"error": {"type": "invalid_request_error", "message": "Invalid API Key provided"}}
            )
        path = request.url.path
        if m := re.fullmatch(r"/v1/payment_intents/([\w]+)", path):
            pi = self.payment_intents.get(m.group(1))
            if not pi:
                return _json(
                    404,
                    {
                        "error": {
                            "type": "invalid_request_error",
                            "code": "resource_missing",
                            "message": "No such payment_intent",
                        }
                    },
                )
            return _json(200, pi)
        if path == "/v1/refunds" and request.method == "POST":
            return self._create_refund(request)
        return _json(404, {"error": {"type": "invalid_request_error", "message": "Unrecognized request URL"}})

    def _create_refund(self, request: httpx.Request) -> httpx.Response:
        body = request.content.decode()
        key = request.headers.get("Idempotency-Key")
        with self._lock:
            if key and key in self._idempotency:
                prev_body, prev_resp = self._idempotency[key]
                if prev_body != body:
                    return _json(
                        400,
                        {
                            "error": {
                                "type": "idempotency_error",
                                "message": "Keys for idempotent requests can only be used with the same parameters they were first used with.",
                            }
                        },
                    )
                return httpx.Response(
                    prev_resp.status_code,
                    content=prev_resp.content,
                    headers={**prev_resp.headers, "Idempotent-Replayed": "true"},
                )
            form = {k: v[0] for k, v in parse_qs(body).items()}
            pi = self.payment_intents.get(form.get("payment_intent", ""))
            if not pi:
                resp = _json(
                    404,
                    {
                        "error": {
                            "type": "invalid_request_error",
                            "code": "resource_missing",
                            "message": "No such payment_intent",
                        }
                    },
                )
            else:
                amount = int(form.get("amount", pi["amount"] - pi["amount_refunded"]))
                if amount <= 0 or amount > pi["amount"] - pi["amount_refunded"]:
                    resp = _json(
                        400,
                        {
                            "error": {
                                "type": "invalid_request_error",
                                "code": "amount_too_large",
                                "message": f"Refund amount ({amount}) is greater than unrefunded amount on charge ({pi['amount'] - pi['amount_refunded']})",
                            }
                        },
                    )
                else:
                    pi["amount_refunded"] += amount
                    self.refund_create_calls += 1
                    refund = {
                        "id": "re_" + uuid.uuid4().hex[:24],
                        "object": "refund",
                        "amount": amount,
                        "currency": pi["currency"],
                        "payment_intent": pi["id"],
                        "charge": pi["latest_charge"],
                        "reason": form.get("reason", "requested_by_customer"),
                        "status": "succeeded",
                        "created": int(time.time()),
                        "metadata": {k[9:-1]: v for k, v in form.items() if k.startswith("metadata[")},
                    }
                    self.refunds[refund["id"]] = refund
                    resp = _json(200, refund)
            if key:
                self._idempotency[key] = (body, resp)
            return resp


class ChaosTransport(httpx.BaseTransport):
    """Wraps another transport and misbehaves like a real third party on a bad day:
    random latency, 429 with Retry-After, 502/503, and — the nasty one — a 502 returned
    *after* the request was processed (the response got lost). Only idempotency keys
    make retrying that last case safe.
    """

    def __init__(
        self,
        inner: httpx.BaseTransport,
        error_rate: float = 0.2,
        rate_limit_rate: float = 0.1,
        latency_ms: int = 150,
        seed: int | None = None,
        sleep=time.sleep,
    ):
        self.inner = inner
        self.error_rate = error_rate
        self.rate_limit_rate = rate_limit_rate
        self.latency_ms = latency_ms
        self.rng = random.Random(seed)
        self.sleep = sleep
        self.injected: dict[str, int] = {"429": 0, "5xx_before": 0, "5xx_after": 0}

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if self.latency_ms:
            self.sleep(self.rng.uniform(0, self.latency_ms) / 1000)
        r = self.rng.random()
        if r < self.rate_limit_rate:
            self.injected["429"] += 1
            return httpx.Response(
                429,
                json={
                    "errors": "Exceeded 2 calls per second for api client. Reduce request rates to resume uninterrupted service."
                },
                headers={"Retry-After": "0.5"},
            )
        if r < self.rate_limit_rate + self.error_rate / 2:
            self.injected["5xx_before"] += 1
            return httpx.Response(self.rng.choice([502, 503]), json={"error": "upstream unavailable"})
        resp = self.inner.handle_request(request)
        if r < self.rate_limit_rate + self.error_rate:
            self.injected["5xx_after"] += 1
            resp.read()
            return httpx.Response(502, json={"error": "bad gateway (response lost)"})
        return resp


def mock_transport(handler) -> httpx.MockTransport:
    return httpx.MockTransport(handler)
