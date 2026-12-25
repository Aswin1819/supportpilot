"""Retries, backoff, Retry-After, idempotency and circuit breaking against flaky APIs."""

from __future__ import annotations

import httpx
import pytest

from supportpilot.config import Settings
from supportpilot.integrations.adapters import build_integrations
from supportpilot.integrations.emulators import ChaosTransport, StripeEmulator
from supportpilot.integrations.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    ResilientClient,
    RetryPolicy,
    UpstreamError,
)


def _scripted(statuses: list[int], headers=None):
    calls = []

    def handler(request):
        calls.append(request)
        st = statuses[min(len(calls) - 1, len(statuses) - 1)]
        return httpx.Response(st, json={"n": len(calls)}, headers=(headers or {}) if st == 429 else {})

    return handler, calls


def _client(handler, sleeps, **kw):
    return ResilientClient(
        "svc",
        httpx.Client(transport=httpx.MockTransport(handler)),
        RetryPolicy(max_attempts=4, base_delay_s=0.1),
        sleep=sleeps.append,
        **kw,
    )


def test_retries_5xx_then_succeeds():
    handler, calls = _scripted([503, 502, 200])
    sleeps = []
    r = _client(handler, sleeps).request("GET", "https://x/y")
    assert r.status_code == 200 and len(calls) == 3 and len(sleeps) == 2


def test_honours_retry_after_on_429():
    handler, calls = _scripted([429, 200], headers={"Retry-After": "1.5"})
    sleeps = []
    _client(handler, sleeps).request("GET", "https://x/y")
    assert sleeps == [1.5]


def test_does_not_retry_4xx():
    handler, calls = _scripted([404])
    r = _client(handler, []).request("GET", "https://x/y")
    assert r.status_code == 404 and len(calls) == 1


def test_post_without_idempotency_key_is_not_retried():
    handler, calls = _scripted([503, 200])
    with pytest.raises(UpstreamError):
        _client(handler, []).request("POST", "https://x/y", data={"a": "1"})
    assert len(calls) == 1


def test_post_with_idempotency_key_is_retried():
    handler, calls = _scripted([503, 200])
    r = _client(handler, []).request("POST", "https://x/y", headers={"Idempotency-Key": "k1"})
    assert r.status_code == 200 and len(calls) == 2


def test_circuit_breaker_opens_and_recovers():
    now = [0.0]
    breaker = CircuitBreaker("svc", failure_threshold=2, cooldown_s=30, clock=lambda: now[0])
    handler, calls = _scripted([503])
    c = _client(handler, [], breaker=breaker)
    for _ in range(2):
        with pytest.raises(UpstreamError):
            c.request("GET", "https://x/y")
    assert breaker.state == "open"
    n = len(calls)
    with pytest.raises(CircuitOpenError):
        c.request("GET", "https://x/y")
    assert len(calls) == n  # failed fast, no network call
    now[0] = 31
    assert breaker.state == "half_open"
    c.client = httpx.Client(transport=httpx.MockTransport(_scripted([200])[0]))
    assert c.request("GET", "https://x/y").status_code == 200
    assert breaker.state == "closed"


def test_lost_response_plus_idempotency_key_refunds_exactly_once():
    """The nasty case: Stripe processed the refund but the response was lost (502)."""
    emu = StripeEmulator("acme")

    class LoseFirstResponse(httpx.BaseTransport):
        def __init__(self):
            self.inner = httpx.MockTransport(emu)
            self.n = 0

        def handle_request(self, request):
            resp = self.inner.handle_request(request)
            self.n += 1
            return httpx.Response(502, json={"error": "lost"}) if self.n == 1 else resp

    from supportpilot.integrations.adapters import StripeAdapter

    http = ResilientClient(
        "stripe", httpx.Client(transport=LoseFirstResponse()), RetryPolicy(), sleep=lambda s: None
    )
    stripe = StripeAdapter(http, "sk_test_x", base_url="https://stripe.test")
    r = stripe.create_refund("pi_3Acme1002Jane", 4500, "idem-1", {})
    assert r.replayed is True  # second attempt got the stored response
    assert emu.refund_create_calls == 1  # money moved once
    assert emu.payment_intents["pi_3Acme1002Jane"]["amount_refunded"] == 4500


def test_same_idempotency_key_different_params_rejected():
    emu = StripeEmulator("acme")
    t = httpx.Client(transport=httpx.MockTransport(emu))
    h = {"Authorization": "Bearer sk_test_x", "Idempotency-Key": "k"}
    assert (
        t.post(
            "https://s/v1/refunds", data={"payment_intent": "pi_3Acme1002Jane", "amount": "100"}, headers=h
        ).status_code
        == 200
    )
    r = t.post(
        "https://s/v1/refunds", data={"payment_intent": "pi_3Acme1002Jane", "amount": "200"}, headers=h
    )
    assert r.status_code == 400 and r.json()["error"]["type"] == "idempotency_error"


def test_live_stripe_keys_are_refused():
    from supportpilot.integrations.adapters import StripeAdapter

    with pytest.raises(ValueError):
        StripeAdapter(None, "sk_live_abc")  # type: ignore[arg-type]


def test_whole_stack_survives_chaos():
    """With 30% injected failures (429, 5xx before and after processing) lookups still work
    and refunds still happen exactly once."""
    s = Settings(
        chaos_enabled=True, chaos_error_rate=0.3, chaos_429_rate=0.1, chaos_latency_ms=0, chaos_seed=7
    )
    integ = build_integrations("acme", s, sleep=lambda _s: None)
    ok = 0
    for _ in range(20):
        try:
            if integ.commerce.find_order("#1001"):
                ok += 1
        except UpstreamError:
            pass
    assert ok >= 18
    r = integ.payments.create_refund("pi_3Acme1002Jane", 1000, "chaos-1", {})
    r2 = integ.payments.create_refund("pi_3Acme1002Jane", 1000, "chaos-1", {})
    assert r.id == r2.id
    assert integ.stripe_emulator.refund_create_calls == 1
    injected = sum(sum(c.injected.values()) for c in integ.chaos)
    assert injected > 0
    assert isinstance(integ.chaos[0], ChaosTransport)
