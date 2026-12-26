# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Draws the text being typed, and shows that HORUS is working while a job runs."""

from __future__ import annotations

import shutil
import sys
import threading
import time
from typing import Any, Callable

from horus.tui.rendering.ansi import clip_to_width, display_width, grapheme_width, graphemes, strip_ansi
from horus.tui.rendering.theme import RenderProfile

CONTINUATION = "... "


def _screen_size() -> tuple[int, int]:
    size = shutil.get_terminal_size(fallback=(80, 24))
    return max(8, size.columns), max(2, size.lines)


def lay_out(
    prompt: str, lines: list[str], row: int, col: int, cols: int
) -> tuple[list[tuple[str, int]], tuple[int, int]]:
    """Screen rows with their widths, and where the cursor is. The last column stays empty."""
    rows: list[tuple[str, int]] = []
    cursor = (0, 0)
    for n, line in enumerate(lines):
        text = prompt if n == 0 else CONTINUATION
        x = display_width(strip_ansi(text))
        at = 0
        for cluster in graphemes(line):
            shown = "    " if cluster == "\t" else "" if cluster < " " else cluster
            width = 4 if cluster == "\t" else grapheme_width(cluster)
            if x + width > cols - 1:
                rows.append((text, x))
                text, x = "", 0
            if n == row and at <= col < at + len(cluster):
                cursor = (len(rows), x)
            text += shown
            x += width
            at += len(cluster)
        if n == row and col >= at:
            cursor = (len(rows), x)
        rows.append((text, x))
    return rows, cursor


class PromptPainter:
    """Keeps the editor on screen: redraws it in place, however many rows it takes.

    `hint_fn(columns)` gives one line drawn under the prompt while nothing is typed (the key
    hints). It goes away with the first key and is cleared on submit, so it never reaches the
    scrollback.
    """

    def __init__(self, prompt: str, *, hint_fn: Callable[[int], str] | None = None) -> None:
        self.prompt = prompt
        self.hint_fn = hint_fn
        self._widths: list[int] = []
        self._cursor = (0, 0)
        self._cols = 0
        self._hint_shown = False

    def _to_start(self) -> str:
        """Back to the first row, allowing for rows that a narrower window has folded."""
        cols = _screen_size()[0]
        up, x = self._cursor
        if self._widths and cols < self._cols:
            up = sum(max(1, -(-w // cols)) for w in self._widths[:up]) + x // cols
        return (f"\x1b[{up}A" if up else "") + "\r\x1b[J"

    def paint(self, lines: list[str], row: int, col: int, *, above: str = "") -> None:
        """Draw the editor; `above` is text to leave permanently over it."""
        cols, height = _screen_size()
        rows, (y, x) = lay_out(self.prompt, lines, row, col, cols)
        if len(rows) >= height:  # show the part around the cursor
            first = min(max(0, y - (height - 2) // 2), len(rows) - (height - 1))
            rows, y = rows[first : first + height - 1], y - first
        empty = len(lines) == 1 and not lines[0]
        hint = self.hint_fn(cols) if self.hint_fn is not None and empty and len(rows) + 1 < height else ""
        out = self._to_start() + (above.rstrip("\n").replace("\n", "\r\n") + "\r\n" if above else "")
        out += "\r\n".join(text for text, _ in rows)
        if hint:
            out += "\r\n" + hint
        up = len(rows) - 1 - y + (1 if hint else 0)
        out += (f"\x1b[{up}A" if up else "") + "\r" + (f"\x1b[{x}C" if x else "")
        sys.stdout.write(out)
        sys.stdout.flush()
        self._widths, self._cursor, self._cols = [w for _, w in rows], (y, x), cols
        self._hint_shown = bool(hint)

    def leave(self) -> None:
        """Go to the line below, and leave what was typed in the scrollback."""
        down = len(self._widths) - 1 - self._cursor[0]
        clear_hint = "\x1b[J" if self._hint_shown else ""  # the line below is the hint: wipe it
        sys.stdout.write((f"\x1b[{down}B" if down > 0 else "") + "\r\n" + clear_hint)
        sys.stdout.flush()
        self._widths, self._cursor, self._hint_shown = [], (0, 0), False


class LiveActivity:
    """Output of a running job. While nothing arrives, the last line says what HORUS is waiting for."""

    def __init__(self, profile: RenderProfile, label: str, *, enabled: bool) -> None:
        self.profile = profile
        self.label = label
        self.enabled = enabled
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._started = self._last_output = time.monotonic()
        self._line_open = False
        self._waiting_shown = False

    def __enter__(self) -> LiveActivity:
        if self.enabled:
            self._thread = threading.Thread(target=self._tick, daemon=True)
            self._thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2)
            with self._lock:
                self._erase()
                if self._line_open:
                    sys.stdout.write("\n")
                    self._line_open = False
                sys.stdout.flush()

    def _erase(self) -> None:
        if self._waiting_shown:
            sys.stdout.write("\r\x1b[2K")
            self._waiting_shown = False

    def _tick(self) -> None:
        while not self._stop.wait(0.5):
            with self._lock:
                now = time.monotonic()
                if self._line_open or now - self._last_output < 1 or self._stop.is_set():
                    continue
                text = f"{self.label} · {int(now - self._started)}s · Ctrl+C stops"
                cols = _screen_size()[0]
                self._erase()
                sys.stdout.write(self.profile.style("fg_muted", clip_to_width(text, cols - 1)))
                sys.stdout.flush()
                self._waiting_shown = True

    def stream(self, text: str) -> None:
        """Text that continues where the last text stopped."""
        if not text:
            return
        with self._lock:
            self._erase()
            sys.stdout.write(text)
            sys.stdout.flush()
            self._line_open = not text.endswith("\n")
            self._last_output = time.monotonic()

    def block(self, text: str) -> None:
        """Text on lines of its own."""
        self.stream(("\n" if self._line_open else "") + text.rstrip("\n") + "\n")
