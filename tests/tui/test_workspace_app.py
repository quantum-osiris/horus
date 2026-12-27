# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The full-screen workspace, driven key by key with Textual's pilot on the real runtime controller.

A local fake Ollama scripts the model. Nothing else is replaced, apart from the engines of the swarm test.
"""

from __future__ import annotations

import asyncio
import contextlib
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Coroutine

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from screen import FakeOllama  # noqa: E402
from textual import events  # noqa: E402
from textual.pilot import Pilot  # noqa: E402

from horus.tui.rendering.theme import RenderProfile  # noqa: E402
from horus.tui.runtime import HorusRuntimeController  # noqa: E402
from horus.tui.workspace import transcript as tr  # noqa: E402
from horus.tui.workspace.app import APPROVAL_GUARD_S, HorusWorkspaceApp  # noqa: E402
from horus.tui.workspace.panels import HelpCard, Inspector, Palette  # noqa: E402
from horus.tui.workspace.prompt import ApprovalBar, ChoiceList, HorusPromptBox  # noqa: E402
from horus.tui.workspace.stream import (  # noqa: E402
    AgentsView,
    HorusFooterBar,
    HorusHeaderWidget,
    HorusStreamCanvas,
    ThinkingView,
    ToolView,
)

READ_APP = {"name": "read_file", "arguments": {"path": "app.py"}}
WRITE_APP = {"name": "write_file", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    (root / "tests").mkdir(parents=True)
    (root / "app.py").write_text("VALUE = 1\n")
    (root / "tests" / "test_app.py").write_text("from app import VALUE\n\n\ndef test_value():\n    assert VALUE\n")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "i"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


class Desk:
    """An operator at the workspace."""

    def __init__(self, app: HorusWorkspaceApp, pilot: Pilot[None]) -> None:
        self.app, self.pilot = app, pilot

    async def until(self, true: Callable[[], Any], seconds: float = 15.0) -> None:
        end = time.monotonic() + seconds
        while not true():
            assert time.monotonic() < end, f"never happened; on the screen:\n{self.screen()}"
            await self.pilot.pause(0.02)

    async def type(self, text: str) -> None:
        await self.pilot.press(*("space" if ch == " " else ch for ch in text))

    async def send(self, text: str) -> None:
        self.app.composer.text = ""
        self.app.composer.insert(text)
        await self.pilot.pause()
        if self.app.composer.menu_open:
            await self.pilot.press("escape")
        await self.pilot.press("enter")

    async def idle(self) -> None:
        await self.until(lambda: self.app.work is None and self.app.engine.news.empty())
        await self.pilot.pause(0.15)

    async def look_at_bar(self) -> None:
        """An answer counts only once the question has been readable for a moment."""
        await self.until(lambda: self.app.query_one(ApprovalBar).is_open)
        await self.pilot.pause(APPROVAL_GUARD_S + 0.05)

    def lines(self) -> list[str]:
        width, height = self.app.size
        rows = [[" "] * width for _ in range(height)]
        for y, strip in enumerate(self.app.screen._compositor.render_strips()):
            rows[y] = [strip.text.ljust(width)]
        return ["".join(r) for r in rows]

    def screen(self) -> str:
        return "\n".join(line.rstrip() for line in self.lines())

    def blocks(self, kind: type) -> list[Any]:
        return [b for b in self.app.transcript.blocks if isinstance(b, kind)]


@contextlib.asynccontextmanager
async def _workspace(repo: Path, home: Path, *replies: Any, size: tuple[int, int] = (120, 40), color: str = "truecolor",
                     unicode_ok: bool = True, **options: Any) -> AsyncIterator[Desk]:
    ollama = FakeOllama(*(replies or (["ok"],)))
    profile = RenderProfile(True, color, unicode_ok, False, *size)
    app = HorusWorkspaceApp(
        lambda: HorusRuntimeController(repo=repo, db_path=home / "horus.db", host=ollama.url, mode="workspace",
                                       use_os_sandbox=False, **options), profile)
    try:
        async with app.run_test(size=size) as pilot:
            desk = Desk(app, pilot)
            await desk.until(lambda: app._joined)
            await pilot.pause(0.15)
            yield desk
    finally:
        app.engine.close()
        ollama.shutdown()
        ollama.server_close()


@pytest.fixture
def drive(repo: Path, tmp_path: Path) -> Callable[..., None]:
    def run(steps: Callable[[Desk], Coroutine[Any, Any, None]], *replies: Any, **options: Any) -> None:
        async def main() -> None:
            async with _workspace(options.pop("at", repo), tmp_path, *replies, **options) as desk:
                await steps(desk)

        asyncio.run(asyncio.wait_for(main(), 60))

    return run


# Layout


@pytest.mark.parametrize("size", [(80, 24), (120, 40), (50, 20), (200, 50)])
def test_four_zones_fill_the_screen(drive: Any, size: tuple[int, int]) -> None:
    async def steps(d: Desk) -> None:
        width, height = size
        header, canvas, prompt, footer = (d.app.query_one(k).region for k in (
            HorusHeaderWidget, HorusStreamCanvas, HorusPromptBox, HorusFooterBar))
        assert (header.y, header.height) == (0, 2)
        assert (canvas.y, canvas.bottom) == (2, prompt.y)
        assert (footer.y, footer.height) == (height - 1, 1)
        assert prompt.bottom == footer.y
        assert {header.width, footer.width} == {width}
        lines = d.lines()
        assert "H O R U S" in lines[0] and "demo" in lines[0]
        assert "qwen25c-7b-16k:latest" in lines[1] and "ctx" in lines[1]
        assert "? Help" in lines[-1] and "Idle" in lines[-1]
        assert all(len(line) == width for line in lines)
        assert d.app.composer.has_focus

    drive(steps, size=size)


def test_resizing_keeps_everything_in_place(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.type("draft")
        for width, height in ((80, 24), (120, 40), (46, 18), (120, 40)):
            await d.pilot.resize_terminal(width, height)
            await d.pilot.pause(0.15)
            lines = d.lines()
            assert (len(lines), len(lines[0])) == (height, width)
            assert "H O R U S" in lines[0] and "? Help" in lines[-1]
            assert any("draft" in line for line in lines)

    drive(steps, size=(120, 40))


def test_the_start_is_not_a_text_dump(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        assert d.app.transcript.blocks == []
        canvas = d.app.query_one(HorusStreamCanvas).region
        assert sum(bool(line.strip()) for line in d.lines()[canvas.y : canvas.bottom]) <= 3

    drive(steps, size=(80, 24))


# Modes, menus and palette


def test_shift_tab_cycles_the_mode(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        for mode, pill in (("swarm", "[SWARM]"), ("chat", "[CHAT]"), ("plan", "[PLAN]"), ("agent", "[AGENT · AUTO]")):
            await d.pilot.press("shift+tab")
            await d.until(lambda mode=mode: d.app.engine.controller.interaction == mode and d.app.mode == mode)
            await d.pilot.pause(0.15)
            assert pill in d.screen()
        assert d.app.engine.controller.policy != "team"

    drive(steps)


def test_plan_mode_never_offers_the_model_a_way_to_write(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        d.app._set_mode("plan")
        await d.until(lambda: d.app.mode == "plan")
        await d.send("Set VALUE to 2 in app.py")
        await d.idle()
        assert (repo / "app.py").read_text() == "VALUE = 1\n"
        assert not d.app.query_one(ApprovalBar).is_open

    drive(steps, [WRITE_APP], ["I would change VALUE."], ["I would change VALUE."])


def test_command_palette_finds_and_runs(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.pilot.press("ctrl+p")
        assert isinstance(d.app.screen, Palette)
        await d.until(lambda: any(c.label == "Model: beta:1" for c in d.app.screen._all))
        await d.type("beta")
        assert d.app.screen.query_one(ChoiceList).picked.value == "run:/model beta:1"
        await d.pilot.press("enter")
        await d.until(lambda: d.app.snap.model == "beta:1")
        await d.pilot.pause(0.15)
        assert "beta:1" in d.lines()[1]

        await d.pilot.press("ctrl+p")
        await d.type("mode plan")
        await d.pilot.press("enter")
        await d.until(lambda: d.app.mode == "plan")

        await d.pilot.press("ctrl+p", "escape")
        assert not d.app.carded and d.app.composer.has_focus
        await d.pilot.press("ctrl+p")
        await d.type("zzzqqq")
        assert "Nothing matches." in d.screen()
        await d.pilot.press("ctrl+c")
        assert not d.app.carded

    drive(steps)


def test_slash_menu(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        menu = d.app.query_one("#menu", ChoiceList)
        await d.pilot.press("slash")
        assert [c.value for c in menu.choices][:4] == ["/model", "/engine", "/repo", "/mode"]
        for name in ("/agents", "/diff", "/checkpoint", "/verify", "/skills", "/mcp", "/compact", "/clear", "/help"):
            assert name in {c.value for c in menu.choices}
        await d.type("dif")
        assert menu.picked.value == "/diff"
        await d.pilot.press("escape")
        assert not menu.has_class("open") and d.app.composer.text == "/dif"

        d.app.composer.reset()
        await d.type("/mod")
        while menu.picked.value != "/model":
            await d.pilot.press("down")
        await d.pilot.press("enter")  # a command with choices asks which one
        assert d.app.composer.text == "/model "
        await d.until(lambda: any(c.hint == "" and c.label == "alpha:1" for c in menu.choices))
        await d.type("alp")
        assert menu.picked.value == "/model alpha:1"
        await d.pilot.press("enter")
        await d.until(lambda: d.app.snap.model == "alpha:1")
        assert d.app.composer.text == ""

    drive(steps)


def test_file_menu(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        menu = d.app.query_one("#menu", ChoiceList)
        await d.type("explain @test_a")
        await d.until(lambda: menu.has_class("open"))
        assert menu.picked.label == "tests/test_app.py"
        await d.pilot.press("tab")
        assert d.app.composer.text == "explain @tests/test_app.py "
        assert not menu.has_class("open")

    drive(steps)


def test_a_project_can_be_attached_without_leaving(drive: Any, tmp_path: Path, repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))

    async def steps(d: Desk) -> None:
        assert "[no project]" in d.lines()[0] and "files changed" not in d.lines()[0]
        assert "/repo <path>" in d.screen()
        await d.pilot.press("shift+tab")
        await d.pilot.pause(0.15)
        assert d.app.mode == "chat" and "Only chat works" in d.screen()
        await d.send(f"/repo {repo}")
        await d.until(lambda: not d.app.snap.chat_only)
        await d.idle()
        assert "demo:main" in d.lines()[0]

    drive(steps, at=home)


# Turns


def test_thoughts_tools_and_diffs_fold(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        await d.send("Set VALUE to 2 in app.py")
        await d.idle()
        assert (repo / "app.py").read_text() == "VALUE = 2\n"
        thought = d.app.query(ThinkingView).first()
        read, write = d.app.query(ToolView)
        assert not thought.expanded and not read.expanded and write.expanded
        text = d.screen()
        assert "▸ Thinking (" in text and "· 2 steps)" in text and "Look first" not in text
        assert "▸ Tool: read_file (ok · " in text
        assert "-VALUE = 1" in text and "+VALUE = 2" in text and "+1 -1" in text
        assert "think>" not in text

        await d.pilot.click(thought)
        await d.pilot.pause(0.15)
        assert "Look first" in d.screen()
        await d.pilot.press("ctrl+o")
        await d.pilot.pause(0.15)
        assert all(v.expanded for v in (thought, read, write))
        await d.pilot.press("ctrl+o")
        await d.pilot.pause(0.15)
        assert not any(v.expanded for v in (thought, read, write))

        d.app.composer.focus()
        await d.pilot.press("ctrl+up", "ctrl+up")
        focused = d.app.focused
        assert isinstance(focused, (ToolView, ThinkingView))
        await d.pilot.press("space")
        assert focused.expanded and d.app.composer.text == ""
        await d.type("x")  # any other key is the next message
        assert d.app.composer.text == "x" and d.app.composer.has_focus

    drive(steps, [{"thinking": "<think>Look first.\n\n"}, 0.05, {"thinking": "Then edit.</think>"}, READ_APP], [WRITE_APP], ["Done."])


def test_rejecting_a_patch_takes_it_back(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        await d.send("Set VALUE to 2 in app.py")
        await d.idle()
        bar = d.app.query_one(ApprovalBar)
        assert bar.is_open and bar.subject == "patch"
        assert "not independently verified" in d.screen()
        assert "[Y] Approve" in d.screen() and "[g] Guide" in d.screen()
        assert "Verified]" not in d.lines()[0]
        await d.look_at_bar()
        await d.pilot.press("tab")
        assert bar.has_focus
        await d.pilot.press("d")
        await d.until(lambda: any(v.expanded for v in d.app.query("PatchView")))
        assert bar.is_open
        await d.pilot.press("n")
        await d.idle()
        assert (repo / "app.py").read_text() == "VALUE = 1\n"
        assert not bar.is_open and d.app.composer.text == ""

    drive(steps, [WRITE_APP], ["Done."])


def test_escape_stops_the_stream(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.send("Tell me a long story")
        await d.until(lambda: "Once upon" in d.screen())
        assert "[Esc Stop]" in d.screen() and "Working" in d.lines()[-1]
        await d.type("next question")
        await d.pilot.press("enter")  # not sent, not lost
        await d.pilot.pause(0.15)
        assert "still working" in d.screen() and len(d.blocks(tr.Said)) == 1
        began = time.monotonic()
        await d.pilot.press("escape")
        await d.until(lambda: d.app.work is None, 6)
        assert time.monotonic() - began < 5
        await d.pilot.pause(0.15)
        assert [n.text for n in d.blocks(tr.Notice)] == ["Stopped."]
        assert d.app.composer.text == "next question"
        assert "[Esc Stop]" not in d.screen() and "Idle" in d.lines()[-1]
        await d.pilot.press("enter")
        await d.idle()
        assert d.blocks(tr.Answer)[-1].text == "Second answer."

    drive(steps, ["Once upon ", 30, "never"], ["Second answer."])


def test_ctrl_c_stops_then_clears_and_never_leaves(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.send("Tell me a long story")
        await d.until(lambda: "Once upon" in d.screen())
        await d.pilot.press("ctrl+c")
        await d.until(lambda: d.app.work is None, 6)
        await d.type("draft")
        await d.pilot.press("ctrl+c", "ctrl+c")
        assert d.app.composer.text == "" and d.app.is_running

    drive(steps, ["Once upon ", 30, "never"])


def test_a_failure_is_said_once(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.send("What does app.py hold?")
        await d.idle()
        notices = d.blocks(tr.Notice)
        assert len(notices) == 1 and notices[0].kind == "danger" and "404" in notices[0].text
        assert "✖ ERROR" in d.screen()

    drive(steps, 404, 404, 404, 404)


# Approvals


def test_a_changing_command_waits_for_a_yes(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        bar = d.app.query_one(ApprovalBar)
        await d.send("!touch made.txt")
        await d.until(lambda: bar.is_open)
        await d.pilot.press("y")  # too early to have been read
        await d.idle()
        assert bar.is_open and not (repo / "made.txt").exists()
        assert "touch made.txt" in d.screen() and "Needs approval" in d.lines()[0]
        await d.look_at_bar()
        await d.pilot.press("n")
        await d.idle()
        assert not bar.is_open and not (repo / "made.txt").exists()

        await d.send("!touch made.txt")
        await d.look_at_bar()
        await d.pilot.press("enter")  # only a y is a yes
        await d.pilot.pause(0.2)
        assert not (repo / "made.txt").exists()
        await d.pilot.press("y")
        await d.until(lambda: (repo / "made.txt").exists())
        await d.idle()
        assert d.app.composer.text == "" and not bar.is_open
        assert "Tool: shell (exit: 0" in d.screen()
        assert "Working" not in d.lines()[0]

    drive(steps)


def test_guiding_rejects_and_asks_what_instead(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        await d.send("!touch made.txt")
        await d.look_at_bar()
        await d.pilot.press("g")
        await d.idle()
        assert not (repo / "made.txt").exists()
        assert d.app.composer.has_focus and not d.app.engine.controller.state.pending_authorizations

    drive(steps)


def test_escape_leaves_an_approval_pending(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        await d.send("!touch made.txt")
        await d.look_at_bar()
        await d.pilot.press("escape")
        await d.pilot.pause(0.15)
        (aid,) = d.app.engine.controller.state.pending_authorizations
        assert f"/approve {aid}" in d.screen()
        await d.send(f"/approve {aid}")
        await d.until(lambda: (repo / "made.txt").exists())

    drive(steps)


def test_pasted_controls_do_not_run(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        d.app.composer.post_message(events.Paste("!touch pasted.txt"))
        await d.until(lambda: d.app.composer.text)
        await d.pilot.press("enter")
        await d.idle()
        assert not (repo / "pasted.txt").exists()
        assert not d.app.query_one(ApprovalBar).is_open

    drive(steps, ["That is a shell command."])


def test_pasted_execute_reviews_then_uses_the_existing_approval_bar(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        command = "/execute touch reviewed.txt"
        d.app.composer.post_message(events.Paste(command + "\n"))
        await d.until(lambda: d.app.composer.text)
        await d.pilot.press("enter")
        await d.idle()
        assert d.app.composer.text.strip() == command
        assert "Press Enter again" in d.screen()
        assert not d.app.query_one(ApprovalBar).is_open
        await d.pilot.press("enter")
        await d.look_at_bar()
        assert not (repo / "reviewed.txt").exists()
        await d.pilot.press("y")
        await d.until(lambda: (repo / "reviewed.txt").exists())
        await d.idle()
        await d.pilot.press("up", "enter")
        await d.idle()
        assert d.app.composer.text == command
        assert not d.app.query_one(ApprovalBar).is_open

    drive(steps)


def test_pasted_commands_support_edit_cancel_and_keep_decisions_typed(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        d.app.composer.post_message(events.Paste("/status"))
        await d.until(lambda: d.app.composer.text)
        await d.pilot.press("enter", "space", "a", "enter")
        await d.idle()
        assert d.app.composer.text == "/status a"
        await d.pilot.press("ctrl+c")
        await d.until(lambda: not d.app.composer.text)
        d.app.composer.post_message(events.Paste("/approve auth_123"))
        await d.until(lambda: d.app.composer.text)
        await d.pilot.press("enter")
        await d.idle()
        assert "Type approval decisions directly" in d.screen()
        assert not d.app.composer.text

    drive(steps)


# Agents


def test_swarm_cards_follow_the_team(drive: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    """The events are the ones `team_orchestrator` emits; the engines behind them are left out."""
    gates = {name: threading.Event() for name in ("planned", "running", "risk", "review")}

    def dispatch(self: Any, binding: Any, *, engine: str, policy: str, on_event: Any, **_work: Any) -> dict[str, Any]:
        assert policy == "team"

        def say(kind: str, **payload: Any) -> None:
            on_event({"event_type": kind, "producer": "horus.team", "payload": payload})

        code = {"engine": "goose", "model": "beta:1", "files": ["app.py"]}
        test = {"engine": "opencode", "model": "beta:1", "files": ["tests/test_app.py"]}
        say("team.planned", planner="aider", reviewer="vibe", parts=[{"id": "p1", **code}, {"id": "p2", **test}])
        gates["planned"].wait(10)
        say("team.part.updated", part_id="p1", status="RUNNING", **code)
        say("team.part.updated", part_id="p2", status="RUNNING", **test)
        gates["running"].wait(10)
        say("team.part.updated", part_id="p2", status="FAILED", error="scoped test failed", **test)
        gates["risk"].wait(10)
        say("team.part.updated", part_id="p1", status="INTEGRATED", wall_s=1.5, **code)
        say("team.part.updated", part_id="p2", status="INTEGRATED", wall_s=2.5, **test)
        gates["review"].wait(10)
        say("team.review.completed", verdict="approved", reviewer="vibe", summary="No findings.")
        return {"outcome": "INDEPENDENT_VERIFICATION_PENDING", "accepted": False, "changed_files": ["app.py"]}

    monkeypatch.setattr(HorusRuntimeController, "_dispatch_assignment", dispatch)

    async def steps(d: Desk) -> None:
        d.app._set_mode("swarm")
        await d.until(lambda: d.app.mode == "swarm")
        await d.send("Fix VALUE in app.py and add a test")
        await d.until(lambda: "[ARCHITECT]" in d.screen())
        text = d.screen()
        assert "[CODER]" in text and "[TESTGEN]" in text and "[AUDITOR]" in text and "[✓ Completed]" in text
        gates["planned"].set()
        await d.until(lambda: "AGENTS: 2 active" in d.lines()[-1])
        spinner = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
        assert any(ch in d.screen() for ch in spinner) and "Swarm working..." in d.screen()
        gates["running"].set()
        await d.until(lambda: "Risk Found" in d.screen())
        assert "scoped test failed" in d.screen()
        gates["risk"].set()
        await d.until(lambda: d.app.transcript.last_agents.find("reviewer").state == tr.RUNNING)
        gates["review"].set()
        await d.idle()
        text = d.screen()
        assert "SYNTHESIS" in text and "no independent test has confirmed it" in text
        assert "Idle" in d.lines()[-1]
        assert "Tier-1 Verified" not in text
        assert d.app.query(AgentsView)

    drive(steps, size=(140, 45))
    for gate in gates.values():
        gate.set()


# Drawer, help, looks


def test_inspector_shows_what_is_there(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        (repo / "app.py").write_text("VALUE = 3\n")
        await d.pilot.press("ctrl+b")
        await d.until(lambda: d.app._adb is not None and d.app._git is not None)
        await d.pilot.pause(0.15)
        text = d.screen()
        for word in ("FILES", "app.py", "AGENTS", "NODE ALPHA", "no phone paired", "RECEIPTS", "No verification receipts yet."):
            assert word in text
        await d.pilot.resize_terminal(70, 30)
        await d.pilot.pause(0.15)
        assert d.app.query_one(Inspector).region.width == 70  # a phone has no room for both
        await d.pilot.press("ctrl+b")
        await d.pilot.pause(0.15)
        assert not d.app.query_one(Inspector).has_class("open")
        assert d.app.query_one(HorusStreamCanvas).region.width == 70

    drive(steps)


def test_question_mark_lists_the_keys(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.pilot.press("question_mark")
        assert isinstance(d.app.screen, HelpCard)
        for key in ("Ctrl+P", "Ctrl+B", "Ctrl+O", "Shift+Tab", "Esc"):
            assert key in d.screen()
        await d.pilot.press("escape")
        await d.type("why?")  # in a sentence it is just a question mark
        assert d.app.composer.text == "why?" and not d.app.carded

    drive(steps, size=(80, 24))


def test_ascii_uses_nothing_else(drive: Any) -> None:
    async def steps(d: Desk) -> None:
        await d.send("Set VALUE to 2 in app.py")
        await d.idle()
        await d.pilot.press("ctrl+b")
        await d.pilot.pause(0.15)
        for card in ("ctrl+p", "f12"):
            text = d.screen()
            assert text.isascii(), sorted({ch for ch in text if not ch.isascii()})
            await d.pilot.press(card)
            await d.pilot.pause(0.15)

    drive(steps, [{"thinking": "Look."}, READ_APP], [WRITE_APP], ["Done."], color="none", unicode_ok=False, size=(110, 40))


def test_an_open_session_comes_back(drive: Any, repo: Path, tmp_path: Path) -> None:
    async def first(d: Desk) -> None:
        await d.send("What does app.py hold?")
        await d.idle()

    async def second(d: Desk) -> None:
        assert [b.text for b in d.blocks(tr.Said)] == ["What does app.py hold?"]
        assert "One value." in d.screen()
        await d.pilot.press("up")
        assert d.app.composer.text == "What does app.py hold?"

    drive(first, ["One value."], ["One value."])
    drive(second, resume_last=True)


def test_files_changed_between_sessions_are_pointed_out(drive: Any, repo: Path) -> None:
    async def first(d: Desk) -> None:
        await d.send("What does app.py hold?")
        await d.idle()

    async def second(d: Desk) -> None:
        assert ["/checkpoint" in n.text for n in d.blocks(tr.Notice)] == [True]
        assert "files changed" in d.lines()[0]
        await d.send("/checkpoint")
        await d.idle()
        assert "files changed" not in d.lines()[0]

    drive(first, ["One value."])
    (repo / "app.py").write_text("VALUE = 9\n")
    drive(second, resume_last=True)


def test_verifying_reports_only_what_was_shown(drive: Any, repo: Path) -> None:
    async def steps(d: Desk) -> None:
        await d.pilot.press("ctrl+b")
        await d.send("/verify")
        await d.idle()
        assert "Own checks passed" in d.lines()[0]  # without an OS sandbox it is not an independent check
        assert "QCA: unverified" in d.lines()[-1] and "✓ vrcpt_" in d.screen()
        (repo / "tests" / "test_app.py").write_text("def test_value():\n    assert False\n")
        await d.send("/verify")
        await d.idle()
        assert "Failed" in d.lines()[0] and "✖ vrcpt_" in d.screen() and "test_failed" in d.screen()

    drive(steps)


def test_a_controller_that_cannot_open_ends_the_app() -> None:
    def broken() -> HorusRuntimeController:
        raise RuntimeError("no database")

    async def main() -> HorusWorkspaceApp:
        app = HorusWorkspaceApp(broken, RenderProfile(True, "none", True, False, 80, 24))
        async with app.run_test(size=(80, 24)) as pilot:
            end = time.monotonic() + 10
            while app.failure is None and time.monotonic() < end:
                await pilot.pause(0.02)
        return app

    app = asyncio.run(main())
    assert str(app.failure) == "no database"
    assert app.engine.close() == {}
