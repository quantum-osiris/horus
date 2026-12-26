# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The command palette, the help card and the inspector drawer."""

from __future__ import annotations

from typing import Any, ClassVar, Sequence

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from horus.tui.commands.registry import COMMAND_SPECS
from horus.tui.input.completion import rank
from horus.tui.workspace import transcript as tr
from horus.tui.workspace.engine import Snapshot
from horus.tui.workspace.look import MODE_LABELS, Look
from horus.tui.workspace.prompt import Choice, ChoiceList
from horus.tui.workspace.stream import look_of

KEYS: tuple[tuple[str, str], ...] = (
    ("Enter", "send"),
    ("Shift+Enter, Alt+Enter, Ctrl+J", "new line"),
    ("Shift+Tab", "next mode: chat, plan, agent, swarm"),
    ("/  @  !", "commands, files and symbols, shell command"),
    ("Up, Down", "earlier messages (Ctrl+R searches them)"),
    ("Ctrl+P", "command palette: models, engines, projects, checks"),
    ("Ctrl+B", "inspector: files, agents, Node Alpha, receipts"),
    ("Ctrl+O", "open or close all thoughts and tools"),
    ("Ctrl+Up, Ctrl+Down", "select a thought or tool; Enter opens it"),
    ("PageUp, PageDown", "scroll; End goes back to the newest line"),
    ("Esc, Ctrl+C", "stop the work that is running"),
    ("Drag, then Ctrl+C", "copy text (or Shift+drag, by the terminal)"),
    ("Ctrl+D, Ctrl+Q, /exit", "leave; the session is saved"),
)


class _Card(ModalScreen[str]):
    """A framed card over the workspace. Esc closes it."""

    DEFAULT_CSS = """
    _Card { align: center top; background: $background 60%; }
    _Card > Vertical { width: 90; max-width: 100%; height: auto; max-height: 90%; margin: 2 1; padding: 0 1;
                       border: round $gold; background: $background;
                       border-title-color: $gold; border-title-style: bold; border-subtitle-color: $muted; }
    _Card.ascii > Vertical { border: ascii $gold; }
    """
    AUTO_FOCUS = "*"  # the app's own setting names the composer, which a card does not have
    BINDINGS: ClassVar[list[Any]] = [Binding("escape,ctrl+c", "close", "Close", show=False, priority=True)]

    def on_mount(self) -> None:
        self.set_class(not look_of(self).unicode, "ascii")

    def action_close(self) -> None:
        self.dismiss("")


class Palette(_Card):
    """Type to narrow the list; Enter picks. Used for commands and for earlier messages."""

    DEFAULT_CSS = """
    Palette Input { border: none; height: 1; padding: 0; margin: 0 0 1 0; background: $background; }
    Palette Input:focus { border: none; }
    Palette .none { color: $muted; height: 1; display: none; }
    Palette.empty .none { display: block; }
    """

    def __init__(self, choices: Sequence[Choice], *, title: str = "Command palette", prompt: str = "Type to search") -> None:
        super().__init__()
        self._all = list(choices)
        self._title, self._prompt = title, prompt

    def compose(self) -> ComposeResult:
        with Vertical() as card:
            card.border_title = self._title
            card.border_subtitle = "Enter pick  Esc close"
            yield Input(placeholder=self._prompt, compact=True)
            yield ChoiceList(rows=12)
            yield Static("Nothing matches.", classes="none")

    def on_mount(self) -> None:
        super().on_mount()
        self._narrow("")

    def offer(self, choices: Sequence[Choice]) -> None:
        """Replace the list, for instance once the installed models are known."""
        self._all = list(choices)
        if self.is_mounted:
            self._narrow(self.query_one(Input).value)

    def _narrow(self, typed: str) -> None:
        found = self._all
        if typed.strip():
            by_text = {f"{c.label} {c.hint}": c for c in reversed(self._all)}
            by_label = {c.label: c for c in reversed(self._all)}
            first = [by_label[t] for t in rank(typed.strip(), list(by_label), limit=60)]
            seen = {id(c) for c in first}
            rest = [by_text[t] for t in rank(typed.strip(), list(by_text), limit=60)]
            found = first + [c for c in rest if id(c) not in seen and typed.strip().lower() in f"{c.label} {c.hint}".lower()]
        self.query_one(ChoiceList).show(found)
        self.set_class(not found, "empty")

    @on(Input.Changed)
    def _typed(self, event: Input.Changed) -> None:
        self._narrow(event.value)

    @on(Input.Submitted)
    def _entered(self) -> None:
        picked = self.query_one(ChoiceList).picked
        if picked is not None:
            self.dismiss(picked.value)

    @on(ChoiceList.Picked)
    def _clicked(self, event: ChoiceList.Picked) -> None:
        self.dismiss(event.choice.value)

    def on_key(self, event: events.Key) -> None:
        step = {"up": -1, "down": 1, "pageup": -10, "pagedown": 10}.get(event.key)
        if step is not None:
            event.stop()
            self.query_one(ChoiceList).move(step)
        elif event.key == "ctrl+p":
            event.stop()
            self.dismiss("")


class HelpCard(_Card):
    BINDINGS: ClassVar[list[Any]] = [Binding("enter,question_mark,q", "close", "Close", show=False)]

    def compose(self) -> ComposeResult:
        look = look_of(self)
        with Vertical() as card:
            card.border_title = "Keys"
            card.border_subtitle = "Esc close  /help lists the commands"
            width = max(len(key) for key, _ in KEYS) + 2
            narrow = self.app.size.width < 80
            lines = []
            for key, what in KEYS:
                line = Text.assemble((key if narrow else key.ljust(width), f"bold {look.gold}"))
                lines.append(line.append(f"{'  ' if narrow else ''}{what}", style=look.fg))
            with VerticalScroll():
                yield Static(Text("\n").join(lines))

    DEFAULT_CSS = """
    HelpCard VerticalScroll { height: auto; max-height: 100%; }
    HelpCard Static { height: auto; }
    """


def palette_choices(found: dict[str, list[str]], look: Look, *, chat_only: bool) -> list[Choice]:
    """`run:` runs a command, `fill:` puts it in the composer for its argument, `do:` acts on the screen."""
    choices = [
        Choice("run:/verify", "Verify the current changes", "independent QCA check, with a receipt"),
        Choice("run:/diff", "Show the git diff", "/diff"),
        Choice("run:/compact", "Compact the context", "/compact"),
        Choice("do:toggle_inspector", "Open or close the inspector", "Ctrl+B"),
        Choice("do:toggle_details", "Open or close all thoughts and tools", "Ctrl+O"),
        Choice("fill:/repo ", "Attach another project folder", "/repo <path>"),
    ]
    choices += [Choice(f"mode:{mode}", f"Mode: {look.plain(label)}", "Shift+Tab") for mode, label in MODE_LABELS.items()
                if mode == "chat" or not chat_only]
    choices += [Choice(f"run:/model {m}", f"Model: {m}", "installed in Ollama") for m in found.get("/model", [])]
    choices += [Choice(f"run:/engine {e}", f"Engine: {e}", "available here") for e in found.get("/engine", [])]
    choices += [Choice(f"run:/repo {p}", f"Project: {p}", "has HORUS sessions") for p in found.get("/repo", [])]
    for spec in COMMAND_SPECS:
        needs = spec.arg_schema.startswith("<")
        choices.append(Choice(f"fill:{spec.name} " if needs else f"run:{spec.name}",
                              f"{spec.name} {spec.arg_schema if needs else ''}".strip(), spec.summary))
    return choices


class Inspector(VerticalScroll, can_focus=False):
    """The side drawer: files, agents, Node Alpha and receipts, as they are now."""

    DEFAULT_CSS = """
    Inspector { width: 44; height: 1fr; display: none; border-left: solid $rail; padding: 1 1 0 1;
                background: $background; scrollbar-size-vertical: 1; }
    Inspector.open { display: block; }
    Inspector.ascii { border-left: ascii $rail; scrollbar-size-vertical: 0; }
    Inspector Static { width: 1fr; height: auto; margin: 0 0 1 0; }
    """

    def compose(self) -> ComposeResult:
        for section in ("files", "crew", "node", "receipts"):
            yield Static(id=f"inspect-{section}")

    def show(self, snap: Snapshot, crew: tr.Agents | None, git: dict[str, Any] | None, adb: bool | None) -> None:
        look = look_of(self)
        self._put("files", "FILES", self._files(snap, git, look))
        self._put("crew", "AGENTS", self._crew(crew, look))
        self._put("node", "NODE ALPHA", self._node(snap, adb, look))
        self._put("receipts", "RECEIPTS (all projects)", self._receipts(snap, look))

    def _put(self, section: str, title: str, lines: list[Text]) -> None:
        head = Text(title, style=f"bold {look_of(self).gold}")
        self.query_one(f"#inspect-{section}", Static).update(Text("\n").join([head, *lines]))

    @staticmethod
    def _files(snap: Snapshot, git: dict[str, Any] | None, look: Look) -> list[Text]:
        if snap.chat_only:
            return [Text("No project attached.", style=look.muted)]
        if git is None:
            return [Text("Reading...", style=look.muted)]
        if not git.get("git"):
            return [Text("Not a git repository.", style=look.muted)]
        away = "".join(f" {word} {git[key]}" for key, word in (("ahead", "ahead"), ("behind", "behind")) if git.get(key))
        lines = [Text(f"{git['branch']} @ {git['head'] or 'no commit yet'}{away}", style=look.cyan)]
        if not git["changed_count"]:
            return [*lines, Text("No changes.", style=look.muted)]
        lines += [Text(f"  {name}", style=look.fg) for name in git["changed"][:20]]
        if git["changed_count"] > 20:
            lines.append(Text(f"  and {git['changed_count'] - 20} more", style=look.muted))
        return lines

    @staticmethod
    def _crew(crew: tr.Agents | None, look: Look) -> list[Text]:
        if crew is None or not crew.agents:
            return [Text("None have worked in this session yet.", style=look.muted)]
        lines = []
        for agent in crew.agents:
            shade = {tr.DONE: look.green, tr.RISK: look.amber}.get(
                agent.state, look.cyan if agent.state in tr.ACTIVE_STATES else look.muted)
            lines.append(Text.assemble((f"[{agent.role}] ", look.fg), (f"{agent.engine} ", look.muted),
                                       (look.plain(agent.state), shade)))
        return lines

    @staticmethod
    def _node(snap: Snapshot, adb: bool | None, look: Look) -> list[Text]:
        phones = f"{snap.phones} paired phone{'s' * (snap.phones != 1)}" if snap.phones else "no phone paired (/pair)"
        wired = {None: "checking...", True: "connected", False: "not connected"}[adb]
        return [Text.assemble(("Phone link: ", look.muted), ("on" if snap.link_on else "off", look.green if snap.link_on else look.fg)),
                Text(f"  {phones}", style=look.muted),
                Text.assemble(("ADB: ", look.muted), (wired, look.green if adb else look.fg))]

    @staticmethod
    def _receipts(snap: Snapshot, look: Look) -> list[Text]:
        if not snap.receipts:
            return [Text("No verification receipts yet.", style=look.muted)]
        lines = []
        for r in snap.receipts:
            good = r["outcome_class"] == "passed"
            lines.append(Text.assemble((f"{look.glyph('ok' if good else 'bad')} ", look.green if good else look.red),
                                       (str(r["receipt_id"]), look.fg)))
            lines.append(Text(f"  {r['outcome_class']}  {r['passed_tests']}/{r['collected_tests']} tests", style=look.muted))
        return lines
