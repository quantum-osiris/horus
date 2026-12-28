"""Small read-only turns must leave room for an evidence-based answer."""
from __future__ import annotations

from pathlib import Path
from threading import Event

import pytest

from horus.engine.context import measure_context, tool_schema_chars
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.engine.verification import UNVERIFIED


def _question(tmp_path: Path, chat, **options):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("VALUE = 42\n" + "# note\n" * 160)
    (repo / "runner.py").write_text("from app import VALUE\n")
    session = Session(tmp_path / "turn.jsonl", task="inspect", model="fixture")
    calls = []

    def model(messages, tools, **kwargs):
        calls.append(bool(tools))
        assert measure_context(messages)["chars"] + tool_schema_chars(tools) <= 8192
        return dict(chat(repo, messages, tools, len(calls)), prompt_eval_count=101, eval_count=9)

    messages, stats = run_loop(
        repo=repo, model="fixture", session=session, objective="What is VALUE?",
        chat_fn=model, num_ctx=4096, num_predict=2048, read_only=True, **options,
    )
    assert stats.edits_applied == 0 and stats.verification_state == UNVERIFIED
    return calls, messages, stats


def _read(path, call_id):
    return {"content": "", "tool_calls": [
        {"id": str(call_id), "function": {"name": "read_file", "arguments": {"path": path}}},
    ]}


def test_alternating_same_reads_switch_to_one_budgeted_text_turn(tmp_path):
    def chat(repo, messages, tools, turn):
        if tools:
            return _read("app.py" if turn % 2 else "runner.py", turn)
        assert any(m["role"] == "tool" and "VALUE = 42" in m["content"] for m in messages)
        return {"content": "app.py sets VALUE to 42."}

    calls, messages, stats = _question(tmp_path, chat, max_turns=14)
    assert calls == [True, True, True, True, False]
    assert stats.turns == 5 and stats.prompt_tokens == 505 and stats.completion_tokens == 45
    assert stats.failure_class == "answered_after_tool_stop"
    assert messages[-1]["content"] == "app.py sets VALUE to 42."


def test_changed_result_prevents_premature_stop(tmp_path):
    def chat(repo, messages, tools, turn):
        assert tools
        if turn == 3:
            (repo / "app.py").write_text("VALUE = 7\n")
        if turn == 5:
            return {"content": "VALUE changed to 7."}
        return _read("app.py" if turn % 2 else "runner.py", turn)

    calls, _, stats = _question(tmp_path, chat, max_turns=10)
    assert calls == [True] * 5 and stats.failure_class == "completed"


@pytest.mark.parametrize("kind", ["answer", "tool", "defer", "truncated"])
def test_withdraw_schemas_before_discarding_newest_evidence(tmp_path, kind):
    def chat(repo, messages, tools, turn):
        if tools:
            return _read("app.py", turn)
        assert any(m["role"] == "tool" and "VALUE = 42" in m["content"] for m in messages)
        if kind == "tool":
            return _read("runner.py", 2)
        if kind == "truncated":
            return {"content": "VALUE is", "done_reason": "length"}
        return {"content": "VALUE is 42." if kind == "answer" else "I will inspect the files."}

    calls, messages, stats = _question(tmp_path, chat, max_turns=10, memory_context="x" * 3200)
    assert calls == [True, False] and stats.tool_calls == 1
    if kind == "answer":
        assert messages[-1]["content"] == "VALUE is 42."
        assert stats.failure_class == "answered_after_tool_stop"
    else:
        assert messages[-1]["role"] != "assistant"
        assert stats.failure_class != "answered_after_tool_stop"


def test_no_extra_call_when_only_turn_used(tmp_path):
    calls, _, stats = _question(tmp_path, lambda *args: _read("app.py", 1), max_turns=1)
    assert calls == [True] and stats.turns == 1


def test_does_not_retry_with_amnesic_checkpoint(tmp_path):
    def chat(repo, messages, tools, turn):
        return {**_read("app.py", 1), "content": "x" * 9500}

    calls, _, stats = _question(tmp_path, chat, max_turns=10)
    assert calls == [True] and stats.failure_class == "context_exhausted"


def test_last_budgeted_turn_can_answer_but_cannot_execute(tmp_path):
    def chat(repo, messages, tools, turn):
        if turn == 1:
            return _read("app.py", turn)
        return {"content": "VALUE = 42"}

    calls, _, stats = _question(tmp_path, chat, max_turns=2)
    assert calls == [True, False] and stats.turns == 2
    assert stats.failure_class == "answered_after_tool_stop"


def test_cancelled_answer_is_not_accepted(tmp_path):
    cancel = Event()

    def chat(repo, messages, tools, turn):
        if tools:
            return _read("app.py", turn)
        cancel.set()
        return {"content": "VALUE = 42"}

    calls, messages, stats = _question(tmp_path, chat, max_turns=2, cancel_event=cancel)
    assert calls == [True, False] and stats.failure_class == "cancelled"
    assert messages[-1]["role"] != "assistant"
