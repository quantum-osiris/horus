# SPDX-License-Identifier: Apache-2.0
"""A bare home-directory launch can converse without treating home as a project."""
from __future__ import annotations

import pytest

from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.views.inline import render_status_line, run_inline_console
from horus.workspace_scan import INCOMPLETE_TREE, MAX_FILE_BYTES, WorkspaceScan


DRAFT = ("Give me the exact Claude Code prompt to get Docker working on Node Beta WSL2 "
         "and verify it before running the Enigma qualification. No pushes or submissions.")


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    monkeypatch.setenv("USERPROFILE", str(folder))
    monkeypatch.chdir(folder)
    (folder / "note.txt").write_text("HOME_FILE_CANARY")
    with (folder / "big.dat").open("wb") as f:
        f.truncate(MAX_FILE_BYTES + 1)
    return folder


def test_plain_prompt_from_home_reaches_model_without_tools(home):
    calls = []

    def chat(**kw):
        calls.append(kw)
        return {"content": "Draft ready."}

    ctrl = runtime.HorusRuntimeController(chat_fn=chat)
    try:
        result = ctrl.run_conversational_objective(DRAFT)
        assert result["ok"], result
        assert result["content"] == "Draft ready."
        assert len(calls) == 1 and calls[0]["tools"] == []
        assert DRAFT in str(calls[0]["messages"])
        assert ctrl.state.reconcile_required and ctrl.state.baseline_tree_sha256 == INCOMPLETE_TREE
        assert ctrl.checkpointer.count == 0
    finally:
        ctrl.close()


def test_no_home_walk_on_start_question_close_or_resume(home, monkeypatch):
    scans = []
    original = WorkspaceScan.files

    def observed(self, *a, **kw):
        if self.root == home:
            scans.append(kw)
        return original(self, *a, **kw)

    monkeypatch.setattr(WorkspaceScan, "files", observed)
    calls = []

    def chat(**kw):
        calls.append(str(kw["messages"]))
        return {"content": "No project is attached."}

    sid = None
    for q in ("? Describe @note.txt", "And what about the previous answer?"):
        ctrl = runtime.HorusRuntimeController(chat_fn=chat, session_id=sid)
        try:
            sid = ctrl.state.session_id
            result = ctrl.run_conversational_objective(q)
            assert result["ok"] and not result["attached_files"]
        finally:
            ctrl.close()
    assert not scans
    assert "HOME_FILE_CANARY" not in str(calls)
    assert "No project is attached." in calls[-1]


def test_home_plain_text_cannot_invoke_an_unsolicited_tool(home, monkeypatch):
    dispatched = []
    monkeypatch.setattr(runtime.Toolbox, "dispatch", lambda *a, **kw: dispatched.append(a) or "denied")
    answers = iter([
        {"content": "", "tool_calls": [{"id": "t1", "function": {
            "name": "read_file", "arguments": {"path": "note.txt"}}}]},
        {"content": "Here is the explanation."},
    ])
    ctrl = runtime.HorusRuntimeController(chat_fn=lambda **_: next(answers))
    try:
        assert ctrl.run_conversational_objective("? Help me write a prompt.")["ok"]
        assert not dispatched
    finally:
        ctrl.close()


def test_home_rejects_project_actions_with_actionable_guidance(home):
    ctrl = runtime.HorusRuntimeController(chat_fn=lambda **_: pytest.fail("unexpected model call"))
    try:
        profile = detect_render_profile(force_plain=True)
        assert "CHAT" in render_status_line(ctrl, profile)
        for result in (ctrl.run_conversational_objective("Fix a bug in note.txt"),
                       ctrl.dispatch_procedure_work("Fix a bug in note.txt"),
                       ctrl.dispatch_procedure_work("Fix it", accept_current_files=True)):
            assert not result["ok"] and "--repo" in result["error"]
        ck = execute_slash_command("/checkpoint", ctrl, profile)
        assert not ck.ok and "--repo" in ck.text
        assert ctrl.state.reconcile_required and ctrl.checkpointer.count == 0
        assert (home / "note.txt").read_text() == "HOME_FILE_CANARY"
    finally:
        ctrl.close()


def test_inline_plain_conversation_and_long_paste(home):
    calls = []

    def chat(**kw):
        calls.append(kw)
        return {"content": "Here is a draft."}

    output = []
    ctrl = runtime.HorusRuntimeController(chat_fn=chat)
    try:
        paste = "\x1b[200~" + DRAFT + "\nBackground." * 361 + "\x1b[201~"
        run_inline_console(ctrl, force_plain=True, scripted_inputs=["hello", paste, "/exit"], output_fn=output.append)
        assert len(calls) == 2 and all(c["tools"] == [] for c in calls)
        assert DRAFT in str(calls[-1]["messages"])
        assert "--repo" in str(output) and "proposal recorded" not in str(output)
    finally:
        ctrl.close()


def test_project_scan_guard_still_blocks_edits_and_allows_questions(home):
    project = home / "project"
    project.mkdir()
    with (project / "big.dat").open("wb") as f:
        f.truncate(MAX_FILE_BYTES + 1)
    ctrl = runtime.HorusRuntimeController(repo=project, chat_fn=lambda **_: {"content": "Read only."})
    try:
        assert ctrl.state.reconcile_required
        assert not ctrl.run_conversational_objective("Fix the bug in app.py")["ok"]
        assert ctrl.run_conversational_objective("? Give me a draft.")["ok"]
        assert ctrl.state.reconcile_required
    finally:
        ctrl.close()


def test_drafting_does_not_require_accepting_an_incomplete_project(home):
    project = home / "project"
    project.mkdir()
    with (project / "big.dat").open("wb") as f:
        f.truncate(MAX_FILE_BYTES + 1)
    ctrl = runtime.HorusRuntimeController(repo=project, chat_fn=lambda **_: {"content": "Draft ready."})
    try:
        result = ctrl.run_conversational_objective(DRAFT)
        assert result["ok"] and result["read_only"]
        assert ctrl.state.reconcile_required
        assert not ctrl.run_conversational_objective("Install Docker and fix this project")["ok"]
    finally:
        ctrl.close()


def test_prompt_drafting_in_a_project_offers_no_tools(tmp_path, monkeypatch):
    import subprocess

    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "hh"))
    repo = tmp_path / "proj"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("print('hi')\n")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    calls = []

    def chat(**kw):
        calls.append(kw)
        return {"content": "Prompt: check `docker info` and report the result."}

    ctrl = runtime.HorusRuntimeController(repo=repo, chat_fn=chat)
    try:
        res = ctrl.run_conversational_objective(
            "Give me a prompt I can use to check whether Docker works on this machine. Do not run anything.")
        assert res["ok"] and calls and all(c["tools"] == [] for c in calls)
    finally:
        ctrl.close()
