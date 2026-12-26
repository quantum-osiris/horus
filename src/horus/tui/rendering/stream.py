# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Colour for streamed model output: prose shows as it arrives, fenced code a line at a time.

The runtime has already sanitized every delta (no escape sequences get this far). This module only
adds colour (SGR) around that text and never changes a character of it, so copying code out of the
terminal gives exactly what the model wrote. With colour off it returns its input unchanged.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from horus.tui.rendering.theme import RenderProfile

_MAYBE_FENCE = re.compile(r"^ {0,3}(?:`{0,3}|~{0,3})$")
_FENCE_OPEN = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")

_KEYWORDS = frozenset(
    """
    and as assert async await break case catch class const continue def default defer del do done
    elif else enum esac except export extends false False fi finally fn for from func function go
    if impl import in interface is lambda let loop match mod mut new nil None nonlocal not null or
    package pass pub raise return self static struct switch then this throw true True try type
    typeof undefined use var where while with yield
    """.split()
)
_TOKEN = re.compile(
    r"(?P<comment>(?:#|//).*$)"
    r"|(?P<string>\"(?:[^\"\\]|\\.)*\"?|'(?:[^'\\]|\\.)*'?|`[^`]*`?)"
    r"|(?P<number>\b\d[\d_]*(?:\.\d+)?\b)"
    r"|(?P<word>\b[A-Za-z_][A-Za-z0-9_]*\b)"
)
_DIFF_LANGS = frozenset({"diff", "patch", "udiff"})


def highlight_code_line(line: str, profile: RenderProfile, lang: str = "") -> str:
    """Keywords, strings, numbers and comments in colour; diffs by +/- line. Text is unchanged."""
    if profile.color_mode == "none" or not line:
        return line
    if lang.lower() in _DIFF_LANGS:
        if line.startswith("+") and not line.startswith("+++"):
            return profile.style("state_green", line)
        if line.startswith("-") and not line.startswith("---"):
            return profile.style("state_red", line)
        if line.startswith("@@"):
            return profile.style("slate_blue", line)
        return line
    out: list[str] = []
    at = 0
    for match in _TOKEN.finditer(line):
        kind = match.lastgroup
        if kind == "word" and match.group() not in _KEYWORDS:
            continue
        out.append(line[at : match.start()])
        token = {"comment": "fg_muted", "string": "state_green", "number": "slate_blue", "word": "gold_accent"}[kind or ""]
        out.append(profile.style(token, match.group()))
        at = match.end()
    out.append(line[at:])
    return "".join(out)


class StreamFormatter:
    """Feed it deltas, write what it returns, and write `flush()` once the answer ends."""

    def __init__(self, profile: RenderProfile) -> None:
        self.profile = profile
        self.enabled = profile.color_mode != "none"
        self._line = ""  # start of a line that is held back: a fence, or code to colour
        self._live = False  # the rest of this prose line goes straight through
        self._fence = ""  # the fence that opened the current code block
        self._lang = ""

    @property
    def in_code(self) -> bool:
        return bool(self._fence)

    def feed(self, text: str) -> str:
        if not self.enabled or not text:
            return text
        out: list[str] = []
        for ch in text:
            if self._live:
                out.append(ch)
                if ch == "\n":
                    self._live = False
                continue
            if ch == "\n":
                out.append(self._finish(self._line) + "\n")
                self._line = ""
                continue
            self._line += ch
            if not self.in_code and not (_MAYBE_FENCE.match(self._line) or _FENCE_OPEN.match(self._line)):
                out.append(self._line)
                self._line = ""
                self._live = True
        return "".join(out)

    def flush(self) -> str:
        """Whatever is still held back (a last line with no newline)."""
        if not self.enabled:
            return ""
        rest, self._line = self._line, ""
        self._live = False
        return self._finish(rest) if rest else ""

    def _finish(self, line: str) -> str:
        if self.in_code:
            stripped = line.strip()
            if stripped.startswith(self._fence) and not stripped.strip(self._fence[0]):
                self._fence = self._lang = ""
                return self.profile.style("fg_muted", line)
            return highlight_code_line(line, self.profile, self._lang)
        opened = _FENCE_OPEN.match(line)
        if opened and not (opened.group(1)[0] == "`" and "`" in opened.group(2)):
            self._fence = opened.group(1)
            self._lang = (opened.group(2).strip().split() or [""])[0]
            return self.profile.style("fg_muted", line)
        return line
