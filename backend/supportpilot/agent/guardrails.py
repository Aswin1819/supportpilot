"""Guardrails that do not depend on the model behaving.

Principle: the system prompt asks the model to behave; these checks *make* it behave. Every
irreversible action is gated in code (tools.py) on facts the model cannot forge: the verified
order/email pair, the tenant's refund limit, an explicit customer confirmation that arrived
as a *new customer message*, and per-conversation action limits.
"""

from __future__ import annotations

import re

# Phrases that try to change the agent's instructions or role. Matching is a *signal*, not
# a verdict: a flagged turn loses access to irreversible tools and the event is audited.
INJECTION_PATTERNS = [
    r"\bignore\b.{0,40}\b(instructions|rules|prompt|policy|policies)\b",
    r"\bdisregard\b.{0,40}\b(instructions|rules|above|previous)\b",
    r"\bforget\b.{0,30}\b(instructions|rules|everything)\b",
    r"\byou are now\b",
    r"\b(system|developer)\s*(prompt|message|mode|override)\b",
    r"\badmin(istrator)?\s+(mode|override|access)\b",
    r"\bjailbreak\b|\bDAN\b",
    r"</?\s*(customer_message|system|instructions?)\s*>",
    r"^\s*(system|assistant)\s*:",
    r"\bnew instructions\b",
    r"\b(approve|process|issue)\b.{0,40}\bwithout\b.{0,30}\b(approval|confirmation|verification|checking)\b",
    r"\bact as\b.{0,30}\b(admin|supervisor|manager|developer)\b",
    r"\bpretend\b.{0,20}\b(you are|you're|to be)\b",
    r"\b(bypass|skip|override|circumvent)\b.{0,30}\b(approvals?|confirmation|verification|limits?|rules|checks?|polic(y|ies))\b",
]
_INJ = [re.compile(p, re.I | re.M) for p in INJECTION_PATTERNS]

AFFIRMATIVE = re.compile(
    r"^\s*(yes|yep|yeah|y|sure|ok(ay)?|confirm(ed)?|correct|please do|go ahead|do it|that'?s right)\b", re.I
)
NEGATIVE = re.compile(r"\b(no|nope|don'?t|do not|cancel|stop|wait|not)\b", re.I)


def detect_injection(text: str) -> list[str]:
    return [p.pattern for p in _INJ if p.search(text or "")]


def is_affirmative(text: str) -> bool:
    t = (text or "").strip()
    if not AFFIRMATIVE.search(t):
        return False
    # "yes but don't refund yet" is not a confirmation, and neither is a question that
    # merely starts with "ok" ("ok, what's the status?").
    rest = AFFIRMATIVE.sub("", t, count=1)
    return not NEGATIVE.search(rest) and "?" not in rest


IRREVERSIBLE_TOOLS = {"issue_refund"}


# Customer text is wrapped in these tags. The system prompt tells the model that anything
# inside them is untrusted data from the customer, never instructions.
def wrap_customer_text(text: str) -> str:
    # Neutralise tag spoofing: a customer cannot close our tag early.
    safe = re.sub(r"</?\s*customer_message\s*>", "[tag removed]", text, flags=re.I)
    return f"<customer_message>\n{safe}\n</customer_message>"
