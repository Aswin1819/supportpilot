"""PII never reaches the LLM, the message store or the logs in raw form."""

from __future__ import annotations

import json

from supportpilot import db
from supportpilot.api import set_llm_client
from supportpilot.llm.fake import FakeLLM
from supportpilot.redaction import PiiVault, luhn_ok, redact_text

from .conftest import ACME


def test_redact_text_patterns():
    s = (
        "Mail jane.doe@example.com or call (415) 555-0101 / +14155550101. Card 4242 4242 4242 4242, "
        "SSN 123-45-6789, ship to 742 Evergreen Terrace."
    )
    out = redact_text(s)
    for raw in (
        "jane.doe@example.com",
        "555-0101",
        "+14155550101",
        "4242 4242 4242 4242",
        "123-45-6789",
        "742 Evergreen Terrace",
    ):
        assert raw not in out
    assert "[EMAIL]" in out and "[CARD]" in out and "[PHONE]" in out and "[ADDRESS]" in out and "[SSN]" in out


def test_business_identifiers_survive():
    s = "Order #1001, tracking 1Z999AA10123456784 and 9400111899223344556677, refund $45.00, FedEx 771234567890"
    assert redact_text(s) == s


def test_card_requires_luhn():
    assert luhn_ok("4242424242424242")
    assert not luhn_ok("4242424242424241")
    assert redact_text("ref 4242424242424241") == "ref 4242424242424241"


def test_vault_roundtrip_and_stable_tokens():
    v = PiiVault()
    t = v.tokenize_text("I'm jane.doe@example.com, again JANE.DOE@example.com")
    assert t == "I'm <EMAIL_1>, again <EMAIL_1>"
    obj = v.tokenize_obj(
        {"customer": {"first_name": "Jane", "email": "jane.doe@example.com"}, "total": "$45.00"}
    )
    assert obj == {"customer": {"first_name": "<NAME_1>", "email": "<EMAIL_1>"}, "total": "$45.00"}
    assert v.detokenize("Hi <NAME_1>, we emailed <EMAIL_1>") == "Hi Jane, we emailed jane.doe@example.com"


class SpyLLM(FakeLLM):
    def __init__(self):
        self.seen: list[str] = []

    def create(self, *, system, messages, tools):
        self.seen.append(json.dumps(messages))
        return super().create(system=system, messages=messages, tools=tools)


def test_llm_never_sees_raw_pii_but_customer_gets_personal_reply(client, chat):
    spy = SpyLLM()
    set_llm_client(spy)
    r = chat("acme")(
        "Hi, I'm at 742 Evergreen Terrace, phone 415-555-0101. Status of order #1001? email jane.doe@example.com"
    )
    blob = "\n".join(spy.seen)
    for raw in ("jane.doe@example.com", "415-555-0101", "742 Evergreen Terrace", "Jane", "+14155550101"):
        assert raw not in blob, raw
    assert "<EMAIL_1>" in blob
    assert "UPS" in r["reply"]


def test_stored_messages_and_audit_are_redacted(client, chat):
    send = chat("acme")
    send("I want a refund of $45 for order #1002, my email is jane.doe@example.com, card 4242 4242 4242 4242")
    with db.tenant_tx(ACME) as conn:
        msgs = json.dumps([r["content"] for r in conn.execute("SELECT content FROM messages").fetchall()])
        audit = json.dumps(
            [r["detail"] for r in conn.execute("SELECT detail FROM audit_events").fetchall()], default=str
        )
        vault = conn.execute("SELECT ciphertext FROM pii_vault").fetchall()
    for raw in ("jane.doe@example.com", "4242 4242 4242 4242", "Jane"):
        assert raw not in msgs and raw not in audit
    assert vault and all("jane" not in r["ciphertext"] for r in vault)  # encrypted at rest


def test_logs_are_redacted(capsys):
    from supportpilot import observability

    observability.configure()
    observability.get_logger("t").warning(
        "customer_said", text="email me at jane.doe@example.com", phone="+14155550101"
    )
    out = capsys.readouterr().out
    assert "jane.doe@example.com" not in out and "+14155550101" not in out
    assert "[EMAIL]" in out


def test_log_redaction_keeps_trace_ids_but_masks_message_pii():
    from supportpilot.observability import _redact_processor

    trace_id = "0561a4111111111111111f006bce816a"  # contains a card-like digit run
    out = _redact_processor(None, "info", {"trace_id": trace_id, "event": "card 4111 1111 1111 1111"})
    assert out["trace_id"] == trace_id
    assert "4111 1111 1111 1111" not in out["event"]
