# SPDX-License-Identifier: Apache-2.0
# Copyright (c) 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""SEARCH/REPLACE block parsing and fuzzy application.

The fuzzy matching functions below are adapted from Aider-AI's
``aider/coders/editblock_coder.py`` (Apache-2.0, revision 5dc9490bb35f), which is
proven effective with small local models: perfect match, then uniform leading-whitespace
tolerance, then ``...`` elision, then closest edit-distance chunk. Modifications: the
functions are decoupled from aider's Coder class and operate on plain strings; block
parsing uses the ``<<<<<<< SEARCH / ======= / >>>>>>> REPLACE`` convention.
"""

from __future__ import annotations

import math
import re
from difflib import SequenceMatcher

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.opencode_edit_hints import miss_hint, normalize_for_match

SEARCH_TAG = "<<<<<<< SEARCH"
DIVIDER_TAG = "======="
REPLACE_TAG = ">>>>>>> REPLACE"
FILE_RE = re.compile(r"^\s*(?:File|Path|file|path)\s*:\s*(\S.*)$")
FENCE_RE = re.compile(r"^\s*```")


# --- adapted from aider editblock_coder.py (Apache-2.0) ---

def prep(content: str):
    if content and not content.endswith("\n"):
        content += "\n"
    lines = content.splitlines(keepends=True)
    return content, lines


def perfect_replace(whole_lines, part_lines, replace_lines):
    part_tup = tuple(part_lines)
    part_len = len(part_lines)
    for i in range(len(whole_lines) - part_len + 1):
        whole_tup = tuple(whole_lines[i : i + part_len])
        if part_tup == whole_tup:
            res = whole_lines[:i] + replace_lines + whole_lines[i + part_len :]
            return "".join(res)
    return None


def replace_part_with_missing_leading_whitespace(whole_lines, part_lines, replace_lines):
    leading = [len(p) - len(p.lstrip()) for p in part_lines if p.strip()] + [
        len(p) - len(p.lstrip()) for p in replace_lines if p.strip()
    ]
    if leading and min(leading):
        num_leading = min(leading)
        part_lines = [p[num_leading:] if p.strip() else p for p in part_lines]
        replace_lines = [p[num_leading:] if p.strip() else p for p in replace_lines]
    num_part_lines = len(part_lines)
    for i in range(len(whole_lines) - num_part_lines + 1):
        add_leading = match_but_for_leading_whitespace(
            whole_lines[i : i + num_part_lines], part_lines
        )
        if add_leading is None:
            continue
        replace_lines = [add_leading + rline if rline.strip() else rline for rline in replace_lines]
        whole_lines = whole_lines[:i] + replace_lines + whole_lines[i + num_part_lines :]
        return "".join(whole_lines)
    return None


def match_but_for_leading_whitespace(whole_lines, part_lines):
    num = len(whole_lines)
    if not all(whole_lines[i].lstrip() == part_lines[i].lstrip() for i in range(num)):
        return None
    add = set(
        whole_lines[i][: len(whole_lines[i]) - len(part_lines[i])]
        for i in range(num)
        if whole_lines[i].strip()
    )
    if len(add) != 1:
        return None
    return add.pop()


def perfect_or_whitespace(whole_lines, part_lines, replace_lines):
    res = perfect_replace(whole_lines, part_lines, replace_lines)
    if res is not None:
        return res
    res = replace_part_with_missing_leading_whitespace(whole_lines, part_lines, replace_lines)
    if res is not None:
        return res
    return None


def try_dotdotdots(whole, part, replace):
    dots_re = re.compile(r"(^\s*\.\.\.\n)", re.MULTILINE | re.DOTALL)
    part_pieces = re.split(dots_re, part)
    replace_pieces = re.split(dots_re, replace)
    if len(part_pieces) != len(replace_pieces):
        raise ValueError("Unpaired ... in SEARCH/REPLACE block")
    if len(part_pieces) == 1:
        return None
    all_dots_match = all(
        part_pieces[i] == replace_pieces[i] for i in range(1, len(part_pieces), 2)
    )
    if not all_dots_match:
        raise ValueError("Unmatched ... in SEARCH/REPLACE block")
    part_pieces = [part_pieces[i] for i in range(0, len(part_pieces), 2)]
    replace_pieces = [replace_pieces[i] for i in range(0, len(replace_pieces), 2)]
    for part, replace in zip(part_pieces, replace_pieces):
        if not part and not replace:
            continue
        if not part and replace:
            if not whole.endswith("\n"):
                whole += "\n"
            whole += replace
            continue
        if whole.count(part) == 0:
            raise ValueError
        if whole.count(part) > 1:
            raise ValueError
        whole = whole.replace(part, replace, 1)
    return whole


def replace_closest_edit_distance(whole_lines, part, part_lines, replace_lines):
    similarity_thresh = 0.8
    max_similarity = 0
    most_similar_chunk_start = -1
    most_similar_chunk_end = -1
    scale = 0.1
    min_len = math.floor(len(part_lines) * (1 - scale))
    max_len = math.ceil(len(part_lines) * (1 + scale))
    for length in range(min_len, max_len):
        for i in range(len(whole_lines) - length + 1):
            chunk = "".join(whole_lines[i : i + length])
            similarity = SequenceMatcher(None, chunk, part).ratio()
            if similarity > max_similarity and similarity:
                max_similarity = similarity
                most_similar_chunk_start = i
                most_similar_chunk_end = i + length
    if max_similarity < similarity_thresh:
        return None
    modified_whole = (
        whole_lines[:most_similar_chunk_start]
        + replace_lines
        + whole_lines[most_similar_chunk_end:]
    )
    return "".join(modified_whole)


def _unicode_normalized_replace(whole: str, part: str, replace: str) -> str | None:
    norm_whole = normalize_for_match(whole)
    norm_part = normalize_for_match(part)
    if not norm_part or norm_whole.count(norm_part) != 1:
        return None
    idx = norm_whole.find(norm_part)
    if idx < 0:
        return None
    return whole[:idx] + replace + whole[idx + len(norm_part) :]


def replace_most_similar_chunk(whole: str, part: str, replace: str):
    """Best-effort: find `part` in `whole` and replace with `replace`. Returns None on failure."""
    whole, whole_lines = prep(whole)
    part, part_lines = prep(part)
    replace, replace_lines = prep(replace)
    res = perfect_or_whitespace(whole_lines, part_lines, replace_lines)
    if res is not None:
        return res
    if len(part_lines) > 2 and not part_lines[0].strip():
        res = perfect_or_whitespace(whole_lines, part_lines[1:], replace_lines)
        if res is not None:
            return res
    res = _unicode_normalized_replace(whole, part, replace)
    if res is not None:
        return res
    try:
        res = try_dotdotdots(whole, part, replace)
        if res is not None:
            return res
    except ValueError:
        pass
    res = replace_closest_edit_distance(whole_lines, part, part_lines, replace_lines)
    if res is not None:
        return res
    return None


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
    """Apply one SEARCH/REPLACE to file content; raises ValueError if not found or ambiguous."""
    if not search.strip():
        # whole-file replacement / creation
        return replace if replace.endswith("\n") or not replace else replace + "\n"
    # Strict ambiguity guard (S9 contract): an exact SEARCH matching more than one location must be
    # rejected, never silently applied to an arbitrary/fuzzy-best chunk.
    n_exact = content.count(search)
    if n_exact > 1:
        raise ValueError(f"ambiguous SEARCH: matched {n_exact} locations; include more context to disambiguate")
    res = replace_most_similar_chunk(content, search, replace)
    if res is None:
        raise ValueError("SEARCH text not found (even fuzzily) in file")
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
