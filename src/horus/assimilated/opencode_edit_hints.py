# Copyright (c) 2025 opencode
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: MIT
"""Unicode normalization and line-voting edit miss hints.

Directly ported from ``anomalyco/opencode`` (commit ``99632c6fec34``, ``MIT``),
``packages/core/src/tool/plugin/edit.ts``.
Modifications for HORUS:
- Translated TypeScript helpers ``normalizeForMatch`` and ``missHint`` into
  zero-dependency Python >=3.12 stdlib equivalents.
- ``missHint`` shows the first of several equally close places. Here every tied place is shown with
  the code that encloses it, because naming one would point the model at the wrong duplicate.
"""

from __future__ import annotations

import re

_HINT_LINES = 12
_HINT_LINE_LENGTH = 200
_HINT_PLACES = 3

_TRANSLATION = str.maketrans({
    "‘": "'",
    "’": "'",
    "‚": "'",
    "‛": "'",
    "“": '"',
    "”": '"',
    "„": '"',
    "‟": '"',
    "‐": "-",
    "‑": "-",
    "‒": "-",
    "–": "-",
    "—": "-",
    "―": "-",
    "−": "-",
    "\u00a0": " ",
    "\u2002": " ",
    "\u2003": " ",
    "\u2004": " ",
    "\u2005": " ",
    "\u2006": " ",
    "\u2007": " ",
    "\u2008": " ",
    "\u2009": " ",
    "\u200a": " ",
    "\u202f": " ",
    "\u205f": " ",
    "\u3000": " ",
})

_ALNUM_RE = re.compile(r"[0-9A-Za-z_]")


def normalize_for_match(value: str) -> str:
    """Normalize typographic quotes, dashes, and non-breaking spaces to ASCII."""
    return (value or "").translate(_TRANSLATION)


def describe_location(source: str, row: int) -> str:
    """Name a 0-based line by its number and the less-indented lines that enclose it."""
    lines = source.split("\n")
    indent = len(lines[row]) - len(lines[row].lstrip())
    enclosing: list[str] = []
    for line in reversed(lines[:row]):
        if indent == 0:
            break
        width = len(line) - len(line.lstrip())
        if line.strip() and width < indent:
            indent = width
            if _ALNUM_RE.search(line):
                enclosing.append(line.strip()[:60])
    where = " > ".join(reversed(enclosing[-3:]))
    return f"line {row + 1}" + (f" in `{where}`" if where else "")


def miss_hint(source: str, old_string: str, new_string: str = "") -> str | None:
    """Return an actionable diagnostic when ``old_string`` fails to match ``source``.

    1. Detects if ``new_string`` (>=20 chars) is already present ("already applied").
    2. Otherwise performs line-offset voting across whitespace-normalized lines
       (requiring >=50% vote agreement) and returns a contiguous line-numbered snippet.
    """
    view = (source or "").replace("\r\n", "\n")
    replacement = (new_string or "").replace("\r\n", "\n")
    if (
        len(replacement.strip()) >= 20
        and normalize_for_match(replacement) in normalize_for_match(view)
    ):
        return "newString is already in the file, so this edit may already be applied."

    def _key(line: str) -> str:
        return re.sub(r"\s+", " ", normalize_for_match(line)).strip()

    lines = view.split("\n")
    search = (old_string or "").replace("\r\n", "\n").split("\n")
    positions: dict[str, list[int]] = {}
    for index, line in enumerate(lines):
        val = _key(line)
        if not val or not _ALNUM_RE.search(val):
            continue
        positions.setdefault(val, []).append(index)

    votes: dict[int, int] = {}
    wanted = 0
    for offset, line in enumerate(search):
        val = _key(line)
        if not val or not _ALNUM_RE.search(val):
            continue
        wanted += 1
        for index in positions.get(val, ()):
            start_pos = index - offset
            votes[start_pos] = votes.get(start_pos, 0) + 1

    if not votes or wanted == 0:
        return None
    best_count = max(votes.values())
    if best_count * 2 < wanted:
        return None

    def _snippet(best_start: int) -> tuple[int, list[str]]:
        matched = [
            best_start + offset
            for offset, line in enumerate(search)
            if (val := _key(line))
            and 0 <= best_start + offset < len(lines)
            and _key(lines[best_start + offset]) == val
        ]
        start_line = matched[0]
        end_line = min(matched[-1] + 1, start_line + _HINT_LINES)
        return start_line, [
            f"{start_line + idx + 1}: {ln[:_HINT_LINE_LENGTH] + '…' if len(ln) > _HINT_LINE_LENGTH else ln}"
            for idx, ln in enumerate(lines[start_line:end_line])
        ]

    tied = sorted(start for start, count in votes.items() if count == best_count)
    if len(tied) == 1:
        return "\n".join(["The closest lines in the file:", *_snippet(tied[0])[1]])
    out = [f"{len(tied)} places in the file are equally close. Copy the exact lines of the one you mean:"]
    for start in tied[:_HINT_PLACES]:
        first_row, snippet = _snippet(start)
        out += [f"- {describe_location(view, first_row)}:", *snippet]
    return "\n".join(out)
