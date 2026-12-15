# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified & intra-line diff renderer without copy-gutter corruption.

Adapted from:
- `earendil-works/pi` (`0799481f2d4e`, MIT) `diff.ts`: intra-line token span emphasis.
- `anomalyco/opencode` (`99632c6fec34`, MIT) `patch-diff.tsx`: responsive width adaptation.
- `openai/codex` (`e9beb27cb011`, Apache-2.0) `ansi-escape/src/lib.rs`: 4-space tab normalization.
"""

from __future__ import annotations

import difflib
from typing import Sequence

from horus.tui.rendering.ansi import clip_to_width, sanitize_terminal_output
from horus.tui.rendering.theme import RenderProfile


def _highlight_intraline_pair(
    old_line: str,
    new_line: str,
    profile: RenderProfile,
) -> tuple[str, str]:
    if profile.color_mode == "none":
        return old_line, new_line
    matcher = difflib.SequenceMatcher(a=old_line, b=new_line)
    old_parts: list[str] = []
    new_parts: list[str] = []
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        a_seg = old_line[i1:i2]
        b_seg = new_line[j1:j2]
        if tag == "equal":
            old_parts.append(a_seg)
            new_parts.append(b_seg)
        else:
            if a_seg:
                old_parts.append(f"\x1b[7m{a_seg}\x1b[27m")
            if b_seg:
                new_parts.append(f"\x1b[7m{b_seg}\x1b[27m")
    return "".join(old_parts), "".join(new_parts)


def render_diff_lines(
    diff_text: str,
    profile: RenderProfile,
    *,
    max_lines: int = 120,
) -> list[str]:
    """Render sanitized unified git diff with semantic colors, intra-line spans, and width clamping."""
    clean = sanitize_terminal_output(diff_text, allow_sgr=False, redact=True, tab_width=4)
    if not clean.strip():
        return [profile.style("fg_muted", "(working tree clean — no source modifications)")]

    raw_lines = clean.splitlines()
    truncated = len(raw_lines) > max_lines
    lines = raw_lines[:max_lines]
    cols = profile.columns
    rendered: list[str] = []

    idx = 0
    while idx < len(lines):
        ln = clip_to_width(lines[idx], cols)
        if ln.startswith(("+++", "---")):
            rendered.append(profile.style("bold", ln))
        elif ln.startswith("@@"):
            rendered.append(profile.style("slate_blue", ln))
        elif (
            ln.startswith("-")
            and not ln.startswith("---")
            and idx + 1 < len(lines)
            and lines[idx + 1].startswith("+")
            and not lines[idx + 1].startswith("+++")
        ):
            nxt = clip_to_width(lines[idx + 1], cols)
            old_hi, new_hi = _highlight_intraline_pair(ln[1:], nxt[1:], profile)
            rendered.append(profile.style("state_red", "-" + old_hi))
            rendered.append(profile.style("state_green", "+" + new_hi))
            idx += 2
            continue
        elif ln.startswith("+"):
            rendered.append(profile.style("state_green", ln))
        elif ln.startswith("-"):
            rendered.append(profile.style("state_red", ln))
        else:
            rendered.append(ln)
        idx += 1

    if truncated:
        rendered.append(
            profile.style("fg_muted", f"... ({len(raw_lines) - max_lines} additional diff lines omitted)")
        )
    return rendered
