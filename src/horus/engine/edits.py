# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright (c) 2025 opencode (MIT; exact-match tiers, see below)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""SEARCH/REPLACE block parsing and unambiguous application.

An edit is applied only where its SEARCH text identifies exactly one location. Matching is tried from
strict to tolerant, and a step that finds several candidates is an error, never a guess:

1. exact text;
2. typographic quotes, dashes and spaces treated as ASCII;
3. whole lines that differ only in trailing whitespace;
4. whole lines that differ only by one uniform indent;
5. ``...`` elision.

Steps 1-3 follow ``matchView`` in opencode's ``packages/core/src/tool/plugin/edit.ts`` (MIT, commit
``99632c6fec34``). Steps 4-5 are adapted from Aider-AI's ``aider/coders/editblock_coder.py``
(Apache-2.0, revision 5dc9490bb35f), which takes the first match; here it has to be the only one.
Aider's closest-edit-distance step is left out: upstream returns before reaching it, and between two
near-identical blocks it rewrites whichever one happens to score higher.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.opencode_edit_hints import describe_location, miss_hint, normalize_for_match

SEARCH_TAG = "<<<<<<< SEARCH"
DIVIDER_TAG = "======="
REPLACE_TAG = ">>>>>>> REPLACE"
FILE_RE = re.compile(r"^\s*(?:File|Path|file|path)\s*:\s*(\S.*)$")
FENCE_RE = re.compile(r"^\s*```")
_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+")
_MAX_LISTED = 5


class AmbiguousEditError(ValueError):
    """SEARCH identifies more than one location."""


def _ends_with_newline(text: str) -> str:
    return text if not text or text.endswith("\n") else text + "\n"


def _is_word(ch: str) -> bool:
    return ch.isalnum() or ch == "_"


def _occurrences(content: str, search: str) -> list[int]:
    """Offsets of `search`, skipping hits that start or end inside a longer word (`x = 1` in `x = 10`)."""
    found: list[int] = []
    at = content.find(search)
    while at != -1:
        end = at + len(search)
        splits_word = (at > 0 and _is_word(content[at - 1]) and _is_word(search[0])) or (
            end < len(content) and _is_word(content[end]) and _is_word(search[-1])
        )
        if not splits_word:
            found.append(at)
        at = content.find(search, at + 1)
    return found


def _require_unique(content: str, rows: list[int]) -> None:
    if len(rows) < 2:
        return
    places = "; ".join(describe_location(content, row) for row in rows[:_MAX_LISTED])
    more = f"; and {len(rows) - _MAX_LISTED} more" if len(rows) > _MAX_LISTED else ""
    raise AmbiguousEditError(
        f"ambiguous SEARCH: matched {len(rows)} locations; include more context to disambiguate. "
        f"Nothing was changed. Candidates: {places}{more}"
    )


def _splice(content: str, start: int, end: int, replace: str) -> str:
    """Replace content[start:end], treating a match that covers whole lines as a line replacement."""
    line_start = content.rfind("\n", 0, start) + 1
    lead = content[line_start:start]
    reaches_line_end = content[end - 1] == "\n" or end == len(content) or content[end] == "\n"
    if not reaches_line_end or lead.strip():
        if content[end - 1] == "\n":
            replace = _ends_with_newline(replace)
        return content[:start] + replace + content[end:]
    if content[end - 1] != "\n" and end < len(content):
        end += 1
    body = _ends_with_newline(replace)
    if lead:
        if not body:
            start = line_start  # deleting the line's whole text deletes its indent too
        elif "\n" not in content[start:end].rstrip("\n"):
            # A one-line SEARCH sent without its indent: REPLACE is relative to the same place.
            first, *rest = _LINE_RE.findall(body)
            body = first + "".join(lead + line if line.strip() else line for line in rest)
    if content[end - 1] != "\n":
        body = body.removesuffix("\n")  # keep a missing final newline missing
    return content[:start] + body + content[end:]


def _uniform_indent(whole_lines: list[str], part_lines: list[str]) -> str | None:
    """The indent that turns `part_lines` into `whole_lines`, or None when it is not uniform."""
    if any(w.lstrip() != p.lstrip() for w, p in zip(whole_lines, part_lines)):
        return None
    added = {w[: len(w) - len(p)] for w, p in zip(whole_lines, part_lines) if w.strip()}
    return added.pop() if len(added) == 1 else None


def _replace_lines(content: str, search: str, replace: str) -> str | None:
    """Match whole lines, ignoring trailing whitespace and then one uniform indent."""
    lines = _LINE_RE.findall(_ends_with_newline(content))
    part = _LINE_RE.findall(_ends_with_newline(search))
    body = _LINE_RE.findall(_ends_with_newline(replace))
    windows = range(len(lines) - len(part) + 1)

    def key(line: str) -> str:
        return normalize_for_match(line.rstrip())

    def finish(row: int, new_lines: list[str]) -> str:
        result = "".join([*lines[:row], *new_lines, *lines[row + len(part):]])
        return result if content.endswith("\n") or not content else result.removesuffix("\n")

    keys, part_keys = [key(line) for line in lines], [key(line) for line in part]
    rows = [i for i in windows if keys[i : i + len(part)] == part_keys]
    _require_unique(content, rows)
    if rows:
        return finish(rows[0], body)

    margins = [len(line) - len(line.lstrip()) for line in [*part, *body] if line.strip()]
    margin = min(margins, default=0)
    part = [line[margin:] if line.strip() else line for line in part]
    body = [line[margin:] if line.strip() else line for line in body]
    indents = {i: _uniform_indent(lines[i : i + len(part)], part) for i in windows}
    rows = [i for i, indent in indents.items() if indent is not None]
    _require_unique(content, rows)
    if rows:
        return finish(rows[0], [indents[rows[0]] + line if line.strip() else line for line in body])
    return None


def try_dotdotdots(whole: str, part: str, replace: str) -> str | None:
    """Apply an edit that elides code with ``...`` lines; every piece has to be unique."""
    dots_re = re.compile(r"(^\s*\.\.\.\n)", re.MULTILINE | re.DOTALL)
    part_pieces = re.split(dots_re, _ends_with_newline(part))
    replace_pieces = re.split(dots_re, _ends_with_newline(replace))
    if len(part_pieces) == 1 or len(part_pieces) != len(replace_pieces):
        return None
    if part_pieces[1::2] != replace_pieces[1::2]:
        return None
    for old, new in zip(part_pieces[::2], replace_pieces[::2]):
        if not old and not new:
            continue
        if not old:
            whole = _ends_with_newline(whole) + new
            continue
        if whole.count(old) != 1:
            return None
        whole = whole.replace(old, new, 1)
    return whole


def _apply_unique(content: str, search: str, replace: str) -> str | None:
    hits = _occurrences(content, search)
    if not hits:
        # The normalization maps characters one to one, so offsets stay valid.
        hits = _occurrences(normalize_for_match(content), normalize_for_match(search))
    _require_unique(content, [content.count("\n", 0, at) for at in hits])
    if hits:
        return _splice(content, hits[0], hits[0] + len(search), replace)
    res = _replace_lines(content, search, replace)
    return res if res is not None else try_dotdotdots(content, search, replace)


# --- HORUS block parsing (new code) ---

def parse_search_replace_blocks(text: str) -> list[tuple[str | None, str, str]]:
    """Parse ``<<<<<<< SEARCH ... ======= ... >>>>>>> REPLACE`` blocks from assistant text.

    Returns a list of (path_or_None, search, replace). A ``File: <path>`` line directly
    preceding a block binds the block to that path. Empty SEARCH means "create file".

    The pending label never leaks: a ``File:``-style line is only honored outside fenced
    code blocks, and it is cleared by any intervening fence boundary or non-blank,
    non-block structure — so shell/command fences, later blocks after a fence closes, or
    unlabeled blocks can never inherit a stale path.
    """
    edits: list[tuple[str | None, str, str]] = []
    lines = strip_all_reasoning_blocks(text).splitlines()
    i = 0
    pending_path: str | None = None
    in_fence = False
    while i < len(lines):
        line = lines[i]
        if FENCE_RE.match(line):
            in_fence = not in_fence
            pending_path = None  # fence boundary is structural; never leak across it
            i += 1
            continue
        if not in_fence:
            m = FILE_RE.match(line)
            if m:
                pending_path = m.group(1).strip().strip("`\"'")
                i += 1
                continue
            stripped = line.strip()
            if stripped and not stripped.startswith(SEARCH_TAG):
                pending_path = None  # intervening non-path structure clears the label
        if line.strip().startswith(SEARCH_TAG):
            search_lines: list[str] = []
            j = i + 1
            while j < len(lines) and not lines[j].strip() == DIVIDER_TAG and not lines[j].startswith(DIVIDER_TAG):
                search_lines.append(lines[j])
                j += 1
            if j >= len(lines):
                break  # malformed; stop
            replace_lines: list[str] = []
            j += 1
            while j < len(lines) and not lines[j].strip().startswith(REPLACE_TAG):
                replace_lines.append(lines[j])
                j += 1
            if j >= len(lines):
                break  # malformed; stop
            edits.append((pending_path, "\n".join(search_lines), "\n".join(replace_lines)))
            pending_path = None
            i = j + 1
            continue
        i += 1
    return edits


def apply_edit_to_content(content: str, search: str, replace: str) -> str:
    """Apply one SEARCH/REPLACE to LF text; raises ValueError if SEARCH is missing or ambiguous."""
    if not search.strip():
        # whole-file replacement / creation
        return _ends_with_newline(replace)
    res = _apply_unique(content, search, replace)
    if res is None:
        # Models sometimes add a blank line in front of SEARCH (aider issue #25).
        first, _, rest = search.partition("\n")
        if not first.strip() and rest.strip():
            res = _apply_unique(content, rest, replace)
    if res is None:
        raise ValueError("SEARCH text not found in file")
    return res


def find_similar_lines(search: str, content: str, threshold: float = 0.6, limit: int = 5) -> list[str]:
    """Return the most similar lines of `content` to the SEARCH block (aider-style helper)."""
    search_lines = [l for l in search.splitlines() if l.strip()]
    if not search_lines:
        return []
    content_lines = content.splitlines()
    scored: list[tuple[float, str]] = []
    for cline in content_lines:
        best = max((SequenceMatcher(None, cline, sline).ratio() for sline in search_lines), default=0.0)
        if best >= threshold:
            scored.append((best, cline))
    scored.sort(key=lambda t: -t[0])
    return [line for _, line in scored[:limit]]


def build_edit_miss_hint(content: str, search: str, replace: str = "") -> str:
    """Combine OpenCode line-offset voting hint with Aider line-similarity fallback."""
    op_hint = miss_hint(content, search, replace)
    if op_hint:
        return f" {op_hint}"
    similar = find_similar_lines(search, content)
    if similar:
        return " Closest lines actually in the file:\n" + "\n".join(similar[:5])
    return ""
