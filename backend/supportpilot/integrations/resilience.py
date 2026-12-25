"""Resilience for third-party HTTP calls: retries with backoff, Retry-After, circuit breaker.

Rules (the ones a reviewer will ask about):
- Retry only what is safe: GET always; POST only when it carries an Idempotency-Key, because
  then the provider guarantees a retried request will not create a second refund.
- Retry 429 and 5xx and transport errors. Never retry other 4xx (it will not get better).
- On 429, honour Retry-After (capped), otherwise exponential backoff with full jitter.
- Circuit breaker: after N consecutive failed *calls* (retries already exhausted) we stop
  calling for `cooldown` seconds and fail fast. Then one trial call (half-open) decides.
"""

from __future__ import annotations

import random
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

import httpx

from ..observability import BREAKER_STATE, HTTP_UPSTREAM, UPSTREAM_RETRIES, get_logger, tracer

log = get_logger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


class UpstreamError(Exception):
    """Raised when a third-party call fails after retries (or fails fast, breaker open)."""

    def __init__(self, service: str, message: str, status: int | None = None, body: dict | None = None):
        super().__init__(f"{service}: {message}")
        self.service = service
        self.status = status
        self.body = body or {}


class CircuitOpenError(UpstreamError):
    pass


@dataclass
class CircuitBreaker:
    service: str
    failure_threshold: int = 5
    cooldown_s: float = 30.0
    clock: Callable[[], float] = time.monotonic
    _failures: int = 0
    _opened_at: float | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock)

    @property
    def state(self) -> str:
        if self._opened_at is None:
            return "closed"
        if self.clock() - self._opened_at >= self.cooldown_s:
            return "half_open"
        return "open"

    def before_call(self) -> None:
        if self.state == "open":
            raise CircuitOpenError(self.service, "circuit open, failing fast")

    def record_success(self) -> None:
        with self._lock:
            self._failures = 0
            self._opened_at = None
        BREAKER_STATE.labels(self.service).set(0)

    def record_failure(self) -> None:
        with self._lock:
            self._failures += 1
            if self._failures >= self.failure_threshold or self._opened_at is not None:
                # In half-open, a single failure re-opens immediately.
                self._opened_at = self.clock()
                BREAKER_STATE.labels(self.service).set(1)
                log.warning("circuit_opened", service=self.service, failures=self._failures)


@dataclass
class RetryPolicy:
    max_attempts: int = 4
    base_delay_s: float = 0.2
    max_delay_s: float = 2.0
    max_retry_after_s: float = 5.0


class ResilientClient:
    def __init__(
        self,
        service: str,
        client: httpx.Client,
        policy: RetryPolicy | None = None,
        breaker: CircuitBreaker | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ):
        self.service = service
        self.client = client
        self.policy = policy or RetryPolicy()
        self.breaker = breaker or CircuitBreaker(service)
        self.sleep = sleep
        self.rng = rng or random.Random()

    def _backoff(self, attempt: int, resp: httpx.Response | None) -> float:
        if resp is not None and resp.status_code == 429:
            ra = resp.headers.get("Retry-After")
            if ra:
                try:
                    return min(float(ra), self.policy.max_retry_after_s)
                except ValueError:
                    pass
        cap = min(self.policy.max_delay_s, self.policy.base_delay_s * (2**attempt))
        return self.rng.uniform(0, cap)  # full jitter avoids synchronized retry storms

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        headers = kwargs.get("headers") or {}
        idempotent = method.upper() in {"GET", "HEAD"} or any(k.lower() == "idempotency-key" for k in headers)
        attempts = self.policy.max_attempts if idempotent else 1
        self.breaker.before_call()
        last_exc: Exception | None = None
        resp: httpx.Response | None = None
        with tracer.start_as_current_span(f"{self.service} {method} {httpx.URL(url).path}") as span:
            for attempt in range(attempts):
                start = time.perf_counter()
                try:
                    resp = self.client.request(method, url, **kwargs)
                    HTTP_UPSTREAM.labels(self.service, str(resp.status_code)).observe(
                        time.perf_counter() - start
                    )
                except httpx.TransportError as e:
                    HTTP_UPSTREAM.labels(self.service, "transport_error").observe(time.perf_counter() - start)
                    last_exc, resp = e, None
                    reason = type(e).__name__
                else:
                    if resp.status_code not in RETRYABLE_STATUS:
                        span.set_attribute("http.status_code", resp.status_code)
                        span.set_attribute("retry.count", attempt)
                        self.breaker.record_success()
                        return resp
                    reason = str(resp.status_code)
                if attempt + 1 < attempts:
                    delay = self._backoff(attempt, resp)
                    UPSTREAM_RETRIES.labels(self.service, reason).inc()
                    log.info(
                        "upstream_retry",
                        service=self.service,
                        attempt=attempt + 1,
                        reason=reason,
                        delay_s=round(delay, 3),
                    )
                    self.sleep(delay)
            span.set_attribute("retry.count", attempts - 1)
            self.breaker.record_failure()
            if resp is not None:
                body = _safe_json(resp)
                raise UpstreamError(
                    self.service,
                    f"HTTP {resp.status_code} after {attempts} attempt(s)",
                    resp.status_code,
                    body,
                )
            raise UpstreamError(self.service, f"transport error after {attempts} attempt(s): {last_exc}")


def _safe_json(resp: httpx.Response) -> dict:
    try:
        data = resp.json()
        return data if isinstance(data, dict) else {"data": data}
    except Exception:
        return {}
