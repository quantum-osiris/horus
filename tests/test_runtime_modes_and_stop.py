# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Attaching a project live, message modes, and stopping work from another thread."""

from __future__ import annotations

import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent / "tui"))
from screen import FakeOllama  # noqa: E402

from horus.engine.loop import _AnswerGate, run_loop  # noqa: E402
from horus.engine.ollama_chat import OllamaChat, OllamaChatError, abort_active_chats  # noqa: E402
from horus.sandbox_os import run_process_bounded, stop_active_processes  # noqa: E402
from horus.tui.commands.registry import execute_slash_command  # noqa: E402
from horus.tui.rendering.theme import detect_render_profile  # noqa: E402
from horus.tui.runtime import HorusRuntimeController  # noqa: E402

PROFILE = detect_render_profile(force_plain=True)


def _repo(root: Path, name: str = "VALUE") -> Path:
    root.mkdir(parents=True)
    (root / "app.py").write_text(f"{name} = 1\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "i"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


@pytest.fixture
def ctrl(tmp_path: Path) -> Any:
    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), chat_fn=lambda **kw: {"content": "Fine."})
    yield c
    c.close()


def _soon(what: Any, seconds: float = 10.0) -> None:
    end = time.monotonic() + seconds
    while not what():
        assert time.monotonic() < end
        time.sleep(0.02)


# /repo


def test_repo_attaches_another_project_and_leaves_the_first_session_whole(ctrl: Any, tmp_path: Path) -> None:
    other = _repo(tmp_path / "two", "OTHER")
    first = ctrl.state.session_id
    ctrl.run_conversational_objective("? hello")
    ctrl.save_workspace_checkpoint("before")
    pending = ctrl.execute_governed_shell("rm app.py")["authorization_request"]

    res = execute_slash_command(f"/repo {other}", ctrl, PROFILE)
    assert res.ok, res.text
    assert ctrl.repo == other and ctrl.state.repo_path == str(other) and ctrl.toolbox.root == other
    assert ctrl.state.session_id != first and ctrl.checkpointer.count == 0
    assert pending.status == "DENIED"  # it named the first project's files
    assert not list(ctrl.state.scrollback) and ctrl.loop_session.messages() == []
    row = ctrl.conn.execute("SELECT * FROM tui_engineering_sessions WHERE session_id = ?", (first,)).fetchone()
    assert row["workspace_path"] == str(tmp_path / "one") and row["last_objective"] == "? hello"

    assert execute_slash_command("/repo ../one", ctrl, PROFILE).ok  # relative to the attached project
    assert ctrl.repo == tmp_path / "one"


def test_a_folder_that_cannot_be_opened_changes_nothing(ctrl: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    before = (ctrl.repo, ctrl.state.session_id, ctrl.toolbox, ctrl.checkpointer)
    assert not execute_slash_command("/repo /no/such/folder", ctrl, PROFILE).ok
    other = _repo(tmp_path / "two")
    monkeypatch.setattr(ctrl, "_open_session", lambda *a, **kw: (_ for _ in ()).throw(ValueError("broken session")))
    res = execute_slash_command(f"/repo {other}", ctrl, PROFILE)
    assert not res.ok and "broken session" in res.text
    assert before == (ctrl.repo, ctrl.state.session_id, ctrl.toolbox, ctrl.checkpointer)
    assert ctrl.run_conversational_objective("? still here")["ok"]


def test_repo_does_not_work_from_pasted_text(ctrl: Any, tmp_path: Path) -> None:
    other = _repo(tmp_path / "two")
    res = execute_slash_command(f"/repo {other}", ctrl, PROFILE, transport_provenance="bracketed_paste")
    assert not res.ok and res.code == "DENIED" and ctrl.repo == tmp_path / "one"


def test_home_can_attach_a_project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    project = _repo(home / "project")
    c = HorusRuntimeController(repo=home, chat_fn=lambda **kw: {"content": "Fine."})
    try:
        assert c.chat_only and c.interaction == "chat"
        assert not c.set_interaction("agent")["ok"]
        assert "/repo" in execute_slash_command("/checkpoint", c, PROFILE).text
        assert execute_slash_command("/repo project", c, PROFILE).ok
        assert not c.chat_only and not c.state.reconcile_required and c.interaction == "agent"
        assert c.repo == project
        assert str(project) in execute_slash_command("/repo", c, PROFILE).text
    finally:
        c.close()


# /mode, /clear, /mcp


def test_chat_and_plan_modes_never_edit(tmp_path: Path) -> None:
    calls: list[dict[str, Any]] = []

    def chat(**kw: Any) -> dict[str, Any]:
        calls.append(kw)
        if len(calls) % 2:
            return {"content": "", "tool_calls": [{"function": {
                "name": "write_file", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}}}]}
        return {"content": "1. Change app.py."}

    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), chat_fn=chat)
    try:
        for mode in ("chat", "plan"):
            assert execute_slash_command(f"/mode {mode}", c, PROFILE).ok and c.interaction == mode
            assert c.run_conversational_objective("Change VALUE to 2 in app.py")["ok"]
            assert (c.repo / "app.py").read_text() == "VALUE = 1\n"
            asked = [m["content"] for m in calls[-1]["messages"] if m["role"] == "user"]
            assert ("plan only" in asked[-1] if mode == "plan" else "plan only" not in asked[-1])
        assert c.checkpointer.count == 0
        c.set_interaction("agent")
        c.run_conversational_objective("Change VALUE to 2 in app.py")
        assert (c.repo / "app.py").read_text() == "VALUE = 2\n"
    finally:
        c.close()


def test_swarm_is_the_team_policy_and_leaving_it_restores_the_old_one(ctrl: Any) -> None:
    ctrl.switch_policy("heterogeneous")
    assert ctrl.interaction == "agent"
    assert ctrl.set_interaction("swarm")["mode"] == "swarm" and ctrl.policy == "team"
    assert ctrl.set_interaction("agent")["mode"] == "agent" and ctrl.policy == "heterogeneous"
    assert not ctrl.set_interaction("yolo")["ok"]


def test_clear_starts_an_empty_session_and_keeps_the_old_one(ctrl: Any) -> None:
    ctrl.run_conversational_objective("? remember the word tulip")
    old = ctrl.state.session_id
    assert execute_slash_command("/clear", ctrl, PROFILE).ok
    assert ctrl.state.session_id != old and ctrl.loop_session.messages() == [] and ctrl.prompt_history() == []
    assert execute_slash_command(f"/resume {old}", ctrl, PROFILE).ok
    assert "tulip" in str(ctrl.loop_session.messages())


def test_mcp_says_there_is_none(ctrl: Any) -> None:
    res = execute_slash_command("/mcp", ctrl, PROFILE)
    assert res.code == "UNAVAILABLE" and "no MCP" in res.text


# Streaming a read-only answer


@pytest.mark.parametrize(("pieces", "accepted", "shown"), [
    (["The ", "entry point"], True, "The entry point"),
    (["I will ", "inspect the repository."], False, ""),
    (["Let me ", "check. main() is in app.py."], True, "Let me check. main() is in app.py."),
    (["I", "nside app.py"], True, "Inside app.py"),
])
def test_the_gate_holds_only_text_that_may_be_a_hand_back(pieces: list[str], accepted: bool, shown: str) -> None:
    out: list[str] = []
    gate = _AnswerGate(out.append)
    for p in pieces:
        gate.feed(p)
    if accepted:
        gate.release()
    else:
        gate.drop()
    assert "".join(out) == shown


def test_an_ordinary_answer_streams_before_it_is_complete() -> None:
    out: list[str] = []
    gate = _AnswerGate(out.append)
    gate.feed("The")
    assert out == ["The"]
    gate.drop()
    gate.feed("I will explain. " + "x" * 500)
    assert out[-1].startswith("I will explain.")


# Tool events


def test_tool_events_carry_the_target_and_the_measured_time(tmp_path: Path) -> None:
    replies = iter([
        {"content": "", "tool_calls": [
            {"function": {"name": "read_file", "arguments": {"path": "app.py"}}} for _ in range(2)]},
        {"content": "VALUE is 1."},
    ])
    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), chat_fn=lambda **kw: next(replies))
    seen: list[Any] = []
    c.listener = seen.append
    try:
        assert c.run_conversational_objective("What is VALUE?")["ok"]
    finally:
        c.close()
    started = [e.payload for e in seen if e.event_type == "tool.executing"]
    done = [e.payload for e in seen if e.event_type == "tool.completed"]
    assert [p["target"] for p in started] == ["app.py", "app.py"]
    assert len({p["call_id"] for p in started}) == 2  # two calls of one tool in one turn stay apart
    assert [p["call_id"] for p in started] == [p["call_id"] for p in done]
    assert "VALUE = 1" in done[0]["output"] and all(p["duration_ms"] >= 0 for p in done)


def test_an_edit_carries_its_diff_and_the_model_call_its_measured_speed(tmp_path: Path) -> None:
    replies = iter([
        {"content": "", "latency_ms": 500, "eval_count": 20, "eval_duration_ns": 400_000_000, "prompt_eval_count": 900,
         "tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}}}]},
        {"content": "Done.", "latency_ms": 100},
    ])
    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), chat_fn=lambda **kw: next(replies))
    seen: list[Any] = []
    c.listener = seen.append
    try:
        c.run_conversational_objective("Change VALUE to 2 in app.py")
        assert "-VALUE = 1" in c.state.tool_cards[-1].diff_preview and "+VALUE = 2" in c.state.tool_cards[-1].diff_preview
        assert (c.state.telemetry["latency_ms"], c.state.telemetry["gen_tok_s"]) == (100, None)  # unknown, not zero
    finally:
        c.close()
    speeds = [e.payload["gen_tok_s"] for e in seen if e.event_type == "telemetry.snapshot"]
    assert speeds[0] == 50.0


def test_a_delegated_engine_reports_progress_and_can_be_stopped(tmp_path: Path) -> None:
    from horus.engines.base import EngineCapabilities, EngineTaskSpec, run_contained_external_engine, stop_active_engines

    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), chat_fn=lambda **kw: {"content": "x"})
    seen: list[Any] = []
    c.listener = seen.append
    caps = EngineCapabilities("codex", "Codex", True, "AVAILABLE")
    out: list[Any] = []
    try:
        worker = threading.Thread(daemon=True, target=lambda: out.append(run_contained_external_engine(
            engine_id="codex", caps=caps, spec=EngineTaskSpec(task_id="t", objective="o", workspace=c.repo, model="m"),
            argv=["sh", "-c", "echo reading app.py; sleep 60"], env={"PATH": "/usr/bin:/bin"},
            parse_tokens_fn=lambda o, e: (0, 0), on_event=c._work_events(c._loop_events("work"), "t"))))
        worker.start()
        _soon(lambda: [e for e in seen if e.payload.get("detail") == "reading app.py"])
        assert seen[-1].event_type == "worker.progress" and seen[-1].payload["engine_id"] == "codex"
        assert stop_active_engines() == 1
        worker.join(timeout=10)
        assert out and stop_active_engines() == 0
        assert not any(e.event_type == "worker.progress" for e in c.journal.load_durable_events())
    finally:
        c.close()


# Stopping


def test_a_stop_from_another_thread_ends_the_model_call(tmp_path: Path) -> None:
    ollama = FakeOllama(["Starting", 60], ["Second answer."])
    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), host=ollama.url, use_os_sandbox=False)
    deltas: list[str] = []
    stopped: list[float] = []

    def stop() -> None:
        _soon(lambda: deltas)
        stopped.append(time.monotonic())
        c.cancel_active()

    threading.Thread(target=stop, daemon=True).start()
    try:
        with pytest.raises(KeyboardInterrupt):  # the same ending as Ctrl+C in the inline console
            c.run_conversational_objective("again", on_delta=deltas.append)
        assert time.monotonic() - stopped[0] < 3
        assert len(ollama.chats) == 1  # closed on purpose: not retried
        assert c.run_conversational_objective("once more", on_delta=deltas.append)["content"] == "Second answer."
    finally:
        c.close()


def test_a_stop_before_the_first_token_also_ends_the_call(tmp_path: Path) -> None:
    ollama = FakeOllama([60, "late"])
    client = OllamaChat(base_url=ollama.url)
    failed: list[BaseException | None] = []

    def ask() -> None:
        try:
            client.chat("alpha:1", [{"role": "user", "content": "x"}], on_token=lambda t: None)
            failed.append(None)
        except OllamaChatError as exc:
            failed.append(exc)

    worker = threading.Thread(target=ask, daemon=True)
    worker.start()
    _soon(lambda: ollama.chats)
    _soon(lambda: abort_active_chats() > 0)
    worker.join(timeout=5)
    assert not worker.is_alive() and failed and len(ollama.chats) == 1


def test_a_stop_ends_a_running_command(tmp_path: Path) -> None:
    result: list[Any] = []
    worker = threading.Thread(target=lambda: result.append(run_process_bounded("sleep 60 & sleep 60", tmp_path, shell=True)), daemon=True)
    worker.start()
    _soon(lambda: stop_active_processes() > 0)
    worker.join(timeout=5)
    assert not worker.is_alive() and result[0][0] != 0
    assert stop_active_processes() == 0  # nothing is left registered


def test_the_loop_stops_between_steps(tmp_path: Path) -> None:
    stop = threading.Event()

    def chat(**kw: Any) -> dict[str, Any]:
        stop.set()
        return {"content": "", "tool_calls": [{"function": {"name": "write_file", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}}}]}

    repo = _repo(tmp_path / "one")
    _, stats = run_loop(repo=repo, objective="change it", model="m", chat_fn=chat, cancel_event=stop, use_os_sandbox=False)
    assert stats.failure_class == "cancelled" and stats.tool_calls == 0
    assert (repo / "app.py").read_text() == "VALUE = 1\n"


def test_reasoning_is_streamed_apart_from_the_answer(tmp_path: Path) -> None:
    ollama = FakeOllama(["<think>", "weigh it up", "</think>", "The answer."])
    c = HorusRuntimeController(repo=_repo(tmp_path / "one"), host=ollama.url, use_os_sandbox=False)
    seen: list[Any] = []
    c.listener = seen.append
    deltas: list[str] = []
    try:
        assert c.run_conversational_objective("again", on_delta=deltas.append)["content"].strip() == "The answer."
        thoughts = "".join(e.payload["delta"] for e in seen if e.event_type == "reasoning.delta")
        assert "weigh it up" in thoughts and "think>" not in thoughts and "weigh" not in "".join(deltas)
        assert not any(e.event_type == "reasoning.delta" for e in c.journal.load_durable_events())
    finally:
        c.close()
