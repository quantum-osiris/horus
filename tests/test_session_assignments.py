# SPDX-License-Identifier: Apache-2.0
"""Request retries, dispatch identity and the process boundaries on either side of receipt."""
from __future__ import annotations

import hashlib
import json
import multiprocessing
import os
import sqlite3
import subprocess
from unittest.mock import patch

import pytest

from horus.sessions import SessionError, SessionService
from horus.tui import runtime


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("HORUS_MISSION_ID", raising=False)
    monkeypatch.delenv("HORUS_MISSION_DB", raising=False)
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    db = tmp_path / "state.db"
    sid = SessionService([repo], db_path=db).create_session({"model": "fixture:latest"})["session_id"]
    return repo, db, sid


def _add_test(repo, db):
    """A project with a test, and a session that starts after it, as chat needs to reach the procedure."""
    (repo / "test_a.py").write_text("def test_a():\n    assert True\n")
    return SessionService([repo], db_path=db).create_session({"model": "fixture:latest"})["session_id"]


REQUEST = {"text": "Check the code", "kind": "task", "request_id": "same", "acceptance_tests": ["/t.py"]}


@pytest.mark.parametrize("change", [
    {"text": "Check the code "}, {"kind": "chat", "acceptance_tests": []},
    {"acceptance_tests": ["/different.py"]},
])
def test_changed_request_conflicts_even_before_journal(session, change):
    repo, db, sid = session
    with patch("horus.sessions.subprocess.Popen") as launch, patch("horus.sessions.threading.Thread"):
        launch.return_value.pid = os.getpid()
        service = SessionService([repo], db_path=db)
        first = service.submit(sid, REQUEST)
        with pytest.raises(SessionError) as err:
            service.submit(sid, {**REQUEST, **change})
        assert (err.value.status, err.value.code) == (409, "REQUEST_CONFLICT")
        restarted = SessionService([repo], db_path=db)
        duplicate = restarted.submit(sid, dict(reversed(list(REQUEST.items()))))
        assert duplicate == {**first, "duplicate": True}
        with pytest.raises(SessionError):
            restarted.submit(sid, {**REQUEST, **change})
        assert launch.call_count == 1


@pytest.mark.parametrize("kind", ["chat", "task"])
def test_worker_uses_one_assignment_per_request_including_resume(session, monkeypatch, kind):
    repo, db, sid = session
    sid = _add_test(repo, db)
    calls = []

    def dispatch(**kwargs):
        calls.append(kwargs)
        return {"outcome": "BLOCKED", "accepted": False}

    monkeypatch.setattr(runtime, "orchestrate_engineering_task", dispatch)
    text = "Fix the bug in a.py please"
    for request_id, origin in [("initial", None), ("initial", None), ("again", "initial")]:
        ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
        try:
            run = ctrl.run_conversational_objective if kind == "chat" else ctrl.dispatch_procedure_work
            result = run(text, request_id=request_id, resumes=origin)
            if len(calls) == 1 and result.get("duplicate"):
                assert not result.get("accepted")
        finally:
            ctrl.close()
    assert len(calls) == 2
    assert calls[0]["task_id"] != calls[1]["task_id"]
    assert calls[0]["session_assignment"].mission_id == calls[1]["session_assignment"].mission_id
    for call in calls:
        assert call["task_id"] == call["session_assignment"].assignment_id
        assert call["mission_store"] is None and call["mission_id"] is None  # local tracking grants no authority
    service = SessionService([repo], db_path=db)
    last = service.get_session(sid)["last_request"]
    assert last["assignment_id"] == calls[-1]["task_id"]
    assert last["mission_id"] == calls[-1]["session_assignment"].mission_id
    assert last["resumes"] == "initial"
    digest_fields = {"kind": kind, "text": text, "acceptance_tests": [], "resumes": "initial",
                     "accept_current_files": False}
    canonical = json.dumps(digest_fields, sort_keys=True, separators=(",", ":")).encode()
    assert last["request_sha256"] == hashlib.sha256(canonical).hexdigest()
    with pytest.raises(SessionError) as err:
        service.submit(sid, {"text": text, "kind": kind, "request_id": "again"})
    assert err.value.code == "REQUEST_CONFLICT"
    with sqlite3.connect(db) as conn:
        records = conn.execute("SELECT assignment_id, routing_json FROM session_requests WHERE session_id=?", (sid,))
        by_id = {assignment: json.loads(routing) for assignment, routing in records}
    for call in calls:
        routing = by_id[call["task_id"]]
        assert routing["policy"] == call["policy"]
        assert routing["engine_id"] == call["preferred_engine"]
        assert routing["model"] == call["preferred_model"]
        assert set(routing["competencies"].values()) == {"UNQUALIFIED"}


@pytest.mark.parametrize("has_tests", [False, True])
def test_chat_change_uses_the_tool_loop_until_the_project_has_tests(session, monkeypatch, has_tests):
    """In an empty folder the procedure stopped before asking the model, so no file was ever written."""
    repo, db, sid = session
    if has_tests:
        sid = _add_test(repo, db)
    used = []
    monkeypatch.setattr(runtime.HorusRuntimeController, "_run_chat_task",
                        lambda self, *a, **k: used.append("procedure") or {"ok": True})

    def loop(*_args, **_kwargs):
        used.append("loop")
        raise RuntimeError("stop here: only the route is under test")

    monkeypatch.setattr(runtime, "run_loop", loop)
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        ctrl.run_conversational_objective("Create calculator.py with add and multiply", request_id="new")
    except RuntimeError:
        pass
    finally:
        ctrl.close()
    assert used[:1] == (["procedure"] if has_tests else ["loop"])


@pytest.mark.parametrize("kind", ["chat", "task"])
def test_explicit_mission_reaches_authorization_and_denies_unknown_id(session, monkeypatch, kind):
    repo, db, sid = session
    monkeypatch.setenv("HORUS_MISSION_ID", "00000000-0000-0000-0000-000000000001")
    monkeypatch.setenv("HORUS_MISSION_DB", str(db.with_name("missions.db")))
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        run = ctrl.run_conversational_objective if kind == "chat" else ctrl.dispatch_procedure_work
        with patch("horus.quality.orchestrator.run_baseline_reproduction") as baseline, \
                patch("horus.tui.runtime.orchestrate_engineering_task", wraps=runtime.orchestrate_engineering_task) as dispatch:
            # A missing grant must stop work before baseline or model selection.
            baseline.side_effect = AssertionError("unauthorized engineering worker started")
            result = run("Fix the bug in a.py please", request_id="explicit")
            assert result["outcome"] == "CAPABILITY_DENIED"
            assert dispatch.call_args.kwargs["mission_id"] == os.environ["HORUS_MISSION_ID"]
            assert str(dispatch.call_args.kwargs["mission_store"].path) == os.environ["HORUS_MISSION_DB"]
            baseline.assert_not_called()
    finally:
        ctrl.close()


def _submitter(repo, db, sid, barrier, log, crash):
    service = SessionService([repo], db_path=db)
    with patch("horus.sessions.subprocess.Popen") as spawn, patch("horus.sessions.threading.Thread") as thread:
        # A live stand-in for the waiting subprocess, shared by both client processes.
        spawn.return_value.pid = os.getppid()
        if crash == "before":
            spawn.side_effect = lambda *_a, **_k: os._exit(41)
        if crash == "after":
            thread.return_value.start.side_effect = lambda: os._exit(42)
        barrier.wait(timeout=10)
        service.submit(sid, REQUEST)
        if spawn.called:
            with log.open("a") as out:
                out.write("spawned\n")


@pytest.mark.parametrize("crash", ["before", "after", None])
def test_racing_clients_and_server_death(session, tmp_path, crash):
    repo, db, sid = session
    ctx = multiprocessing.get_context("spawn")
    log = tmp_path / "launches"
    barrier = ctx.Barrier(1 if crash else 2)
    workers = [ctx.Process(target=_submitter, args=(repo, db, sid, barrier, log, crash))
               for _ in range(1 if crash else 2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(20)
        assert worker.exitcode == {"before": 41, "after": 42, None: 0}[crash]
    with patch("horus.sessions.subprocess.Popen") as spawn, patch("horus.sessions.threading.Thread"):
        spawn.return_value.pid = os.getpid()
        service = SessionService([repo], db_path=db)
        retry = service.submit(sid, REQUEST)
        assert retry["duplicate"] == (crash != "before")
        assert spawn.call_count == int(crash == "before")
        if crash is None:
            assert log.read_text().splitlines() == ["spawned"]
        assert service.submit(sid, REQUEST)["assignment_id"] == retry["assignment_id"]


def test_distinct_sessions_cannot_borrow_or_discard_the_others_baseline(session):
    from horus.quality.originals import (
        discard_request_original,
        load_request_original,
        record_request_original,
    )

    repo, _db, sid = session
    (repo / "sample").write_text("one")
    record_request_original(repo, "repeat", session_id=sid)
    (repo / "sample").write_text("two")
    record_request_original(repo, "repeat", session_id="second")
    assert load_request_original("repeat", session_id=sid)["sample"] == b"one"
    assert load_request_original("repeat", session_id="second")["sample"] == b"two"
    assert load_request_original("repeat") is None
    discard_request_original("repeat", session_id="second")
    assert load_request_original("repeat", session_id=sid)["sample"] == b"one"
    assert load_request_original("repeat", session_id="second") is None


def _worker_crash(repo, db, sid, log, phase):
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)

    def dispatch(**kwargs):
        with log.open("a") as stream:
            stream.write(kwargs["task_id"] + "\n")
        if phase == "before":
            os._exit(51)
        return {"outcome": "BLOCKED", "accepted": False}

    with patch("horus.tui.runtime.orchestrate_engineering_task", dispatch), \
            patch("horus.protocol.assignments.Assignment.finish", side_effect=lambda *_a: os._exit(52)):
        ctrl.dispatch_procedure_work(REQUEST["text"], request_id="same", acceptance_tests=REQUEST["acceptance_tests"])


@pytest.mark.parametrize("phase", ["before", "after"])
def test_real_process_death_around_terminal_journal_receipt_does_not_repeat_dispatch(session, tmp_path, phase):
    repo, db, sid = session
    log = tmp_path / "dispatches"
    worker = multiprocessing.get_context("spawn").Process(target=_worker_crash, args=(repo, db, sid, log, phase))
    worker.start()
    worker.join(20)
    assert worker.exitcode == (51 if phase == "before" else 52)
    service = SessionService([repo], db_path=db)
    assert bool(service.recover_interrupted()) == (phase == "before")
    with patch("horus.sessions.subprocess.Popen") as spawn:
        retry = service.submit(sid, REQUEST)
        assert retry["duplicate"] is True
        assert log.read_text().splitlines() == [retry["assignment_id"]]
        spawn.assert_not_called()


@pytest.mark.parametrize("case", ["missing", "deterministic_only", "mismatch", "advisor"])
def test_worker_acceptance_does_not_invent_reviewer_coverage(session, monkeypatch, case):
    repo, db, sid = session
    attempt = {"attempt": 1, "det_all_passed": True, "qca_verdict": "accepted", "verification_receipt_id": "v1"}
    order = {"iteration": 1, "verdict": "accepted", "advisory_model_audit": case != "deterministic_only",
             "reproducible_evidence": {"receipt_id": "other" if case == "mismatch" else "v1", "audited_requirements": 1}}
    result = {"accepted": True, "outcome": "VERIFIED_SUCCESS", "acceptance_receipt_id": "r1",
              "worker_history": [attempt] if case != "missing" else [], "work_orders": [order] if case != "missing" else []}
    monkeypatch.setattr(runtime, "orchestrate_engineering_task", lambda **_kw: dict(result))
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        ctrl.dispatch_procedure_work("Check one requirement.")
        payload = next(e.payload for e in ctrl.journal.load_durable_events() if e.event_type == "verification.completed")
        assert (payload["qca_verdict"] == "accepted") == (case == "advisor")
        assert payload["independent_review_recorded"] is (case == "advisor")
        assert payload["deterministic_all_passed"] is (case != "missing")
        assert payload["worker_outcome"] == "VERIFIED_SUCCESS"
    finally:
        ctrl.close()


def test_console_resume_preserves_procedure_and_tests_and_refuses_unaccepted_edits(session, tmp_path, monkeypatch):
    from horus.tui.commands.registry import execute_slash_command
    from horus.tui.rendering.theme import detect_render_profile

    repo, db, sid = session
    hidden = tmp_path / "test_outside.py"
    hidden.write_text("def test_x(): assert True\n")
    seen = []

    def dispatch(**kwargs):
        seen.append(kwargs)
        return {"outcome": "CAPABILITY_DENIED", "accepted": False}

    monkeypatch.setattr(runtime, "orchestrate_engineering_task", dispatch)
    profile = detect_render_profile(force_plain=True)
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        ctrl.dispatch_procedure_work("Fix the bug in a.py.", request_id="one", acceptance_tests=[str(hidden)])
    finally:
        ctrl.close()
    (repo / "external").write_text("operator edits")
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        assert ctrl.state.reconcile_required
        assert not execute_slash_command("/resume", ctrl, profile).ok
        assert len(seen) == 1
        ctrl.reconcile_workspace_baseline()
        result = execute_slash_command("/resume", ctrl, profile)
        assert len(seen) == 2
        assert seen[1]["acceptance_tests"] == [str(hidden)]
        assert seen[1]["session_assignment"].mission_id == seen[0]["session_assignment"].mission_id
        assert seen[1]["task_id"] == result.data["assignment_id"] != seen[0]["task_id"]
        assert (repo / "external").read_text() == "operator edits"
    finally:
        ctrl.close()


def test_resume_mission_and_consent_cannot_be_rebound(session, monkeypatch):
    repo, db, sid = session
    ctrl = runtime.HorusRuntimeController(repo=repo, db_path=db, session_id=sid)
    try:
        with patch("horus.tui.runtime.orchestrate_engineering_task", return_value={"outcome": "CAPABILITY_DENIED"}):
            ctrl.dispatch_procedure_work("Fix a.py.", request_id="first")
            ctrl.dispatch_procedure_work("Fix a.py.", request_id="again", resumes="first")
    finally:
        ctrl.close()
    service = SessionService([repo], db_path=db)
    assert service.resume(sid, {"request_id": "again"})["duplicate"]
    with pytest.raises(SessionError) as refused:
        service.resume(sid, {"request_id": "again", "accept_current_files": True})
    assert refused.value.code == "REQUEST_CONFLICT"
    monkeypatch.setenv("HORUS_MISSION_ID", "00000000-0000-0000-0000-000000000002")
    monkeypatch.setenv("HORUS_MISSION_DB", str(db.with_name("different.db")))
    with pytest.raises(SessionError) as changed:
        service.resume(sid, {"request_id": "again"})
    assert changed.value.code == "REQUEST_CONFLICT"
