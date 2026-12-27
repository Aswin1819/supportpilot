"""Structured logs, traces and metrics.

- Logs: JSON lines via structlog. A processor runs every event through the PII redactor, so
  even a careless `log.info("x", email=...)` cannot leak an email into the log pipeline.
- Traces: OpenTelemetry. Spans for HTTP requests, agent turns, LLM calls, tool calls and
  third-party HTTP calls. Exported via OTLP when OTEL_EXPORTER_OTLP_ENDPOINT is set
  (Jaeger in docker-compose, ADOT/X-Ray in AWS); otherwise kept in-process.
- Metrics: Prometheus counters/histograms served at /metrics.
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog
from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from prometheus_client import Counter, Gauge, Histogram

from .config import get_settings
from .redaction import redact_text

# ------------------------------------------------------------------ metrics
AGENT_TURNS = Counter("supportpilot_agent_turns_total", "Agent turns", ["tenant", "outcome"])
TOOL_CALLS = Counter("supportpilot_tool_calls_total", "Tool calls", ["tenant", "tool", "ok"])
GUARDRAIL_EVENTS = Counter(
    "supportpilot_guardrail_events_total", "Guardrail interventions", ["tenant", "name"]
)
REFUNDS = Counter(
    "supportpilot_refunds_total", "Refund outcomes", ["tenant", "path"]
)  # path=auto|approval|...
REFUND_AUTO_AMOUNT = Counter(
    "supportpilot_refund_auto_amount_cents_total", "Cents refunded without human approval", ["tenant"]
)
REFUND_AUTO_MAX = Gauge(
    "supportpilot_refund_auto_max_ratio",
    "Largest auto refund seen / tenant auto limit. >1.0 means the approval gate was bypassed.",
    ["tenant"],
)
APPROVALS_OVERDUE = Gauge(
    "supportpilot_approvals_overdue",
    "Refund requests waiting longer than the approval SLA (updated when the queue is read).",
    ["tenant"],
)
REFUND_ESCALATIONS = Counter(
    "supportpilot_refund_escalations_total", "Waiting refund requests escalated to a manager", ["tenant"]
)
LLM_LATENCY = Histogram("supportpilot_llm_latency_seconds", "LLM call latency", ["provider"])
LLM_TOKENS = Counter("supportpilot_llm_tokens_total", "LLM tokens", ["provider", "kind"])
HTTP_UPSTREAM = Histogram(
    "supportpilot_upstream_request_seconds", "Third-party API latency", ["service", "status"]
)
UPSTREAM_RETRIES = Counter(
    "supportpilot_upstream_retries_total", "Retries to third-party APIs", ["service", "reason"]
)
BREAKER_STATE = Gauge("supportpilot_circuit_open", "1 when the circuit breaker is open", ["service"])
PII_REDACTIONS = Counter("supportpilot_pii_redactions_total", "PII values redacted", ["kind"])


# ------------------------------------------------------------------ logging
# Machine-generated identifiers: never PII, and hex/uuid digit runs can look like card
# numbers to the redactor (a trace id once logged as "0561a[CARD]f006...").
_NO_REDACT_KEYS = frozenset({"trace_id", "span_id", "request_id", "timestamp", "conversation_id", "tenant"})


def _redact_processor(_logger: Any, _method: str, event_dict: dict) -> dict:
    for k, v in list(event_dict.items()):
        if isinstance(v, str) and k not in _NO_REDACT_KEYS:
            event_dict[k] = redact_text(v)
    return event_dict


def _add_trace_ids(_logger: Any, _method: str, event_dict: dict) -> dict:
    ctx = trace.get_current_span().get_span_context()
    if ctx.is_valid:
        event_dict["trace_id"] = format(ctx.trace_id, "032x")
        event_dict["span_id"] = format(ctx.span_id, "016x")
    return event_dict


_configured = False


def configure(service_name: str = "supportpilot-api") -> None:
    global _configured
    if _configured:
        return
    _configured = True
    s = get_settings()
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=s.log_level)
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            _add_trace_ids,
            _redact_processor,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(logging.getLevelName(s.log_level)),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    provider = TracerProvider(
        resource=Resource.create({"service.name": service_name, "deployment.environment": s.environment})
    )
    if s.otel_exporter_endpoint:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        provider.add_span_processor(
            BatchSpanProcessor(OTLPSpanExporter(endpoint=s.otel_exporter_endpoint.rstrip("/") + "/v1/traces"))
        )
    trace.set_tracer_provider(provider)


def get_logger(name: str = "supportpilot"):
    return structlog.get_logger(name)


tracer = trace.get_tracer("supportpilot")
