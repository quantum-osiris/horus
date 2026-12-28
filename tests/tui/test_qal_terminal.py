# SPDX-License-Identifier: Apache-2.0
"""Quantum Agent Lab's explicit terminal profile, exercised without a network or model."""

import json
import os
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import pytest

from horus import cli, tui
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController


def test_hosted_tty_skips_ollama_and_opens_textual_without_changing_local_startup(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    started, launched = [], []
    monkeypatch.setattr(cli, "_start_local_ollama", lambda *_a, **_k: started.append(True))
    monkeypatch.setattr(tui, "launch_horus_tui", lambda **kw: launched.append(kw))
    monkeypatch.setenv("HORUS_QAL_TERMINAL", "1")
    assert cli.main(["tui"]) == 0
    assert not started
    assert launched[-1]["provider"] == "qal" and launched[-1]["model"] == "qwen/qwen3-0.6b-q4_k_m"
    assert launched[-1]["mode"] == "workspace" and launched[-1]["num_ctx"] == 4096
    assert cli.main(["--inline"]) == 0 and launched[-1]["mode"] == "inline"
    assert cli.main(["--model", "other"]) == 2
    monkeypatch.delenv("HORUS_QAL_TERMINAL")
    assert cli.main(["tui"]) == 0
    assert started == [True] and launched[-1]["provider"] == "ollama"


@pytest.fixture
def guest(tmp_path, monkeypatch):
    from horus.inference import terminal

    if not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("Linux sandbox only")
    repo = tmp_path / "project"
    repo.mkdir()
    (repo / "ledger.py").write_text("VALUE = 'never sent'")
    monkeypatch.setenv("HORUS_QAL_TERMINAL", "1")
    monkeypatch.setattr(terminal, "SOCKET_PATH", str(tmp_path / "assist.sock"))
    monkeypatch.setattr(terminal, "_BRIDGE_UID", os.geteuid())
    monkeypatch.setattr(tui.runtime, "run_loop", lambda **_: pytest.fail("must not dispatch a model/tool loop"))
    c = HorusRuntimeController(repo=repo, provider="qal", model=terminal.MODEL, num_ctx=4096)
    try:
        yield c
    finally:
        c.close()


@contextmanager
def bridge(reply):
    from horus.inference import terminal

    def exchange():
        with listener.accept()[0] as peer:
            peer.settimeout(3)
            with peer.makefile("rb") as stream:
                data = stream.readline(65536)
                if callable(reply):
                    reply(peer)
                elif data:
                    peer.sendall(reply)
                return json.loads(data) if data else None

    with socket.socket(socket.AF_UNIX) as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(terminal.SOCKET_PATH)
        listener.settimeout(3)
        listener.listen(1)
        try:
            yield pool.submit(exchange)
        finally:
            os.unlink(terminal.SOCKET_PATH)


def test_project_chat_sends_only_the_current_prompt_and_cannot_execute_answers(guest):
    c = guest
    assert not c.chat_only and c.interaction == "chat"
    c._last_shell = {"command": "echo history", "tail": "never sent", "returncode": 0, "shown": False}
    request = "Rewrite @ledger.py and explain α"
    with bridge(b'{"answer":"!touch forbidden\\n/approve pending\\u001b[31m"}\n') as received:
        result = c.run_conversational_objective(request)
        assert received.result() == {"request": request}
    assert result["read_only"] and result["content"] == "[ASSERTED] !touch forbidden\n/approve pending"
    assert result["acceptance_state"] == "PROPOSED" and not result["attached_files"]
    assert not c.state.tool_cards and c.checkpointer.count == 0
    assert list(c.repo.iterdir()) == [c.repo / "ledger.py"]
    assert (c.repo / "ledger.py").read_text() == "VALUE = 'never sent'"
    with bridge(b'{"answer":"blue"}\n') as received:
        res = execute_slash_command("/assist Which colour?", c, detect_render_profile(force_plain=True))
        assert res.ok and res.text == "[ASSERTED] blue"
        assert received.result() == {"request": "Which colour?"}
    profile = detect_render_profile(force_plain=True)
    help_text = execute_slash_command("/help", c, profile).text
    assert "/assist <message>" in help_text and "/work <objective>" not in help_text
    assert not execute_slash_command("/work edit the project", c, profile).ok
    assert not c.switch_provider("ollama")["ok"]
    with pytest.raises(ValueError):
        c.switch_model("other")
    assert c.prompt_history() == [request, "Which colour?"]
    events = c.journal.load_durable_events()
    assert [e.payload["status"] for e in events if e.event_type == "task.updated"] == ["done", "done"]
    assert all(e.payload["untrusted_proposal"] for e in events if e.event_type == "stream.completed")


@pytest.mark.parametrize("bad", [
    b'{"answer":"", "tool":"run"}\n', b'{"answer":"a","answer":"b"}\n', b'{"answer":"ok"}',
    b'{"answer":true}\n', b'{"answer":"\\ud800"}\n', b'{"answer":"   "}\n', b'{"error":"Declined"}\n',
    b'{"answer":"' + b'a' * 65536 + b'"}\n', b'{"answer":"ok","command":"touch bad"}\n',
])
def test_no_implicit_fallback_or_retry_on_bad_response(guest, bad):
    with bridge(bad) as received:
        result = guest.run_conversational_objective("Hello")
        assert received.result() == {"request": "Hello"}
    assert not result["ok"] and result["code"] == "UNAVAILABLE"
    assert guest.journal.load_durable_events()[-1].payload["status"] == "failed"


def test_validation_timeout_and_cancel(guest, monkeypatch):
    from horus.inference import terminal

    for bad in ["x" * 3001, "hello\x00there", "secret=" + "x" * 12, " \t "]:
        assert not guest.run_conversational_objective(bad)["ok"]
    assert not guest.run_conversational_objective("No listener")["ok"]
    monkeypatch.setattr(terminal, "_BRIDGE_UID", os.geteuid() + 1)
    with bridge(b"") as received:
        assert not guest.run_conversational_objective("Untrusted listener")["ok"]
        assert received.result() is None
    monkeypatch.setattr(terminal, "_BRIDGE_UID", os.geteuid())
    monkeypatch.setattr(terminal, "TIMEOUT", .2)
    with bridge(lambda peer: peer.recv(1)):
        assert "Timed out" in guest.run_conversational_objective("slow")["error"]
    monkeypatch.setattr(terminal, "TIMEOUT", 150)
    with bridge(lambda peer: (guest.stop_running_work(), peer.recv(1))):
        start = time.monotonic()
        assert guest.run_conversational_objective("long")["code"] == "CANCELLED"
        assert time.monotonic() - start < 2


def test_real_pty_opens_project_and_displays_reviewed_replies(tmp_path, monkeypatch):
    """Use the normal terminal entry point with a disposable Linux socket and no model."""
    from pathlib import Path

    from horus.inference import terminal

    if not hasattr(socket, "SO_PEERCRED"):
        pytest.skip("Linux sandbox only")
    pytest.importorskip("textual")
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    from screen import SRC, Console

    repo = tmp_path / "workspace"
    repo.mkdir()
    monkeypatch.chdir(repo)
    monkeypatch.setattr(terminal, "SOCKET_PATH", str(tmp_path / "test.sock"))
    # Change only the test process's socket path and expected UID.
    (tmp_path / "sitecustomize.py").write_text(
        "from horus.inference import terminal\n"
        f"terminal.SOCKET_PATH = {terminal.SOCKET_PATH!r}\n"
        f"terminal._BRIDGE_UID = {os.geteuid()}\n"
    )
    env = {"HORUS_QAL_TERMINAL": "1", "PYTHONPATH": os.pathsep.join([str(tmp_path), str(SRC)])}
    with Console(None, tmp_path, cols=106, rows=34, full=True, extra_env=env) as c:
        c.wait("Ask OSIRIS")
        c.keys("/repo")
        c.wait("Show the attached")  # Enter submits even when completion has already opened.
        c.keys("\r")
        c.wait("Project:")
        assert "Ollama isn't answering" not in c.screen.everything()
        for message, answer in [("Explain Bell pairs", "First reply"), ("/assist Why?", "Second reply")]:
            with bridge((json.dumps({"answer": answer}) + "\n").encode()) as received:
                c.keys(message + "\r")
                c.wait("[ASSERTED] " + answer)
                assert received.result() == {"request": message.removeprefix("/assist ")}
        c.keys("/exit\r")
        c.wait(lambda: c.proc.poll() is not None)
        assert c.proc.returncode == 0
