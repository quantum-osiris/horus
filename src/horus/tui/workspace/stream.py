# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Header, footer and the conversation: an open canvas with a thin rail beside each block.

Nothing here is boxed in on four sides, so long code lines and diffs wrap at the full width.
"""

from __future__ import annotations

from typing import Any, ClassVar

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.message import Message
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Markdown, Static

from horus.tui.rendering.callout import CALLOUT_KINDS
from horus.tui.rendering.diff_view import render_diff_lines
from horus.tui.workspace import transcript as tr
from horus.tui.workspace.engine import Snapshot
from horus.tui.workspace.look import Look, footer_line, header_lines, seconds, shorten

DIFF_LINES = 400
_STATE_LOOK = {  # agent state -> (glyph or "" for the spinner, colour)
    tr.WAITING: ("off", "muted"),
    tr.PLANNING: ("", "cyan"),
    tr.ANALYZING: ("", "cyan"),
    tr.RUNNING: ("", "cyan"),
    tr.TOOL: ("", "gold"),
    tr.GENERATING: ("", "cyan"),
    tr.WRITING_CODE: ("", "gold"),
    tr.RISK: ("warn", "amber"),
    tr.DONE: ("ok", "green"),
    tr.STOPPED: ("bad", "muted"),
}
_GATES = {
    "VERIFIED_SUCCESS": ("ok", "VERIFIED", "green"),
    "INDEPENDENT_VERIFICATION_PENDING": ("dot", "NOT YET INDEPENDENTLY VERIFIED", "amber"),
    "INTERNAL_CHECKS_PASSED": ("dot", "OWN CHECKS PASSED", "amber"),
}


def look_of(widget: Widget) -> Look:
    return widget.app.look  # type: ignore[attr-defined, no-any-return]


def diff_text(diff: str, look: Look) -> Text:
    """A unified diff in colour. Long lines stay whole; the screen wraps them."""
    return Text.from_ansi("\n".join(render_diff_lines(diff, look.profile_for(100_000), max_lines=DIFF_LINES)))


class HorusHeaderWidget(Widget):
    """Zone 1: who and where on the left, what is verified and measured on the right."""

    DEFAULT_CSS = """
    HorusHeaderWidget { height: 2; background: $panel; }
    """
    snapshot: reactive[Snapshot] = reactive(Snapshot(), init=False)
    memory: reactive[tuple[float, float] | None] = reactive(None, init=False)

    def render(self) -> Text:
        return Text("\n").join(header_lines(self.snapshot, look_of(self), self.size.width, memory=self.memory))


class HorusFooterBar(Widget):
    """Zone 4: the keys, the session, the agents and the last receipt."""

    DEFAULT_CSS = """
    HorusFooterBar { height: 1; background: $panel; }
    """
    snapshot: reactive[Snapshot] = reactive(Snapshot(), init=False)
    agents: reactive[int] = reactive(0, init=False)
    busy: reactive[bool] = reactive(False, init=False)

    def render(self) -> Text:
        return footer_line(self.snapshot, look_of(self), self.size.width, agents=self.agents, busy=self.busy)


# Blocks


class BlockView(Widget):
    """One block of the transcript. `show` draws it again when it has changed."""

    DEFAULT_CSS = """
    BlockView { height: auto; margin: 0 0 1 0; }
    """

    def __init__(self, block: Any) -> None:
        super().__init__()
        self.block = block
        self.shown = -1

    async def show(self, now: float) -> None:
        if self.shown != self.block.revision or self.ticking:
            self.shown = self.block.revision
            await self.draw(now)

    @property
    def ticking(self) -> bool:
        """Whether it shows something that moves, such as a spinner or a clock."""
        return False

    async def draw(self, now: float) -> None:
        raise NotImplementedError


class SaidView(BlockView):
    DEFAULT_CSS = """
    SaidView { border-left: outer $gold; padding: 0 1; background: $panel; }
    SaidView.ascii { border-left: ascii $gold; }
    SaidView Static { width: 1fr; height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield Static()

    async def draw(self, now: float) -> None:
        look = look_of(self)
        text = Text.assemble((f"{look.glyph('prompt')} ", f"bold {look.gold}"))
        if self.block.remote:
            text.append(f"from another device {look.glyph('dot')} ", style=look.cyan)
        text.append(self.block.text, style=look.fg)
        self.query_one(Static).update(text)


class AnswerView(BlockView):
    DEFAULT_CSS = """
    AnswerView { border-left: solid $rail; padding: 0 1; }
    AnswerView.ascii { border-left: ascii $rail; }
    AnswerView Markdown { height: auto; margin: 0; padding: 0; background: transparent; }
    AnswerView Markdown > * { margin: 0 0 1 0; }
    AnswerView Markdown > *:last-child { margin: 0; }
    AnswerView MarkdownHeader { text-align: left; content-align: left middle; background: transparent;
                                color: $gold; text-style: bold; border: none; padding: 0; }
    AnswerView MarkdownFence { background: $panel; color: $foreground; overflow: hidden hidden; height: auto; }
    AnswerView MarkdownFence > Label { width: 1fr; height: auto; padding: 0 1; }
    AnswerView > Static { width: 1fr; height: auto; }
    """

    def __init__(self, block: tr.Answer) -> None:
        super().__init__(block)
        self._text = ""
        self._stream: Any = None

    def compose(self) -> ComposeResult:
        # Markdown draws bullets and rules that ASCII does not have.
        yield Markdown() if look_of(self).unicode else Static()

    async def draw(self, now: float) -> None:
        text = self.block.text
        if not look_of(self).unicode:
            self.query_one(Static).update(Text(text))
            return
        view = self.query_one(Markdown)
        if text.startswith(self._text):
            if text != self._text:
                if self._stream is None:
                    self._stream = Markdown.get_stream(view)
                await self._stream.write(text[len(self._text) :])
                self._text = text
        if self.block.done and self._stream is not None:
            await self._stream.stop()
            self._stream = None
        if text != self._text:
            if self._stream is not None:
                await self._stream.stop()
                self._stream = None
            await view.update(text)
            self._text = text


class NoticeView(BlockView):
    """`ℹ INFO`, `⚠ WARNING` or `✖ ERROR` beside a rail in the same colour."""

    DEFAULT_CSS = """
    NoticeView { border-left: thick $cyan; padding: 0 1; }
    NoticeView.warning { border-left: thick $warning; }
    NoticeView.danger { border-left: thick $error; }
    NoticeView.note { border-left: thick $rail; }
    NoticeView.ascii { border-left: ascii $cyan; }
    NoticeView.ascii.warning { border-left: ascii $warning; }
    NoticeView.ascii.danger { border-left: ascii $error; }
    NoticeView.ascii.note { border-left: ascii $rail; }
    NoticeView Static { width: 1fr; height: auto; }
    """
    _LABELS: ClassVar[dict[str, tuple[str, str, str]]] = {
        "info": ("info", "INFO", "cyan"), "note": ("info", "INFO", "muted"),
        "warning": ("warn", "WARNING", "amber"), "danger": ("bad", "ERROR", "red"),
    }

    def compose(self) -> ComposeResult:
        yield Static()

    async def draw(self, now: float) -> None:
        look, kind = look_of(self), self.block.kind
        for name in CALLOUT_KINDS:
            self.set_class(name == kind, name)
        glyph, label, colour = self._LABELS[kind]
        text = Text.assemble((f"{look.glyph(glyph)} {label}  ", f"bold {getattr(look, colour)}"))
        text.append(self.block.text, style=look.muted if kind == "note" else look.fg)
        self.query_one(Static).update(text)


class OutputView(BlockView):
    DEFAULT_CSS = """
    OutputView { border-left: solid $rail; padding: 0 1; }
    OutputView.ascii { border-left: ascii $rail; }
    OutputView Static { width: 1fr; height: auto; }
    """

    def compose(self) -> ComposeResult:
        yield Static()

    async def draw(self, now: float) -> None:
        look = look_of(self)
        text = Text.from_ansi(self.block.text)
        if not self.block.ok:
            text = Text(f"{look.glyph('bad')} ", style=look.red).append_text(Text(text.plain, style=look.red))
        self.query_one(Static).update(text)


class Disclosure(BlockView, can_focus=True):
    """A header line that opens and closes what belongs to it: click it, or Enter when it is selected."""

    DEFAULT_CSS = """
    Disclosure { border-left: solid $rail; padding: 0 1; }
    Disclosure.ascii { border-left: ascii $rail; }
    Disclosure:focus { border-left: thick $gold; background: $panel; }
    Disclosure.ascii:focus { border-left: ascii $gold; }
    Disclosure:nocolor:focus { text-style: bold; }
    Disclosure .title { width: 1fr; height: auto; }
    Disclosure .body { width: 1fr; height: auto; padding: 0 0 0 2; display: none; }
    Disclosure.expanded .body { display: block; }
    """
    BINDINGS: ClassVar[list[Any]] = [Binding("enter,space", "open_close", "Open or close", show=False)]
    expanded: reactive[bool] = reactive(False, init=False)

    def __init__(self, block: Any, *, expanded: bool = False) -> None:
        super().__init__(block)
        self.set_reactive(Disclosure.expanded, expanded)
        self.set_class(expanded, "expanded")
        self.chosen = False  # the operator opened or closed it, so HORUS leaves it as it is

    def compose(self) -> ComposeResult:
        yield Static(classes="title")
        yield Static(classes="body")

    async def draw(self, now: float) -> None:
        self.query_one(".title", Static).update(self.title_text(now))
        if self.expanded:
            self.query_one(".body", Static).update(self.body_text())

    def title_text(self, now: float) -> Text:
        raise NotImplementedError

    def body_text(self) -> Text:
        raise NotImplementedError

    def arrow(self) -> str:
        return look_of(self).glyph("open" if self.expanded else "closed")

    def watch_expanded(self, expanded: bool) -> None:
        self.set_class(expanded, "expanded")
        self.shown = -1
        self.post_message(Redraw(self))

    def action_open_close(self) -> None:
        self.chosen = True
        self.expanded = not self.expanded

    def on_click(self, event: events.Click) -> None:
        """The title and the rail open and close it. Clicks in the text are for selecting."""
        event.stop()
        if event.widget is None or not event.widget.has_class("body"):
            self.action_open_close()


class Redraw(Message):
    def __init__(self, view: BlockView) -> None:
        super().__init__()
        self.view = view


class ThinkingView(Disclosure):
    @property
    def ticking(self) -> bool:
        return self.block.seconds is None

    def title_text(self, now: float) -> Text:
        look, block = look_of(self), self.block
        dot = look.glyph("dot")
        if block.seconds is None:
            return Text(f"{look.spinner(now)} Thinking ({seconds(now - block.started)})", style=look.muted)
        steps = f"{block.steps} step{'s' * (block.steps != 1)}"
        return Text(f"{self.arrow()} Thinking ({seconds(block.seconds)} {dot} {steps})", style=look.muted)

    def body_text(self) -> Text:
        return Text(self.block.text.strip(), style=f"italic {look_of(self).muted}")

    async def draw(self, now: float) -> None:
        if self.block.seconds is not None and self.expanded and not self.chosen and not self.app.show_details:  # type: ignore[attr-defined]
            self.expanded = False  # thinking folds away once it is over
        await super().draw(now)


class ToolView(Disclosure):
    @property
    def ticking(self) -> bool:
        return bool(self.block.status == tr.RUNNING)

    def title_text(self, now: float) -> Text:
        look, use = look_of(self), self.block
        name = "shell" if use.name == "governed_shell" else use.name
        dot = look.glyph("dot")
        if use.status == tr.RUNNING:
            text = Text(f"{look.spinner(now)} Tool: ", style=look.cyan)
            text.append(name, style=f"bold {look.fg}")
            text.append(f" ({seconds(now - use.started)})", style=look.muted)
        else:
            colour = {"OK": look.green, "DENIED": look.amber}.get(use.status, look.red)
            facts = f"exit: {use.exit_code}" if use.exit_code is not None else use.status.lower()
            text = Text(f"{self.arrow()} Tool: ", style=look.muted)
            text.append(name, style=f"bold {look.fg}")
            text.append(f" ({facts} {dot} {seconds(use.seconds)})", style=colour)
        if use.target:
            text.append(f"  {use.target.splitlines()[0]}", style=look.muted)
        if use.diff:
            text.append_text(_counts(use.diff, look))
        shorten(text, max(10, 2 * (self.size.width or 80)), look)
        return text

    async def draw(self, now: float) -> None:
        if self.block.diff and not self.chosen and not self.expanded:
            self.chosen = self.expanded = True  # an edit shows what it changed
        await super().draw(now)

    def body_text(self) -> Text:
        look, use = look_of(self), self.block
        if use.diff:
            return diff_text(use.diff, look)
        return Text(use.output.strip() or "(no output)", style=look.muted)


class PatchView(Disclosure):
    """What a turn changed in the files."""

    def title_text(self, now: float) -> Text:
        look, patch = look_of(self), self.block
        n = len(patch.files)
        text = Text.assemble((f"{self.arrow()} Patch ({n} file{'s' * (n != 1)})", f"bold {look.gold}"))
        text.append(f"  {', '.join(patch.files[:4])}{look.glyph('more') if n > 4 else ''}", style=look.muted)
        text.append_text(_counts(patch.diff, look))
        return text

    def body_text(self) -> Text:
        return diff_text(self.block.diff, look_of(self))


def _counts(diff: str, look: Look) -> Text:
    lines = diff.splitlines()
    added = sum(1 for line in lines if line.startswith("+") and not line.startswith("+++"))
    removed = sum(1 for line in lines if line.startswith("-") and not line.startswith("---"))
    return Text.assemble((f"  +{added}", look.green), (f" -{removed}", look.red))


class AgentsView(BlockView, can_focus=True):
    """The crew of a request: live 4-phase sub-agent cards, tool telemetry, Tab focus, and synthesis gate."""

    DEFAULT_CSS = """
    AgentsView { border-left: outer $cyan; padding: 0 1; }
    AgentsView.ascii { border-left: ascii $cyan; }
    AgentsView:focus { border-left: thick $gold; background: $panel; }
    AgentsView.ascii:focus { border-left: ascii $gold; }
    AgentsView Static { width: 1fr; height: auto; }
    """
    BINDINGS: ClassVar[list[Any]] = [
        Binding("tab", "focus_next_subagent", "Focus Sub", show=False),
        Binding("enter,space", "toggle_subagent", "Toggle Sub", show=False),
    ]
    focused_idx: reactive[int] = reactive(-1, init=False)

    def compose(self) -> ComposeResult:
        yield Static()

    @property
    def ticking(self) -> bool:
        return bool(self.block.running)

    def action_focus_next_subagent(self) -> None:
        n = len(self.block.agents)
        if n <= 0:
            return
        self.focused_idx = (self.focused_idx + 1) % n
        self.shown = -1
        self.post_message(Redraw(self))

    def action_toggle_subagent(self) -> None:
        if 0 <= self.focused_idx < len(self.block.agents):
            ag = self.block.agents[self.focused_idx]
            ag.collapsed = not ag.collapsed
            self.shown = -1
            self.post_message(Redraw(self))

    async def draw(self, now: float) -> None:
        look, crew = look_of(self), self.block
        lines: list[Text] = []
        solo = len(crew.agents) == 1 and crew.agents[0].key == "runner"
        for idx, agent in enumerate(crew.agents):
            selected = self.has_focus and self.focused_idx == idx
            lines += self._agent(agent, idx + 1, solo, look, now, selected=selected)
        if crew.gate:
            glyph, label, colour = _GATES.get(crew.gate, ("bad", crew.gate.replace("_", " "), "red"))
            shade = getattr(look, colour)
            lead_tag = "" if solo else " (Lead Agent)"
            gate = Text.assemble((f"{look.glyph('prompt')} SYNTHESIS{lead_tag} ", f"bold {look.gold}"))
            gate.append(f"{look.glyph('rule') * 3} ", style=look.rail)
            gate.append(f"[{look.glyph(glyph)} {label}]", style=f"bold {shade}")
            lines.append(gate)
            if crew.gate_text:
                lines.append(Text(f"  {look.plain(crew.gate_text)}", style=look.fg))
        self.query_one(Static).update(Text("\n").join(lines))

    def _agent(
        self, agent: tr.Agent, number: int, solo: bool, look: Look, now: float, *, selected: bool = False
    ) -> list[Text]:
        glyph, colour = _STATE_LOOK.get(agent.state, ("dot", "muted"))
        shade = getattr(look, colour)
        mark = look.glyph(glyph) if glyph else look.spinner(now)
        prefix = f"{look.glyph('prompt')} " if selected else ""
        head = Text(prefix + ("RUNNER " if solo else f"AGENT {number:02d}: "), style=f"bold {look.gold}" if selected else look.muted)
        head.append(f"[{agent.engine if solo else agent.role}]", style=f"bold {look.gold if selected else look.cyan}")
        head.append(f" {look.glyph('rule') * 3} ", style=look.rail)
        head.append(f"[{mark} {look.plain(agent.state)}]", style=shade)
        spent = agent.seconds if agent.seconds is not None else (now - agent.started if agent.started is not None else None)
        if spent is not None:
            head.append(f" {seconds(spent)}", style=look.muted)
        dot = f" {look.glyph('dot')} "
        facts = dot.join(p for p in (("" if solo else agent.engine), agent.model, agent.task) if p)
        found = [head]
        if agent.collapsed:
            return found
        if facts:
            found.append(Text(f"  {facts}", style=look.muted))
        for tool in agent.tools:
            t_line = Text(f"  Tool: {tool.name}", style=f"bold {look.fg}")
            if tool.target:
                t_line.append(f" ({tool.target})", style=look.muted)
            if tool.seconds is not None:
                t_line.append(f"  {seconds(tool.seconds)}", style=look.muted)
            found.append(t_line)
            for out_ln in tool.lines:
                st_ln = (
                    look.green if out_ln.lstrip().startswith("+")
                    else (look.red if out_ln.lstrip().startswith("-") else look.muted)
                )
                found.append(Text(f"    {look.plain(out_ln)}", style=st_ln))
            if tool.warning:
                found.append(Text(f"    Warning: {look.plain(tool.warning)}", style=look.amber))
        if agent.activity:
            found.append(Text(f"  {look.plain(agent.activity)}", style=look.amber if agent.state == tr.RISK else look.fg))
        return found


class Welcome(Static):
    """What an empty canvas says. Gone with the first message."""

    DEFAULT_CSS = """
    Welcome { width: 1fr; height: auto; margin: 1 2; }
    """


class HorusStreamCanvas(VerticalScroll, can_focus=False):
    """Zone 2: the conversation. Follows the newest line until the operator scrolls away."""

    DEFAULT_CSS = """
    HorusStreamCanvas { width: 1fr; height: 1fr; padding: 1 2 0 1; scrollbar-size-vertical: 1; background: $background; }
    HorusStreamCanvas.ascii { scrollbar-size-vertical: 0; }
    """

    def __init__(self, transcript: tr.Transcript) -> None:
        super().__init__()
        self.transcript = transcript
        self._views: dict[int, BlockView] = {}

    def compose(self) -> ComposeResult:
        yield Welcome()

    def on_mount(self) -> None:
        self.anchor()

    async def sync(self, now: float) -> None:
        """Bring the screen up to date with the transcript."""
        blocks = self.transcript.blocks
        current = {id(b) for b in blocks}
        gone = [key for key in self._views if key not in current]
        if gone:
            await self.remove_children([self._views.pop(key) for key in gone])
        fresh = [self._make(b) for b in blocks if id(b) not in self._views]
        self.query_one(Welcome).display = not blocks
        if fresh:
            await self.mount_all(fresh)
        for block in blocks:
            await self._views[id(block)].show(now)

    def _make(self, block: tr.Block) -> BlockView:
        details: bool = self.app.show_details  # type: ignore[attr-defined]
        view: BlockView
        if isinstance(block, tr.Said):
            view = SaidView(block)
        elif isinstance(block, tr.Answer):
            view = AnswerView(block)
        elif isinstance(block, tr.Thinking):
            view = ThinkingView(block, expanded=details or block.seconds is None)
        elif isinstance(block, tr.ToolUse):
            view = ToolView(block, expanded=details or block.own or bool(block.diff))
        elif isinstance(block, tr.Patch):
            view = PatchView(block, expanded=details)
        elif isinstance(block, tr.Agents):
            view = AgentsView(block)
        elif isinstance(block, tr.Notice):
            view = NoticeView(block)
        else:
            view = OutputView(block)
        view.set_class(not look_of(self).unicode, "ascii")
        self._views[id(block)] = view
        return view

    def view_of(self, block: tr.Block) -> BlockView | None:
        return self._views.get(id(block))

    def set_details(self, expanded: bool) -> None:
        for view in self.query(Disclosure):
            view.chosen = True
            view.expanded = expanded

    def redraw_all(self) -> None:
        for view in self._views.values():
            view.shown = -1

    @on(Redraw)
    async def _redraw(self, message: Redraw) -> None:
        message.stop()
        await message.view.show(self.app.now())  # type: ignore[attr-defined]

    def move_focus(self, step: int) -> None:
        """Select the next or previous block that opens or focuses sub-agents."""
        stops = [w for w in self.children if isinstance(w, (Disclosure, AgentsView))]
        if not stops:
            return
        here = self.app.focused
        index = stops.index(here) + step if here in stops else (len(stops) - 1 if step < 0 else 0)
        target = stops[max(0, min(len(stops) - 1, index))]
        if isinstance(target, AgentsView) and target.focused_idx < 0 and target.block.agents:
            target.focused_idx = 0
        target.focus()
