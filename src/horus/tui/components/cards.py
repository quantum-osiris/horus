# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Progressive-disclosure tool invocation cards (`Ctrl+O` / `/details`)."""

from __future__ import annotations

from horus.tui.rendering.ansi import clip_to_width, display_width, sanitize_terminal_output
from horus.tui.rendering.chrome import Segment, clip_words, fit_segments
from horus.tui.rendering.theme import RenderProfile
from horus.tui.state.store import ToolCardState


def render_tool_card(card: ToolCardState, profile: RenderProfile, *, force_expand: bool = False) -> str:
    """Render compact 1-line tool card or expanded sanitized details with tail collapsing."""
    cols = profile.columns
    exp = card.expanded or force_expand
    arrow = ("▾" if exp else "▸") if profile.unicode_ok else ("[-]" if exp else "[+]")
    st_tok = {
        "OK": "state_green",
        "DENIED": "state_red",
        "ERROR": "state_red",
        "EXECUTING": "state_amber",
        "PROPOSED": "state_amber",
    }.get(card.status, "fg_muted")

    if profile.is_tty:
        lines = [_framed_header(card, profile, arrow, st_tok, exp)]
    else:  # logs keep the one-line form
        header = (
            f"{arrow} {card.tool_name} · {card.target or 'workspace'} · "
            f"{card.status} · {card.duration_ms}ms · auth:{card.authorization_state}"
        )
        if card.summary and not exp:
            header += f" · {card.summary}"
        lines = [profile.style(st_tok, clip_to_width(header, cols))]

    if exp:
        # Details hang off the card on a gutter, so tool output never reads as the model's answer.
        bar = "│" if profile.unicode_ok else "|"
        gutter = "  " + profile.style("fg_muted", bar) + " "
        body = cols - 4
        if card.sanitized_args:
            lines.append(gutter + profile.style("fg_muted", clip_to_width(f"args: {card.sanitized_args}", body)))
        if card.receipt_id:
            lines.append(gutter + profile.style("slate_blue", clip_to_width(f"receipt: {card.receipt_id}", body)))
        if card.sanitized_output:
            out_lines = sanitize_terminal_output(card.sanitized_output).splitlines()
            if len(out_lines) > 12:
                lines.append(gutter + profile.style("fg_muted", f"... ({len(out_lines) - 10} earlier lines)"))
                out_lines = out_lines[-10:]
            for oln in out_lines:
                lines.append(gutter + clip_to_width(oln, body))
    return "\n".join(lines)


def _framed_header(card: ToolCardState, profile: RenderProfile, arrow: str, st_tok: str, expanded: bool) -> str:
    """`▸ read_file · src/x.py · summary ────── OK · 12ms · auth:AUTHORIZED`, fitted to the width.

    The tool and its target lead; status and duration sit at the right edge of a rule, so a run of
    tool calls lines up. The summary and the authorization state give way first when it is narrow.
    """
    width = max(20, profile.columns - 1)
    sep = " · " if profile.unicode_ok else " | "
    rule = "─" if profile.unicode_ok else "-"
    ell = "…" if profile.unicode_ok else "..."
    summary = card.summary if card.summary and not expanded else ""
    segments = [
        Segment(f"{arrow} {card.tool_name}", 0),
        Segment(card.target or "workspace", 1, clip_words(card.target or "workspace", 24, ellipsis=ell)),
        Segment(summary, 3) if summary else None,
        Segment(card.status, 0),
        Segment(f"{card.duration_ms}ms", 2),
        Segment(f"auth:{card.authorization_state}", 2),
    ]
    present = [seg for seg in segments if seg is not None]
    n_left = 3 if summary else 2

    def parts(forms: list[str | None]) -> tuple[str, str]:
        return sep.join(f for f in forms[:n_left] if f), sep.join(f for f in forms[n_left:] if f)

    def measure(forms: list[str | None]) -> int:
        left, right = parts(forms)
        return display_width(left) + display_width(right) + 3

    left, right = parts(fit_segments(present, width, measure))
    room = width - display_width(left) - display_width(right)
    if room < 3:
        left = clip_words(left, max(4, width - display_width(right) - 3), ellipsis=ell)
        room = width - display_width(left) - display_width(right)
    return f"{profile.style(st_tok, left)} {profile.style('fg_muted', rule * max(1, room - 2))} {profile.style(st_tok, right)}"
