# SPDX-License-Identifier: Apache-2.0
"""Engine unit tests — no GPU required (loop tested with an injected fixture chat_fn)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.edits import apply_edit_to_content, parse_search_replace_blocks
from horus.engine.loop import run_loop
from horus.engine.repomap import build_repo_map
from horus.engine.session import Session
from horus.engine.tools import Toolbox


def test_parse_blocks_with_file_header():
    text = (
        "Here is the fix:\n"
        "File: a.py\n"
        "<<<<<<< SEARCH\nold\n=======\nnew\n>>>>>>> REPLACE\n"
    )
    edits = parse_search_replace_blocks(text)
    assert edits == [("a.py", "old", "new")]


def test_apply_edit_exact_and_fuzzy():
    content = "def f():\n    return 1\n"
    assert apply_edit_to_content(content, "return 1", "return 2") == "def f():\n    return 2\n"
    # whitespace-tolerant (uniform extra indent, as aider's algorithm handles)
    assert apply_edit_to_content(content, "  def f():\n      return 1", "  def f():\n      return 2") == "def f():\n    return 2\n"
    with pytest.raises(ValueError):
        apply_edit_to_content(content, "not present at all", "x")


def test_apply_edit_create_new_file():
    assert apply_edit_to_content("", "", "hello\n") == "hello\n"


def test_toolbox_confinement(tmp_path):
    box = Toolbox(tmp_path)
    (tmp_path / "ok.py").write_text("x = 1\n")
    with pytest.raises(Exception):
        box._resolve("../escape.py")
    with pytest.raises(Exception):
        box.apply_edit("tests/test_x.py", "a", "b")
    out = box.apply_edit("ok.py", "x = 1", "x = 2")
    assert "applied" in out
    assert (tmp_path / "ok.py").read_text() == "x = 2\n"


def test_toolbox_dangerous_command_rejected(tmp_path):
    box = Toolbox(tmp_path)
    with pytest.raises(Exception):
        box.run_command("rm -rf /")
    with pytest.raises(Exception):
        box.run_command("git push origin main")
    out = box.run_command("echo hello")
    assert "hello" in out and "exit=0" in out


def test_repomap_ranks_relevant(tmp_path):
    (tmp_path / "mathx.py").write_text("def weighted_mean():\n    pass\n")
    (tmp_path / "unrelated.py").write_text("def nothing():\n    pass\n")
    rmap = build_repo_map(tmp_path, "fix weighted_mean computation")
    assert "mathx.py" in rmap.splitlines()[0]


def test_session_roundtrip(tmp_path):
    s = Session(tmp_path / "s.jsonl", task="t", model="m")
    s.event("system_message", content="sys")
    s.event("user_message", content="do it")
    s.event("llm_turn", content="hi", tool_calls=[])
    msgs = s.messages()
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]


def _fixture_repo(tmp_path):
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    return tmp_path


def test_loop_with_fixture_chat(tmp_path):
    """The loop must apply a model-emitted edit and record the session, no GPU needed."""
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "sess.jsonl", task="fix add", model="fixture")
    calls = {"n": 0}

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "content": "I will fix add.",
                "tool_calls": [{
                    "id": "c1",
                    "function": {"name": "apply_edit",
                                 "arguments": {"path": "calc.py", "search": "return a - b",
                                               "replace": "return a + b"}},
                }],
            }
        if calls["n"] == 2:
            return {
                "content": "done",
                "tool_calls": [{
                    "id": "c2",
                    "function": {"name": "run_command", "arguments": {"command": "python -m pytest tests -q"}},
                }],
            }
        return {"content": "All tests pass now.", "tool_calls": []}

    messages, stats = run_loop(repo=repo, objective="make add() correct", model="fixture",
                               session=session, max_turns=6, chat_fn=fake_chat)
    assert stats.edits_applied == 1
    assert stats.failure_class == "completed"
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert len(session.messages()) >= 4


def test_loop_text_fallback_edits(tmp_path):
    """If the model emits no tool calls but SEARCH/REPLACE text, the loop applies it."""
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s2.jsonl", task="fix add", model="fixture")

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        if len(messages) < 4:
            return {"content": "File: calc.py\n<<<<<<< SEARCH\nreturn a - b\n=======\nreturn a + b\n>>>>>>> REPLACE\n",
                    "tool_calls": []}
        return {"content": "fixed", "tool_calls": []}

    messages, stats = run_loop(repo=repo, objective="fix add", model="fixture",
                               session=session, max_turns=4, chat_fn=fake_chat)
    assert stats.edits_applied == 1
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"
