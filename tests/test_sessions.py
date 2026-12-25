# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The session service end to end: real server, real worker processes, fake model."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from horus.protocol.events import SessionEventJournal
from horus.protocol.worklock import repo_work_lock
from horus.server import create_server
from horus.sessions import load_or_create_token
from horus.tui.runtime import HorusRuntimeController


class FakeModel(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self) -> None:
        self.hang = threading.Event()
        self.release = threading.Event()
        self.chats = 0
        super().__init__(("127.0.0.1", 0), _ModelHandler)


class _ModelHandler(BaseHTTPRequestHandler):
    def log_message(self, *_a: Any) -> None:
        pass

    def _reply(self, *chunks: dict[str, Any]) -> None:
        self.send_response(200)
        self.end_headers()
        for chunk in chunks:
            self.wfile.write(json.dumps(chunk).encode() + b"\n")
            self.wfile.flush()

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/api/ps":
            self._reply({"models": []})
        else:
            self._reply({"models": [{"name": "fixture:latest", "digest": "d"}]} if "tags" in self.path else {"version": "1"})

    def do_POST(self) -> None:  # noqa: N802
        server = self.server
        assert isinstance(server, FakeModel)
        self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/api/show":
            self._reply({"model_info": {"fixture.context_length": 16384}})
            return
        server.chats += 1
        self._reply({"message": {"role": "assistant", "content": "Hello "}})
        if server.hang.is_set():
            server.release.wait(60)
            return
        self.wfile.write(json.dumps({"message": {"role": "assistant", "content": "there."}, "done": True}).encode() + b"\n")


class Client:
    def __init__(self, base: str, token: str) -> None:
        self.base, self.token = base, token

    def __call__(self, method: str, path: str, body: Any = None, **headers: str) -> tuple[int, dict[str, Any]]:
        sent = {"Authorization": f"Bearer {self.token}", **headers}
        data = json.dumps(body or {}).encode() if method == "POST" else None
        req = urllib.request.Request(self.base + path, data=data, headers=sent, method=method)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=40) as resp:
                return resp.status, json.loads(resp.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def until(self, sid: str, kind: str, after: int = 0) -> list[dict[str, Any]]:
        """Follow the journal as a client does, until an event of this kind arrives."""
        seen: list[dict[str, Any]] = []
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            _, page = self("GET", f"/api/sessions/{sid}/events?after={after}&wait=5")
            seen += page["events"]
            after = page["after"]
            if any(ev["event_type"] == kind for ev in seen):
                return seen
        raise AssertionError(f"no {kind}; saw {[ev['event_type'] for ev in seen]}")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "a.py").write_text("A = 1\n", encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    return root


@pytest.fixture
def model() -> Iterator[FakeModel]:
    server = FakeModel()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.release.set()
    server.shutdown()
    server.server_close()


@pytest.fixture
def horus_home(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    home = tmp_path / "home"
    monkeypatch.setenv("HORUS_HOME", str(home))
    return home


@pytest.fixture
def client(tmp_path: Path, repo: Path, model: FakeModel, horus_home: Path) -> Iterator[Client]:
    env = {
        **os.environ,
        "HORUS_HOME": str(horus_home),
        "HORUS_OLLAMA_HOST": f"http://127.0.0.1:{model.server_address[1]}",
        "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
    }
    server = create_server(port=0, db_path=tmp_path / "h.db", repos=[repo], worker_env=env)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield Client(f"http://127.0.0.1:{server.server_address[1]}", load_or_create_token(horus_home))
    assert server.sessions is not None
    server.sessions.close()
    server.shutdown()
    server.server_close()


def _new(client: Client) -> str:
    status, session = client("POST", "/api/sessions", {"model": "fixture:latest"})
    assert status == 200
    return session["session_id"]


def test_a_message_is_answered_and_both_sides_are_in_the_journal(client: Client) -> None:
    sid = _new(client)
    status, sent = client("POST", f"/api/sessions/{sid}/messages", {"text": "hi", "request_id": "r1"})
    assert (status, sent["duplicate"]) == (200, False)
    events = client.until(sid, "stream.completed")
    said = next(ev for ev in events if ev["event_type"] == "message.submitted")
    assert (said["payload"]["text"], said["correlation_id"]) == ("hi", "r1")
    assert next(ev for ev in events if ev["event_type"] == "stream.completed")["payload"]["content"] == "Hello there."
    assert len({ev["seq"] for ev in events}) == len(events)
    # A client that reconnects asks only for what it missed.
    _, later = client("GET", f"/api/sessions/{sid}/events?after={said['seq']}")
    assert all(ev["seq"] > said["seq"] for ev in later["events"])


def test_a_message_sent_twice_runs_once(client: Client, model: FakeModel) -> None:
    sid = _new(client)
    body = {"text": "hi", "request_id": "same"}
    client("POST", f"/api/sessions/{sid}/messages", body)
    assert client("POST", f"/api/sessions/{sid}/messages", body)[1]["duplicate"] is True
    events = client.until(sid, "session.closed", after=client("GET", f"/api/sessions/{sid}/events")[1]["after"])
    assert events and model.chats == 1


def test_cancel_stops_a_hung_model_and_the_session_goes_on(client: Client, model: FakeModel) -> None:
    sid = _new(client)
    model.hang.set()
    client("POST", f"/api/sessions/{sid}/messages", {"text": "hi", "request_id": "r1"})
    deadline = time.monotonic() + 40
    page: dict[str, Any] = {}
    while page.get("live_text") != "Hello " and time.monotonic() < deadline:
        page = client("GET", f"/api/sessions/{sid}/events?after=0&wait=1")[1]
    assert page["live_text"] == "Hello " and page["running"] == "r1"
    assert client("POST", f"/api/sessions/{sid}/messages", {"text": "more", "request_id": "r2"})[0] == 409

    assert client("POST", f"/api/sessions/{sid}/cancel")[1]["cancelled"] is True
    events = client.until(sid, "execution.cancelled")
    assert sum(ev["event_type"] == "execution.cancelled" for ev in events) == 1
    assert client("GET", f"/api/sessions/{sid}")[1]["running"] is None

    model.hang.clear()
    client("POST", f"/api/sessions/{sid}/messages", {"text": "again", "request_id": "r3"})
    client.until(sid, "stream.completed", after=events[-1]["seq"])


def test_a_killed_worker_is_reported(client: Client, model: FakeModel) -> None:
    sid = _new(client)
    model.hang.set()
    client("POST", f"/api/sessions/{sid}/messages", {"text": "hi", "request_id": "r1"})
    while not model.chats:
        time.sleep(0.05)
    found = subprocess.run(["pgrep", "-f", "--", f"--session {sid}"], capture_output=True, text=True, check=True).stdout
    os.kill(int(found.split()[0]), signal.SIGKILL)
    failed = next(ev for ev in client.until(sid, "error.structured") if ev["event_type"] == "error.structured")
    assert failed["payload"]["code"] == "WORKER_FAILED"


@pytest.mark.parametrize("headers", [{"Authorization": ""}, {"Authorization": "Bearer wrong"}])
def test_the_token_is_required(client: Client, headers: dict[str, str]) -> None:
    assert client("GET", "/api/sessions", **headers)[0] == 401


def test_a_web_page_using_its_own_hostname_is_refused(client: Client) -> None:
    assert client("GET", "/api/sessions", Host="evil.example:8775")[0] == 403


def test_the_token_file_must_be_private(horus_home: Path) -> None:
    load_or_create_token(horus_home)
    path = horus_home / "serve.token"
    assert path.stat().st_mode & 0o777 == 0o600
    path.chmod(0o644)
    with pytest.raises(PermissionError):
        load_or_create_token(horus_home)


def test_only_named_repositories_are_open(client: Client, tmp_path: Path, horus_home: Path) -> None:
    assert client("POST", "/api/sessions", {"repo": str(tmp_path)})[0] == 403
    other = tmp_path / "other"
    other.mkdir()
    outside = HorusRuntimeController(repo=other, db_path=tmp_path / "h.db")
    sid = outside.state.session_id
    outside.close()
    for path in (f"/api/sessions/{sid}", f"/api/sessions/{sid}/events", f"/api/sessions/{sid}/diff"):
        assert client("GET", path)[0] == 404


@pytest.mark.parametrize("text", ["/model x", "!rm -rf .", "  /quit", "", 5])
def test_typed_text_never_becomes_a_command(client: Client, model: FakeModel, text: Any) -> None:
    sid = _new(client)
    assert client("POST", f"/api/sessions/{sid}/messages", {"text": text})[0] == 400
    assert model.chats == 0


def test_sessions_are_off_unless_a_repository_is_named(tmp_path: Path, horus_home: Path) -> None:
    server = create_server(port=0, db_path=tmp_path / "h.db")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert Client(f"http://127.0.0.1:{server.server_address[1]}", "x")("GET", "/api/sessions")[0] == 404
        assert not (horus_home / "serve.token").exists()
    finally:
        server.shutdown()
        server.server_close()


def test_the_diff_shows_the_work(client: Client, repo: Path) -> None:
    sid = _new(client)
    (repo / "a.py").write_text("A = 2\n", encoding="utf-8")
    (repo / "b.py").write_text("B = 1\n", encoding="utf-8")
    _, diff = client("GET", f"/api/sessions/{sid}/diff")
    assert "+A = 2" in diff["diff"] and diff["untracked"] == ["b.py"]


def test_two_jobs_never_change_one_repository(repo: Path, tmp_path: Path, horus_home: Path) -> None:
    controller = HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db", chat_fn=lambda **_k: {"content": "x"})
    try:
        with repo_work_lock(repo) as free:
            assert free
            assert controller.run_conversational_objective("hi")["code"] == "WORKSPACE_BUSY"
            assert controller.dispatch_procedure_work("hi")["outcome"] == "WORKSPACE_BUSY"
        assert controller.run_conversational_objective("hi").get("code") != "WORKSPACE_BUSY"
    finally:
        controller.close()


def test_opening_a_session_leaves_a_running_jobs_edits_alone(
    repo: Path, tmp_path: Path, horus_home: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovered: list[Path] = []
    monkeypatch.setattr("horus.tui.runtime.recover_incomplete_transactions", recovered.append)
    with repo_work_lock(repo):
        HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db").close()
    assert recovered == []
    HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db").close()
    assert recovered == [repo]


def test_two_writers_share_one_journal(tmp_path: Path) -> None:
    path = tmp_path / "j" / "s.jsonl"
    first, second = SessionEventJournal(path, session_id="s"), SessionEventJournal(path, session_id="s")
    for _ in range(3):
        first.emit("command.executed", producer="a")
        second.emit("command.executed", producer="b")
    with path.open("ab") as fh:
        fh.write(b'{"half')  # a writer killed in the middle of a line
    assert [ev.producer for ev in first.poll()] == ["b"]  # each event once, and never its own
    assert first.poll() == []
    first.emit("command.executed", producer="a")
    assert [ev.seq for ev in SessionEventJournal(path).load_durable_events()] == [1, 2, 3, 4, 5, 6, 7]


def test_an_open_console_shows_work_from_another_device(client: Client, tmp_path: Path, repo: Path) -> None:
    from horus.tui.rendering.theme import detect_render_profile
    from horus.tui.views.inline import render_remote_activity

    sid = _new(client)
    console = HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db", session_id=sid)
    try:
        plain = detect_render_profile(force_plain=True)
        assert render_remote_activity(console, plain) == ""
        client("POST", f"/api/sessions/{sid}/messages", {"text": "from the phone\x1b[2J", "request_id": "r1"})
        client.until(sid, "stream.completed")
        shown = render_remote_activity(console, plain)
        assert "[other device] from the phone" in shown and "Hello there." in shown
        assert "\x1b" not in shown
        assert [m["role"] for m in console.state.scrollback][-2:] == ["operator", "assistant"]
    finally:
        console.close()
