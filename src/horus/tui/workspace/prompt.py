# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The composer, the menus above it and the bar that asks for a decision.

Single-line pasted commands require a separate review. A paste cannot answer an approval.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, ClassVar, Sequence

from rich.text import Text
from textual import events, on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.message import Message
from textual.reactive import reactive
from textual.widget import Widget
from textual.widgets import Static, TextArea

from horus.tui.input.composer import pasted_command_mode
from horus.tui.workspace.look import MODE_LABELS, Look, shorten
from horus.tui.workspace.stream import look_of

PLACEHOLDER = 'Try "/help", "@files", or enter an agentic instruction...'
SHORT_PLACEHOLDER = 'Ask, "/help" or "@files"'
MAX_INPUT_ROWS = 8


@dataclass(frozen=True)
class Choice:
    value: str
    label: str
    hint: str = ""


class ChoiceList(Widget):
    """Rows to pick from with the arrow keys or a click. Never takes the focus from the text."""

    DEFAULT_CSS = """
    ChoiceList { height: auto; }
    """
    index: reactive[int] = reactive(0, init=False)

    class Picked(Message):
        def __init__(self, view: ChoiceList, choice: Choice) -> None:
            super().__init__()
            self.view = view
            self.choice = choice

        @property
        def control(self) -> ChoiceList:
            return self.view

    def __init__(self, *, rows: int = 8, **kw: Any) -> None:
        super().__init__(**kw)
        self.rows = rows
        self.choices: tuple[Choice, ...] = ()
        self._top = 0

    def show(self, choices: Sequence[Choice], *, index: int = 0) -> None:
        self.choices = tuple(choices)
        self._top = 0
        self.set_reactive(ChoiceList.index, min(index, len(self.choices) - 1))
        self.refresh(layout=True)

    @property
    def picked(self) -> Choice | None:
        return self.choices[self.index] if 0 <= self.index < len(self.choices) else None

    def move(self, step: int) -> None:
        if self.choices:
            self.index = (self.index + step) % len(self.choices) if self.index >= 0 else (0 if step > 0 else -1) % len(self.choices)

    def get_content_height(self, container: Any, viewport: Any, width: int) -> int:
        return min(self.rows, len(self.choices))

    def render(self) -> Text:
        look, width = look_of(self), self.size.width
        rows = min(self.rows, len(self.choices))
        if self.index >= self._top + rows:
            self._top = self.index - rows + 1
        elif 0 <= self.index < self._top:
            self._top = self.index
        label_width = min(max((len(c.label) for c in self.choices), default=0) + 2, max(12, width // 2))
        lines = []
        for i, choice in enumerate(self.choices[self._top : self._top + rows], start=self._top):
            here = i == self.index
            line = Text.assemble((f"{look.glyph('prompt') if here else ' '} ", f"bold {look.gold}"))
            label = Text(choice.label, style=f"bold {look.gold}" if here else look.fg)
            shorten(label, label_width if choice.hint else width - 2, look)
            line.append_text(label)
            if choice.hint:
                line.append(" " * max(1, label_width - label.cell_len))
                line.append(look.plain(choice.hint), style=look.muted)
            shorten(line, width, look)
            if here and not look.colour:
                line.stylize("reverse")
            lines.append(line)
        return Text("\n", no_wrap=True).join(lines)

    def on_click(self, event: events.Click) -> None:
        event.stop()
        row = self._top + event.y
        if row < len(self.choices):
            self.index = row
            self.post_message(self.Picked(self, self.choices[row]))


class HorusComposer(TextArea):
    """The text being written. Enter sends it; Shift+Enter, Alt+Enter or Ctrl+J start a new line."""

    DEFAULT_CSS = """
    HorusComposer { height: auto; max-height: 8; border: none; padding: 0; background: $background; }
    HorusComposer:focus { border: none; }
    HorusComposer .text-area--cursor-line { background: $background; }
    HorusComposer .text-area--placeholder { color: $muted; }
    """

    class Submitted(Message):
        def __init__(self, text: str, mode: str, provenance: str) -> None:
            super().__init__()
            self.text, self.mode, self.provenance = text, mode, provenance

    class Asked(Message):
        """A key the app answers: `up`, `down`, `accept`, `close`, `leave`, `help`, `attend`."""

        def __init__(self, what: str) -> None:
            super().__init__()
            self.what = what

    def __init__(self) -> None:
        super().__init__(soft_wrap=True, show_line_numbers=False, tab_behavior="focus", compact=True, placeholder=PLACEHOLDER)
        self.cursor_blink = False
        self.menu_open = False
        self.sent: list[str] = []
        self._at: int | None = None  # where in the history
        self._draft = ""
        self._only_text = False  # what is here came from a paste into an empty composer
        self._has_paste = False
        self.reviewing = ""
        self._pasted_history: set[str] = set()
        self._folded: dict[str, str] = {}
        self._pastes = 0

    # What is in it

    @property
    def mode(self) -> str:
        if self._only_text:
            return "prompt"
        return {"/": "slash", "!": "shell"}.get(self.text[:1], "prompt")

    @property
    def before_cursor(self) -> str:
        row, col = self.cursor_location
        return self.document.get_line(row)[:col]

    def full_text(self) -> str:
        text = self.text
        for token, block in self._folded.items():
            text = text.replace(token, block)
        return text

    def reset(self) -> None:
        self.text = ""
        self._only_text = False
        self._has_paste = False
        self.reviewing = ""
        self._folded.clear()
        self._at = None

    def fill(self, text: str) -> None:
        """Put text the operator chose into the composer, cursor at the end."""
        self.reset()
        self.text = text
        self._only_text = self._has_paste = text in self._pasted_history
        self.move_cursor(self.document.end)

    def replace_word(self, length: int, text: str) -> None:
        row, col = self.cursor_location
        self.replace(text, (row, col - length), (row, col))

    def submit(self) -> None:
        text = self.full_text().strip()
        if text:
            provenance = "bracketed_paste" if self._only_text else "mixed" if self._has_paste else "typed"
            review = pasted_command_mode(text, provenance, self.reviewing)
            if review in ("shell", "slash"):
                provenance = "reviewed_paste"
            if self._has_paste:
                self._pasted_history.add(text)
            self.post_message(self.Submitted(text, review or self.mode, provenance))

    # Keys

    async def _on_key(self, event: events.Key) -> None:
        key = event.key
        ask = ""
        if key == "enter":
            ask = "enter" if self.menu_open else "submit"
        elif key in ("shift+enter", "alt+enter", "ctrl+j"):
            self.insert("\n")
            ask = "done"
        elif self.menu_open and key in ("up", "down", "tab", "escape"):
            ask = {"tab": "accept", "escape": "close"}.get(key, key)
        elif key == "tab":
            ask = "attend"
        elif key == "up" and self.cursor_location[0] == 0 and self._browse(-1):
            ask = "done"
        elif key == "down" and self.cursor_location[0] == self.document.line_count - 1 and self._browse(1):
            ask = "done"
        elif key == "ctrl+d" and not self.text:
            ask = "leave"
        elif event.character == "?" and not self.text:
            ask = "help"
        if not ask:
            await super()._on_key(event)
            return
        event.stop()
        event.prevent_default()
        if ask == "submit":
            self.submit()
        elif ask != "done":
            self.post_message(self.Asked(ask))

    async def _on_paste(self, event: events.Paste) -> None:
        event.stop()
        event.prevent_default()
        text = event.text.replace("\r\n", "\n").replace("\r", "\n")
        if not text:
            return
        self.reviewing = ""
        self._has_paste = True
        if not self.text:
            self._only_text = True
        lines = text.splitlines()
        if len(lines) > 10 or len(text) > 800:
            self._pastes += 1
            token = f"[paste #{self._pastes} +{len(lines)} lines]"
            self._folded[token] = text
            text = token
        self.insert(text)

    @on(TextArea.Changed)
    def _emptied(self) -> None:
        if not self.text:
            self._only_text = False
            self._has_paste = False
            self.reviewing = ""

    def _browse(self, step: int) -> bool:
        if self._at is None:
            if step > 0 or not self.sent:
                return False
            self._draft, self._at = self.text, len(self.sent)
            if self._has_paste:
                self._draft = self.full_text()
                self._pasted_history.add(self._draft)
        at = self._at + step
        if at < 0:
            return True
        if at >= len(self.sent):
            self.fill(self._draft)
        else:
            self.fill(self.sent[at])
            self._at = at
        return True


class HorusPromptBox(Vertical):
    """Zone 3: the composer in its frame, the mode on the frame, and what HORUS is doing now."""

    DEFAULT_CSS = """
    HorusPromptBox { height: auto; border: round $rail; padding: 0 1; background: $background;
                     border-title-color: $gold; border-title-style: bold;
                     border-subtitle-color: $muted; border-subtitle-style: none; }
    HorusPromptBox:focus-within { border: round $gold; }
    HorusPromptBox.ascii { border: ascii $rail; }
    HorusPromptBox.ascii:focus-within { border: ascii $gold; }
    HorusPromptBox.busy { border: round $cyan; }
    HorusPromptBox.ascii.busy { border: ascii $cyan; }
    HorusPromptBox Horizontal { height: auto; }
    HorusPromptBox .glyph { width: 2; height: 1; }
    """

    def compose(self) -> ComposeResult:
        with Horizontal():
            yield Static(classes="glyph")
            yield HorusComposer()

    _shown: tuple[Any, ...] = ()

    @property
    def composer(self) -> HorusComposer:
        return self.query_one(HorusComposer)

    def show(self, *, mode: str, doing: str, spent: str, now: float,
             stopping: bool, hint: str = "", hosted_chat: bool = False) -> None:
        """`doing` is empty when nothing runs. `hint` is something to tell the operator for a moment."""
        look = look_of(self)
        self.set_class(bool(doing), "busy")
        dot = look.glyph("dot")
        pill = f"[{look.plain(MODE_LABELS.get(mode, mode.upper()))}]"
        shell = self.composer.mode == "shell"
        glyph = Text(f"{'!' if shell else look.glyph('prompt')} ", style=f"bold {look.amber if shell else look.gold}")
        title = Text.assemble((pill, f"bold {look.gold}"))
        if doing:
            title.append(f" {look.spinner(now)} {doing} {dot} {spent} ", style=look.cyan)
            title.append("Stopping" + look.glyph("more") if stopping else "[Esc Stop]", style=f"bold {look.amber}")
        keys = "Enter send" if self.size.width < 70 else f"Enter send {dot} Shift+Enter new line {dot} / commands {dot} @ files"
        if hosted_chat:
            keys = "Enter to request review" if self.size.width < 70 else f"Enter to request review {dot} Shift+Enter new line {dot} / commands"
        below = Text(look.plain(hint), style=look.amber) if hint else Text("" if doing else keys, style=look.muted)
        shown = (glyph, title, below, self.size.width >= 70, hosted_chat)
        if shown == self._shown and [t.style for t in shown[:3]] == [t.style for t in self._shown[:3]]:
            return  # a screen where nothing happens must not cost a phone its battery
        self._shown = shown
        self.query_one(".glyph", Static).update(glyph)
        placeholder = PLACEHOLDER if self.size.width >= 70 else SHORT_PLACEHOLDER
        self.composer.placeholder = "Ask OSIRIS or type /assist…" if hosted_chat else placeholder
        self.border_title = title  # type: ignore[assignment]
        self.border_subtitle = below  # type: ignore[assignment]


class ApprovalBar(Vertical, can_focus=True):
    """Asks the operator to decide: `[Y] Approve · [n] Reject · [d] View Diff · [g] Guide`."""

    DEFAULT_CSS = """
    ApprovalBar { height: auto; max-height: 8; border-left: thick $warning; padding: 0 1; margin: 0 1; display: none;
                  background: $panel; }
    ApprovalBar.ascii { border-left: ascii $warning; }
    ApprovalBar.open { display: block; }
    ApprovalBar:focus { border-left: thick $gold; }
    ApprovalBar.ascii:focus { border-left: ascii $gold; }
    ApprovalBar .question { width: 1fr; height: auto; }
    ApprovalBar Horizontal { height: 1; }
    ApprovalBar .key { width: auto; height: 1; margin: 0 2 0 0; }
    .narrow ApprovalBar .key { margin: 0 1 0 0; }
    .narrow ApprovalBar { margin: 0; }
    ApprovalBar .key:hover { text-style: underline; }
    """
    BINDINGS: ClassVar[list[Any]] = [
        Binding("y,Y", "answer('approve')", "Approve", show=False),
        Binding("n,N", "answer('reject')", "Reject", show=False),
        Binding("d,D", "answer('diff')", "View Diff", show=False),
        Binding("g,G", "answer('guide')", "Guide", show=False),
        Binding("escape", "answer('later')", "Later", show=False),
    ]
    _KEYS: ClassVar[tuple[tuple[str, str, str], ...]] = (
        ("Y", "Approve", "approve"), ("n", "Reject", "reject"), ("d", "View Diff", "diff"), ("g", "Guide", "guide"))

    class Answered(Message):
        def __init__(self, answer: str, subject: str, ref: str) -> None:
            super().__init__()
            self.answer, self.subject, self.ref = answer, subject, ref

    def __init__(self) -> None:
        super().__init__()
        self.subject = ""  # "command" (waits for a yes) | "patch" (already in the files)
        self.ref = ""

    def compose(self) -> ComposeResult:
        yield Static(classes="question")
        with Horizontal():
            for _key, _name, answer in self._KEYS:
                yield Static(classes="key", id=f"answer-{answer}")

    def ask(self, subject: str, ref: str, question: Text) -> None:
        look: Look = look_of(self)
        self.subject, self.ref = subject, ref
        self.query_one(".question", Static).update(question)
        for key, name, answer in self._KEYS:
            self.query_one(f"#answer-{answer}", Static).update(
                Text.assemble((f"[{key}]", f"bold {look.gold}"), (f" {name}", look.fg)))
        self.add_class("open")

    def dismiss(self) -> None:
        self.remove_class("open")
        self.subject = self.ref = ""

    @property
    def is_open(self) -> bool:
        return self.has_class("open")

    def action_answer(self, answer: str) -> None:
        if self.is_open:
            self.post_message(self.Answered(answer, self.subject, self.ref))

    @on(events.Click, ".key")
    def _clicked(self, event: events.Click) -> None:
        event.stop()
        if event.widget is not None and event.widget.id:
            self.action_answer(event.widget.id.removeprefix("answer-"))
