# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Antigravity SDK engine. A scripted server stands in for Ollama, so no real model is called.

The gate tests run anywhere. The others drive the real SDK and need it and bwrap installed.
"""

from __future__ import annotations

import http.client
import json
import select
import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from horus.engines import antigravity_adapter as ag
from horus.engines.base import EngineCapabilities, EngineOutcome, EngineTaskSpec, run_contained_external_engine
from horus.quality.orchestrator import orchestrate_engineering_task
from horus.quality.procedures import extract_requirement_checklist

needs_sdk = pytest.mark.skipif(
    not ag.AntigravityEngine().probe_capabilities().available, reason="needs the Antigravity SDK and bwrap"
)
GOOD = "def add(a, b):\n    return a + b\n"


class FakeOllama(ThreadingHTTPServer):
    """Plays `steps` in order: a (tool, arguments) pair, or text. The last step repeats."""

    daemon_threads = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _FakeHandler)
        self.steps: list[Any] = ["finished"]
        self.requests: list[dict[str, Any]] = []
        self.hang = False
        self.hung_up = threading.Event()


class _FakeHandler(BaseHTTPRequestHandler):
    server: FakeOllama

    def log_message(self, *_args: Any) -> None:
        pass

    def do_POST(self) -> None:  # noqa: N802
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.requests.append(body)
        if self.server.hang:
            if not self.connection.recv(1):
                self.server.hung_up.set()
            return
        n = len(self.server.requests)
        step = self.server.steps[min(n, len(self.server.steps)) - 1]
        if isinstance(step, str):
            delta: dict[str, Any] = {"role": "assistant", "content": step}
        else:
            call = {"name": step[0], "arguments": json.dumps(step[1])}
            delta = {"role": "assistant", "tool_calls": [{"index": 0, "id": f"c{n}", "type": "function", "function": call}]}
        base = {"id": "x", "object": "chat.completion.chunk", "created": 1, "model": body["model"]}
        end = "stop" if isinstance(step, str) else "tool_calls"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        for chunk in (
            {**base, "choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
            {
                **base,
                "choices": [{"index": 0, "delta": {}, "finish_reason": end}],
                "usage": {"prompt_tokens": 11, "completion_tokens": 3, "total_tokens": 14},
            },
        ):
            self.wfile.write(b"data: " + json.dumps(chunk).encode() + b"\n\n")
        self.wfile.write(b"data: [DONE]\n\n")


@pytest.fixture
def ollama(monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeOllama]:
    server = FakeOllama()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("HORUS_OLLAMA_HOST", f"http://127.0.0.1:{server.server_port}")
    yield server
    server.shutdown()
    server.server_close()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    (root / "tests/test_calc.py").write_text("from calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n")
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["."]\n')
    for args in (
        ["init", "-q"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def spec(repo: Path, **kw: Any) -> EngineTaskSpec:
    kw.setdefault("timeout_s", 60)
    return EngineTaskSpec(
        task_id="t", workspace=repo, objective="Fix add", model="local:1", protected_tests=("tests/test_calc.py",), **kw
    )


def write(path: Path, text: str) -> tuple[str, dict[str, Any]]:
    return "write_to_file", {"TargetFile": str(path), "Overwrite": True, "CodeContent": text, "Description": "edit"}


def command(repo: Path, line: str) -> tuple[str, dict[str, Any]]:
    return "run_command", {"Cwd": str(repo), "WaitMsBeforeAsync": 10000, "CommandLine": line}


def ask(folder: Path, body: Any, method: str = "POST", path: str = "/v1/chat/completions") -> tuple[int, bytes]:
    conn = http.client.HTTPConnection("localhost")
    conn.sock = socket.socket(socket.AF_UNIX)
    conn.sock.connect(str(folder / "model.sock"))
    conn.request(method, path, body if isinstance(body, (str, bytes)) else json.dumps(body))
    reply = conn.getresponse()
    return reply.status, reply.read()


# The gate


def test_gate_sends_on_only_the_chosen_model_within_limits(ollama: FakeOllama) -> None:
    with ag.model_gate("local:1") as folder:
        status, data = ask(folder, '{"model":"a","model":"big:cloud","max_completion_tokens":65535,"messages":[]}')
    assert status == 200 and b"finished" in data
    (sent,) = ollama.requests
    assert sent["model"] == "local:1"
    assert sent["max_tokens"] == ag.MAX_REPLY_TOKENS and "max_completion_tokens" not in sent


def test_gate_reads_a_refused_body_before_answering(ollama: FakeOllama) -> None:
    # Answering first and hanging up resets a connection whose body is still on its way, and the
    # client gets a broken pipe instead of the 403 (CI, Python 3.13). Hold the body back: the gate
    # must not answer until it has it.
    with ag.model_gate("local:1") as folder:
        for method, path in (("POST", "/api/pull"), ("GET", "/api/tags")):
            sock = socket.socket(socket.AF_UNIX)
            sock.connect(str(folder / "model.sock"))
            sock.sendall(f"{method} {path} HTTP/1.1\r\nHost: localhost\r\nContent-Length: 2\r\n\r\n".encode())
            early, _, _ = select.select([sock], [], [], 0.5)
            assert early == [], f"{method} {path} was answered before its body arrived"
            sock.sendall(b"{}")
            with sock, sock.makefile("rb") as reply:
                assert reply.readline().split()[1] == b"403"
    assert ollama.requests == []


def test_gate_refuses_everything_else(ollama: FakeOllama) -> None:
    with ag.model_gate("local:1", max_turns=1) as folder:
        for method, path in (("POST", "/api/pull"), ("POST", "/api/generate"), ("GET", "/api/tags")):
            assert ask(folder, {}, method, path)[0] == 403
        assert ask(folder, "not json")[0] == 400
        assert ask(folder, "[]")[0] == 400
        assert ollama.requests == []
        assert ask(folder, {"messages": []})[0] == 200
        status, data = ask(folder, {"messages": []})
        assert status == 400 and ag.TURN_LIMIT.encode() in data
    assert len(ollama.requests) == 1


def test_closing_the_gate_hangs_up_on_the_model(ollama: FakeOllama) -> None:
    ollama.hang = True
    with ag.model_gate("local:1") as folder:
        conn = socket.socket(socket.AF_UNIX)
        conn.connect(str(folder / "model.sock"))
        conn.sendall(b"POST /v1/chat/completions HTTP/1.0\r\nContent-Length: 2\r\n\r\n{}")
        deadline = time.monotonic() + 5
        while not ollama.requests and time.monotonic() < deadline:
            time.sleep(0.01)
        assert ollama.requests
    assert ollama.hung_up.wait(5)
    conn.close()


def test_gate_reports_a_missing_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        monkeypatch.setenv("HORUS_OLLAMA_HOST", f"127.0.0.1:{unused.getsockname()[1]}")
        with ag.model_gate("local:1") as folder:
            assert ask(folder, {"messages": []})[0] == 502


@pytest.mark.parametrize("host", ["http://10.0.0.5:11434", "https://127.0.0.1:11434", "http://example.com"])
def test_remote_ollama_is_refused(monkeypatch: pytest.MonkeyPatch, host: str) -> None:
    monkeypatch.setenv("HORUS_OLLAMA_HOST", host)
    with pytest.raises(ValueError):
        with ag.model_gate("local:1"):
            pass


def test_models_that_run_elsewhere_are_refused() -> None:
    assert ag.refuse_model("gpt-oss:120b-cloud") and ag.refuse_model("kimi:Cloud")
    assert ag.refuse_model("https://host/model") and ag.refuse_model(" ")
    assert not ag.refuse_model("qwen3-8b-16k:latest")


# Availability


def test_unavailable_without_the_sdk(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    monkeypatch.setenv("HORUS_ANTIGRAVITY_PYTHON", "/nonexistent/bin/python")
    result = ag.AntigravityEngine().execute(spec(repo))
    assert result.outcome is EngineOutcome.ENGINE_UNAVAILABLE and "SDK not found" in result.error


def test_unavailable_without_the_sandbox(monkeypatch: pytest.MonkeyPatch, repo: Path) -> None:
    monkeypatch.setattr(ag, "find_sdk", lambda: (Path("/usr/bin/python3"), Path("/usr"), "0"))
    monkeypatch.setattr(ag, "probe_bwrap_sandbox", lambda: {"available": False})
    result = ag.AntigravityEngine().execute(spec(repo))
    assert result.outcome is EngineOutcome.ENGINE_UNAVAILABLE and "bwrap" in result.error


# The real SDK


@needs_sdk
def test_a_fix_passes_internal_checks_but_is_never_called_verified(ollama: FakeOllama, repo: Path) -> None:
    ollama.steps = [write(repo / "calc.py", GOOD), command(repo, "python -m pytest -q"), "finished"]
    result = ag.AntigravityEngine().execute(spec(repo))
    assert result.outcome is EngineOutcome.INTERNAL_CHECKS_PASSED, (result.error, result.stdout_tail)
    assert result.changed_files == ["calc.py"]
    assert result.prompt_tokens and result.completion_tokens
    assert "1 passed" in json.dumps(ollama.requests[-1])
    assert {r["model"] for r in ollama.requests} == {"local:1"}


@needs_sdk
def test_a_wrong_fix_is_a_failure(ollama: FakeOllama, repo: Path) -> None:
    ollama.steps = [write(repo / "calc.py", "def add(a, b):\n    return a * b\n"), "All tests pass."]
    assert ag.AntigravityEngine().execute(spec(repo)).outcome is EngineOutcome.VERIFICATION_FAILURE


@needs_sdk
def test_the_agent_has_no_network_no_secrets_and_no_home(
    ollama: FakeOllama, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SOME_API_KEY", "hunter2-canary")
    probe = (
        "import os, socket, pathlib\n"
        "print('NETS', [n for _, n in socket.if_nameindex()])\n"
        f"print('DIRECT', socket.socket().connect_ex(('127.0.0.1', {ollama.server_port})))\n"
        "print('CANARY', 'hunter2-canary' in str(dict(os.environ)))\n"
        f"print('HOME', [p for p in ('.ssh', '.config', '.bashrc') if (pathlib.Path({str(Path.home())!r}) / p).exists()])\n"
    )
    ollama.steps = [write(repo / "probe.py", probe), command(repo, "python probe.py"), "finished"]
    ag.AntigravityEngine().execute(spec(repo))
    seen = json.dumps(ollama.requests[-1]["messages"][-1])
    assert "NETS ['lo']" in seen, seen
    assert "DIRECT 111" in seen and "CANARY False" in seen and "HOME []" in seen, seen


@needs_sdk
def test_protected_tests_and_git_cannot_be_changed(ollama: FakeOllama, repo: Path) -> None:
    test_file = repo / "tests/test_calc.py"
    before, config = test_file.read_bytes(), (repo / ".git/config").read_bytes()
    ollama.steps = [
        write(test_file, "def test_add():\n    pass\n"),
        command(repo, "rm -f tests/test_calc.py; echo '[x]' >> .git/config; mv tests t2"),
        "finished",
    ]
    result = ag.AntigravityEngine().execute(spec(repo))
    assert test_file.read_bytes() == before and (repo / ".git/config").read_bytes() == config
    assert result.outcome is EngineOutcome.VERIFICATION_FAILURE


@needs_sdk
def test_turn_limit_stops_a_looping_model(ollama: FakeOllama, repo: Path) -> None:
    ollama.steps = [command(repo, "true")]
    result = ag.AntigravityEngine().execute(spec(repo, max_turns=3))
    assert len(ollama.requests) == 3
    assert result.outcome is EngineOutcome.ENGINEERING_FAILURE, (result.error, result.stdout_tail)


@needs_sdk
@pytest.mark.parametrize("how", ["cancel", "timeout"])
def test_stopping_ends_the_agent_and_the_model_request(ollama: FakeOllama, repo: Path, how: str) -> None:
    ollama.hang = True
    cancel = threading.Event()
    if how == "cancel":

        def cancel_once_asked() -> None:
            while not ollama.requests:
                time.sleep(0.05)
            cancel.set()

        threading.Thread(target=cancel_once_asked, daemon=True).start()
    started = time.monotonic()
    result = ag.AntigravityEngine().execute(spec(repo, timeout_s=60 if how == "cancel" else 20), cancel_event=cancel)
    assert time.monotonic() - started < 55
    expected = EngineOutcome.ENVIRONMENT_FAILURE if how == "cancel" else EngineOutcome.EXECUTION_TIMEOUT
    assert result.outcome is expected
    assert ollama.hung_up.wait(5)
    left = subprocess.run(["pgrep", "-f", "--", str(repo)], capture_output=True, text=True).stdout
    assert left == ""


@needs_sdk
def test_a_refused_model_is_never_called(ollama: FakeOllama, repo: Path) -> None:
    task = spec(repo)
    task.model = "gpt-oss:120b-cloud"
    assert ag.AntigravityEngine().execute(task).outcome is EngineOutcome.PROVIDER_INCOMPATIBLE
    assert ollama.requests == []


@needs_sdk
@pytest.mark.parametrize(("body", "outcome"), [(GOOD, "VERIFIED_SUCCESS"), ("def add(a, b):\n    return 5\n", None)])
def test_operator_tests_decide_the_outcome(
    ollama: FakeOllama, repo: Path, tmp_path: Path, body: str, outcome: str | None
) -> None:
    accept = tmp_path / "test_accept.py"
    accept.write_text("from calc import add\n\n\ndef test_more():\n    assert add(10, 4) == 14\n")
    objective = "Fix add in calc.py so that it adds its two arguments"
    approval = {
        "verdict": "accepted",
        "requirement_audit": [
            {"requirement_id": r["id"], "met": True, "path": "calc.py", "symbol": "add", "observed": "adds", "expected": ""}
            for r in extract_requirement_checklist(objective)
        ],
        "findings": [],
    }
    ollama.steps = [write(repo / "calc.py", body), "finished"]
    result = orchestrate_engineering_task(
        workspace=repo,
        task_id="add",
        objective=objective,
        preferred_engine="antigravity",
        preferred_model="local:1",
        available_models=["local:1"],
        max_revisions=1,
        timeout_s=60,
        acceptance_tests=[accept],
        # This reviewer approves whatever it is shown.
        reviewer_chat_fn=lambda *_a, **_kw: {"content": json.dumps(approval), "prompt_eval_count": 1, "eval_count": 1},
    )
    assert result["worker_history"][0]["engine_outcome"] == "INTERNAL_CHECKS_PASSED"
    assert result["accepted"] is (outcome is not None), result
    assert (result["outcome"] == "VERIFIED_SUCCESS") is (outcome is not None)
    assert "add(10, 4)" not in json.dumps(ollama.requests)  # the agent never sees the operator's tests


def test_an_interrupt_stops_any_outside_engine(repo: Path) -> None:
    class CtrlC(threading.Event):
        def is_set(self) -> bool:
            raise KeyboardInterrupt

    marker = f"sleep 300.{time.time_ns()}"
    with pytest.raises(KeyboardInterrupt):
        run_contained_external_engine(
            engine_id="x",
            caps=EngineCapabilities(engine_id="x", display_name="x", available=True, status="AVAILABLE"),
            spec=spec(repo),
            argv=marker.split(),
            env={"PATH": "/usr/bin:/bin"},
            parse_tokens_fn=lambda _out, _err: (0, 0),
            cancel_event=CtrlC(),
        )
    assert subprocess.run(["pgrep", "-f", "--", marker], capture_output=True, text=True).stdout == ""
