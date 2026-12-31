# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The HORUS workspace: one full-screen view of a session on the existing runtime controller.

It adds no way of its own to change files. Every message, command and approval goes through the same
controller methods as in the inline console, on the engine thread.
"""

from __future__ import annotations

import asyncio
import contextlib
import re
import shutil
import signal
import subprocess
import time
from concurrent.futures import Future
from dataclasses import replace
from pathlib import Path
from typing import Any, Callable, ClassVar, Iterable, Sequence

from rich.text import Text
from textual import events, on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal
from textual.filter import LineFilter, Monochrome, NoColor
from textual.screen import ModalScreen
from textual.widgets import TextArea

from horus.protocol.events import ProtocolEvent
from horus.tui.commands.registry import (
    COMMAND_SPECS,
    CommandResult,
    command_arguments,
    execute_slash_command,
    list_command_names,
)
from horus.tui.input.completion import complete_at_reference, complete_slash_command, rank
from horus.tui.input.composer import control_input_refusal, normalize_control_line, split_pasted_batch
from horus.tui.rendering.theme import RenderProfile, _appearance_settings
from horus.tui.runtime import INTERACTION_MODES, HorusRuntimeController
from horus.tui.workspace import transcript as tr
from horus.tui.workspace.engine import Failed, News, Opened, Snapshot, Stopped, WorkspaceEngine, answer_request, ask, catalogue
from horus.tui.workspace.look import Look, read_memory, seconds, textual_theme
from horus.tui.workspace.panels import HelpCard, Inspector, Palette, palette_choices
from horus.tui.workspace.prompt import ApprovalBar, Choice, ChoiceList, HorusComposer, HorusPromptBox
from horus.tui.workspace.stream import Disclosure, HorusFooterBar, HorusHeaderWidget, HorusStreamCanvas, Welcome
from horus.tui.workspace_context import git_facts

TICK_S = 0.05
REDRAW_S = 0.1  # spinners and clocks
STOP_AGAIN_S = 0.25
NARROW = 100  # below this the inspector takes the whole width
APPROVAL_GUARD_S = 0.5  # a key pressed as the bar appears was meant for something else

_SPECS = {s.name: s for s in COMMAND_SPECS}
# Commands whose argument is worth picking from a list, although they also run without one.
_PICKS = frozenset({"/model", "/engine", "/repo", "/mode", "/provider", "/route", "/theme", "/resume"})
# What a bare `/` offers first.
_FIRST = ("/model", "/engine", "/repo", "/mode", "/agents", "/diff", "/checkpoint", "/verify", "/skills", "/mcp",
          "/compact", "/clear", "/help")


class HorusWorkspaceApp(App[None]):
    TITLE = "HORUS"
    ENABLE_COMMAND_PALETTE = False
    AUTO_FOCUS = "HorusComposer"
    CSS = """
    #body { height: 1fr; }
    #menu { display: none; margin: 0 2; background: $panel; padding: 0 1; }
    #menu.open { display: block; }
    Screen.narrow Inspector.open { width: 100%; border-left: none; }
    Screen.narrow.inspecting HorusStreamCanvas { display: none; }
    """
    BINDINGS: ClassVar[list[Any]] = [
        Binding("ctrl+p", "palette", "Command Palette", priority=True),
        Binding("ctrl+b", "toggle_inspector", "Inspector", priority=True),
        Binding("f2", "view_chat", "Chat", show=False, priority=True),
        Binding("f3", "view_section('system')", "System", show=False, priority=True),
        Binding("f4", "view_section('crew')", "Workforce", show=False, priority=True),
        Binding("f5", "view_section('receipts')", "Evidence", show=False, priority=True),
        Binding("f6", "approve_proposal_f6", "Approve Proposal", show=False, priority=True),
        Binding("f7", "view_section('missions')", "Missions", show=False, priority=True),
        Binding("f8", "view_section('research')", "Research", show=False, priority=True),
        Binding("ctrl+o", "toggle_details", "Toggle Thoughts/Tools", priority=True),
        Binding("shift+tab", "cycle_mode", "Cycle Mode", priority=True),
        Binding("ctrl+c", "stop_or_clear", "Interrupt", priority=True),
        Binding("ctrl+q", "leave", "Leave", priority=True),
        Binding("ctrl+r", "search_history", "Earlier messages", priority=True),
        Binding("pageup", "scroll(-1)", "Scroll up", priority=True),
        Binding("pagedown", "scroll(1)", "Scroll down", priority=True),
        Binding("ctrl+up", "select(-1)", "Previous block", priority=True),
        Binding("ctrl+down", "select(1)", "Next block", priority=True),
        Binding("escape", "stop", "Interrupt"),
        Binding("end", "newest", "Newest"),
    ]

    def __init__(self, factory: Callable[[], HorusRuntimeController], profile: RenderProfile) -> None:
        self.look = Look.of(profile)
        self._profile = profile
        super().__init__()
        self.engine = WorkspaceEngine(factory)
        self.transcript = tr.Transcript()
        self.snap = Snapshot()
        self.show_details = False
        self.mode = "agent"
        self.turns = 0
        self.failure: BaseException | None = None
        self.work: Future[Any] | None = None  # what the operator is waiting for
        self._doing = ""
        self._since = 0.0
        self._stopping = False
        self._stopped_at = 0.0
        self._mode_wanted = ""
        self._hint = ""
        self._hint_until = 0.0
        self._drawn_at = 0.0
        self._last_details: bool | None = None
        self._bar_since = 0.0
        self._arguments: dict[str, list[str]] = {}
        self._found: dict[str, list[str]] = {}
        self._git: dict[str, Any] | None = None
        self._adb: bool | None = None
        self._joined = False
        self._batch_queue: list[tuple[str, str, str]] = []

    @staticmethod
    def now() -> float:
        return time.monotonic()

    # Look

    def get_theme_variable_defaults(self) -> dict[str, str]:
        return dict(textual_theme(self.look).variables)

    def get_line_filters(self) -> Sequence[LineFilter]:
        if self.look.colour:
            return super().get_line_filters()
        # Textual would show greys; `NO_COLOR` asks for the terminal's own two colours.
        return [*(f for f in super().get_line_filters() if not isinstance(f, (Monochrome, NoColor))), NoColor()]

    def restyle(self) -> None:
        """Take over the theme, accent and plain-text settings as they are now."""
        theme, accent, plain = _appearance_settings()
        self.look = Look.of(replace(self._profile, theme=theme, accent=accent,
                                    unicode_ok=self._profile.unicode_ok and not plain,
                                    color_mode="none" if plain else self._profile.color_mode))
        self._apply_look()

    def _apply_look(self) -> None:
        self.no_color = not self.look.colour
        self.register_theme(textual_theme(self.look))
        if self.theme == "horus-workspace":
            self.refresh_css()
        self.theme = "horus-workspace"
        for kind in (HorusStreamCanvas, HorusPromptBox, ApprovalBar, Inspector):
            for widget in self.screen.query(kind):
                widget.set_class(not self.look.unicode, "ascii")
        self.query_one(HorusStreamCanvas).redraw_all()
        self.screen.refresh(layout=True)
        self._welcome()

    # Screen

    def compose(self) -> ComposeResult:
        yield HorusHeaderWidget()
        with Horizontal(id="body"):
            yield HorusStreamCanvas(self.transcript)
            yield Inspector()
        yield ApprovalBar()
        yield ChoiceList(id="menu")
        yield HorusPromptBox()
        yield HorusFooterBar()

    def on_mount(self) -> None:
        self._apply_look()
        self.screen.set_class(self.size.width < NARROW, "narrow")
        self.engine.start()
        self.set_interval(TICK_S, self._tick)
        self.set_interval(2.0, self._measure)
        self.set_interval(1.0, self.engine.poll)
        self._measure()
        loop = asyncio.get_running_loop()
        for name in ("SIGTERM", "SIGHUP"):  # a `kill` or a closed terminal: leave in order, session saved
            with contextlib.suppress(AttributeError, NotImplementedError, RuntimeError, ValueError):
                loop.add_signal_handler(getattr(signal, name), self.exit)

    def on_resize(self, event: events.Resize) -> None:
        self.screen_stack[0].set_class(event.size.width < NARROW, "narrow")
        self._welcome()

    def _main(self, kind: Any) -> Any:
        """A widget of the workspace itself, also while a card lies over it."""
        return self.screen_stack[0].query_one(kind)

    @property
    def composer(self) -> HorusComposer:
        return self._main(HorusComposer)  # type: ignore[no-any-return]

    @property
    def carded(self) -> bool:
        return isinstance(self.screen, ModalScreen)

    def _measure(self) -> None:
        if self.is_running:
            memory = read_memory()
            # As exact as it is shown, so that the header is drawn again only when it reads differently.
            self._main(HorusHeaderWidget).memory = (round(memory[0], 1), round(memory[1])) if memory else None

    def _welcome(self) -> None:
        look = self.look
        text = Text.assemble((f"{look.glyph('brand')} HORUS ", f"bold {look.gold}"))
        text.append(look.plain("· Autonomous Engineering Workforce · Powered by dna::}{::lang\n"), style=look.muted)
        if self.snap.chat_only:
            text.append("No project attached. You can chat, or attach one with /repo <path>.\n", style=look.fg)
        else:
            text.append("Ask about this project or describe a change.\n", style=look.fg)
        wide = self.size.width >= 88
        line3 = (
            "Educated by THOTH · Qualified by Evidence · Agile Defense Systems LLC · CAGE 9HUP5"
            if wide
            else "THOTH · Qualified by Evidence · Agile Defense · CAGE 9HUP5"
        )
        text.append(look.plain(line3), style=look.muted)
        self._main(Welcome).update(text)

    def hint(self, text: str, for_s: float = 5.0) -> None:
        """A line on the composer's frame that goes away by itself."""
        self._hint, self._hint_until = text, self.now() + for_s

    async def _tick(self) -> None:
        try:
            await self._catch_up()
        except Exception:
            if self.is_running:
                raise  # else the screen was being taken down meanwhile

    async def _catch_up(self) -> None:
        now, news = self.now(), False
        for _ in range(500):  # leave time to draw when an engine talks a lot
            if self.engine.news.empty():
                break
            news = True
            self._take(self.engine.news.get_nowait(), now)
        if self._stopping and self.work is not None and now - self._stopped_at >= STOP_AGAIN_S:
            self._stopped_at = now
            self.engine.stop(self.work)  # the work may only now have reached a point that can stop
        if news or now - self._drawn_at >= REDRAW_S:
            self._drawn_at = now
            await self._draw(now)

    async def _draw(self, now: float) -> None:
        await self._main(HorusStreamCanvas).sync(now)
        crew = self.transcript.agents
        doing = ""
        if self.work is not None:
            doing = "Swarm working..." if crew is not None and len(crew.agents) > 1 else self._doing
        if self._hint and now > self._hint_until:
            self._hint = ""
        self._main(HorusPromptBox).show(mode=self._mode_wanted or self.mode, doing=doing, spent=seconds(now - self._since),
                                        now=now, stopping=self._stopping, hint=self._hint)
        footer = self._main(HorusFooterBar)
        footer.agents = crew.running if crew is not None else 0
        footer.busy = self.work is not None

    # News from the engine thread

    def _take(self, news: News, now: float) -> None:
        if news.kind == "event":
            self._event(news.value, now, remote=news.remote)
        elif news.kind == "snapshot":
            self._snapshot(news.value)
        elif news.kind == "ready":
            self._opened(news.value)
        elif news.kind == "failed":
            self.failure = news.value
            self.exit()
        elif news.kind == "done":
            self._done(news.job, news.value, now)

    def _event(self, ev: ProtocolEvent, now: float, *, remote: bool) -> None:
        self.transcript.apply(ev, now, remote=remote)
        bar = self._main(ApprovalBar)
        if ev.event_type == "auth.requested" and not remote:
            self._ask_about_command(ev.payload, now)
        elif ev.event_type == "auth.decided" and bar.ref == str(ev.payload.get("authorization_id") or ""):
            self._close_bar()

    def _snapshot(self, snap: Snapshot) -> None:
        was, self.snap = self.snap, snap
        self.mode = snap.interaction
        self._main(HorusHeaderWidget).snapshot = snap
        self._main(HorusFooterBar).snapshot = snap
        if snap.details_expanded != self._last_details:
            self._last_details = snap.details_expanded
            if snap.details_expanded != self.show_details:
                self._set_details(snap.details_expanded)
        if (was.chat_only, was.repo) != (snap.chat_only, snap.repo):
            self._git = None
            self._welcome()
        self._show_inspector()

    def _opened(self, opened: Opened) -> None:
        self.transcript.clear()
        self.transcript.recap(list(opened.scrollback))
        if opened.reconcile_required:
            self.transcript.reconcile(opened.scan_incomplete)
        self.composer.sent = list(opened.history)
        self._arguments.clear()
        self._close_bar()
        self._main(HorusStreamCanvas).anchor()
        if not self._joined:
            self._joined = True
            self.engine.submit("link", _join_phones)

    def _done(self, job: str, result: Any, now: float) -> None:
        if job == "arguments":
            if isinstance(result, tuple):
                self._arguments[result[0]] = result[1]
                self._update_menu()
            return
        if job == "catalogue":
            if isinstance(result, dict):
                self._found = result
                if isinstance(self.screen, Palette):
                    self.screen.offer(palette_choices(result, self.look, chat_only=self.snap.chat_only))
            return
        if job == "link":
            if isinstance(result, str) and result:
                self.hint(result, 10)
            return
        if job == "mode":
            self._mode_wanted = ""
            if isinstance(result, dict) and not result.get("ok"):
                self.hint(str(result.get("message") or result.get("error") or "The mode did not change."))
            return
        if job == "proposal_f6":
            self.work, self._stopping = None, False
            if isinstance(result, dict) and result.get("ok"):
                done = [r for r in result.get("results", []) if r.get("status") == "executed"]
                handed = [r for r in result.get("results", []) if r.get("status") == "handed_off"]
                msg = self.look.plain(
                    f"[Approved once · rev {result['grant']['revision']} · digest {result['grant']['digest'][:16]} "
                    f"· executed {len(done)} · handed to their own gate {len(handed)} · receipt {result['receipt_sha256'][:16]}]"
                )
                self.transcript.add(tr.Output(text=msg, ok=True))
            else:
                reason = result.get("reason", "no_challenge") if isinstance(result, dict) else "error"
                self._say("warning", f"[Not approved: {reason}. Nothing was executed.]")
            return
        self.work, self._stopping = None, False
        self.transcript.settle(now, tr.STOPPED if isinstance(result, Stopped) else "ERROR")
        if isinstance(result, Failed):
            self._say("danger", result.message)
        elif isinstance(result, Stopped):
            self._say("warning", "Stopped." + (" The changes so far are below." if result.files else ""))
            self._offer_patch(list(result.files), result.diff)
        elif isinstance(result, CommandResult):
            self._command_result(result)
        elif job == "ask":
            self._answered(result)
        elif job == "shell" and not result.get("requires_authorization") and "returncode" not in result:
            self._say("danger", str(result.get("output") or "The command did not run."))
        if self._main(Inspector).has_class("open"):
            self._look_around()
        if self.work is None and self._batch_queue:
            next_mode, next_text, next_prov = self._batch_queue.pop(0)
            self._dispatch_turn(next_text, next_mode, next_prov)

    def _answered(self, res: dict[str, Any]) -> None:
        if not res.get("ok"):
            error = str(res.get("error") or "No answer.")
            shown = [b.text for b in self.transcript.blocks if isinstance(b, tr.Notice)][-3:]
            crew = self.transcript.agents
            if not any(error in text for text in shown) and not (crew is not None and crew.gate_text == error):
                self._say("danger", f"[{res.get('code') or 'ERROR'}] {error}")
        self._offer_patch([str(f) for f in res.get("changed_files") or []], str(res.get("diff") or ""))

    def _command_result(self, res: CommandResult) -> None:
        if res.data.get("appearance_changed"):
            self.restyle()
        if res.command == "/diff" and res.data.get("diff"):
            diff = str(res.data["diff"])
            self._reveal(self.transcript.add(tr.Patch(files=_files_in(diff), diff=diff)))
        elif not (res.command == "/approve" and "returncode" in res.data) and res.text:  # else: its tool block says it
            self.transcript.add(tr.Output(text=res.text, ok=res.ok))
        if res.should_exit:
            self.exit()

    def _say(self, kind: str, text: str) -> None:
        self.transcript.add(tr.Notice(kind=kind, text=text))

    # Work

    def _begin(self, job: str, doing: str, run: Callable[[HorusRuntimeController], Any]) -> None:
        self.work = self.engine.submit(job, run)
        self._doing, self._since, self._stopping = doing, self.now(), False
        self._main(HorusStreamCanvas).anchor()

    def run_command(self, line: str, *, provenance: str = "typed") -> None:
        name = line.split()[0].lower()
        if name in ("/exit", "/quit"):
            self.action_leave()
            return
        if self._waiting():
            return
        self.transcript.add(tr.Said(text=line))
        profile = self.look.profile_for(max(40, self._main(HorusStreamCanvas).size.width - 6))
        self._begin("command", f"{name} is running", lambda c: execute_slash_command(line, c, profile, transport_provenance=provenance))

    def _waiting(self) -> bool:
        if self.work is None:
            return False
        self.hint("HORUS is still working. Esc stops it. Your draft is kept.")
        return True

    def _dispatch_turn(self, text: str, mode: str, provenance: str) -> None:
        norm = normalize_control_line(text) if "\n" not in text else text
        eff_mode = {"/": "slash", "!": "shell"}.get(norm[:1], mode) if "\n" not in norm else mode
        refusal = control_input_refusal(norm, eff_mode, provenance)
        if refusal:
            self._say("danger", refusal)
            return
        if self._main(ApprovalBar).subject == "patch":  # going on means keeping the changes
            self._close_bar()
        if eff_mode == "slash":
            self.run_command(norm, provenance=provenance)
        elif eff_mode == "shell":
            self._begin("shell", "Command is running", lambda c: c.execute_governed_shell(norm[1:]))
        else:
            self.transcript.add(tr.Said(text=norm))
            self._begin("ask", "Working", ask(norm))

    @on(HorusComposer.Submitted)
    def _send(self, message: HorusComposer.Submitted) -> None:
        text, composer = message.text, self.composer
        leaving = message.mode == "slash" and message.provenance == "typed" and text.lower() in ("/exit", "/quit")
        if not leaving and self._waiting():
            return
        composer.reset()
        self._close_menu()
        if message.provenance != "typed" and "\n" in text:
            batch = split_pasted_batch(text)
            if len(batch) > 1 and any(m in ("slash", "shell") for m, _ in batch):
                composer.sent.append(text)
                self.turns += 1
                self._batch_queue = [(m, t, message.provenance) for m, t in batch[1:]]
                self._dispatch_turn(batch[0][1], batch[0][0], message.provenance)
                return
        norm_single = normalize_control_line(text) if "\n" not in text else text
        eff_mode = {"/": "slash", "!": "shell"}.get(norm_single[:1], message.mode) if "\n" not in norm_single else message.mode
        refusal = control_input_refusal(norm_single, eff_mode, message.provenance)
        if refusal:
            self._say("danger", refusal)
            return
        composer.sent.append(text)
        self.turns += 1
        self._dispatch_turn(norm_single, eff_mode, message.provenance)

    @on(HorusComposer.Asked)
    def _asked(self, message: HorusComposer.Asked) -> None:
        what, menu = message.what, self._main(ChoiceList)
        if what in ("up", "down"):
            menu.move(-1 if what == "up" else 1)
        elif what == "accept":
            self._accept(menu.picked)
        elif what == "close":
            self._close_menu()
        elif what == "leave":
            self.action_leave()
        elif what == "help":
            self.push_screen(HelpCard())
        elif what == "attend":
            bar = self._main(ApprovalBar)
            if bar.is_open:
                bar.focus()
            else:
                self.action_select(1)

    # Menus for / and @

    @on(TextArea.Changed)
    @on(TextArea.SelectionChanged)
    def _composing(self) -> None:
        self._update_menu()

    def _update_menu(self) -> None:
        composer = self.composer
        before, first_line = composer.before_cursor, composer.cursor_location[0] == 0
        if composer.mode == "slash" and first_line and before:
            command, space, typed = before.partition(" ")
            if not space:
                names = [n for n in _FIRST] + [n for n in list_command_names() if n not in _FIRST]
                found = names if before == "/" else complete_slash_command(before, names, limit=20)
                self._open_menu([Choice(n, n, _SPECS[n].summary) for n in found])
                return
            if command in _SPECS:
                self._offer_arguments(command, typed)
                return
        reference = re.search(r"(?:^|\s)(@\S*)$", before)
        if reference and composer.mode == "prompt" and not self.snap.chat_only and self.snap.repo:
            self._find_references(reference.group(1), self.snap.repo)
            return
        self._close_menu()

    def _offer_arguments(self, command: str, typed: str) -> None:
        if command == "/repo" and typed[:1] in ("/", "~", "."):
            found = _folders(typed)
        elif command in self._arguments:
            found = rank(typed, self._arguments[command], limit=20)
        else:
            self._close_menu()
            if self.work is None:
                self._arguments[command] = []  # asked for once per opening
                self.engine.submit("arguments", lambda c: (command, command_arguments(command, c)))
            return
        # With nothing typed no row is chosen, so Enter runs the command as it stands.
        self._open_menu([Choice(f"{command} {a}", a) for a in found], index=0 if typed else -1)

    @work(exclusive=True, group="references")
    async def _find_references(self, token: str, repo: str) -> None:
        await asyncio.sleep(0.05)  # do not search for every key of a fast typist
        found = await asyncio.to_thread(_references, token, repo)
        if self.composer.before_cursor.endswith(token):
            self._open_menu([Choice(f"@{f.removeprefix('@')}", f.removeprefix("@")) for f in found])

    def _open_menu(self, choices: Sequence[Choice], *, index: int = 0) -> None:
        if not choices:
            self._close_menu()
            return
        menu = self._main(ChoiceList)
        menu.show(choices, index=index)
        menu.add_class("open")
        self.composer.menu_open = True

    def _close_menu(self) -> None:
        self._main(ChoiceList).remove_class("open")
        self.composer.menu_open = False
        if not self.composer.text:
            self._arguments.clear()

    @on(ChoiceList.Picked, "#menu")
    def _clicked(self, message: ChoiceList.Picked) -> None:
        message.stop()
        self.composer.focus()
        self._accept(message.choice)

    def _accept(self, choice: Choice | None) -> None:
        composer = self.composer
        self._close_menu()
        if choice is None:
            composer.submit()
        elif choice.value.startswith("@"):
            composer.replace_word(len(composer.before_cursor) - composer.before_cursor.rindex("@"), choice.value + " ")
        elif " " in choice.value:
            composer.fill(choice.value)
            if choice.value.endswith("/"):  # a folder: go on into it
                return
            self._close_menu()
            composer.submit()
        elif choice.value in _PICKS or _SPECS[choice.value].arg_schema.startswith("<"):
            composer.fill(choice.value + " ")
        else:
            composer.fill(choice.value)
            composer.submit()

    # Decisions

    def _ask_about_command(self, request: dict[str, Any], now: float) -> None:
        look = self.look
        question = Text.assemble(("Run this command?  ", f"bold {look.amber}"))
        question.append(str(request.get("requested_action") or "").removeprefix("!"), style=f"bold {look.fg}")
        question.append(f"\n{request.get('expected_side_effects') or ''} {look.glyph('dot')} "
                        f"{str(request.get('risk_classification') or '').lower()} risk", style=look.muted)
        self._main(ApprovalBar).ask("command", str(request.get("authorization_id") or ""), question)
        self._bar_since = now
        if not self.composer.text and not self.carded:
            self._main(ApprovalBar).focus()

    def _offer_patch(self, files: list[str], diff: str) -> None:
        if not files:
            return
        self.transcript.add(tr.Patch(files=files, diff=diff))
        look = self.look
        verified = self.snap.acceptance == "VERIFIED_SUCCESS"
        if self.mode == "swarm":
            question = Text.assemble(("Approve patch? [Y/n] or provide guidance to swarm...  ", f"bold {look.amber}"))
            question.append(
                f"{len(files)} file{'s' * (len(files) != 1)} changed"
                + (" (independently verified)." if verified else " (not yet independently verified)."),
                style=look.fg,
            )
        else:
            question = Text.assemble((f"Keep the changes to {len(files)} file{'s' * (len(files) != 1)}?  ", f"bold {look.amber}"))
            question.append("Written" + (" and independently verified." if verified else
                                         ", not independently verified (/verify)."), style=look.fg)
            question.append(" Reject undoes them. Tab to answer, or keep typing.", style=look.muted)
        self._main(ApprovalBar).ask("patch", "", question)
        self._bar_since = self.now()

    def _close_bar(self) -> None:
        bar = self._main(ApprovalBar)
        focused = bar.has_focus
        bar.dismiss()
        if focused:
            self.composer.focus()

    @on(ApprovalBar.Answered)
    def _decided(self, message: ApprovalBar.Answered) -> None:
        if self.now() - self._bar_since < APPROVAL_GUARD_S:
            return
        answer, command, aid = message.answer, message.subject == "command", message.ref
        if answer == "diff":
            if command:
                self.run_command("/diff")
            else:
                self._reveal(next((b for b in reversed(self.transcript.blocks) if isinstance(b, tr.Patch)), None))
            return
        if answer != "later" and (command or answer == "reject") and self._waiting():
            return
        self._close_bar()
        if answer == "later":
            if command:
                self.hint(f"Still waiting: /approve {aid} or /deny {aid}", 10)
        elif answer == "guide":
            if command:
                self._begin("command", "Rejecting", answer_request(aid, approve=False))
            self.composer.focus()
            self.hint("Say what HORUS should do instead.", 10)
        elif command:
            self._begin("command", "Command is running" if answer == "approve" else "Rejecting",
                        answer_request(aid, approve=answer == "approve"))
        elif answer == "reject":
            self.run_command("/undo")
        else:
            self.hint("Kept.")

    def _reveal(self, block: tr.Block | None) -> None:
        """Open a block and scroll to it, once it is on the screen."""
        async def show() -> None:
            canvas = self._main(HorusStreamCanvas)
            await canvas.sync(self.now())
            view = canvas.view_of(block) if block is not None else None
            if isinstance(view, Disclosure):
                view.chosen = view.expanded = True
                self.call_after_refresh(canvas.scroll_to_widget, view, top=True, animate=False)

        self.call_later(show)

    # Keys

    def action_palette(self) -> None:
        if self.carded:
            return
        self.push_screen(Palette(palette_choices(self._found, self.look, chat_only=self.snap.chat_only)), self._from_palette)
        if self.work is None:
            self.engine.submit("catalogue", catalogue)

    def _from_palette(self, value: str | None) -> None:
        kind, _, rest = (value or "").partition(":")
        if kind == "run":
            self.run_command(rest)
        elif kind == "fill":
            self.composer.fill(rest)
            self.composer.focus()
        elif kind == "mode":
            self._set_mode(rest)
        elif kind == "do":
            self.call_later(self.run_action, rest)

    def action_search_history(self) -> None:
        if self.carded or not self.composer.sent:
            return
        recent = list(dict.fromkeys(reversed(self.composer.sent)))[:200]
        self.push_screen(Palette([Choice(f"fill:{t}", " ".join(t.split())[:200]) for t in recent], title="Earlier messages"),
                         self._from_palette)

    def action_cycle_mode(self) -> None:
        if self.carded:
            return
        here = self._mode_wanted or self.mode
        self._set_mode(INTERACTION_MODES[(INTERACTION_MODES.index(here) + 1) % len(INTERACTION_MODES)])

    def _set_mode(self, mode: str) -> None:
        if self.snap.chat_only:
            self.hint("Only chat works without a project. Attach one with /repo <path>.")
            return
        self._mode_wanted = mode  # shown at once; the runtime takes it over for the next message
        self.engine.submit("mode", lambda c: c.set_interaction(mode))

    def action_toggle_details(self) -> None:
        self._set_details(not self.show_details)

    def _set_details(self, expanded: bool) -> None:
        self.show_details = expanded
        self._main(HorusStreamCanvas).set_details(expanded)

    def action_toggle_inspector(self) -> None:
        inspector = self._main(Inspector)
        inspector.toggle_class("open")
        self.screen_stack[0].set_class(inspector.has_class("open"), "inspecting")
        if inspector.has_class("open"):
            self._show_inspector()
            self._look_around()

    def action_view_chat(self) -> None:
        if self.carded:
            return
        inspector = self._main(Inspector)
        if self.screen_stack[0].has_class("narrow") and inspector.has_class("open"):
            inspector.remove_class("open")
            self.screen_stack[0].remove_class("inspecting")
        self.composer.focus()

    def action_view_section(self, section: str) -> None:
        if self.carded:
            return
        inspector = self._main(Inspector)
        if not inspector.has_class("open"):
            inspector.add_class("open")
            self.screen_stack[0].set_class(True, "inspecting")
            self._show_inspector()
            self._look_around()
        else:
            self._show_inspector()
        inspector.focus_section(section)

    def action_approve_proposal_f6(self) -> None:
        if self.carded or self._waiting():
            return
        self._begin("proposal_f6", "Checking F6 proposal gate", lambda c: c.approve_proposal_gesture("terminal_key_f6"))

    def _show_inspector(self) -> None:
        inspector = self._main(Inspector)
        if inspector.has_class("open"):
            inspector.show(self.snap, self.transcript.last_agents, self._git, self._adb)

    @work(exclusive=True, group="inspector")
    async def _look_around(self) -> None:
        """Git and ADB take a moment, so they answer from another thread."""
        repo, chat_only = self.snap.repo, self.snap.chat_only
        if repo and not chat_only:
            self._git = await asyncio.to_thread(git_facts, repo)
        self._show_inspector()
        self._adb = await asyncio.to_thread(_phone_on_adb)
        self._show_inspector()

    def action_select(self, step: int) -> None:
        if not self.carded:
            self._main(HorusStreamCanvas).move_focus(step)

    def action_scroll(self, pages: int) -> None:
        if isinstance(self.screen, Palette):
            self.screen.query_one(ChoiceList).move(10 * pages)
            return
        inspector = self._main(Inspector)
        narrow = self.screen_stack[0].has_class("narrow")
        target = inspector if narrow and inspector.has_class("open") else self._main(HorusStreamCanvas)
        if pages < 0:
            target.scroll_page_up(animate=False)
        else:
            target.scroll_page_down(animate=False)

    def action_newest(self) -> None:
        self._main(HorusStreamCanvas).anchor()

    def action_stop(self) -> None:
        if self.work is not None:
            if not self._stopping:
                self._stopping, self._stopped_at = True, self.now()
                self.engine.stop(self.work)
        elif self.screen.has_class("narrow") and self._main(Inspector).has_class("open"):
            self.action_toggle_inspector()
        else:
            self.composer.focus()

    def action_stop_or_clear(self) -> None:
        if self.carded:
            self.screen.dismiss("")
            return
        chosen = self.screen.get_selected_text() or self.composer.selected_text
        if chosen:
            self.copy_to_clipboard(chosen)
            self.screen.clear_selection()
            self.hint("Copied.")
        elif self.work is not None:
            self.action_stop()
        elif self.composer.text:
            self.composer.reset()
            self.hint("Cleared. Ctrl+D or /exit leaves HORUS.")
        else:
            self.hint("Ctrl+D or /exit leaves HORUS.")

    def action_leave(self) -> None:
        self.engine.stop(self.work)
        self.exit()

    async def action_quit(self) -> None:
        self.action_leave()

    def on_key(self, event: events.Key) -> None:
        """Typing goes to the composer, wherever the focus is."""
        if self.carded or not event.is_printable or event.character is None or self.composer.has_focus:
            return
        if event.key in self.screen.active_bindings:  # an answer in the approval bar, or opening a block
            return
        event.stop()
        self.composer.focus()
        self.composer.insert(event.character)


# Helpers


def _join_phones(c: HorusRuntimeController) -> str:
    """A paired phone can join whenever HORUS is open, as in the inline console."""
    from horus.link import devices

    return c.start_link() if devices() else ""


def _references(token: str, repo: str) -> list[str]:
    from horus.configuration.settings import load_settings

    if not load_settings().get("appearance.file_autocomplete"):
        return []
    return complete_at_reference(token, repo, limit=20)


def _phone_on_adb() -> bool:
    adb = shutil.which("adb")
    if adb is None:
        return False
    try:
        listed = subprocess.run([adb, "devices"], capture_output=True, text=True, timeout=3, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    return any("\tdevice" in line for line in listed.splitlines()[1:])


def _folders(typed: str, *, limit: int = 20) -> list[str]:
    """Folders that `typed` could become, written the way it was typed."""
    head, slash, tail = typed.rpartition("/")
    base = Path((head + slash) or typed).expanduser()
    if not slash:
        return ["~/"] if typed == "~" else ["./", "../"]
    try:
        names = sorted(p.name for p in base.iterdir() if p.is_dir() and p.name.startswith(tail)
                       and (tail.startswith(".") or not p.name.startswith(".")))
    except OSError:
        return []
    return [f"{head}{slash}{name}" for name in names[:limit]]


def _files_in(diff: str) -> list[str]:
    found: Iterable[str] = (line[6:] for line in diff.splitlines() if line.startswith(("+++ b/", "--- a/")))
    return list(dict.fromkeys(found))
