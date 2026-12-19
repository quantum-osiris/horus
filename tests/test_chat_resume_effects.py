# SPDX-License-Identifier: Apache-2.0
"""A resumed request is told what its interrupted attempt already changed, from the files.

Resume is not a blind rerun. The interrupted worker's in-memory checkpoint dies with it, so a
request that may change files records how the repository looked when it first started (the same
record tasks use to judge a resumed result against the original). On resume, HORUS compares the
files now with that record and tells the operator and the model which files were created, changed
or deleted since. The model checks that work instead of redoing it, and leaves alone what it did
not change (it may be the operator's own edit).
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from horus.quality.originals import load_request_original
from horus.tui import runtime
from horus.tui.views.headless import run_headless_json

CHANGE = "Set X to 2 in app.py and write notes.txt."


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("X = 1\n", encoding="utf-8")
    (repo / "old.txt").write_text("to be removed\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    return repo


def _controller(tmp_path: Path, repo: Path, chat, **kw) -> runtime.HorusRuntimeController:
    return runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                          chat_fn=chat, use_os_sandbox=False, **kw)


def _interrupt_first_attempt(tmp_path: Path, repo: Path) -> str:
    """Start CHANGE, let its edits land, then stop HORUS the way a service restart does."""

    def interrupted(**_kw):
        (repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        (repo / "notes.txt").write_text("half done\n", encoding="utf-8")
        (repo / "old.txt").unlink()
        raise KeyboardInterrupt  # SIGTERM in a worker becomes KeyboardInterrupt (cli.py)

    first = _controller(tmp_path, repo, interrupted)
    sid = first.state.session_id
    with pytest.raises(KeyboardInterrupt):
        first.run_conversational_objective(CHANGE, request_id="req-first")
    first.interrupted("req-first")  # what the worker does on KeyboardInterrupt (cli.py)
    first.close()
    assert load_request_original("req-first") is not None, "the change request kept no record of its start"
    return sid


def _effects(ctrl) -> list[dict]:
    return [e.payload for e in ctrl.journal.load_durable_events() if e.event_type == "request.effects"]


def test_a_resumed_change_request_is_told_what_the_interrupted_attempt_changed(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sid = _interrupt_first_attempt(tmp_path, repo)
    prompts: list[str] = []

    def chat(**kw):
        prompts.append(str(kw["messages"][-1]["content"]))
        return {"content": "X is already 2 and notes.txt exists; nothing is left to do."}

    resumed = _controller(tmp_path, repo, chat, session_id=sid)
    try:
        if resumed.state.reconcile_required:
            resumed.reconcile_workspace_baseline()  # the operator continues from the files as they are
        res = resumed.run_conversational_objective(CHANGE, request_id="req-resume", resumes="req-first")
        assert res["ok"], res
        [effects] = _effects(resumed)
        assert effects["resumes"] == "req-first" and effects["known"] is True
        assert effects["changes"] == [
            {"path": "app.py", "change": "changed"},
            {"path": "notes.txt", "change": "created"},
            {"path": "old.txt", "change": "deleted"},
        ]
        told = prompts[0]
        assert "app.py (changed), notes.txt (created), old.txt (deleted)" in told
        assert "do not redo" in told.lower()
        shown = "\n".join(str(i.get("text")) for i in resumed.state.scrollback)
        assert "app.py (changed)" in shown, "the operator was not shown what the first attempt changed"
    finally:
        resumed.close()
    assert (repo / "app.py").read_text() == "X = 2\n"
    assert load_request_original("req-first") is None, "the record outlived the finished request"


def test_a_resume_that_finds_nothing_changed_says_so(tmp_path: Path) -> None:
    repo = _repo(tmp_path)

    def stopped_before_any_edit(**_kw):
        raise KeyboardInterrupt

    first = _controller(tmp_path, repo, stopped_before_any_edit)
    sid = first.state.session_id
    with pytest.raises(KeyboardInterrupt):
        first.run_conversational_objective(CHANGE, request_id="req-first")
    first.interrupted("req-first")
    first.close()
    prompts: list[str] = []
    resumed = _controller(tmp_path, repo, lambda **kw: prompts.append(str(kw["messages"][-1]["content"]))
                          or {"content": "done"}, session_id=sid)
    try:
        resumed.run_conversational_objective(CHANGE, request_id="req-resume", resumes="req-first")
        [effects] = _effects(resumed)
        assert effects["known"] is True and effects["changes"] == []
        assert "no file has changed since it first started" in prompts[0]
    finally:
        resumed.close()


def test_a_resume_without_a_record_says_it_cannot_tell(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    prompts: list[str] = []
    ctrl = _controller(tmp_path, repo, lambda **kw: prompts.append(str(kw["messages"][-1]["content"]))
                       or {"content": "done"})
    try:
        ctrl.run_conversational_objective(CHANGE, request_id="req-resume", resumes="req-from-an-older-horus")
        [effects] = _effects(ctrl)
        assert effects["known"] is False and effects["changes"] == []
        assert "cannot tell what the interrupted attempt already changed" in prompts[0]
    finally:
        ctrl.close()


def test_a_question_keeps_no_record_and_a_failed_change_keeps_its_record(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    ctrl = _controller(tmp_path, repo, lambda **_kw: {"content": "X is 1."})
    try:
        ctrl.run_conversational_objective("What is X in app.py?", request_id="req-question")
        assert load_request_original("req-question") is None  # a question cannot change files
        ctrl.run_conversational_objective("Set X to 5 in app.py.", request_id="req-done")
        assert load_request_original("req-done") is None  # finished: nothing left to resume
    finally:
        ctrl.close()

    def failing(**_kw):
        raise RuntimeError("model server went away")

    broken = _controller(tmp_path, repo, failing)
    try:
        res = broken.run_conversational_objective("Set X to 6 in app.py.", request_id="req-failed")
        assert not res["ok"]
        assert load_request_original("req-failed") is not None  # kept, so a resume can compare
    finally:
        broken.close()


def test_the_service_worker_passes_the_resumed_request_through(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    sid = _interrupt_first_attempt(tmp_path, repo)
    lines: list[str] = []
    worker = _controller(tmp_path, repo, lambda **_kw: {"content": "already done"}, session_id=sid)
    try:
        if worker.state.reconcile_required:
            worker.reconcile_workspace_baseline()
        run_headless_json(worker, CHANGE, request_id="req-resume", resumes="req-first", emit_fn=lines.append)
        [effects] = _effects(worker)
        assert effects["resumes"] == "req-first" and len(effects["changes"]) == 3
        submitted = [e.payload for e in worker.journal.load_durable_events()
                     if e.event_type == "message.submitted" and e.correlation_id == "req-resume"]
        assert submitted and submitted[0].get("resumes") == "req-first"
        assert any('"request.effects"' in line for line in lines)
    finally:
        worker.close()


def test_a_question_asked_again_is_answered_on_a_fresh_context(tmp_path: Path) -> None:
    """Seen live (2026-12-19): asked again, a local model repeated its earlier wrong answer 4/4 times,
    even after reading the right file (a note saying the earlier answer was unchecked did not help);
    in a fresh session it answered correctly."""
    repo = _repo(tmp_path)
    calls: list[str] = []
    replies = iter(["X is 7.", "X is 1.", "Y is not defined."])

    def chat(**kw):
        calls.append(" ".join(str(m.get("content")) for m in kw["messages"]))
        return {"content": next(replies, "done")}

    ctrl = _controller(tmp_path, repo, chat)
    try:
        ctrl.run_conversational_objective("What is X in app.py?")  # answered wrongly
        ctrl.run_conversational_objective("what is X in app.py")  # the same question again
        ctrl.run_conversational_objective("What is Y in app.py?")  # a follow-up on the session
        history = [m["content"] for m in ctrl.loop_session.messages() if m["role"] == "assistant"]
        leftovers = list(ctrl.loop_session.path.parent.glob("*.reask-*"))
    finally:
        ctrl.close()
    assert len(calls) == 3  # one model call per question
    assert "X is 7." not in calls[1], "the earlier reply was in the context of the repeated question"
    assert "X is 1." in calls[2], "the fresh answer did not join the session's history"
    assert history[-3:] == ["X is 7.", "X is 1.", "Y is not defined."]
    assert not leftovers


def test_the_console_resume_command_says_what_the_interrupted_attempt_changed(tmp_path: Path) -> None:
    from horus.tui.commands.registry import execute_slash_command
    from horus.tui.rendering.theme import detect_render_profile

    repo = _repo(tmp_path)
    sid = _interrupt_first_attempt(tmp_path, repo)
    prompts: list[str] = []
    console = _controller(tmp_path, repo, lambda **kw: prompts.append(str(kw["messages"][-1]["content"]))
                          or {"content": "already done"}, session_id=sid)
    try:
        if console.state.reconcile_required:
            console.reconcile_workspace_baseline()
        res = execute_slash_command("/resume", console, detect_render_profile(force_plain=True, columns=100, rows=30))
        assert res.ok, res.text
        [effects] = _effects(console)
        assert effects["resumes"] == "req-first" and len(effects["changes"]) == 3
        assert "app.py (changed)" in prompts[0]
        again = execute_slash_command("/resume", console, detect_render_profile(force_plain=True, columns=100, rows=30))
        assert "already" in again.text.lower() or not _effects(console)[1:], "a finished request was resumed again"
    finally:
        console.close()


def test_a_question_asked_again_and_stopped_leaves_no_temporary_context(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    answers = iter([{"content": "X is 1."}])

    def chat(**_kw):
        try:
            return next(answers)
        except StopIteration:
            raise KeyboardInterrupt from None  # Ctrl-C during the repeated question

    ctrl = _controller(tmp_path, repo, chat)
    try:
        ctrl.run_conversational_objective("What is X in app.py?")
        with pytest.raises(KeyboardInterrupt):
            ctrl.run_conversational_objective("What is X in app.py?")
        assert not list(ctrl.loop_session.path.parent.glob("*.reask-*"))
    finally:
        ctrl.close()
