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

import re
from dataclasses import dataclass, field

_PASTE_START = "\x1b[200~"
_PASTE_END = "\x1b[201~"
_UNSOLICITED_OSC_RE = re.compile(r"\x1b\]1[01];[^\x07\x1b]*(?:\x07|\x1b\\)")
_MALFORMED_MOUSE_RE = re.compile(r"\x1b\[<[^Mm]*NaN[^Mm]*[Mm]")


@dataclass(frozen=True)
class ComposerEvent:
    kind: str  # "submit" | "interrupt" | "eof" | "palette" | "toggle_details" | "reverse_search" | "hotkey_panel" | "complete" | "noop"
    text: str = ""
    mode: str = "prompt"  # "prompt" | "slash" | "shell"
    transport_provenance: str = "typed"  # "typed" | "bracketed_paste"
    panel: str = ""


@dataclass
class ComposerState:
    buffer: list[str] = field(default_factory=lambda: [""])
    row: int = 0
    col: int = 0
    history: list[str] = field(default_factory=list)
    history_idx: int = -1
    pasted_blocks: dict[str, str] = field(default_factory=dict)
    paste_counter: int = 0
    in_bracketed_paste: bool = False
    paste_accum: str = ""
    literal_pasted: bool = False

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
            if self.is_empty():
                self.literal_pasted = True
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
            self.buffer[self.row] = cur[: self.col - 1] + cur[self.col :]
            self.col -= 1
        elif self.row > 0:
            cur = self.buffer.pop(self.row)
            self.row -= 1
            prev_len = len(self.buffer[self.row])
            self.buffer[self.row] += cur
            self.col = prev_len
        if self.is_empty():
            self.literal_pasted = False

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
            self.col -= 1
        elif self.row > 0:
            self.row -= 1
            self.col = len(self.buffer[self.row])

    def move_right(self) -> None:
        if self.col < len(self.buffer[self.row]):
            self.col += 1
        elif self.row + 1 < len(self.buffer):
            self.row += 1
            self.col = 0

    def history_prev(self) -> None:
        if not self.history:
            return
        if self.history_idx < 0:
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
        if self.history_idx + 1 < len(self.history):
            self.history_idx += 1
            entry = self.history[self.history_idx]
            self.buffer = entry.splitlines() or [""]
            self.row = len(self.buffer) - 1
            self.col = len(self.buffer[-1])
        else:
            self.clear()


def parse_input_chunk(state: ComposerState, chunk: str) -> list[ComposerEvent]:
    """Feed raw terminal bytes/text into `ComposerState` and return emitted `ComposerEvent`s.

    Crucial Security Invariant: Content inside `\x1b[200~...\x1b[201~` bracketed paste NEVER
    triggers submit (`\r`/`\n` inside paste inserts literal lines into the buffer as data!).
    """
    if not chunk:
        return []
    cleaned = _UNSOLICITED_OSC_RE.sub("", chunk)
    cleaned = _MALFORMED_MOUSE_RE.sub("", cleaned)
    events: list[ComposerEvent] = []

    i = 0
    n = len(cleaned)
    while i < n:
        if state.in_bracketed_paste:
            end_idx = cleaned.find(_PASTE_END, i)
            if end_idx == -1:
                state.paste_accum += cleaned[i:]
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
        if cleaned.startswith(("\x1b[H", "\x1bOH"), i):
            state.col = 0
            i += 3
            continue
        if cleaned.startswith(("\x1b[F", "\x1bOF"), i):
            state.col = len(state.buffer[state.row])
            i += 3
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
        elif ch == "\x10":  # Ctrl+P
            events.append(ComposerEvent(kind="palette"))
        elif ch == "\x0f":  # Ctrl+O
            events.append(ComposerEvent(kind="toggle_details"))
        elif ch == "\x12":  # Ctrl+R
            events.append(ComposerEvent(kind="reverse_search"))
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
            mode = state.active_mode()
            prov = "bracketed_paste" if state.literal_pasted else "typed"
            if full.strip():
                state.history.append(full)
            state.clear()
            events.append(ComposerEvent(kind="submit", text=full, mode=mode, transport_provenance=prov))
        elif ord(ch) >= 0x20:
            state.insert_text(ch, from_paste=False)

    return events
