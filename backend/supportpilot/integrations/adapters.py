"""Commerce (Shopify) and Payments (Stripe) adapters.

The agent's tools depend on the two Protocols, not on Shopify or Stripe. A merchant on
BigCommerce or Adyen means a new adapter, not a new agent. Each adapter takes an
httpx transport: the emulator locally, the real network in "real" mode.
"""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Protocol

import httpx

from ..config import Settings, get_settings
from ..money import from_decimal_string
from .emulators import ChaosTransport, ShopifyEmulator, StripeEmulator, load_store_fixtures
from .resilience import CircuitBreaker, ResilientClient, RetryPolicy, UpstreamError


@dataclass
class Order:
    id: str
    name: str
    email: str
    created_at: str
    currency: str
    total_cents: int
    refunded_cents: int
    financial_status: str
    fulfillment_status: str | None
    line_items: list[dict]
    payment_ref: str | None
    customer: dict
    shipping_address: dict


@dataclass
class Shipment:
    carrier: str | None
    tracking_number: str | None
    tracking_url: str | None
    status: str
    estimated_delivery_at: str | None
    delivered_at: str | None


@dataclass
class RefundResult:
    id: str
    amount_cents: int
    status: str
    replayed: bool


class CommerceAdapter(Protocol):
    def find_order(self, order_name: str) -> Order | None: ...
    def get_shipments(self, order_id: str) -> list[Shipment]: ...


class PaymentsAdapter(Protocol):
    def refundable_cents(self, payment_ref: str) -> int: ...
    def create_refund(
        self, payment_ref: str, amount_cents: int, idempotency_key: str, metadata: dict
    ) -> RefundResult: ...


def _cents(price: str, currency: str = "usd") -> int:
    """Shopify prices are decimal strings in major units; convert using the currency's exponent."""
    return from_decimal_string(price, currency)


class ShopifyAdapter:
    def __init__(self, http: ResilientClient, base_url: str, access_token: str, api_version: str = "2025-01"):
        self.http = http
        self.base = f"{base_url.rstrip('/')}/admin/api/{api_version}"
        self.headers = {"X-Shopify-Access-Token": access_token, "Accept": "application/json"}

    def find_order(self, order_name: str) -> Order | None:
        name = order_name if order_name.startswith("#") else f"#{order_name}"
        resp = self.http.request(
            "GET", f"{self.base}/orders.json", params={"name": name, "status": "any"}, headers=self.headers
        )
        if resp.status_code != 200:
            raise UpstreamError("shopify", f"HTTP {resp.status_code}", resp.status_code)
        orders = resp.json().get("orders", [])
        if not orders:
            return None
        o = orders[0]
        pi = next(
            (a["value"] for a in o.get("note_attributes", []) if a.get("name") == "stripe_payment_intent"),
            None,
        )
        return Order(
            id=str(o["id"]),
            name=o["name"],
            email=(o.get("email") or "").lower(),
            created_at=o["created_at"],
            currency=o.get("currency", "USD").lower(),
            total_cents=_cents(o["total_price"], o.get("currency", "USD")),
            refunded_cents=0,  # authoritative refundable amount comes from the payment provider
            financial_status=o.get("financial_status", ""),
            fulfillment_status=o.get("fulfillment_status"),
            line_items=[
                {"title": li["title"], "quantity": li["quantity"], "price": li["price"], "sku": li.get("sku")}
                for li in o.get("line_items", [])
            ],
            payment_ref=pi,
            customer=o.get("customer", {}),
            shipping_address=o.get("shipping_address", {}),
        )

    def get_shipments(self, order_id: str) -> list[Shipment]:
        resp = self.http.request(
            "GET", f"{self.base}/orders/{order_id}/fulfillments.json", headers=self.headers
        )
        if resp.status_code != 200:
            raise UpstreamError("shopify", f"HTTP {resp.status_code}", resp.status_code)
        return [
            Shipment(
                carrier=f.get("tracking_company"),
                tracking_number=f.get("tracking_number"),
                tracking_url=f.get("tracking_url"),
                status=f.get("shipment_status") or f.get("status", "unknown"),
                estimated_delivery_at=f.get("estimated_delivery_at"),
                delivered_at=f.get("delivered_at"),
            )
            for f in resp.json().get("fulfillments", [])
        ]


class StripeAdapter:
    def __init__(self, http: ResilientClient, secret_key: str, base_url: str = "https://api.stripe.com"):
        if not secret_key.startswith("sk_test_"):
            # Hard guard: this project must never move real money.
            raise ValueError("Only Stripe test-mode keys (sk_test_...) are allowed")
        self.http = http
        self.base = base_url.rstrip("/")
        self.headers = {"Authorization": f"Bearer {secret_key}", "Stripe-Version": "2024-06-20"}

    def refundable_cents(self, payment_ref: str) -> int:
        resp = self.http.request(
            "GET",
            f"{self.base}/v1/payment_intents/{payment_ref}",
            params={"expand[]": "latest_charge"},
            headers=self.headers,
        )
        if resp.status_code != 200:
            raise UpstreamError("stripe", f"HTTP {resp.status_code}", resp.status_code, resp.json())
        pi = resp.json()
        charge = pi.get("latest_charge")
        if isinstance(charge, dict):  # real API: refunded total lives on the expanded Charge
            refunded = charge.get("amount_refunded", 0)
        else:  # emulator flattens it onto the PaymentIntent
            refunded = pi.get("amount_refunded", 0)
        return int(pi.get("amount_received", pi["amount"])) - int(refunded)

    def create_refund(
        self, payment_ref: str, amount_cents: int, idempotency_key: str, metadata: dict
    ) -> RefundResult:
        data = {"payment_intent": payment_ref, "amount": str(amount_cents), "reason": "requested_by_customer"}
        data.update({f"metadata[{k}]": str(v) for k, v in metadata.items()})
        resp = self.http.request(
            "POST",
            f"{self.base}/v1/refunds",
            data=data,
            headers={**self.headers, "Idempotency-Key": idempotency_key},
        )
        if resp.status_code != 200:
            raise UpstreamError("stripe", f"HTTP {resp.status_code}", resp.status_code, resp.json())
        r = resp.json()
        return RefundResult(
            id=r["id"],
            amount_cents=r["amount"],
            status=r["status"],
            replayed=resp.headers.get("Idempotent-Replayed") == "true",
        )


# ---------------------------------------------------------------------------- factory
@dataclass
class TenantIntegrations:
    commerce: CommerceAdapter
    payments: PaymentsAdapter
    mode: str  # "emulated" | "real"
    stripe_emulator: StripeEmulator | None = None
    chaos: list[ChaosTransport] | None = None


_cache: dict[str, TenantIntegrations] = {}
_cache_lock = threading.Lock()


def build_integrations(
    store_key: str,
    settings: Settings | None = None,
    *,
    chaos: bool | None = None,
    sleep=None,
    fixtures: dict | None = None,
) -> TenantIntegrations:
    s = settings or get_settings()
    chaos = s.chaos_enabled if chaos is None else chaos
    real_tenant = os.getenv("REAL_INTEGRATIONS_TENANT", "acme")
    policy = RetryPolicy()
    kw = {"sleep": sleep} if sleep else {}

    def wrap(t: httpx.BaseTransport) -> httpx.BaseTransport:
        if not chaos:
            return t
        return ChaosTransport(t, s.chaos_error_rate, s.chaos_429_rate, s.chaos_latency_ms, s.chaos_seed, **kw)

    chaos_layers: list[ChaosTransport] = []
    # Shopify
    if s.use_real_shopify and store_key == real_tenant:
        shop_client = httpx.Client(timeout=10)
        commerce = ShopifyAdapter(
            ResilientClient("shopify", shop_client, policy, CircuitBreaker("shopify"), **kw),
            f"https://{s.shopify_shop_domain}",
            s.shopify_access_token or "",
            s.shopify_api_version,
        )
        mode = "real"
    else:
        t = wrap(httpx.MockTransport(ShopifyEmulator(store_key, fixtures)))
        if isinstance(t, ChaosTransport):
            chaos_layers.append(t)
        commerce = ShopifyAdapter(
            ResilientClient(
                "shopify", httpx.Client(transport=t, timeout=10), policy, CircuitBreaker("shopify"), **kw
            ),
            "https://emulated.myshopify.local",
            "shpat_emulated_token",
        )
        mode = "emulated"
    # Stripe
    stripe_emu = None
    if s.use_real_stripe and store_key == real_tenant:
        payments = StripeAdapter(
            ResilientClient("stripe", httpx.Client(timeout=15), policy, CircuitBreaker("stripe"), **kw),
            s.stripe_secret_key or "",
        )
    else:
        stripe_emu = StripeEmulator(store_key, fixtures)
        t = wrap(httpx.MockTransport(stripe_emu))
        if isinstance(t, ChaosTransport):
            chaos_layers.append(t)
        payments = StripeAdapter(
            ResilientClient(
                "stripe", httpx.Client(transport=t, timeout=15), policy, CircuitBreaker("stripe"), **kw
            ),
            "sk_test_emulated",
            base_url="https://emulated.stripe.local",
        )
    return TenantIntegrations(commerce, payments, mode, stripe_emu, chaos_layers)


def get_integrations(store_key: str) -> TenantIntegrations:
    with _cache_lock:
        if store_key not in _cache:
            _cache[store_key] = build_integrations(store_key)
        return _cache[store_key]


def set_integrations(store_key: str, integ: TenantIntegrations) -> None:
    """Test/eval hook to inject a specific (e.g. chaotic or fresh) integration set."""
    with _cache_lock:
        _cache[store_key] = integ


def clear_integrations() -> None:
    with _cache_lock:
        _cache.clear()


__all__ = [
    "load_store_fixtures",
    "build_integrations",
    "get_integrations",
    "set_integrations",
    "clear_integrations",
]
