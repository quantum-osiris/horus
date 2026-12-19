# SPDX-License-Identifier: Apache-2.0
"""A request that says "do not change any files" runs with every file-changing tool refused.

Found live on Beta (2026-12-19): asked "Reply with one short sentence about what this repository
contains. Do not change any files.", the local model tried to edit HORUS's own source anyway.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from horus.engine.tools import READ_ONLY_REFUSAL, Toolbox, ToolError_
from horus.tui import runtime
from horus.tui.intent import forbids_changes, only_asks

READ_ONLY = [
    "Reply with one short sentence about what this repository contains. Do not change any files.",
    "Why does test_x fail? Don't modify anything.",
    "Explain the bug without editing the code.",
    "Summarize stock.py and make no changes.",
    "Do not make any changes.",
    "don\u2019t touch the files",
]
MAY_EDIT = [
    "Fix the bug but do not change the public API",
    "Fix it without changing any other files",
    "Don't change anything in tests/",
    "Fix X, don't change files except stock.py",
    "Fix the bug without changing anything else",
    "Do not make any changes to the API",
    "Add a read-only property",
    "Change the file header",
]


@pytest.mark.parametrize("text", READ_ONLY)
def test_whole_request_prohibitions_make_it_read_only(text: str) -> None:
    assert forbids_changes(text)


@pytest.mark.parametrize("text", MAY_EDIT)
def test_partial_limits_leave_the_request_able_to_edit(text: str) -> None:
    assert not forbids_changes(text)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def test_a_read_only_toolbox_writes_nothing(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    box = Toolbox(repo, use_os_sandbox=False, allow_new_tests=True, read_only=True)
    with pytest.raises(ToolError_, match="read-only"):
        box.write_file("app.py", "X = 2\n", overwrite=True)
    with pytest.raises(ToolError_, match="read-only"):
        box.write_file("new.py", "Y = 1\n")
    with pytest.raises(ToolError_, match="read-only"):
        box.apply_edit("app.py", "X = 1", "X = 3")
    for command in ("echo hi > out.txt", "touch made.txt", "rm app.py", "sed -i s/1/9/ app.py",
                    "cat app.py>copy.py", "ls $(touch made.txt)", "ls `touch made.txt`", "cat <(touch made.txt)"):
        with pytest.raises(ToolError_, match="read-only"):
            box.run_command(command)
    assert (repo / "app.py").read_text(encoding="utf-8") == "X = 1\n"
    assert sorted(p.name for p in repo.iterdir() if p.name != ".git") == ["app.py"]
    # Reading still works.
    assert box.run_command("ls").startswith("exit=0")
    assert "X = 1" in box.run_command("cat app.py")


def test_a_normal_toolbox_still_writes(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    box = Toolbox(repo, use_os_sandbox=False, allow_new_tests=True)
    box.write_file("app.py", "X = 2\n", overwrite=True)
    assert (repo / "app.py").read_text(encoding="utf-8") == "X = 2\n"


def _call(name: str, **args: object) -> dict:
    return {"content": "", "tool_calls": [{"id": name, "function": {"name": name, "arguments": args}}]}


def test_a_chat_that_forbids_changes_refuses_the_models_edit(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    replies = iter([
        _call("write_file", path="app.py", content="X = 99\n", overwrite=True),
        {"content": "It holds one constant, X."},
    ])
    seen: list[str] = []

    def chat(**kw):
        seen.extend(str(m.get("content") or "") for m in kw["messages"] if m.get("role") == "tool")
        return next(replies)

    ctrl = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"), chat_fn=chat)
    try:
        res = ctrl.run_conversational_objective("What is in this repository? Do not change any files.")
    finally:
        ctrl.close()
    assert res["ok"] and res["content"] == "It holds one constant, X."
    assert (repo / "app.py").read_text(encoding="utf-8") == "X = 1\n"
    assert any(READ_ONLY_REFUSAL in text for text in seen)


@pytest.mark.parametrize("text", [
    "Why did this build fail?",
    "Why did that last command fail? Answer in one or two sentences.",
    "Find where this function is called.",
    "Show me what changed since the last verified build.",
    "How do I add a test?",
    "Why did the build fail and how do I fix it?",
])
def test_questions_are_read_only(text: str) -> None:
    assert only_asks(text)


@pytest.mark.parametrize("text", [
    "Fix the failing tests and show me the diff.",
    "Can you fix the failing test?",
    "Why does it fail? Fix it.",
    "Show me the diff and apply it.",
    "Explain the bug, then fix it.",
    "do it",
    "Compile this circuit for the selected simulator.",
])
def test_requests_for_a_change_stay_able_to_edit(text: str) -> None:
    assert not only_asks(text)


def test_a_question_cannot_change_files_even_when_the_model_tries(tmp_path: Path) -> None:
    """Found live on Beta: asked why `ls build/` failed, the model wrote a file named `build`."""
    repo = _repo(tmp_path)
    replies = iter([
        _call("write_file", path="build", content="mkdir build\n"),
        {"content": "There is no build directory."},
    ])
    seen: list[str] = []

    def chat(**kw):
        seen.extend(str(m.get("content") or "") for m in kw["messages"] if m.get("role") == "tool")
        return next(replies)

    ctrl = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"), chat_fn=chat)
    try:
        res = ctrl.run_conversational_objective("Why did that last command fail?")
    finally:
        ctrl.close()
    assert res["ok"] and res["content"] == "There is no build directory."
    assert not (repo / "build").exists() and any(READ_ONLY_REFUSAL in text for text in seen)


def test_a_chat_that_ends_without_an_answer_is_not_recorded_as_finished(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ctrl = runtime.HorusRuntimeController(
        repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
        chat_fn=lambda **_kw: _call("read_file", path="app.py"),  # the same read, over and over
    )
    try:
        res = ctrl.run_conversational_objective("What is in this repository?", request_id="r1")
        journal = ctrl.journal.path
    finally:
        ctrl.close()
    assert (res["ok"], res["code"]) == (False, "NO_ANSWER")
    assert "without a final answer" in res["error"] and res["content"] == ""
    ends = [json.loads(line) for line in Path(journal).read_text(encoding="utf-8").splitlines()]
    ends = [e["payload"] for e in ends if e["event_type"] == "task.updated" and e["payload"].get("request_id") == "r1"]
    assert ends and (ends[-1]["status"], ends[-1]["outcome"]) == ("failed", "NO_ANSWER")
