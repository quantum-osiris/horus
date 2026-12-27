# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Multiline nonblocking input composer, chunked escape parser, and paste-injection containment.

Inherits audited patterns from:
- `earendil-works/pi` (`0799481f2d4e`, MIT) `stdin-buffer.ts` & `editor.ts`: chunked CSI/OSC/paste
  reassembly, atomic `[paste #N +K lines]` paste markers, `Alt+Enter`/Kitty/`modifyOtherKeys` newline.
- `mistralai/mistral-vibe` v3.2.3 (`35af0100f57d`, Apache-2.0) `input_modes.rs` & v2.25.5
  `terminal_input_filter.py`: mode classification (`prompt` / `slash` / `shell`) ignoring pasted
  leading `/` or `!` (`pasted_literally`), and filtering unsolicited OSC 10/11 replies & SGR mouse `NaN`.
- `osiris-android` NEXUS IME (`4f6e75b818b0`): `\x17` (`Ctrl+W` swipe word-delete), `\x1b[D`
  (`SymmetricPair` cursor-back), sticky `ALT`+Enter (`\x1b\r`), zero auto-newline on literal chips.
"""

from __future__ import annotations

import codecs
import re
from dataclasses import dataclass, field

from horus.tui.rendering.ansi import graphemes

_PASTE_START = "\x1b[200~"
_PASTE_END = "\x1b[201~"
_UNSOLICITED_OSC_RE = re.compile(r"\x1b\]1[01];[^\x07\x1b]*(?:\x07|\x1b\\)")
# An escape sequence whose end has not arrived yet.
_UNFINISHED_ESC_RE = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|O|\][^\x07\x1b]*\x1b?)?\Z")
_MALFORMED_MOUSE_RE = re.compile(r"\x1b\[<[^Mm]*NaN[^Mm]*[Mm]")
_SLASH_TOKEN = re.compile(r"^/[A-Za-z?][A-Za-z0-9_-]*$")
REVIEW_HINT = "Review the pasted command. Press Enter again to run, edit to revise, or Ctrl+C to cancel."


def pasted_command_mode(text: str, provenance: str, reviewed: str) -> str:
    """Only a second submit of the same, visible single line can dispatch a pasted command."""
    if provenance == "typed" or not text.strip():
        return ""
    token = text.split()[0].lower()
    if not (text.startswith("!") or _SLASH_TOKEN.fullmatch(token)):
        return ""
    if token in ("/approve", "/deny") or not text.isprintable():
        return ""
    if text != reviewed:
        return "review"
    return "shell" if text.startswith("!") else "slash"


@dataclass(frozen=True)
class ComposerEvent:
    kind: str  # "submit" | "review" | "interrupt" | "eof" | "palette" | "toggle_details" | "reverse_search" | "hotkey_panel" | "complete" | "noop"
    text: str = ""
    mode: str = "prompt"  # "prompt" | "slash" | "shell"
    transport_provenance: str = "typed"  # typed, mixed, bracketed_paste, recalled_paste or reviewed_paste
    panel: str = ""
    display: str = ""  # a submitted text as it looked in the editor, with long pastes folded
    pasted: tuple[str, ...] = ()  # every bracketed-paste block in the submission (untrusted evidence)


class TerminalInput:
    """Turns bytes from the terminal into text, holding back characters and key codes cut in two."""

    def __init__(self) -> None:
        self._decoder = codecs.getincrementaldecoder("utf-8")(errors="replace")
        self._held = ""
        self.unread = ""  # arrived together with a key that HORUS had to handle first

    @property
    def waiting(self) -> bool:
        return bool(self._held)

    def feed(self, data: bytes) -> str:
        text = self._held + self._decoder.decode(data)
        cut = _UNFINISHED_ESC_RE.search(text)
        self._held = text[cut.start() :] if cut else ""
        return text[: cut.start()] if cut else text

    def give_up(self) -> None:
        """The rest never came, so it was a lone Esc key or a broken sequence."""
        self._held = ""


@dataclass
class ComposerState:
    buffer: list[str] = field(default_factory=lambda: [""])
    row: int = 0
    col: int = 0
    history: list[str] = field(default_factory=list)
    history_idx: int = -1
    draft: str = ""  # what was being typed before going back through the history
    draft_pasted: bool = False
    pasted_blocks: dict[str, str] = field(default_factory=dict)
    paste_counter: int = 0
    in_bracketed_paste: bool = False
    paste_accum: str = ""
    literal_pasted: bool = False
    paste_segments: list[str] = field(default_factory=list)
    history_pastes: dict[str, tuple[str, ...]] = field(default_factory=dict)
    reviewing: str = ""

    def current_text(self) -> str:
        return "\n".join(self.buffer)

    def expanded_text(self) -> str:
        txt = self.current_text()
        for placeholder, raw_block in self.pasted_blocks.items():
            txt = txt.replace(placeholder, raw_block)
        return txt

    def is_empty(self) -> bool:
        return len(self.buffer) == 1 and self.buffer[0] == ""

    def clear(self) -> None:
        self.buffer = [""]
        self.row = 0
        self.col = 0
        self.history_idx = -1
        self.pasted_blocks.clear()
        self.literal_pasted = False
        self.paste_segments = []
        self.reviewing = ""

    def submitted_pastes(self, full: str) -> tuple[str, ...]:
        """Pasted blocks in this submission, including ones brought back from history."""
        segs = [s for s in self.paste_segments if s.strip()]
        # Only recalled input inherits history. Typing a previously refused line is a fresh action.
        if 0 <= self.history_idx < len(self.history):
            old = self.history_pastes.get(self.history[self.history_idx], ())
            if old and full.strip().startswith(("/", "!")):
                return (full,)  # Editing or trimming a recalled command cannot make it typed.
            segs += [s for s in old if s.strip() and s in full and s not in segs]
        return tuple(segs)

    def active_mode(self) -> str:
        if self.literal_pasted:
            return "prompt"
        txt = self.current_text()
        if txt.startswith("/"):
            return "slash"
        if txt.startswith("!"):
            return "shell"
        return "prompt"

    def insert_text(self, s: str, *, from_paste: bool = False) -> None:
        if not s:
            return
        norm = s.replace("\r\n", "\n").replace("\r", "\n")
        if from_paste:
            self.reviewing = ""
            if self.is_empty():
                self.literal_pasted = True
            self.paste_segments.append(norm)
            lines = norm.splitlines()
            if len(lines) > 10 or len(norm) > 800:
                self.paste_counter += 1
                token = f"[paste #{self.paste_counter} +{len(lines)} lines]"
                self.pasted_blocks[token] = norm
                norm = token
        parts = norm.split("\n")
        cur_line = self.buffer[self.row]
        before = cur_line[: self.col]
        after = cur_line[self.col :]
        if len(parts) == 1:
            self.buffer[self.row] = before + parts[0] + after
            self.col += len(parts[0])
        else:
            self.buffer[self.row] = before + parts[0]
            for idx, mid in enumerate(parts[1:-1], start=1):
                self.buffer.insert(self.row + idx, mid)
            last_row = self.row + len(parts) - 1
            self.buffer.insert(last_row, parts[-1] + after)
            self.row = last_row
            self.col = len(parts[-1])

    def insert_newline(self) -> None:
        cur_line = self.buffer[self.row]
        before = cur_line[: self.col]
        after = cur_line[self.col :]
        self.buffer[self.row] = before
        self.row += 1
        self.buffer.insert(self.row, after)
        self.col = 0

    def backspace(self) -> None:
        if self.col > 0:
            cur = self.buffer[self.row]
            cut = self.col - self._step_left()
            self.buffer[self.row] = cur[:cut] + cur[self.col :]
            self.col = cut
        elif self.row > 0:
            cur = self.buffer.pop(self.row)
            self.row -= 1
            prev_len = len(self.buffer[self.row])
            self.buffer[self.row] += cur
            self.col = prev_len
        if self.is_empty():
            self.literal_pasted = False

    def _step_left(self) -> int:
        return len(graphemes(self.buffer[self.row][: self.col])[-1])

    def _step_right(self) -> int:
        return len(graphemes(self.buffer[self.row][self.col :])[0])

    def delete_forward(self) -> None:
        if self.row + 1 < len(self.buffer) or self.col < len(self.buffer[self.row]):
            self.move_right()
            self.backspace()

    def delete_to_start(self) -> None:
        self.buffer[self.row] = self.buffer[self.row][self.col :]
        self.col = 0
        if self.is_empty():
            self.literal_pasted = False

    def delete_to_end(self) -> None:
        self.buffer[self.row] = self.buffer[self.row][: self.col]
        if self.is_empty():
            self.literal_pasted = False

    def replace_before_cursor(self, length: int, text: str) -> None:
        line = self.buffer[self.row]
        start = self.col - length
        self.buffer[self.row] = line[:start] + text + line[self.col :]
        self.col = start + len(text)

    def word_left(self) -> None:
        if self.col == 0:
            self.move_left()
            return
        left = self.buffer[self.row][: self.col].rstrip()
        self.col = left.rfind(" ") + 1

    def word_right(self) -> None:
        line = self.buffer[self.row]
        if self.col == len(line):
            self.move_right()
            return
        m = re.compile(r"\s*\S*").match(line, self.col)
        self.col = m.end() if m else len(line)

    def delete_word_backward(self) -> None:
        """`Ctrl+W` (`\x17`) word deletion — heavily used by OSIRIS NEXUS swipe-backspace."""
        cur = self.buffer[self.row]
        if self.col == 0:
            self.backspace()
            return
        left = cur[: self.col]
        right = cur[self.col :]
        trimmed = left.rstrip()
        cut = max(trimmed.rfind(" "), trimmed.rfind("/"), trimmed.rfind("."))
        new_left = "" if cut < 0 else trimmed[: cut + 1]
        self.buffer[self.row] = new_left + right
        self.col = len(new_left)
        if self.is_empty():
            self.literal_pasted = False

    def move_left(self) -> None:
        if self.col > 0:
            self.col -= self._step_left()
        elif self.row > 0:
            self.row -= 1
            self.col = len(self.buffer[self.row])

    def move_right(self) -> None:
        if self.col < len(self.buffer[self.row]):
            self.col += self._step_right()
        elif self.row + 1 < len(self.buffer):
            self.row += 1
            self.col = 0

    def history_prev(self) -> None:
        if not self.history:
            return
        self.reviewing = ""
        if self.history_idx < 0:
            self.draft = self.expanded_text()
            self.draft_pasted = bool(self.paste_segments)
            self.history_idx = len(self.history) - 1
        elif self.history_idx > 0:
            self.history_idx -= 1
        entry = self.history[self.history_idx]
        self.buffer = entry.splitlines() or [""]
        self.row = len(self.buffer) - 1
        self.col = len(self.buffer[-1])

    def history_next(self) -> None:
        if self.history_idx < 0:
            return
        self.reviewing = ""
        if self.history_idx + 1 < len(self.history):
            self.history_idx += 1
            entry = self.history[self.history_idx]
            self.buffer = entry.splitlines() or [""]
            self.row = len(self.buffer) - 1
            self.col = len(self.buffer[-1])
        else:
            self.clear()
            self.insert_text(self.draft, from_paste=self.draft_pasted)


def _home(state: ComposerState) -> None:
    state.col = 0


def _end(state: ComposerState) -> None:
    state.col = len(state.buffer[state.row])


_EDIT_KEYS = {
    **dict.fromkeys(("\x1b[H", "\x1bOH", "\x1b[1~", "\x1b[7~"), _home),
    **dict.fromkeys(("\x1b[F", "\x1bOF", "\x1b[4~", "\x1b[8~"), _end),
    "\x1b[3~": ComposerState.delete_forward,
    # Ctrl+arrow, Alt+arrow, Alt+b/f
    **dict.fromkeys(("\x1b[1;5D", "\x1b[1;3D", "\x1bb"), ComposerState.word_left),
    **dict.fromkeys(("\x1b[1;5C", "\x1b[1;3C", "\x1bf"), ComposerState.word_right),
    **dict.fromkeys(("\x1b\x7f", "\x1b\x08"), ComposerState.delete_word_backward),
}
_EDIT_KEYS_RE = re.compile("|".join(re.escape(k) for k in _EDIT_KEYS))


def parse_input_chunk(state: ComposerState, chunk: str) -> list[ComposerEvent]:
    """Feed raw terminal bytes/text into `ComposerState` and return emitted `ComposerEvent`s.

    Crucial Security Invariant: Content inside `\x1b[200~...\x1b[201~` bracketed paste NEVER
    triggers submit (`\r`/`\n` inside paste inserts literal lines into the buffer as data!).
    """
    events: list[ComposerEvent] = []
    while chunk:
        event, chunk = parse_next_event(state, chunk)
        if event is not None:
            events.append(event)
    return events


def parse_next_event(state: ComposerState, chunk: str) -> tuple[ComposerEvent | None, str]:
    """Take in keys up to the first event. The rest must wait: handling the event can change the editor."""
    if state.in_bracketed_paste:
        cleaned = chunk
    else:
        cleaned = _UNSOLICITED_OSC_RE.sub("", chunk)
    cleaned = _MALFORMED_MOUSE_RE.sub("", cleaned)
    events: list[ComposerEvent] = []

    i = 0
    n = len(cleaned)
    while i < n and not events:
        if state.in_bracketed_paste:
            end_idx = cleaned.find(_PASTE_END, i)
            if end_idx == -1:
                state.paste_accum += cleaned[i:]
                i = n
                break
            state.paste_accum += cleaned[i:end_idx]
            state.insert_text(state.paste_accum, from_paste=True)
            state.paste_accum = ""
            state.in_bracketed_paste = False
            i = end_idx + len(_PASTE_END)
            continue

        if cleaned.startswith(_PASTE_START, i):
            state.in_bracketed_paste = True
            state.paste_accum = ""
            i += len(_PASTE_START)
            continue

        # Modified Enter -> multiline newline (Shift+Enter Kitty, tmux modifyOtherKeys, Alt+Enter NEXUS)
        if cleaned.startswith("\x1b[13;2u", i):
            state.insert_newline()
            i += 7
            continue
        if cleaned.startswith("\x1b[27;2;13~", i):
            state.insert_newline()
            i += 10
            continue
        if cleaned.startswith(("\x1b\r", "\x1b\n"), i):
            state.insert_newline()
            i += 2
            continue

        # F6: the one dedicated Approve-once key (Termux extra-keys F6 on the Fold sends the same code).
        # It is only recognised outside a bracketed paste, so pasted bytes can never produce it.
        if cleaned.startswith("\x1b[17~", i):
            events.append(ComposerEvent(kind="approve_once", text="terminal_key_f6"))
            i += 5
            continue

        # Function keys F2..F5 (SS3 \x1bOQ..T and CSI \x1b[12~..15~)
        f_map = (
            ("\x1bOQ", "Workspace"),
            ("\x1bOR", "Inference"),
            ("\x1bOS", "Workforce"),
            ("\x1b[15~", "Evidence"),
            ("\x1b[12~", "Workspace"),
            ("\x1b[13~", "Inference"),
            ("\x1b[14~", "Workforce"),
        )
        matched_fkey = False
        for seq, panel in f_map:
            if cleaned.startswith(seq, i):
                events.append(ComposerEvent(kind="hotkey_panel", panel=panel))
                i += len(seq)
                matched_fkey = True
                break
        if matched_fkey:
            continue

        # Arrow & navigation sequences
        if cleaned.startswith(("\x1b[D", "\x1bOD"), i):
            state.move_left()
            i += 3
            continue
        if cleaned.startswith(("\x1b[C", "\x1bOC"), i):
            state.move_right()
            i += 3
            continue
        if cleaned.startswith(("\x1b[A", "\x1bOA"), i):
            if state.row > 0:
                state.row -= 1
                state.col = min(state.col, len(state.buffer[state.row]))
            else:
                state.history_prev()
            i += 3
            continue
        if cleaned.startswith(("\x1b[B", "\x1bOB"), i):
            if state.row + 1 < len(state.buffer):
                state.row += 1
                state.col = min(state.col, len(state.buffer[state.row]))
            else:
                state.history_next()
            i += 3
            continue
        m_key = _EDIT_KEYS_RE.match(cleaned, i)
        if m_key:
            _EDIT_KEYS[m_key.group()](state)
            i = m_key.end()
            continue
        m_page = re.compile(r"\x1b\[([56])~").match(cleaned, i)
        if m_page:
            events.append(ComposerEvent(kind="scroll", text="up" if m_page.group(1) == "5" else "down"))
            i = m_page.end()
            continue

        # Skip any unknown CSI sequence safely
        if cleaned.startswith("\x1b[", i):
            m_csi = re.match(r"\x1b\[[0-?]*[ -/]*[@-~]", cleaned[i:])
            if m_csi:
                i += len(m_csi.group(0))
                continue

        ch = cleaned[i]
        i += 1
        if ch == "\x03":  # Ctrl+C
            events.append(ComposerEvent(kind="interrupt"))
        elif ch == "\x04":  # Ctrl+D
            if state.is_empty():
                events.append(ComposerEvent(kind="eof"))
        elif ch == "\x10":  # Ctrl+P: the palette helps with the line as it is when the key is pressed
            events.append(ComposerEvent(kind="palette", text=state.current_text()))
        elif ch == "\x0f":  # Ctrl+O
            events.append(ComposerEvent(kind="toggle_details"))
        elif ch == "\x12":  # Ctrl+R
            events.append(ComposerEvent(kind="reverse_search"))
        elif ch == "\x01":  # Ctrl+A
            state.col = 0
        elif ch == "\x05":  # Ctrl+E
            state.col = len(state.buffer[state.row])
        elif ch == "\x15":  # Ctrl+U
            state.delete_to_start()
        elif ch == "\x0b":  # Ctrl+K
            state.delete_to_end()
        elif ch == "\x17":  # Ctrl+W (NEXUS swipe word-delete)
            state.delete_word_backward()
        elif ch in ("\x7f", "\x08"):  # Backspace
            state.backspace()
        elif ch == "\t":  # Tab completion
            events.append(ComposerEvent(kind="complete", text=state.current_text()))
        elif ch in ("\r", "\n"):
            # Mobile keyboard fallback: trailing `\` before Enter continues multiline input!
            cur_ln = state.buffer[state.row]
            if cur_ln.endswith("\\") and state.col == len(cur_ln):
                state.buffer[state.row] = cur_ln[:-1]
                state.col -= 1
                state.insert_newline()
                continue
            if ch == "\r" and i < n and cleaned[i] == "\n":
                i += 1
            full = state.expanded_text()
            shown = state.current_text()
            mode = state.active_mode()
            pastes = state.submitted_pastes(full)
            if state.literal_pasted or any(full.lstrip().startswith(x.strip()) for x in pastes):
                prov = "bracketed_paste"  # the first token came from a paste
            elif pastes and not state.paste_segments:
                prov = "recalled_paste"  # brought back from history: provenance kept inert
            else:
                prov = "mixed" if pastes else "typed"
            line = full.strip()
            # A typed slash command with pasted arguments retains its existing path, except for shell execution.
            if prov != "mixed" or mode != "slash" or line.lower().startswith("/execute"):
                review = pasted_command_mode(line, prov, state.reviewing)
                if review == "review":
                    state.reviewing = line
                    events.append(ComposerEvent(kind="review", text=line, transport_provenance=prov))
                    continue
                if review:
                    mode, prov = review, "reviewed_paste"
                    # History drops final line breaks. Keep the exact reviewed line marked as pasted.
                    full, pastes = line, (line,)
            if full.strip() and state.history[-1:] != [full]:
                state.history.append(full)
            if pastes:
                state.history_pastes[full] = pastes
            state.clear()
            events.append(ComposerEvent(kind="submit", text=full, mode=mode, transport_provenance=prov, display=shown,
                                        pasted=pastes))
        elif ord(ch) >= 0x20:
            state.insert_text(ch, from_paste=False)

    return (events[0] if events else None), cleaned[i:]


def control_input_refusal(text: str, mode: str, provenance: str) -> str:
    """Why this text must not run as a command and must not go to the model either, or "".

    Clipboard contents cannot authorize actions. A reviewed command keeps its provenance.
    """
    if mode in ("slash", "shell") and provenance == "typed":
        return ""
    first_line = text.splitlines()[0].strip() if text else ""
    first_token = first_line.split()[0] if first_line else ""
    looks_like_slash = bool(_SLASH_TOKEN.fullmatch(first_token))
    if provenance == "reviewed_paste" and mode == pasted_command_mode(text, provenance, text) and mode in ("slash", "shell"):
        return ""
    if provenance != "typed" and first_token.lower() in ("/approve", "/deny"):
        return "Type approval decisions directly. A paste cannot grant or deny permission."
    if provenance != "typed" and (looks_like_slash or first_line.startswith("!")) and not text.isprintable():
        return "Paste one command at a time on a single line. Nothing ran or went to chat."
    if not (
        mode in ("slash", "shell")
        or first_line.startswith(("/approve", "/deny"))
        or ("\n" not in text and (looks_like_slash or text.startswith("!")))
    ):
        return ""
    reason = (
        "pasted control commands are not auto-executed"
        if provenance != "typed"
        else "control commands must start at column 1 without leading whitespace"
    )
    return f"Refused control input ({reason}); not sent to model chat."
