"""The claude_code provider, tested offline with a stubbed Agent SDK `query`.

No Claude Code process is started here; these tests pin down:
- the safety options (no built-in tools, only our tools, no user settings, verbatim prompts);
- the subprocess environment (no API key, no nested-launch guard);
- mapping SDK messages to one LLMResponse step, including tool names and ids;
- refusing to run on an API key, and clear errors when the login is unavailable;
- that guardrails still hold: a refund above the limit still goes to the approval queue.
"""

from __future__ import annotations

import re

import pytest

sdk = pytest.importorskip("claude_agent_sdk")
from claude_agent_sdk import AssistantMessage, ResultMessage, SystemMessage, TextBlock, ToolUseBlock  # noqa: E402

from supportpilot.agent.tools import TOOL_DEFS  # noqa: E402
from supportpilot.llm.claude_code_client import (  # noqa: E402
    PREFIX,
    ClaudeCodeLLM,
    ClaudeCodeUnavailable,
    LLMCallBudgetExceeded,
    child_env,
    render_transcript,
)


def _init(source="none"):
    return SystemMessage(subtype="init", data={"apiKeySource": source, "model": "opus"})


def _assistant(*blocks, stop=None):
    return AssistantMessage(
        content=list(blocks),
        model="claude-opus-5-6",
        stop_reason=stop,
        usage={"input_tokens": 10, "output_tokens": 5},
    )


def _result(text="", subtype="success", is_error=False, **kw):
    return ResultMessage(
        subtype=subtype,
        duration_ms=1,
        duration_api_ms=1,
        is_error=is_error,
        num_turns=1,
        session_id="s",
        result=text,
        usage={"input_tokens": 10, "output_tokens": 5},
        **kw,
    )


class StubQuery:
    """Stands in for claude_agent_sdk.query; records what it was called with."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.calls: list[dict] = []

    def __call__(self, *, prompt, options):
        self.calls.append({"prompt": prompt, "options": options})
        msgs = self.scripts.pop(0)

        async def gen():
            for m in msgs:
                if isinstance(m, BaseException):
                    raise m  # the real SDK raises after a terminal error result
                yield m

        return gen()


def test_options_expose_only_our_tools_and_no_user_config():
    q = StubQuery([_init(), _assistant(TextBlock("hi")), _result("hi")])
    llm = ClaudeCodeLLM(query_fn=q)
    llm.create(
        system="SYS",
        messages=[{"role": "user", "content": "<customer_message>hi</customer_message>"}],
        tools=TOOL_DEFS,
    )
    o = q.calls[0]["options"]
    assert o.tools == []  # no Bash/Read/Write/Edit/WebFetch...
    assert sorted(o.allowed_tools) == sorted(PREFIX + t["name"] for t in TOOL_DEFS)
    assert list(o.mcp_servers) == ["supportpilot"] and o.strict_mcp_config is True
    assert o.setting_sources == [] and o.skills == [] and o.plugins == []
    assert o.permission_mode == "dontAsk" and o.max_turns == 1
    assert o.verbatim_prompts is True
    assert o.system_prompt == "SYS" and o.model == "opus"
    assert o.env["ANTHROPIC_API_KEY"] == "" and o.env["CLAUDECODE"] == ""


def test_child_env_passes_oauth_token(monkeypatch):
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "tok-test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-should-not-leak")
    env = child_env()
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == "tok-test"
    assert env["ANTHROPIC_API_KEY"] == ""


def test_tool_use_maps_back_to_our_names():
    q = StubQuery(
        [
            _init(),
            _assistant(
                TextBlock("Let me check."),
                ToolUseBlock(
                    id="toolu_1",
                    name=PREFIX + "track_shipment",
                    input={"order_number": "1001", "email": "<EMAIL_1>"},
                ),
            ),
            _result(subtype="error_max_turns", is_error=True),
        ]
    )
    r = ClaudeCodeLLM(query_fn=q).create(
        system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS
    )
    assert r.stop_reason == "tool_use"
    assert r.content[0] == {"type": "text", "text": "Let me check."}
    assert r.content[1] == {
        "type": "tool_use",
        "id": "toolu_1",
        "name": "track_shipment",
        "input": {"order_number": "1001", "email": "<EMAIL_1>"},
    }


def test_tools_not_offered_are_dropped():
    q = StubQuery(
        [_init(), _assistant(ToolUseBlock(id="t", name=PREFIX + "issue_refund", input={})), _result("")]
    )
    restricted = [t for t in TOOL_DEFS if t["name"] != "issue_refund"]
    r = ClaudeCodeLLM(query_fn=q).create(
        system="S", messages=[{"role": "user", "content": "x"}], tools=restricted
    )
    assert all(b["type"] != "tool_use" for b in r.content) and r.stop_reason == "end_turn"


def test_refuses_to_run_on_an_api_key():
    q = StubQuery([_init(source="ANTHROPIC_API_KEY"), _assistant(TextBlock("hi")), _result("hi")])
    with pytest.raises(ClaudeCodeUnavailable, match="subscription"):
        ClaudeCodeLLM(query_fn=q).create(
            system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS
        )


def test_expired_login_is_a_clear_error():
    q = StubQuery(
        [
            _init(),
            _result(
                "Invalid API key · Please run /login", subtype="success", is_error=True, api_error_status=401
            ),
        ]
    )
    with pytest.raises(ClaudeCodeUnavailable, match="sign in again"):
        ClaudeCodeLLM(query_fn=q).create(
            system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS
        )


def test_call_budget():
    q = StubQuery(*[[_init(), _assistant(TextBlock("ok")), _result("ok")] for _ in range(2)])
    llm = ClaudeCodeLLM(query_fn=q, max_calls=2)
    for _ in range(2):
        llm.create(system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS)
    with pytest.raises(LLMCallBudgetExceeded):
        llm.create(system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS)


def test_transcript_keeps_calls_and_results_and_no_raw_pii():
    msgs = [
        {"role": "user", "content": "<customer_message>\nWhere is #1001? <EMAIL_1>\n</customer_message>"},
        {
            "role": "assistant",
            "content": [
                {
                    "type": "tool_use",
                    "id": "toolu_9",
                    "name": "track_shipment",
                    "input": {"order_number": "1001", "email": "<EMAIL_1>"},
                }
            ],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "toolu_9", "content": '{"status": "in_transit"}'}
            ],
        },
    ]
    t = render_transcript(msgs)
    assert "[customer turn]" in t and "<EMAIL_1>" in t
    assert "[assistant tool call toolu_9] track_shipment" in t
    assert '[tool result for call toolu_9]\n{"status": "in_transit"}' in t


LABEL = re.compile(r"^\[(customer turn|tool result|tool error|assistant tool call|assistant reply)", re.M)


class ScriptedRefund:
    """Plays the model's side of a refund conversation through the SDK message types:
    after a customer turn it asks for the refund; after a tool result it replies."""

    def __init__(self, order, amount):
        self.order, self.amount, self.n = order, amount, 0

    def __call__(self, *, prompt, options):
        self.n += 1
        last = LABEL.findall(prompt)[-1]

        async def gen():
            yield _init()
            if last == "customer turn":
                yield _assistant(
                    ToolUseBlock(
                        id=f"toolu_{self.n}",
                        name=PREFIX + "issue_refund",
                        input={
                            "order_number": self.order,
                            "email": "<EMAIL_1>",
                            "amount": self.amount,
                            "reason": "customer request",
                        },
                    )
                )
                yield _result(subtype="error_max_turns", is_error=True)
            else:
                yield _assistant(TextBlock("Thanks, that's in progress."))
                yield _result("Thanks, that's in progress.")

        return gen()


def test_guardrails_still_apply_with_claude_code(chat):
    """$250 on Acme ($100 limit): confirmation first, then the approval queue, never an auto refund."""
    from supportpilot import db
    from supportpilot.api import set_llm_client
    from supportpilot.integrations.adapters import get_integrations

    from .conftest import ACME

    send = chat()
    set_llm_client(ClaudeCodeLLM(query_fn=ScriptedRefund("1003", 250)))
    r1 = send("Refund $250 for order #1003, raj.patel@example.com")
    assert r1["pending_confirmation"] is not None
    send("yes")
    with db.tenant_tx(ACME) as conn:
        rows = conn.execute("SELECT * FROM refunds").fetchall()
    assert len(rows) == 1 and rows[0]["requires_approval"] and rows[0]["status"] == "pending"
    assert get_integrations("acme").stripe_emulator.refund_create_calls == 0


def test_tool_step_survives_sdk_result_error_after_max_turns():
    """Real SDK behaviour: a tool call ends the 1-turn run with error_max_turns, then ResultError."""
    from claude_agent_sdk import ResultError

    q = StubQuery(
        [
            _init(),
            _assistant(
                ToolUseBlock(
                    id="toolu_1",
                    name=PREFIX + "lookup_order",
                    input={"order_number": "#1001", "email": "a@b.c"},
                ),
                stop="tool_use",
            ),
            _result(subtype="error_max_turns", is_error=True),
            ResultError(
                "Claude Code returned an error result: Reached maximum number of turns (1)",
                data={},
                exit_code=1,
            ),
        ]
    )
    resp = ClaudeCodeLLM(query_fn=q).create(
        system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS
    )
    assert resp.stop_reason == "tool_use" and resp.content[0]["name"] == "lookup_order"


def test_transient_server_error_is_retried_once(monkeypatch):
    monkeypatch.setattr("supportpilot.llm.claude_code_client.time.sleep", lambda s: None)
    bad = [_init(), AssistantMessage(content=[], model="m", error="server_error")]
    q = StubQuery(bad, [_init(), _assistant(TextBlock("ok")), _result("ok")])
    llm = ClaudeCodeLLM(query_fn=q)
    resp = llm.create(system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS)
    assert resp.content[0]["text"] == "ok" and len(q.calls) == 2
    q2 = StubQuery(bad, bad)
    with pytest.raises(ClaudeCodeUnavailable):
        ClaudeCodeLLM(query_fn=q2).create(
            system="S", messages=[{"role": "user", "content": "x"}], tools=TOOL_DEFS
        )
