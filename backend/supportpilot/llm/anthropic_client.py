"""Claude via the official Anthropic SDK (manual tool-use loop lives in agent/loop.py).

We use a manual loop rather than the SDK's tool runner because our loop has to interleave
guardrails between model calls: confirmation gating, injection restrictions, action limits
and audit writes. That is exactly the "human-in-the-loop / conditional execution" case the
SDK docs recommend the manual loop for.

Notes for Claude Sonnet 5.6 (default model):
- Thinking is adaptive and cannot be disabled; effort is set explicitly (`medium`).
- Thinking blocks are returned in `content`; we store and resend the assistant content
  unchanged, which keeps the history append-only as the API requires.
- Server-side refusal fallbacks are enabled (`fallbacks="default"`).
- The system prompt + tool definitions are stable, so they are cached (cache_control on the
  last tool and on the system block).
"""

from __future__ import annotations

import time

import anthropic

from ..observability import LLM_LATENCY, LLM_TOKENS, tracer
from .base import LLMResponse, LLMUnavailable


class AnthropicLLM:
    name = "anthropic"

    def __init__(self, model: str = "claude-sonnet-5-6", effort: str = "medium", max_tokens: int = 4096):
        from ..config import get_settings

        # Reads ANTHROPIC_API_KEY. The SDK retries 429/5xx itself; a timed-out call raises,
        # and the agent loop turns that into a clean 503 (or a partial-failure reply if tools ran).
        self.client = anthropic.Anthropic(timeout=get_settings().llm_timeout_s, max_retries=2)
        self.model = model
        self.effort = effort
        self.max_tokens = max_tokens

    def create(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse:
        cached_tools = [dict(t) for t in tools]
        if cached_tools:
            cached_tools[-1]["cache_control"] = {"type": "ephemeral"}
        start = time.perf_counter()
        with tracer.start_as_current_span("llm anthropic.messages.create") as span:
            span.set_attribute("llm.model", self.model)
            try:
                resp = self.client.beta.messages.create(
                    model=self.model,
                    max_tokens=self.max_tokens,
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
                    messages=messages,
                    tools=cached_tools,
                    output_config={"effort": self.effort},
                    betas=["server-side-fallback-2026-07-01"],
                    fallbacks="default",
                )
            except (
                anthropic.APIConnectionError,
                anthropic.RateLimitError,
                anthropic.InternalServerError,
            ) as e:
                # Timeouts (APITimeoutError is a connection error), 429 and 5xx after the SDK's
                # own retries: the customer gets a clean "try again" (503), not a 500.
                raise LLMUnavailable(f"anthropic: {type(e).__name__}") from e
            span.set_attribute("llm.stop_reason", resp.stop_reason or "")
        LLM_LATENCY.labels("anthropic").observe(time.perf_counter() - start)
        u = resp.usage
        for kind in (
            "input_tokens",
            "output_tokens",
            "cache_read_input_tokens",
            "cache_creation_input_tokens",
        ):
            LLM_TOKENS.labels("anthropic", kind).inc(getattr(u, kind, 0) or 0)
        # Keep every block (thinking included) exactly as returned so it can be replayed.
        content = [b.model_dump(exclude_none=True) for b in resp.content]
        return LLMResponse(
            content=content,
            stop_reason=resp.stop_reason or "end_turn",
            usage=u.model_dump() if u else {},
            provider="anthropic",
        )
