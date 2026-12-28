# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Terminal escape-injection sanitizer, Unicode display-width engine, and fail-safe state restoration.

Adapted from audited open-source upstream implementations:
- `google-gemini/gemini-cli` (`a637190d501a`, Apache-2.0): `textUtils.ts` (`stripUnsafeCharacters`,
  8-bit C1 CSI `0x9B`, BiDi override neutralization, Thai/Lao SARA AM width) &
  `terminalCapabilityManager.ts` (synchronous `TERMINAL_CLEANUP_SEQUENCE`).
- `earendil-works/pi` (`0799481f2d4e`, MIT): `packages/tui/src/utils.ts` (LRU `visibleWidth`
  cache and safe ANSI SGR reset on line clipping).
- `openai/codex` (`e9beb27cb011`, Apache-2.0): `codex-rs/tui/src/width.rs` (Box Drawing
  `U+2500..U+259F` forced narrow 1-cell width, `usable_content_width` >=40-col floor, tab expansion).
- `anomalyco/opencode` (`99632c6fec34`, MIT): `packages/tui/src/util/renderer.ts` (control-char
  stripping on terminal titles & subprocess streams).
"""

from __future__ import annotations

import atexit
import functools
import os
import re
import signal
import threading
import sys
import unicodedata
from typing import Any

try:
    import termios
except ImportError:  # pragma: no cover - non-POSIX fallback
    termios = None  # type: ignore[assignment]

# Synchronous terminal restoration sequence (exits Kitty/modifyOtherKeys/bracketed-paste/mouse/ restores wrap & cursor)
TERMINAL_CLEANUP_SEQUENCE = (
    "\x1b[<u"
    "\x1b[>4;0m"
    "\x1b[?2004l"
    "\x1b[?1000l"
    "\x1b[?1002l"
    "\x1b[?1003l"
    "\x1b[?1006l"
    "\x1b[?2026l"
    "\x1b[?7h"
    "\x1b[?25h"
    "\x1b[0m"
)

# OSC (ESC ] ... BEL/ST), DCS (ESC P ... ST), SOS/PM/APC (ESC X/^/_ ... ST)
_OSC_DCS_APC_RE = re.compile(
    r"(?:\x1b\]|\x9d).*?(?:\x07|\x1b\\|\x9c|$)"
    r"|(?:\x1b[PX^_]|[\x90\x98\x9e\x9f]).*?(?:\x1b\\|\x9c|$)",
    re.DOTALL,
)
# CSI sequences (7-bit ESC [ and 8-bit 0x9B)
_CSI_RE = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")
# Any remaining two-byte ESC sequence
_ESC_OTHER_RE = re.compile(r"\x1b[@-Z\\-_]")
# Safe SGR-only subset (`ESC [ <digits;> m`)
_SAFE_SGR_RE = re.compile(r"^\x1b\[[0-9;]{0,32}m$")

# Trojan-Source BiDi overrides & C0/C1 control chars (excluding \n and \t)
_BIDI_CODEPOINTS: frozenset[int] = frozenset(
    {*range(0x202A, 0x202F), *range(0x2066, 0x206A), 0x061C, 0x200E, 0x200F}
)

_SECRET_REDACT_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bnt_live_[A-Za-z0-9._~-]+"), "[REDACTED_NEON]"),
    (re.compile(r"\bghp_[A-Za-z0-9]{20,}\b"), "ghp_[REDACTED]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "github_pat_[REDACTED]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"), "sk-[REDACTED]"),
    (re.compile(r"\bsb_secret_[A-Za-z0-9_-]{16,}\b"), "sb_secret_[REDACTED]"),
    (re.compile(r"\bsb_publishable_[A-Za-z0-9_-]{16,}\b"), "sb_publishable_[REDACTED]"),
    (re.compile(r"\bAIza[0-9A-Za-z_-]{30,}\b"), "AIza[REDACTED]"),
    (
        re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"(?i)\b(bearer|token|password|api[_-]?key|secret)\s*[:=]\s*([^\s'\",;]{8,})"), r"\1=[REDACTED]"),
)


def redact_secrets(text: str) -> str:
    """Redact API keys, bearer tokens, private keys, and credentials from display/log text."""
    out = str(text or "")
    for pat, repl in _SECRET_REDACT_PATTERNS:
        out = pat.sub(repl, out)
    return out


def strip_ansi(text: str) -> str:
    """Remove all ANSI/VT100 CSI, OSC, DCS, APC, and 8-bit C1 escape sequences."""
    s = str(text or "")
    s = _OSC_DCS_APC_RE.sub("", s)
    s = _CSI_RE.sub("", s)
    s = _ESC_OTHER_RE.sub("", s)
    return s


def sanitize_terminal_output(
    text: str,
    *,
    allow_sgr: bool = False,
    redact: bool = True,
    tab_width: int = 4,
) -> str:
    """Sanitize untrusted model/tool/subprocess output against terminal escape & BiDi injection.

    Rejects OSC-52 clipboard writes, OSC-8 deceptive links, window title mutations, cursor moves,
    alternate-screen hijacks, 8-bit C1 CSI (`0x9B`), carriage-return line-overwrite attacks, and
    BiDi Trojan-Source overrides.
    """
    s = str(text or "")
    if redact:
        s = redact_secrets(s)
    # Normalize CRLF -> LF, then neutralize bare CR overwrite attacks (`evil\rSAFE`)
    s = s.replace("\r\n", "\n").replace("\r", "")
    # Always strip OSC/DCS/APC/PM/SOS completely (no clipboard/title/hyperlink escapes allowed)
    s = _OSC_DCS_APC_RE.sub("", s)

    if allow_sgr:
        def _keep_safe_sgr(match: re.Match[str]) -> str:
            seq = match.group(0)
            return seq if _SAFE_SGR_RE.match(seq) else ""

        s = _CSI_RE.sub(_keep_safe_sgr, s)
    else:
        s = _CSI_RE.sub("", s)

    s = _ESC_OTHER_RE.sub("", s)
    if tab_width > 0 and "\t" in s:
        s = s.expandtabs(tab_width)

    cleaned_chars: list[str] = []
    for ch in s:
        cp = ord(ch)
        if cp == 0x0A:  # '\n'
            cleaned_chars.append(ch)
        elif cp == 0x1B and allow_sgr:
            cleaned_chars.append(ch)
        elif cp < 0x20 or (0x7F <= cp <= 0x9F) or cp in _BIDI_CODEPOINTS:
            continue
        else:
            cleaned_chars.append(ch)
    return "".join(cleaned_chars)


def _char_cell_width(ch: str) -> int:
    cp = ord(ch)
    if cp < 0x20 or (0x7F <= cp < 0xA0):
        return 0
    if cp < 0x7F:
        return 1
    # Zero-width joiner / variation selectors / BOM
    if cp in (0x200B, 0x200C, 0x200D, 0xFEFF) or (0xFE00 <= cp <= 0xFE0F) or (0xE0100 <= cp <= 0xE01EF):
        return 0
    # Box drawing & block elements + geometric shapes forced 1 cell (`codex` width.rs)
    if 0x2500 <= cp <= 0x259F:
        return 1
    # Thai/Lao SARA AM (`gemini-cli` textUtils.ts)
    if cp in (0x0E33, 0x0EB3):
        return 1
    cat = unicodedata.category(ch)
    if cat in ("Mn", "Me", "Cf"):
        return 0
    eaw = unicodedata.east_asian_width(ch)
    if eaw in ("W", "F"):
        return 2
    # Supplemental emoji / pictographs block
    if 0x1F300 <= cp <= 0x1FAFF:
        return 2
    return 1


@functools.lru_cache(maxsize=4096)
def display_width(text: str) -> int:
    """Compute terminal column display width after stripping ANSI sequences."""
    plain = strip_ansi(text).expandtabs(4)
    if plain.isascii():
        return sum(1 for ch in plain if ord(ch) >= 0x20 and ord(ch) != 0x7F)
    total = 0
    idx = 0
    n = len(plain)
    while idx < n:
        ch = plain[idx]
        w = _char_cell_width(ch)
        # ZWJ emoji cluster coalescing: `A + U+200D + B` occupies width of lead glyph (2), not 2+2
        if idx + 1 < n and ord(plain[idx + 1]) == 0x200D:
            total += max(w, 2)
            while idx + 1 < n and ord(plain[idx + 1]) == 0x200D:
                idx += 2
                while idx + 1 < n and _char_cell_width(plain[idx + 1]) == 0 and ord(plain[idx + 1]) != 0x200D:
                    idx += 1
            idx += 1
            continue
        # Emoji presentation selector U+FE0F widens base symbol to 2 cells
        if idx + 1 < n and ord(plain[idx + 1]) == 0xFE0F and w == 1:
            total += 2
            idx += 2
            continue
        total += w
        idx += 1
    return total


def graphemes(text: str) -> list[str]:
    """Split text into what a person sees as single characters, so editing never cuts one in half."""
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        joins = cp >= 0x20 and _char_cell_width(ch) == 0 or 0x1F3FB <= cp <= 0x1F3FF
        if out and out[-1] >= " ":
            flag = 0x1F1E6 <= cp <= 0x1F1FF and len(out[-1]) == 1 and 0x1F1E6 <= ord(out[-1]) <= 0x1F1FF
            if joins or flag or out[-1].endswith("\u200d"):
                out[-1] += ch
                continue
        out.append(ch)
    return out


def grapheme_width(cluster: str) -> int:
    return 0 if cluster < " " else min(2, display_width(cluster))


def clip_to_width(text: str, max_cols: int, *, ellipsis: str = "…") -> str:
    """Clip a plain or sanitized line to `max_cols` columns without splitting wide CJK/emoji cells."""
    if max_cols <= 0:
        return ""
    plain = strip_ansi(text).expandtabs(4)
    if display_width(plain) <= max_cols:
        return plain
    ell_w = display_width(ellipsis)
    if max_cols <= ell_w:
        return "." * max_cols
    budget = max_cols - ell_w
    out: list[str] = []
    used = 0
    for ch in plain:
        w = _char_cell_width(ch)
        if used + w > budget:
            break
        out.append(ch)
        used += w
    return "".join(out) + ellipsis


def wrap_to_width(text: str, max_cols: int) -> list[str]:
    """Wrap multiline text to `max_cols` terminal columns with CJK/emoji cell accuracy."""
    eff_cols = max(2, int(max_cols))
    wrapped: list[str] = []
    for raw_line in strip_ansi(text).expandtabs(4).splitlines() or [""]:
        if not raw_line:
            wrapped.append("")
            continue
        cur: list[str] = []
        used = 0
        for ch in raw_line:
            w = _char_cell_width(ch)
            if used + w > eff_cols and cur:
                wrapped.append("".join(cur))
                cur = [ch]
                used = w
            else:
                cur.append(ch)
                used += w
        wrapped.append("".join(cur))
    return wrapped


def usable_content_width(total_cols: int, *, reserved_gutter: int = 4, min_cols: int = 40) -> tuple[int, bool]:
    """Return `(content_cols, drop_outer_chrome)` supporting Node Alpha 40-column compact terminals."""
    clamped = max(min_cols, int(total_cols))
    if clamped <= 48:
        return clamped, True
    return max(20, clamped - reserved_gutter), False


class TerminalStateGuard:
    """Crash-safe `termios` and alternate-screen lifecycle manager."""

    def __init__(self, *, use_alt_screen: bool = False, enable_bracketed_paste: bool = True) -> None:
        self.use_alt_screen = bool(use_alt_screen)
        self.enable_bracketed_paste = bool(enable_bracketed_paste)
        self._stdin_fd: int | None = None
        self._stdout_fd: int | None = None
        self._saved_termios: list[Any] | None = None
        self._active = False
        self._entered_alt = False
        self._prev_sigint: Any = None
        self._prev_sigterm: Any = None
        self._prev_handlers: dict[int, Any] = {}

    @staticmethod
    def _on_terminate(signum: int, _frame: Any) -> None:
        # SIGTERM/SIGHUP would end Python on the spot, leaving the terminal raw with echo off.
        # Exiting through SystemExit runs every `finally` and `restore()` on the way out.
        raise SystemExit(128 + signum)

    def enter(self) -> None:
        if self._active:
            return
        try:
            if sys.stdin.isatty():
                self._stdin_fd = sys.stdin.fileno()
                if termios is not None:
                    self._saved_termios = termios.tcgetattr(self._stdin_fd)
            if sys.stdout.isatty():
                self._stdout_fd = sys.stdout.fileno()
        except (OSError, ValueError):
            self._stdin_fd = None
            self._stdout_fd = None

        self._active = True
        atexit.register(self.restore)
        if self._stdin_fd is not None and threading.current_thread() is threading.main_thread():
            for name in ("SIGTERM", "SIGHUP"):  # a `kill`, a closed Termux session, a service stop
                sig = getattr(signal, name, None)
                if sig is None:
                    continue
                try:
                    self._prev_handlers[sig] = signal.signal(sig, self._on_terminate)
                except (ValueError, OSError):
                    pass

        if self._stdout_fd is not None:
            init_seq = ""
            if self.use_alt_screen:
                init_seq += "\x1b[?1049h\x1b[H\x1b[2J"
                self._entered_alt = True
            if self.enable_bracketed_paste:
                init_seq += "\x1b[?2004h"
            if init_seq:
                try:
                    os.write(self._stdout_fd, init_seq.encode("ascii"))
                except OSError:
                    pass

    @property
    def normal_mode(self) -> list[Any] | None:
        """Terminal settings from before HORUS started; None when stdin is not a terminal."""
        return self._saved_termios

    def set_cbreak_no_echoctl(self) -> bool:
        """Disable `ECHOCTL` (`^[[200~` echo on Termux) while keeping line/signal safety or raw input."""
        if self._stdin_fd is None or termios is None or self._saved_termios is None:
            return False
        attrs = termios.tcgetattr(self._stdin_fd)
        echoctl = getattr(termios, "ECHOCTL", 0)
        if echoctl:
            attrs[3] = attrs[3] & ~echoctl
            termios.tcsetattr(self._stdin_fd, termios.TCSADRAIN, attrs)
        return True

    def restore(self) -> None:
        if not self._active:
            return
        self._active = False
        for sig, previous in self._prev_handlers.items():
            try:
                signal.signal(sig, previous)
            except (ValueError, OSError, TypeError):
                pass
        self._prev_handlers.clear()
        if self._stdin_fd is not None and termios is not None and self._saved_termios is not None:
            try:
                termios.tcsetattr(self._stdin_fd, termios.TCSADRAIN, self._saved_termios)
            except OSError:
                pass
        if self._stdout_fd is not None:
            seq = TERMINAL_CLEANUP_SEQUENCE
            if self._entered_alt:
                seq += "\x1b[?1049l"
                self._entered_alt = False
            try:
                os.write(self._stdout_fd, seq.encode("ascii"))
            except OSError:
                pass

    def __enter__(self) -> TerminalStateGuard:
        self.enter()
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.restore()
