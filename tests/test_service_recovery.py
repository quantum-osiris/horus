# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Service lifecycle and restart recovery: `horus up/down/status`, interrupted work, resume."""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from horus.protocol.events import ProtocolEvent, SessionEventJournal
from horus.protocol.worklock import repo_work_lock
from horus.service import (
    HORUS_UNIT,
    ProcessBackend,
    ServiceError,
    ServicePlan,
    check_horus,
    down,
    listening_pids,
    render_unit_file,
    up,
)
from horus.sessions import last_request
from tests.test_sessions import Client, FakeModel, client, horus_home, model, repo  # noqa: F401 - fixtures

SRC = str(Path(__file__).resolve().parents[1] / "src")


def _new(c: Client) -> str:
    status, session = c("POST", "/api/sessions", {"model": "fixture:latest"})
    assert status == 200
    return session["session_id"]


def _ev(event_type: str, seq: int, rid: str = "", **payload: Any) -> ProtocolEvent:
    return ProtocolEvent.from_dict(
        {"schema_version": "horus.protocol.v1", "event_type": event_type, "seq": seq, "session_id": "s",
         "correlation_id": rid, "payload": payload, "event_id": f"e{seq}", "producer": "t",
         "timestamp": "2026-12-19T00:00:00Z"}
    )


def _journal(c: Client, sid: str) -> SessionEventJournal:
    """The session's journal on disk, as a worker process would open it."""
    import sqlite3

    del c
    conn = sqlite3.connect(os.environ["PYTEST_TMP_DB"])
    try:
        row = conn.execute("SELECT journal_path FROM tui_engineering_sessions WHERE session_id = ?", (sid,)).fetchone()
    finally:
        conn.close()
    assert row, "session row not found"
    return SessionEventJournal(row[0], session_id=sid)


@pytest.fixture(autouse=True)
def _db_hint(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PYTEST_TMP_DB", str(tmp_path / "h.db"))


# -- request endings


def test_last_request_reads_how_the_newest_request_ended() -> None:
    sub = _ev("message.submitted", 1, "r1", text="fix it", kind="task", acceptance_tests=["/t/test_x.py"])
    assert last_request([]) is None
    assert last_request([sub])["state"] == "open"  # running, or its process died
    done = last_request([sub, _ev("task.updated", 2, "r1", request_id="r1", status="done", outcome="VERIFIED_SUCCESS")])
    assert (done["state"], done["kind"], done["acceptance_tests"]) == ("finished", "task", ["/t/test_x.py"])
    assert last_request([sub, _ev("task.updated", 2, "r1", request_id="r1", status="failed")])["state"] == "failed"
    assert last_request([sub, _ev("task.updated", 2, "", task_id="task_1", status="EXECUTING")])["state"] == "open"
    assert last_request([sub, _ev("execution.cancelled", 2)])["state"] == "cancelled"
    assert last_request([sub, _ev("error.structured", 2, "r1", code="INTERRUPTED")])["state"] == "interrupted"
    assert last_request([sub, _ev("error.structured", 2, "other", code="X")])["state"] == "open"
    # Journals written before request endings existed: a normal exit still wrote session.closed.
    assert last_request([sub, _ev("session.closed", 2)])["state"] == "finished_unrecorded"
    later = _ev("message.submitted", 3, "r2", text="next")
    assert last_request([sub, _ev("session.closed", 2), later])["request_id"] == "r2"


def _until_end(c: Client, sid: str, rid: str, after: int = 0) -> list[dict[str, Any]]:
    """Follow the journal until the request's ending (task.updated with its request id) arrives."""
    seen: list[dict[str, Any]] = []
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        page = c("GET", f"/api/sessions/{sid}/events?after={after}&wait=5")[1]
        seen += page["events"]
        after = page["after"]
        if any(ev["event_type"] == "task.updated" and ev["payload"].get("request_id") == rid for ev in seen):
            return seen
    raise AssertionError(f"request {rid} never ended; saw {[ev['event_type'] for ev in seen]}")


def test_every_request_records_its_end(client: Client) -> None:  # noqa: F811
    sid = _new(client)
    client("POST", f"/api/sessions/{sid}/messages", {"text": "hi", "request_id": "r1"})
    events = _until_end(client, sid, "r1")
    end = next(ev for ev in events if ev["event_type"] == "task.updated")
    assert (end["correlation_id"], end["payload"]["ok"], end["payload"]["kind"]) == ("r1", True, "chat")
    assert end["payload"]["status"] == "done" and end.get("task_id") is None
    assert client("GET", f"/api/sessions/{sid}")[1]["last_request"]["state"] == "finished"


# -- interrupted work after a restart


def _open_request(c: Client, sid: str, rid: str = "dead1", text: str = "hi") -> None:
    """What a journal holds after the service and its worker were killed mid-request."""
    _journal(c, sid).emit("message.submitted", producer="horus.runtime", correlation_id=rid,
                          payload={"text": text, "kind": "chat"})


def test_restart_reports_interrupted_work_and_resume_runs_it_once(client: Client, model: FakeModel) -> None:  # noqa: F811
    sid = _new(client)
    _open_request(client, sid)
    assert client("GET", f"/api/sessions/{sid}")[1]["last_request"]["state"] == "open"

    from horus.sessions import SessionService

    service = SessionService([_repo_of(client, sid)], db_path=Path(os.environ["PYTEST_TMP_DB"]))
    recovered = service.recover_interrupted()
    assert [r["session_id"] for r in recovered] == [sid]
    assert service.recover_interrupted() == []  # recorded once, never again

    info = client("GET", f"/api/sessions/{sid}")[1]["last_request"]
    assert (info["state"], info["resumable"], info["request_id"]) == ("interrupted", True, "dead1")
    events = client("GET", f"/api/sessions/{sid}/events")[1]["events"]
    err = next(ev for ev in events if ev["event_type"] == "error.structured")
    assert err["payload"]["code"] == "INTERRUPTED" and err["correlation_id"] == "dead1"

    before = model.chats
    status, started = client("POST", f"/api/sessions/{sid}/resume", {"request_id": "again1"})
    assert status == 200 and started["resumed"] is True and started["resumes"] == "dead1"
    events = _until_end(client, sid, "again1", after=events[-1]["seq"])
    again = next(ev for ev in events if ev["event_type"] == "message.submitted")
    assert (again["payload"]["text"], again["correlation_id"]) == ("hi", "again1")
    assert model.chats == before + 1
    # A duplicate resume with the same request id does not run it a second time.
    assert client("POST", f"/api/sessions/{sid}/resume", {"request_id": "again1"})[1]["duplicate"] is True
    assert client("GET", f"/api/sessions/{sid}")[1]["last_request"]["state"] == "finished"
    assert client("POST", f"/api/sessions/{sid}/resume", {})[1]["resumed"] is False


def _repo_of(c: Client, sid: str) -> Path:
    return Path(c("GET", f"/api/sessions/{sid}")[1]["workspace_path"])


def test_recovery_leaves_a_repository_alone_while_work_holds_it(client: Client) -> None:  # noqa: F811
    sid = _new(client)
    _open_request(client, sid)
    from horus.sessions import SessionService

    service = SessionService([_repo_of(client, sid)], db_path=Path(os.environ["PYTEST_TMP_DB"]))
    with repo_work_lock(_repo_of(client, sid)) as free:
        assert free
        assert service.recover_interrupted() == []
        # Clients see that a terminal is still on it, and are not offered Resume.
        info = client("GET", f"/api/sessions/{sid}")[1]["last_request"]
        assert (info["state"], info["resumable"]) == ("running_elsewhere", False)
    assert client("GET", f"/api/sessions/{sid}")[1]["last_request"]["state"] == "open"
    assert len(service.recover_interrupted()) == 1


def test_resume_asks_before_continuing_from_changed_files(client: Client, repo: Path) -> None:  # noqa: F811
    sid = _new(client)
    _open_request(client, sid)
    (repo / "a.py").write_text("A = 2  # an edit made while the work was stopped\n", encoding="utf-8")
    status, refused = client("POST", f"/api/sessions/{sid}/resume", {})
    assert (status, refused["code"]) == (409, "RECONCILE_REQUIRED")
    assert client("POST", f"/api/sessions/{sid}/resume", {"accept_current_files": "yes"})[0] == 400
    status, started = client("POST", f"/api/sessions/{sid}/resume", {"accept_current_files": True, "request_id": "r9"})
    assert status == 200 and started["resumed"] is True
    _until_end(client, sid, "r9")
    assert (repo / "a.py").read_text(encoding="utf-8").startswith("A = 2")  # the operator's edit is kept


def test_resume_keeps_the_kind_and_acceptance_tests(client: Client, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    sid = _new(client)
    hidden = tmp_path / "test_hidden.py"
    hidden.write_text("def test_x():\n    assert True\n", encoding="utf-8")
    _journal(client, sid).emit("message.submitted", producer="horus.runtime", correlation_id="t1",
                               payload={"text": "repair totals", "kind": "task", "acceptance_tests": [str(hidden)]})
    from horus.sessions import SessionService

    service = SessionService([_repo_of(client, sid)], db_path=Path(os.environ["PYTEST_TMP_DB"]))
    seen: dict[str, Any] = {}

    def fake_spawn(session_id: str, row: dict[str, Any], text: str, **kw: Any) -> dict[str, Any]:
        seen.update(text=text, **kw)
        return {"request_id": kw["request_id"], "duplicate": False}

    monkeypatch.setattr(service, "_spawn", fake_spawn)
    out = service.resume(sid, {"request_id": "t2"})
    assert out["kind"] == "task" and seen["kind"] == "task" and seen["tests"] == [str(hidden)]
    assert list(seen["extra_args"]) == ["--resumes", "t1"]  # judged against the files as t1 found them
    # Resuming a request that was itself a resume keeps the first request as the origin.
    _journal(client, sid).emit("message.submitted", producer="horus.runtime", correlation_id="t2",
                               payload={"text": "repair totals", "kind": "task", "acceptance_tests": [str(hidden)],
                                        "resumes": "t1"})
    service.resume(sid, {"request_id": "t3"})
    assert list(seen["extra_args"]) == ["--resumes", "t1"]
    assert seen["text"] == "repair totals"
    hidden.unlink()
    from horus.sessions import SessionError

    with pytest.raises(SessionError, match="no longer there"):
        service.resume(sid, {"request_id": "t4"})


def test_a_terminated_worker_records_its_own_cancellation(client: Client, model: FakeModel) -> None:  # noqa: F811
    sid = _new(client)
    model.hang.set()
    client("POST", f"/api/sessions/{sid}/messages", {"text": "hi", "request_id": "r1"})
    while not model.chats:
        time.sleep(0.05)
    found = subprocess.run(["pgrep", "-f", "--", f"--session {sid}"], capture_output=True, text=True, check=True).stdout
    os.kill(int(found.split()[0]), signal.SIGTERM)  # what `systemctl stop` or `kill` sends
    events = client.until(sid, "execution.cancelled")
    assert not any(ev["event_type"] == "error.structured" for ev in events)
    deadline = time.monotonic() + 20
    while client("GET", f"/api/sessions/{sid}")[1]["running"] and time.monotonic() < deadline:
        time.sleep(0.1)
    assert client("GET", f"/api/sessions/{sid}")[1]["last_request"]["state"] == "cancelled"


# -- the service process


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _serve(port: int, repo_dir: Path, home: Path) -> subprocess.Popen[str]:
    env = {**os.environ, "HORUS_HOME": str(home), "PYTHONPATH": SRC}
    return subprocess.Popen(
        [sys.executable, "-m", "horus", "serve", "--port", str(port), "--repo", str(repo_dir)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True,
    )


def _wait_listening(port: int, timeout: float = 30.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if check_horus(port)["healthy"]:
            return
        time.sleep(0.2)
    raise AssertionError(f"nothing healthy on {port}")


def test_the_server_stops_cleanly_on_sigterm(repo: Path, horus_home: Path) -> None:  # noqa: F811
    port = _free_port()
    proc = _serve(port, repo, horus_home)
    try:
        _wait_listening(port)
        assert proc.pid in listening_pids(port)
        proc.send_signal(signal.SIGTERM)
        out, _ = proc.communicate(timeout=30)
    finally:
        if proc.poll() is None:
            proc.kill()
    assert proc.returncode == 0, out
    assert "server stopped" in out
    assert not listening_pids(port)


def test_unit_file_is_quoted_and_stops_gently(repo: Path) -> None:  # noqa: F811
    settings = _settings(repos=[str(repo)], port=8800)
    plan = ServicePlan.from_settings(settings)
    unit = plan.horus_unit()
    text = render_unit_file(unit)
    assert "KillMode=mixed" in text and "Restart=on-failure" in text
    assert f'"--repo" "{repo}"' in text and '"--port" "8800"' in text
    assert f"WorkingDirectory={repo}\n" in text  # systemd rejects a quoted working directory
    weird = ServicePlan(python="/opt/my python/bin/python", horus_home=Path("/h%x"), port=8800, repos=(str(repo),))
    rendered = render_unit_file(weird.horus_unit())
    assert '"/opt/my python/bin/python"' in rendered and "HORUS_HOME=/h%%x" in rendered


@pytest.mark.skipif(not shutil.which("systemd-analyze"), reason="needs systemd-analyze")
def test_systemd_accepts_the_unit_file(repo: Path, tmp_path: Path) -> None:  # noqa: F811
    """Checked by systemd's own parser, not by what this code expects to have written."""
    unit = ServicePlan(python=sys.executable, horus_home=tmp_path / "h", port=8800, repos=(str(repo),)).horus_unit()
    path = tmp_path / "horus-test-unit.service"
    path.write_text(render_unit_file(unit), encoding="utf-8")
    res = subprocess.run(["systemd-analyze", "--user", "verify", str(path)], capture_output=True, text=True, timeout=60)
    complaints = [ln for ln in (res.stderr + res.stdout).splitlines() if "horus-test-unit" in ln]
    assert res.returncode == 0 and not complaints, res.stderr + res.stdout


def test_plan_explains_what_is_missing(tmp_path: Path, repo: Path) -> None:  # noqa: F811
    with pytest.raises(ServiceError, match="horus up --repo"):
        ServicePlan.from_settings(_settings(repos=[]))
    with pytest.raises(ServiceError, match="Not a directory"):
        ServicePlan.from_settings(_settings(repos=[str(tmp_path / "nope")]))
    with pytest.raises(ServiceError, match="package.json"):
        ServicePlan.from_settings(_settings(repos=[str(repo)], ide=str(tmp_path)))
    ide = tmp_path / "ide"
    ide.mkdir()
    (ide / "package.json").write_text("{}", encoding="utf-8")
    plan = ServicePlan.from_settings(_settings(repos=[str(repo)], ide=str(ide)))
    unit = plan.ide_unit()
    assert unit is not None and unit.argv[1:] == ("dev", "-H", "127.0.0.1", "-p", "3000")
    assert unit.env["NEXT_TELEMETRY_DISABLED"] == "1" and unit.env["HORUS_LOCAL_URL"].endswith(":8775")
    assert ServicePlan.from_settings(_settings(repos=[str(repo)], ide=str(ide)), no_ide=True).ide_unit() is None


def _settings(*, repos: list[str], port: int = 8775, ide: str = "") -> Any:
    from horus.configuration.settings import load_settings

    return load_settings(flags={"service.repos": repos, "service.port": port, "ide.path": ide}, environ={})


def test_up_status_down_with_the_process_backend(repo: Path, isolated_horus_env: Path) -> None:  # noqa: F811
    port = _free_port()
    plan = ServicePlan.from_settings(_settings(repos=[str(repo)], port=port))
    backend = ProcessBackend()
    try:
        report = up(plan, backend=backend, timeout_s=40)
        assert report["ok"], report
        assert report["horus"]["sessions"]["repos"] == [str(repo.resolve())]
        assert backend.is_active(HORUS_UNIT) and backend.main_pid(HORUS_UNIT) in listening_pids(port)
        again = up(plan, backend=backend, timeout_s=40)  # idempotent: the same process keeps running
        assert again["ok"] and backend.main_pid(HORUS_UNIT) in listening_pids(port)
    finally:
        stopped = down(backend=backend)
    assert stopped == [HORUS_UNIT]
    assert not listening_pids(port) and not backend.is_active(HORUS_UNIT)
    assert "server stopped" in backend.logs(HORUS_UNIT)


def test_up_takes_over_from_an_unmanaged_copy_only_when_told(repo: Path, isolated_horus_env: Path) -> None:  # noqa: F811
    port = _free_port()
    stray = _serve(port, repo, isolated_horus_env)
    backend = ProcessBackend()
    plan = ServicePlan.from_settings(_settings(repos=[str(repo)], port=port))
    try:
        _wait_listening(port)
        with pytest.raises(ServiceError, match="--replace"):
            up(plan, backend=backend, timeout_s=10)
        assert stray.poll() is None  # untouched without the flag
        report = up(plan, backend=backend, replace=True, timeout_s=40)
        assert report["ok"] and report["replaced"] == {HORUS_UNIT: [stray.pid]}
        stray.wait(timeout=30)
        assert backend.main_pid(HORUS_UNIT) in listening_pids(port)
    finally:
        down(backend=backend)
        if stray.poll() is None:
            stray.kill()


def test_status_tells_a_busy_ollama_from_an_unreachable_one(capsys) -> None:
    from horus.service import _print_status

    busy = {"available": False, "reason": "Single-slot GPU contention guard", "models": ["a", "b"],
            "resident_models": ["qwen25c-7b-16k:latest"], "metadata": {"reachable": True, "gpu_contended": True}}
    _print_status({"horus": {"healthy": True, "port": 8775, "ollama": busy}})
    out = capsys.readouterr().out
    assert "NOT reachable" not in out
    assert "reachable; 2 models installed; loaded: qwen25c-7b-16k:latest (busy: Single-slot GPU contention guard)" in out
    _print_status({"horus": {"healthy": True, "port": 8775, "ollama": {"available": False, "reason": "connection refused"}}})
    assert "ollama       NOT reachable: connection refused" in capsys.readouterr().out
