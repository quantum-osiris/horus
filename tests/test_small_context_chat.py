"""A 4,096-token local model must still answer.

Seen live on Node Beta (session hsess_096cbcfe33df): every chat turn ended `context_exhausted` with zero
tokens sent, because the repository map and the full tool list were sized for a 16K model.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from horus.engine.context import (
    ContextBudgetExceeded,
    enforce_context_budget,
    measure_context,
    tool_schema_chars,
)
from horus.engine.loop import run_loop
from horus.engine.session import Session

NUM_CTX, NUM_PREDICT = 4096, 768
PROMPT_TOKENS = NUM_CTX - NUM_PREDICT


def _project(root: Path) -> Path:
    """Enough named symbols that the ranked repository map fills its whole 6,000-character allowance."""
    repo = root / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "pyproject.toml").write_text("[project]\nname='fixture'\nversion='0'\n", encoding="utf-8")
    for index in range(60):
        body = "".join(f"def remember_identifier_{index}_{n}(value):\n    return value\n\n" for n in range(14))
        (repo / f"module_{index:02d}.py").write_text(body, encoding="utf-8")
    (repo / "tests" / "test_module.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    (repo / "PLAN.md").write_text("HA-01 has no dependency.\n" + "detail line about the plan\n" * 600, encoding="utf-8")
    return repo


class _Model:
    """Refuses what a real 4,096-token context could not hold, and records each dispatch."""

    def __init__(self, *replies: dict[str, Any]) -> None:
        self.replies = list(replies)
        self.seen: list[tuple[list[dict[str, Any]], list[dict[str, Any]]]] = []

    def __call__(self, *, messages, tools, temperature, num_ctx, num_predict) -> dict[str, Any]:
        self.seen.append(([dict(m) for m in messages], list(tools or ())))
        used = measure_context(messages)["chars"] + tool_schema_chars(tools)
        assert used <= PROMPT_TOKENS * 3, f"{used} characters do not fit {PROMPT_TOKENS} tokens"
        return self.replies.pop(0) if self.replies else {"content": "done", "tool_calls": []}


def _ask(repo: Path, session: Session, model: _Model, text: str, **kw: Any):
    return run_loop(repo=repo, objective=text, model="fixture", session=session, chat_fn=model, num_ctx=NUM_CTX,
                    num_predict=NUM_PREDICT, append_user_turn=True, use_os_sandbox=False, max_turns=6, **kw)


@pytest.mark.parametrize("read_only", [False, True])
def test_a_plain_message_reaches_a_4k_model(tmp_path: Path, read_only: bool) -> None:
    repo = _project(tmp_path)
    session = Session(tmp_path / "s.jsonl", task="chat", model="fixture")
    model = _Model({"content": "HX-1234", "tool_calls": []})
    messages, stats = _ask(repo, session, model, "Remember this identifier: HX-1234.", read_only=read_only)
    assert stats.failure_class != "context_exhausted", stats.terminal_failure
    assert messages[-1]["content"] == "HX-1234"
    assert "HX-1234" in str(model.seen[0][0])
    assert model.seen[0][1], "the model still has tools"


def test_a_session_started_with_a_large_model_still_answers_on_a_4k_model(tmp_path: Path) -> None:
    """The first message, map included, is stored: a session resumed on a smaller model must drop the map."""
    repo = _project(tmp_path)
    session = Session(tmp_path / "s.jsonl", task="chat", model="fixture")
    run_loop(repo=repo, objective="Remember this identifier: HX-1234.", model="fixture", session=session,
             chat_fn=lambda **kw: {"content": "noted", "tool_calls": []}, num_ctx=32768, append_user_turn=True,
             use_os_sandbox=False)
    assert "module_00.py" in str(session.messages()[1]["content"])
    model = _Model({"content": "HX-1234", "tool_calls": []})
    messages, stats = _ask(repo, session, model, "Return the identifier.", read_only=True)
    assert messages[-1]["content"] == "HX-1234", stats.terminal_failure
    sent = str(model.seen[0][0])
    assert "HX-1234" in sent and "Return the identifier." in sent


def test_large_tool_results_leave_room_for_the_answer_and_the_question(tmp_path: Path) -> None:
    repo = _project(tmp_path)
    session = Session(tmp_path / "s.jsonl", task="chat", model="fixture")
    read = [{"content": "", "tool_calls": [
        {"id": f"c{i}", "function": {"name": "read_file", "arguments": {"path": path}}}
        for i, path in enumerate(paths)]} for paths in (("PLAN.md", "module_01.py"), ("module_02.py",))]
    question = "Which story in PLAN.md has no dependency?"
    model = _Model({"content": "hello", "tool_calls": []}, *read, {"content": "HA-01", "tool_calls": []})
    _ask(repo, session, model, "Hello.", read_only=True)
    messages, stats = _ask(repo, session, model, question, read_only=True)
    assert messages[-1]["content"] == "HA-01", stats.terminal_failure
    assert "HA-01 has no dependency" in str(model.seen[2][0]), "the newest result was cut before the model saw it"
    for sent, _tools in model.seen[1:]:
        assert question in str(sent), "the question the operator is waiting on was dropped"


def test_a_measured_token_count_corrects_the_character_estimate(tmp_path: Path) -> None:
    """Dense text can need twice the estimated tokens. Ollama then cuts the start of the prompt silently."""
    repo = _project(tmp_path)
    session = Session(tmp_path / "s.jsonl", task="chat", model="fixture")
    sizes: list[int] = []

    def dense(*, messages, tools, temperature, num_ctx, num_predict):
        used = measure_context(messages)["chars"] + tool_schema_chars(tools)
        sizes.append(used)
        calls = [{"id": "c", "function": {"name": "read_file", "arguments": {"path": "PLAN.md"}}}]
        return {"content": "" if len(sizes) == 1 else "ok", "tool_calls": calls if len(sizes) == 1 else [],
                "prompt_eval_count": used // 2}

    _messages, stats = _ask(repo, session, dense, "Read the plan.", read_only=True)
    assert stats.failure_class != "context_exhausted", stats.terminal_failure
    assert sizes[1] <= PROMPT_TOKENS * 2


def test_the_current_question_survives_dropping_old_rounds() -> None:
    question = {"role": "user", "content": "the current question", "current_objective": True}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": "system"}, {"role": "user", "content": "first"},
        {"role": "assistant", "content": "old " * 300}, question,
    ]
    kept, stats = enforce_context_budget(messages, 600, hard_max_chars=700)
    assert stats["dropped_rounds"] == 1
    assert [m["content"] for m in kept] == ["system", "first", "the current question"]
    call = {"id": "a", "function": {"name": "write_file", "arguments": {"content": "z" * 5000}}}
    with pytest.raises(ContextBudgetExceeded):  # the newest tool round itself is still never dropped
        enforce_context_budget([*messages, {"role": "assistant", "content": "", "tool_calls": [call]},
                                {"role": "tool", "name": "write_file", "tool_call_id": "a", "content": "ok"}],
                               600, hard_max_chars=700)
