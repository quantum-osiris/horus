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


def test_a_question_that_loops_on_one_read_still_gets_an_answer(tmp_path: Path) -> None:
    """Found live through the browser API: asked why HORUS uses bubblewrap, qwen25c-7b read
    src/horus/tui/runtime.py five times and HORUS stopped it with no answer at all."""
    repo = _repo(tmp_path)
    offered_tools: list[int] = []
    nudges: list[str] = []

    def chat(**kw):
        offered_tools.append(len(kw.get("tools") or []))
        nudges.extend(str(m["content"]) for m in kw["messages"][-1:] if m.get("role") == "user")
        if not kw.get("tools"):  # tools withdrawn: the model answers from what it read
            return {"content": "app.py sets X to 1."}
        return _call("read_file", path="app.py")  # the same read, over and over

    ctrl = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"), chat_fn=chat)
    try:
        res = ctrl.run_conversational_objective("What does app.py set X to?")
    finally:
        ctrl.close()
    assert res["ok"] and res["content"] == "app.py sets X to 1."
    assert offered_tools[-1] == 0 and min(offered_tools[:-1]) > 0, "the answer was asked for before tools ran out"
    assert any("Answer the question now" in n for n in nudges), "a question was nudged toward making an edit"
    assert not any("make the edit" in n for n in nudges)


def test_grep_reads_a_pattern_in_the_folder_argument_as_everywhere(tmp_path: Path) -> None:
    from horus.engine.tools import Toolbox

    repo = _repo(tmp_path)
    assert "app.py:1: X = 1" in Toolbox(repo, use_os_sandbox=False).grep("X = ", ".*")


def test_a_question_does_not_wait_for_reconciliation_but_a_change_does(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    first = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                           chat_fn=lambda **_: {"content": "ok"})
    sid = first.state.session_id
    first.close()
    (repo / "app.py").write_text("X = 2\n", encoding="utf-8")  # an edit made outside the session
    prompts: list[str] = []

    def chat(**kw):
        prompts.append(str(kw["messages"][-1]["content"]))
        return {"content": "app.py sets X to 2."}

    resumed = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                             session_id=sid, chat_fn=chat)
    try:
        assert resumed.state.reconcile_required
        asked = resumed.run_conversational_objective("What does app.py set X to?")
        assert asked["ok"] and asked["content"] == "app.py sets X to 2."
        assert "changed since this session last saw them" in prompts[-1]
        change = resumed.run_conversational_objective("Set X to 3 in app.py.")
        assert not change["ok"] and "checkpoint" in change["error"]
    finally:
        resumed.close()
    assert (repo / "app.py").read_text() == "X = 2\n"


def test_a_search_that_finds_nothing_in_one_file_says_where_else_it_occurs(tmp_path: Path) -> None:
    from horus.engine.tools import Toolbox

    repo = _repo(tmp_path)
    (repo / "sandbox.py").write_text("BWRAP = 'bubblewrap'\n", encoding="utf-8")
    box = Toolbox(repo, use_os_sandbox=False)
    assert box.grep("bubblewrap", "app.py") == "(no matches in app.py; elsewhere in the repository: sandbox.py)"
    assert box.grep("nothing-like-this", "app.py") == "(no matches in app.py, nor anywhere else in the repository)"
    assert box.grep("nothing-like-this") == "(no matches)"


def test_a_test_run_in_a_question_cannot_change_files(tmp_path: Path) -> None:
    """Seen live (2026-12-19): asked "what does this repository contain? Do not change any files",
    the model ran the whole test suite. Test runs stay allowed in a question (to answer "why does this
    test fail?"), but they run in the OS sandbox with the repository mounted read-only."""
    import sys

    from horus.sandbox_os import probe_bwrap_sandbox

    if not probe_bwrap_sandbox().get("available"):
        pytest.skip("needs the bwrap OS sandbox")
    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_w.py").write_text(
        "from pathlib import Path\n\n\ndef test_w():\n"
        "    Path(__file__).resolve().parent.parent.joinpath('written.txt').write_text('x')\n",
        encoding="utf-8",
    )
    run = f"{sys.executable} -m pytest -q -p no:cacheprovider tests/test_w.py"
    out = Toolbox(repo, use_os_sandbox=True, read_only=True).run_command(run)
    assert out.startswith("exit=1") and "Read-only file system" in out, out
    assert not (repo / "written.txt").exists()
    assert "exit=0" in Toolbox(repo, use_os_sandbox=True, read_only=True).run_command("ls")
    # The same run when changes are allowed writes the file: the read-only mount is what stopped it.
    assert Toolbox(repo, use_os_sandbox=True).run_command(run).startswith("exit=0")
    assert (repo / "written.txt").exists()


def test_a_test_run_in_a_question_needs_the_sandbox(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    box = Toolbox(repo, use_os_sandbox=False, read_only=True)
    with pytest.raises(ToolError_, match="read-only.*OS sandbox"):
        box.run_command("python3 -m pytest -q")
    assert "exit=0" in box.run_command("ls")  # a command that only reads still runs


def test_without_bwrap_a_question_still_reads_but_runs_no_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Termux on the Fold has no bwrap: `ls` in a question still runs, a test run is refused."""
    import horus.sandbox_os as sandbox_os

    monkeypatch.setattr(sandbox_os, "_BWRAP_PROBE_CACHE", {"available": False, "reason": "no bwrap (test)"})
    repo = _repo(tmp_path)
    box = Toolbox(repo, use_os_sandbox=True, read_only=True)
    assert "exit=0" in box.run_command("ls")
    with pytest.raises(ToolError_, match="OS sandbox required but unavailable"):
        box.run_command("python3 -m pytest -q")


@pytest.mark.parametrize("text,about", [
    ("Why does test_parse fail?", True),
    ("Do the tests pass?", True),
    ("What broke CI yesterday?", True),
    ("Explain this traceback.", True),
    ("Reply with one short sentence about what this repository contains. Do not change any files.", False),
    ("Where is run_in_os_sandbox defined?", False),
    ("Why does HORUS run shell commands inside bubblewrap?", False),
])
def test_only_a_question_about_tests_or_failures_runs_tests(text: str, about: bool) -> None:
    from horus.tui.intent import asks_about_tests

    assert asks_about_tests(text) is about


def test_a_question_not_about_tests_gets_no_test_run(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    box = Toolbox(repo, use_os_sandbox=False, read_only=True, question_runs_tests=False)
    with pytest.raises(ToolError_, match="not about tests"):
        box.run_command("python3 -m pytest -q")
    assert "exit=0" in box.run_command("ls")


def test_the_console_tells_the_loop_whether_a_question_may_run_tests(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[bool, bool]] = []
    real = runtime.run_loop

    def spy(**kw):
        seen.append((kw["read_only"], kw["question_runs_tests"]))
        return real(**kw)

    monkeypatch.setattr(runtime, "run_loop", spy)
    repo = _repo(tmp_path)
    ctrl = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                          chat_fn=lambda **_: {"content": "ok"})
    try:
        ctrl.run_conversational_objective("What does this repository contain?")
        ctrl.run_conversational_objective("Why does test_x fail?")
        ctrl.run_conversational_objective("Set X to 2 in app.py.")
    finally:
        ctrl.close()
    assert seen == [(True, False), (True, True), (False, True)]
