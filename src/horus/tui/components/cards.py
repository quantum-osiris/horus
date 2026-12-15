# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Progressive-disclosure tool invocation cards (`Ctrl+O` / `/details`)."""

from __future__ import annotations

from horus.tui.rendering.ansi import clip_to_width, sanitize_terminal_output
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

    header = (
        f"{arrow} {card.tool_name} · {card.target or 'workspace'} · "
        f"{card.status} · {card.duration_ms}ms · auth:{card.authorization_state}"
    )
    if card.summary and not exp:
        header += f" · {card.summary}"
    lines = [profile.style(st_tok, clip_to_width(header, cols))]

    if exp:
        if card.sanitized_args:
            lines.append(profile.style("fg_muted", clip_to_width(f"    args: {card.sanitized_args}", cols)))
        if card.receipt_id:
            lines.append(profile.style("slate_blue", clip_to_width(f"    receipt: {card.receipt_id}", cols)))
        if card.sanitized_output:
            out_lines = sanitize_terminal_output(card.sanitized_output).splitlines()
            if len(out_lines) > 12:
                lines.append(profile.style("fg_muted", f"    ... ({len(out_lines) - 10} earlier lines)"))
                out_lines = out_lines[-10:]
            for oln in out_lines:
                lines.append(clip_to_width(f"    {oln}", cols))
    return "\n".join(lines)
