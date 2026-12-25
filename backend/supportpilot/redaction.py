"""PII redaction.

Two modes:

1. `redact_text(s)` — one-way, for logs and traces. "jane@x.com" -> "[EMAIL]".
2. `PiiVault` — reversible tokenization, for the LLM. "jane@x.com" -> "<EMAIL_1>".
   The model only ever sees tokens. When it calls a tool with "<EMAIL_1>", the tool executor
   swaps the real value back in (server side). When it writes a reply containing
   "<NAME_1>", we re-hydrate it just before showing the customer. Messages are *stored*
   tokenized; the raw values live in `pii_vault`, Fernet-encrypted.

Regexes are deliberately conservative (prefer a missed tracking number over mangling one)
and card numbers must pass a Luhn check, so order numbers like #1001 are left alone.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

EMAIL_RE = re.compile(r"(?<![\w.+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(
    r"(?<![\w+])(?:\+?1[\s.-]?)?(?:\(\d{3}\)\s?|\d{3}[\s.-])\d{3}[\s.-]\d{4}(?!\w)"
    r"|(?<![\w+])\+\d{10,14}(?!\d)"
)
CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")
SSN_RE = re.compile(r"(?<!\d)\d{3}-\d{2}-\d{4}(?!\d)")
ADDRESS_RE = re.compile(
    r"\b\d{1,5}\s+(?:[A-Z][a-z]+\s+){1,3}"
    r"(?:St|Street|Ave|Avenue|Rd|Road|Blvd|Boulevard|Dr|Drive|Ln|Lane|Way|Terrace|Ct|Court|Pl|Place)\b\.?"
    r"(?:\s+(?:Apt|Suite|Unit)\s*\w+)?"
)

# Order matters: cards before phones (a 16-digit card contains phone-shaped runs).
_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("EMAIL", EMAIL_RE),
    ("CARD", CARD_RE),
    ("SSN", SSN_RE),
    ("PHONE", PHONE_RE),
    ("ADDRESS", ADDRESS_RE),
]

# Keys in structured tool results whose values are PII regardless of their format.
PII_KEYS: dict[str, str] = {
    "email": "EMAIL",
    "contact_email": "EMAIL",
    "phone": "PHONE",
    "first_name": "NAME",
    "last_name": "NAME",
    "name_on_card": "NAME",
    "address1": "ADDRESS",
    "address2": "ADDRESS",
    "zip": "ZIP",
}

TOKEN_RE = re.compile(r"<(EMAIL|CARD|SSN|PHONE|ADDRESS|NAME|ZIP)_(\d+)>")


def luhn_ok(digits: str) -> bool:
    d = [int(c) for c in digits if c.isdigit()]
    if not 13 <= len(d) <= 19:
        return False
    total = 0
    for i, n in enumerate(reversed(d)):
        if i % 2 == 1:
            n *= 2
            if n > 9:
                n -= 9
        total += n
    return total % 10 == 0


def _sub_all(text: str, repl: Callable[[str, str], str]) -> str:
    for kind, pattern in _PATTERNS:

        def _r(m: re.Match[str], kind: str = kind) -> str:
            value = m.group(0)
            if kind == "CARD" and not luhn_ok(value):
                return value
            return repl(kind, value)

        text = pattern.sub(_r, text)
    return text


def redact_text(text: str) -> str:
    """One-way redaction for logs."""
    if not text:
        return text
    return _sub_all(text, lambda kind, _v: f"[{kind}]")


def contains_pii(text: str) -> bool:
    return redact_text(text) != text


@dataclass
class PiiVault:
    """Per-conversation reversible tokenizer. `new_entries` tracks what must be persisted."""

    entries: dict[str, str] = field(default_factory=dict)  # token -> raw value
    new_entries: dict[str, str] = field(default_factory=dict)
    on_redact: Callable[[str], None] | None = None  # metrics hook

    def _token_for(self, kind: str, value: str) -> str:
        norm = value.strip().lower() if kind == "EMAIL" else value.strip()
        for tok, raw in self.entries.items():
            if tok.startswith(f"<{kind}_") and raw == norm:
                return tok
        n = sum(1 for t in self.entries if t.startswith(f"<{kind}_")) + 1
        tok = f"<{kind}_{n}>"
        self.entries[tok] = norm
        self.new_entries[tok] = norm
        if self.on_redact:
            self.on_redact(kind)
        return tok

    def tokenize_text(self, text: str) -> str:
        if not text:
            return text
        return _sub_all(text, self._token_for)

    def tokenize_obj(self, obj: Any, key: str | None = None) -> Any:
        """Tokenize a JSON-like tool result: known PII keys by name, other strings by pattern."""
        if isinstance(obj, dict):
            return {k: self.tokenize_obj(v, k) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.tokenize_obj(v, key) for v in obj]
        if isinstance(obj, str):
            if key in PII_KEYS and obj:
                return self._token_for(PII_KEYS[key], obj)
            return self.tokenize_text(obj)
        return obj

    def detokenize(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return TOKEN_RE.sub(lambda m: self.entries.get(m.group(0), m.group(0)), obj)
        if isinstance(obj, dict):
            return {k: self.detokenize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self.detokenize(v) for v in obj]
        return obj
