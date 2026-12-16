# Copyright (c) 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Unified diff parser and fuzzy applier for local model fallback edits.

Directly adapted from ``Aider-AI/aider`` (commit ``5dc9490bb35f``,
``Apache-2.0``):
- ``aider/coders/search_replace.py`` (``RelativeIndenter``)
- ``aider/coders/udiff_coder.py`` (``find_diffs``, ``process_fenced_block``,
  ``hunk_to_before_after``, ``normalize_hunk``, ``directly_apply_hunk``,
  ``apply_partial_hunk``, ``apply_hunk``)

Modifications for HORUS:
- Wired ``apply_edit_to_content`` from ``horus.engine.edits`` (vendored from
  Aider ``editblock_coder.py``) and stdlib ``difflib`` instead of external
  ``diff_match_patch`` / ``tqdm``.
- Completed ``RelativeIndenter.make_absolute`` (with Aider's newline-separated
  indent/body format) and wired relative-indent fallback + ``normalize_hunk``
  directly into ``directly_apply_hunk`` / ``apply_hunk``.
- Fixed ``cleanup_pure_whitespace_lines`` slice indexing bug, unclosed fence
  handling in ``process_fenced_block``, consecutive-hunk ``last_path`` propagation
  in ``find_diffs``, and ``strip_all_reasoning_blocks`` pre-filtering.
- A hunk whose lines occur in several places is refused and the places are named. Upstream drops
  context or re-indents until something matches, which can select a neighbouring block.
"""

from __future__ import annotations

import difflib
from typing import Iterable

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks


def _apply_edit_to_content(content: str, before: str, after: str) -> str:
    # Lazy import: horus.engine.edits imports this package (via
    # horus.assimilated.__init__), so a module-level import would be circular.
    from horus.engine.edits import apply_edit_to_content

    return apply_edit_to_content(content, before, after)


class RelativeIndenter:
    """Encode uniform indent deltas cleanly for indentation-tolerant matching."""

    def __init__(self, texts: Iterable[str]) -> None:
        chars: set[str] = set()
        for text in texts:
            chars.update(text)
        arrow = "←"
        if arrow not in chars:
            self.marker = arrow
        else:
            for code in range(0x1000, 0x10000):
                cand = chr(code)
                if cand not in chars and cand not in ("\n", "\r"):
                    self.marker = cand
                    break
            else:
                self.marker = "\x0b"

    def make_relative(self, text: str) -> str:
        """Transform ``text`` to newline-separated relative indent delta + body lines."""
        if self.marker in text:
            raise ValueError(f"Text already contains the outdent marker: {self.marker}")
        lines = text.splitlines(keepends=True)
        output: list[str] = []
        prev_indent = ""
        for line in lines:
            line_without_end = line.rstrip("\n\r")
            len_indent = len(line_without_end) - len(line_without_end.lstrip())
            indent = line[:len_indent]
            change = len_indent - len(prev_indent)
            if change > 0:
                cur_indent = indent[-change:]
            elif change < 0:
                cur_indent = self.marker * -change
            else:
                cur_indent = ""
            output.append(cur_indent + "\n" + line[len_indent:])
            prev_indent = indent
        return "".join(output)

    def make_absolute(self, text: str) -> str:
        """Transform relative-indented text back to absolute indentation."""
        lines = text.splitlines(keepends=True)
        output: list[str] = []
        prev_indent = ""
        for i in range(0, len(lines), 2):
            dent = lines[i].rstrip("\r\n")
            non_indent = lines[i + 1] if i + 1 < len(lines) else ""
            if dent.startswith(self.marker):
                len_outdent = len(dent)
                cur_indent = prev_indent[:-len_outdent] if len_outdent <= len(prev_indent) else ""
            else:
                cur_indent = prev_indent + dent
            if not non_indent.rstrip("\r\n"):
                out_line = non_indent
            else:
                out_line = cur_indent + non_indent
            output.append(out_line)
            prev_indent = cur_indent
        res = "".join(output)
        if self.marker in res:
            raise ValueError("Error transforming text back to absolute indents")
        return res


def cleanup_pure_whitespace_lines(lines: list[str]) -> list[str]:
    """Strip whitespace from blank lines while preserving their original trailing newline."""
    out: list[str] = []
    for line in lines:
        if line.strip():
            out.append(line)
        else:
            out.append(line[len(line.rstrip("\r\n")) :])
    return out


def hunk_to_before_after(
    hunk: list[str], *, lines: bool = False
) -> tuple[str | list[str], str | list[str]]:
    before: list[str] = []
    after: list[str] = []
    for raw_line in hunk:
        if len(raw_line) < 2:
            op = " "
            line = raw_line
        else:
            op = raw_line[0]
            line = raw_line[1:]
        if op == " ":
            before.append(line)
            after.append(line)
        elif op == "-":
            before.append(line)
        elif op == "+":
            after.append(line)
    if lines:
        return before, after
    return "".join(before), "".join(after)


def normalize_hunk(hunk: list[str]) -> list[str]:
    before, after = hunk_to_before_after(hunk, lines=True)
    assert isinstance(before, list) and isinstance(after, list)
    before = cleanup_pure_whitespace_lines(before)
    after = cleanup_pure_whitespace_lines(after)
    return list(difflib.unified_diff(before, after, n=max(len(before), len(after))))[3:]


def _apply_with_relative_indent(content: str, before: str, after: str) -> str | None:
    try:
        ri = RelativeIndenter([content, before, after])
        rel_content = ri.make_relative(content)
        rel_before = ri.make_relative(before)
        rel_after = ri.make_relative(after)
        rel_updated = _apply_edit_to_content(rel_content, rel_before, rel_after)
        return ri.make_absolute(rel_updated)
    except ValueError:
        return None


def directly_apply_hunk(content: str, hunk: list[str]) -> str | None:
    before, after = hunk_to_before_after(hunk)
    assert isinstance(before, str) and isinstance(after, str)
    if not before:
        return None
    before_lines, _ = hunk_to_before_after(hunk, lines=True)
    if len("".join(ln.strip() for ln in before_lines)) < 8 and content.count(before) > 1:
        return None
    from horus.engine.edits import AmbiguousEditError

    try:
        return _apply_edit_to_content(content, before, after)
    except AmbiguousEditError:
        return None  # a looser comparison can only match more places
    except ValueError:
        return _apply_with_relative_indent(content, before, after)


def apply_partial_hunk(
    content: str,
    preceding_context: list[str],
    changes: list[str],
    following_context: list[str],
) -> str | None:
    len_prec = len(preceding_context)
    len_foll = len(following_context)
    use_all = len_prec + len_foll
    for drop in range(use_all + 1):
        use = use_all - drop
        for use_prec in range(len_prec, -1, -1):
            if use_prec > use:
                continue
            use_foll = use - use_prec
            if use_foll > len_foll:
                continue
            this_prec = preceding_context[-use_prec:] if use_prec else []
            this_foll = following_context[:use_foll]
            res = directly_apply_hunk(content, this_prec + changes + this_foll)
            if res is not None:
                return res
    return None


def apply_hunk(content: str, hunk: list[str]) -> str | None:
    normalized = normalize_hunk(hunk) or hunk
    res = directly_apply_hunk(content, normalized)
    if res is not None:
        return res
    if normalized != hunk:
        res = directly_apply_hunk(content, hunk)
        if res is not None:
            return res
    ops = "".join(ln[0] if ln else " " for ln in normalized)
    ops = ops.replace("-", "x").replace("+", "x").replace("\n", " ")
    cur_op = " "
    section: list[str] = []
    sections: list[list[str]] = []
    for idx, op in enumerate(ops):
        if op != cur_op:
            sections.append(section)
            section = []
            cur_op = op
        section.append(normalized[idx])
    sections.append(section)
    if cur_op != " ":
        sections.append([])
    for i in range(2, len(sections), 2):
        res = apply_partial_hunk(content, sections[i - 2], sections[i - 1], sections[i])
        if res is None:
            return None
        content = res
    return content


def process_fenced_block(
    lines: list[str], start_line_num: int
) -> tuple[int, list[tuple[str | None, list[str]]]]:
    end_idx = len(lines)
    for idx in range(start_line_num, len(lines)):
        if lines[idx].startswith("```"):
            end_idx = idx
            break
    block = list(lines[start_line_num:end_idx])
    block.append("@@ @@\n")
    fname: str | None = None
    if len(block) >= 2 and block[0].startswith("--- ") and block[1].startswith("+++ "):
        a_fname = block[0][4:].strip()
        b_fname = block[1][4:].strip()
        if (a_fname.startswith("a/") or a_fname == "/dev/null") and b_fname.startswith("b/"):
            fname = b_fname[2:]
        else:
            fname = b_fname
        block = block[2:]

    edits: list[tuple[str | None, list[str]]] = []
    keeper = False
    hunk: list[str] = []
    for line in block:
        hunk.append(line)
        if len(line) < 2:
            continue
        if line.startswith("+++ ") and len(hunk) >= 2 and hunk[-2].startswith("--- "):
            hunk = hunk[:-3] if len(hunk) >= 3 and hunk[-3] == "\n" else hunk[:-2]
            if hunk and keeper:
                edits.append((fname, hunk))
            hunk = []
            keeper = False
            raw_b = line[4:].strip()
            fname = raw_b[2:] if raw_b.startswith("b/") else raw_b
            continue
        op = line[0]
        if op in "-+":
            keeper = True
            continue
        if op != "@":
            continue
        if not keeper:
            hunk = []
            continue
        hunk = hunk[:-1]
        edits.append((fname, hunk))
        hunk = []
        keeper = False
    return end_idx + 1, edits


def find_diffs(content: str) -> list[tuple[str | None, list[str]]]:
    """Extract ``(path, hunk_lines)`` pairs from fenced `` ```diff `` blocks."""
    clean = strip_all_reasoning_blocks(content or "")
    if not clean:
        return []
    if not clean.endswith("\n"):
        clean += "\n"
    lines = clean.splitlines(keepends=True)
    line_num = 0
    raw_edits: list[tuple[str | None, list[str]]] = []
    while line_num < len(lines):
        if lines[line_num].startswith("```diff"):
            line_num, these = process_fenced_block(lines, line_num + 1)
            raw_edits.extend(these)
        else:
            line_num += 1
    last_path: str | None = None
    resolved: list[tuple[str | None, list[str]]] = []
    for path, hunk in raw_edits:
        if path:
            last_path = path
        else:
            path = last_path
        resolved.append((path, hunk))
    return resolved


def apply_unified_diff_to_content(content: str | None, hunk: list[str]) -> str:
    """Apply a parsed unified diff *hunk* to *content*, or raise ValueError."""
    before_text, after_text = hunk_to_before_after(hunk)
    assert isinstance(before_text, str) and isinstance(after_text, str)
    if content is None:
        if not before_text.strip():
            return after_text
        raise ValueError("Unified diff targets missing file with non-empty context")
    if not before_text.strip():
        return content + after_text
    res = apply_hunk(content, hunk)
    if res is None:
        detail = ""
        try:
            _apply_edit_to_content(content, before_text, after_text)
        except ValueError as exc:
            detail = f": {exc}"
        raise ValueError(f"UnifiedDiff hunk failed to apply cleanly{detail}")
    return res
