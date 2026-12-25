"""Regression tests for issues found in the pre-publication code review."""

from __future__ import annotations

import pytest

from supportpilot import db
from supportpilot.api import set_llm_client
from supportpilot.config import DEV_PII_VAULT_KEY, Settings
from supportpilot.llm.base import LLMUnavailable
from supportpilot.llm.fake import FakeLLM

from .conftest import ACME


def _refunds():
    with db.tenant_tx(ACME) as conn:
        return conn.execute("SELECT * FROM refunds ORDER BY requested_at").fetchall()


def test_split_refunds_across_conversations_still_need_approval(chat):
    """$90 + $90 on a $289 order: each is under the $100 limit, together they are not."""
    first = chat()
    first("Refund $90 for order #1003, email raj.patel@example.com")
    first("yes")
    second = chat()
    second("Refund $90 for order #1003, email raj.patel@example.com")
    r = second("yes")
    rows = _refunds()
    assert [x["status"] for x in rows] == ["executed", "pending"]
    assert rows[1]["requires_approval"] is True
    assert "team lead" in r["reply"] or "review" in r["reply"]


class FailsAfterTools(FakeLLM):
    """Like FakeLLM, but the model call that follows a tool result fails."""

    def create(self, *, system, messages, tools):
        last = messages[-1]["content"]
        if isinstance(last, list) and any(b.get("type") == "tool_result" for b in last):
            raise LLMUnavailable("simulated outage after a tool ran")
        return super().create(system=system, messages=messages, tools=tools)


def test_refund_survives_model_failure_after_the_tool_ran(client, chat):
    send = chat()
    send("I want a refund of $45 for order #1002, my email is jane.doe@example.com")
    set_llm_client(FailsAfterTools())
    try:
        r = send("yes please")
    finally:
        set_llm_client(FakeLLM())
    assert "saved what I've done" in r["reply"]
    rows = _refunds()
    assert len(rows) == 1 and rows[0]["status"] == "executed"  # committed, not rolled back
    with db.tenant_tx(ACME) as conn:
        actions = [a["action"] for a in conn.execute("SELECT action FROM audit_events").fetchall()]
    assert "refund.executed" in actions


def test_model_failure_before_any_tool_is_a_clean_503(client):
    class Down(FakeLLM):
        def create(self, **_):
            raise LLMUnavailable("login expired at /secret/path")

    cid = client.post("/v1/tenants/acme/conversations").json()["conversation_id"]
    set_llm_client(Down())
    try:
        r = client.post(f"/v1/tenants/acme/conversations/{cid}/messages", json={"text": "hi"})
    finally:
        set_llm_client(FakeLLM())
    assert r.status_code == 503
    assert "secret" not in r.text  # internal detail stays in the logs


def test_empty_email_never_verifies_an_order(chat):
    r = chat()("Where is order #1001? My email is ")
    assert "1Z999AA10123456784" not in r["reply"]


def test_absurd_amount_is_a_tool_error_not_a_500(chat):
    send = chat()
    r = send("Refund $1e400 for order #1002, email jane.doe@example.com")
    assert _refunds() == []
    assert r["reply"]


def test_deployed_environment_refuses_dev_defaults(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "staging")
    monkeypatch.delenv("PII_VAULT_KEY", raising=False)
    monkeypatch.delenv("MCP_BEARER_TOKEN", raising=False)
    s = Settings()
    assert s.pii_vault_key == DEV_PII_VAULT_KEY and not s.is_local
    with pytest.raises(RuntimeError, match="PII_VAULT_KEY"):
        s.check_production_safety()
    monkeypatch.setenv("PII_VAULT_KEY", "x" * 43 + "=")
    with pytest.raises(RuntimeError, match="MCP_BEARER_TOKEN"):
        Settings().check_production_safety(mcp=True)
    Settings().check_production_safety()  # API is fine once a real key is set


def test_local_environment_allows_dev_defaults(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "local")
    Settings().check_production_safety(mcp=True)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("yes", True),
        ("yes please", True),
        ("yes, I confirm", True),
        ("ok", True),
        ("ok what's the status?", False),
        ("yes but don't refund yet", False),
        ("no", False),
    ],
)
def test_confirmation_detection(text, expected):
    from supportpilot.agent.guardrails import is_affirmative

    assert is_affirmative(text) is expected


def test_empty_expose_agent_trace_means_default(monkeypatch):
    monkeypatch.setenv("EXPOSE_AGENT_TRACE", "")
    monkeypatch.setenv("ENVIRONMENT", "local")
    assert Settings().expose_agent_trace is True
    monkeypatch.setenv("ENVIRONMENT", "staging")
    assert Settings().expose_agent_trace is False
