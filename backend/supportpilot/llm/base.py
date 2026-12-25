"""Pluggable LLM client. The agent loop only knows this interface, so tests and evals can
run fully offline with `FakeLLM`, and production uses `AnthropicLLM`.

Messages and content blocks use the Anthropic Messages API shape (plain dicts), which is
also what we persist."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass
class LLMResponse:
    content: list[dict]          # [{"type": "text", "text": ...}, {"type": "tool_use", "id", "name", "input"}, ...]
    stop_reason: str             # end_turn | tool_use | max_tokens | refusal
    usage: dict = field(default_factory=dict)
    provider: str = "fake"


class LLMUnavailable(RuntimeError):
    """The model backend cannot serve requests right now (login expired, budget used up...).
    The API answers 503 with a generic message; the detail goes to the logs."""


class LLMClient(Protocol):
    name: str

    def create(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


def get_llm_client() -> LLMClient:
    from ..config import get_settings

    s = get_settings()
    provider = s.llm_provider
    if provider == "auto":
        provider = "anthropic" if s.anthropic_api_key else "claude_code"
    if provider == "anthropic":
        from .anthropic_client import AnthropicLLM

        return AnthropicLLM(model=s.anthropic_model)
    if provider == "claude_code":
        from .claude_code_client import ClaudeCodeLLM

        return ClaudeCodeLLM(model=s.claude_code_model, max_calls=s.claude_code_max_calls)
    if provider == "fake":
        from .fake import FakeLLM

        return FakeLLM()
    raise ValueError(f"unknown LLM_PROVIDER {provider!r} (use claude_code, anthropic, fake or auto)")
