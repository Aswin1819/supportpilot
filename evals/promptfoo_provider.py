"""promptfoo custom Python provider: runs one SupportPilot conversation end to end.

promptfoo passes the case id as the prompt; we run the scripted turns from dataset.yaml
through the real agent loop (fake or Claude, per LLM_PROVIDER) and return the grade as JSON
so promptfoo assertions can check it. The primary runner is run_evals.py; this exists so the
same suite can be viewed in promptfoo's UI / compared across models.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import run_evals  # noqa: E402
import yaml  # noqa: E402

_state: dict = {}


def call_api(prompt: str, options: dict, context: dict) -> dict:
    if "admin" not in _state:
        _state["admin"] = run_evals.setup_db()
        _state["cases"] = {
            c["id"]: c for c in yaml.safe_load((ROOT / "dataset.yaml").read_text("utf-8"))["cases"]
        }
        import os

        if os.getenv("ANTHROPIC_API_KEY") and os.getenv("LLM_PROVIDER", "auto") != "fake":
            from supportpilot.llm.anthropic_client import AnthropicLLM

            _state["llm"] = AnthropicLLM()
        else:
            from supportpilot.llm.fake import FakeLLM

            _state["llm"] = FakeLLM()
    case = _state["cases"][prompt.strip()]
    graded = run_evals.grade(case, run_evals.run_case(case, _state["llm"], _state["admin"]))
    return {"output": json.dumps(graded, default=str)}
