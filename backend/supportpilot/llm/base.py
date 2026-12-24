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


class LLMClient(Protocol):
    name: str

    def create(self, *, system: str, messages: list[dict], tools: list[dict]) -> LLMResponse: ...


def get_llm_client() -> LLMClient:
    from ..config import get_settings

    s = get_settings()
    provider = s.llm_provider
    if provider == "auto":
        provider = "anthropic" if s.anthropic_api_key else "fake"
    if provider == "anthropic":
        from .anthropic_client import AnthropicLLM

        return AnthropicLLM(model=s.anthropic_model)
    from .fake import FakeLLM

    return FakeLLM()
