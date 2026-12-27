# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""What the workspace is built on: the transcript, the header's facts, launch rules and the new runtime calls."""

from __future__ import annotations

import io
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from horus import cli
from horus.assimilated.vibe_checkpoints import VibeWorkspaceCheckpointer
from horus.protocol.events import ProtocolEvent
from horus.tui import launch_horus_tui, select_auto_tui_mode
from horus.tui.commands.registry import decide_authorization
from horus.tui.input.composer import control_input_refusal
from horus.tui.rendering.theme import RenderProfile
from horus.tui.runtime import HorusRuntimeController
from horus.tui.workspace import transcript as tr
from horus.tui.workspace import workspace_problem
from horus.tui.workspace.engine import Snapshot, Stopped, WorkspaceEngine
from horus.tui.workspace.look import Look, footer_line, gauge, header_lines

LOOK = Look.of(RenderProfile(True, "truecolor", True, False, 120, 40))
PLAIN = Look.of(RenderProfile(True, "none", False, False, 120, 40))


def _event(kind: str, producer: str = "horus.test", evidence_id: str = "", **payload: Any) -> ProtocolEvent:
    return ProtocolEvent(schema_version="1", event_id="e", session_id="s", seq=1, timestamp="", producer=producer, event_type=kind,
                         correlation_id="r", durable=True, payload=payload, evidence_id=evidence_id or None)


# Transcript


def test_a_turn_in_order() -> None:
    t = tr.Transcript()
    t.add(tr.Said(text="hi"))
    t.apply(_event("reasoning.delta", delta="<think>one\n\n"), 10.0)
    t.apply(_event("reasoning.delta", delta="two</think>"), 11.0)
    t.apply(_event("tool.executing", call_id="c1", tool_name="read_file", target="a.py"), 11.7)
    t.apply(_event("tool.completed", call_id="c1", ok=True, duration_ms=340, output="text", exit_code=0), 12.0)
    t.apply(_event("stream.delta", delta="Hel"), 12.1)
    t.apply(_event("stream.completed", content="Hello."), 12.2)
    said, thought, tool, answer = t.blocks
    assert thought.text.split() == ["one", "two"] and thought.steps == 2 and thought.seconds == pytest.approx(1.7)
    assert (tool.status, tool.exit_code, tool.seconds) == ("OK", 0, 0.34)
    assert answer.text == "Hello." and answer.done


def test_nothing_keeps_running_after_the_turn() -> None:
    t = tr.Transcript()
    t.apply(_event("tool.executing", call_id="c1", tool_name="run_command", target="pytest"), 1.0)
    t.apply(_event("team.planned", planner="aider", reviewer="vibe", parts=[{"id": "p", "engine": "goose", "files": ["a.py"]}]), 1.0)
    t.apply(_event("team.part.updated", part_id="p", status="RUNNING"), 1.0)
    crew = t.agents
    assert crew is not None and crew.running == 1
    t.settle(3.0, tr.STOPPED)
    assert t.blocks[0].status == tr.STOPPED and crew.running == 0
    assert [a.state for a in crew.agents] == [tr.DONE, tr.STOPPED, tr.STOPPED]


@pytest.mark.parametrize(
    ("facts", "evidence", "gate"),
    [
        ({"qca_verdict": "accepted", "deterministic_all_passed": True}, "rcpt_1", "VERIFIED_SUCCESS"),
        ({"qca_verdict": "accepted", "deterministic_all_passed": True}, "", "FAILED"),
        ({"qca_verdict": "rejected", "deterministic_all_passed": True}, "rcpt_1", "FAILED"),
        ({"qca_verdict": "accepted", "deterministic_all_passed": False}, "rcpt_1", "FAILED"),
    ],
)
def test_verified_needs_a_verdict_checks_and_a_receipt(facts: dict[str, Any], evidence: str, gate: str) -> None:
    t = tr.Transcript()
    t.apply(_event("verification.completed", evidence_id=evidence, outcome="VERIFIED_SUCCESS", **facts), 1.0)
    crew = t.last_agents
    assert crew is not None and crew.gate == gate


# Header and footer


@pytest.mark.parametrize("look", [LOOK, PLAIN])
@pytest.mark.parametrize("width", [40, 50, 66, 80, 100, 120, 200])
def test_the_bars_fit_their_line(look: Look, width: int) -> None:
    snap = Snapshot(session_id="hsess_0123456789ab", repo="/srv/a-project-with-quite-a-long-name", branch="feature/long-branch-name",
                    model="qwen25c-7b-16k:latest", engine_id="native_horus", ctx_used=4600, ctx_window=16384, thoth=(3, 10),
                    can_verify=True, phones=1, link_on=True, telemetry={"gen_tok_s": 42.1, "latency_ms": 900})
    for line in (*header_lines(snap, look, width, memory=(6.0, 16.0)), footer_line(snap, look, width, agents=2, busy=True)):
        assert line.cell_len <= width
        assert look.unicode or line.plain.isascii()
    assert "28%" in header_lines(snap, look, width)[1].plain


def test_what_nobody_measured_shows_as_unknown() -> None:
    first, second = header_lines(Snapshot(repo="/srv/demo", model="m", engine_id="native_horus", telemetry={}), LOOK, 160)
    assert "— tok/s" in second.plain and "Verified]" not in first.plain.replace("Not verified]", "")


@pytest.mark.parametrize(("used", "colour"), [(4000, LOOK.cyan), (8300, LOOK.amber), (14000, LOOK.red)])
def test_context_gauge_changes_colour(used: int, colour: str) -> None:
    text = gauge(used, 16384, LOOK)
    assert any(colour in str(span.style) for span in text.spans)
    assert text.plain.count("▰") == round(int(used / 16384 * 100) / 10)


# Runtime calls the workspace added


def test_the_last_change_can_be_seen_before_it_is_undone(tmp_path: Path) -> None:
    (tmp_path / "a.py").write_text("one\n")
    (tmp_path / "b.py").write_text("same\n")
    checkpoints = VibeWorkspaceCheckpointer(tmp_path)
    checkpoints.save_checkpoint("before")
    (tmp_path / "a.py").write_text("two\n")
    (tmp_path / "new.py").write_text("new\n")
    files, diff = checkpoints.diff_since_last()
    assert files == ["a.py", "new.py"]
    assert "-one" in diff and "+two" in diff and "+new" in diff
    assert (tmp_path / "a.py").read_text() == "two\n" and checkpoints.count == 1  # only looked
    checkpoints.undo_last()
    assert (tmp_path / "a.py").read_text() == "one\n" and not (tmp_path / "new.py").exists()


def test_a_stop_that_comes_too_late_still_shows_what_changed(tmp_path: Path) -> None:
    engine = WorkspaceEngine(lambda: HorusRuntimeController(repo=tmp_path, use_os_sandbox=False))
    engine.start().result(20)
    begun, end = threading.Event(), threading.Event()

    def work(_c: HorusRuntimeController) -> dict[str, Any]:
        begun.set()
        end.wait(10)
        return {"ok": True, "changed_files": ["a.py"], "diff": "+a"}

    try:
        ticket = engine.submit("ask", work)
        begun.wait(10)
        engine.stop(ticket)
        end.set()
        assert ticket.result(10) == Stopped(("a.py",), "+a")
        assert engine.submit("ask", lambda _c: {"ok": True}).result(10) == {"ok": True}  # the stop was for that one only
    finally:
        assert engine.close()["repo"] == str(tmp_path)


def test_a_key_pressed_too_early_is_no_approval(tmp_path: Path) -> None:
    ctrl = HorusRuntimeController(repo=tmp_path, use_os_sandbox=False)
    try:
        aid = ctrl.execute_governed_shell("touch made.txt")["authorization_request"].authorization_id
        assert not decide_authorization(ctrl, aid, "approve_once", by_key=True).ok
        assert not (tmp_path / "made.txt").exists()
        time.sleep(0.55)
        assert decide_authorization(ctrl, aid, "approve_once", by_key=True).ok
        assert (tmp_path / "made.txt").exists()
        assert ctrl.state.acceptance_state.value == "PROPOSED"  # the command ended; nothing still runs
    finally:
        ctrl.close()


def test_control_input_must_be_typed() -> None:
    assert control_input_refusal("/exit", "slash", "pasted")
    assert control_input_refusal("!rm x", "shell", "pasted")
    assert not control_input_refusal("/exit", "slash", "typed")
    assert not control_input_refusal("hello", "prompt", "pasted")


# Launching


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


def _a_terminal(monkeypatch: pytest.MonkeyPatch, *, columns: int = 100, termux: bool = False) -> None:
    monkeypatch.setattr(sys, "stdin", _Terminal())
    monkeypatch.setattr(sys, "stdout", _Terminal())
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setenv("COLUMNS", str(columns))
    monkeypatch.delenv("TERMUX_VERSION", raising=False)
    monkeypatch.delenv("PREFIX", raising=False)
    if termux:
        monkeypatch.setenv("TERMUX_VERSION", "0.118")


def test_a_terminal_gets_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    _a_terminal(monkeypatch)
    assert select_auto_tui_mode() == ("workspace", False)
    assert select_auto_tui_mode(explicit_mode="workspace") == ("workspace", False)
    assert select_auto_tui_mode(explicit_mode="inline") == ("inline", False)
    monkeypatch.setenv("TERM", "dumb")
    assert select_auto_tui_mode() == ("inline", True)
    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.setattr(sys, "stdin", io.StringIO())
    assert select_auto_tui_mode()[0] == "inline"
    monkeypatch.setattr(sys, "stdout", io.StringIO())
    assert select_auto_tui_mode(explicit_mode="workspace") == ("inline", True)


@pytest.mark.parametrize(("columns", "termux"), [(64, False), (40, False), (64, True), (40, True)])
def test_narrow_terminals_get_the_inline_console(monkeypatch: pytest.MonkeyPatch, columns: int, termux: bool) -> None:
    _a_terminal(monkeypatch, columns=columns, termux=termux)
    assert select_auto_tui_mode() == ("inline", False)
    # Asking for the workspace still opens it, and the other consoles open as asked.
    assert select_auto_tui_mode(explicit_mode="workspace") == ("workspace", False)
    assert select_auto_tui_mode(explicit_mode="compact") == ("compact", False)
    assert select_auto_tui_mode(explicit_mode="dashboard") == ("dashboard", False)


@pytest.mark.parametrize("termux", [False, True])
def test_65_columns_is_wide_enough_for_the_workspace(monkeypatch: pytest.MonkeyPatch, termux: bool) -> None:
    _a_terminal(monkeypatch, columns=65, termux=termux)
    assert select_auto_tui_mode() == ("workspace", False)


def test_an_unfolded_phone_in_termux_gets_the_workspace(monkeypatch: pytest.MonkeyPatch) -> None:
    _a_terminal(monkeypatch, columns=100, termux=True)
    assert select_auto_tui_mode() == ("workspace", False)
    monkeypatch.delenv("TERMUX_VERSION")
    monkeypatch.setenv("PREFIX", "/data/data/com.termux/files/usr")
    assert select_auto_tui_mode() == ("workspace", False)
    assert select_auto_tui_mode(explicit_mode="inline") == ("inline", False)


@pytest.mark.parametrize(
    ("argv", "mode"),
    [(["--mode=inline"], "inline"), (["--mode", "inline"], "inline"), (["--inline"], "inline"), (["--mode=workspace"], "workspace"),
     ([], None), (["--repo", "."], None)],
)
def test_mode_flags(monkeypatch: pytest.MonkeyPatch, argv: list[str], mode: str | None) -> None:
    seen: list[Any] = []
    monkeypatch.setattr("horus.tui.launch_horus_tui", lambda **kw: seen.append(kw["mode"]) or {"ok": True})
    monkeypatch.setattr(sys, "stdin", _Terminal())
    monkeypatch.setattr(sys, "stdout", _Terminal())
    assert cli.main(argv) == 0
    assert seen == [mode]


def test_without_textual_the_inline_console_opens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    monkeypatch.setitem(sys.modules, "textual", None)
    monkeypatch.setattr("horus.tui.workspace.importlib.util.find_spec", lambda _name: None)
    monkeypatch.setattr("horus.tui.select_auto_tui_mode", lambda **_kw: ("workspace", False))
    monkeypatch.setattr("horus.tui.run_inline_console", lambda ctrl, **_kw: {"mode": ctrl.mode})
    assert "pip install 'textual" in workspace_problem()
    assert launch_horus_tui(repo=tmp_path, use_os_sandbox=False)["mode"] == "inline"
    assert "Opening the inline console instead." in capsys.readouterr().err


def test_only_the_workspace_needs_textual() -> None:
    code = textwrap.dedent("""
        import sys
        class Blocked:
            def find_spec(self, name, path=None, target=None):
                if name.split(".")[0] in ("textual", "rich"):
                    raise ImportError(name)
        sys.meta_path.insert(0, Blocked())
        import horus.cli, horus.tui, horus.tui.views.headless, horus.link
        assert not {"textual", "rich"} & set(sys.modules)
    """)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
