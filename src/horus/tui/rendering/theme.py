# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI Restrained Design System (Obsidian / Muted Gold / Slate-Blue / ASCII Fallback)."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass

from horus.tui.rendering.ansi import clip_to_width

HORUS_PALETTE: dict[str, dict[str, str]] = {
    "obsidian_bg": {"hex": "#0D1117", "ansi": "\x1b[48;2;13;17;23m", "ansi16": ""},
    "gold_accent": {"hex": "#C9A24D", "ansi": "\x1b[38;2;201;162;77m", "ansi16": "\x1b[33m"},
    "slate_blue": {"hex": "#5E81AC", "ansi": "\x1b[38;2;94;129;172m", "ansi16": "\x1b[36m"},
    "fg_high": {"hex": "#E6EDF3", "ansi": "\x1b[38;2;230;237;243m", "ansi16": "\x1b[37m"},
    "fg_muted": {"hex": "#8B949E", "ansi": "\x1b[38;2;139;148;158m", "ansi16": "\x1b[90m"},
    "state_green": {"hex": "#3FB950", "ansi": "\x1b[38;2;63;185;80m", "ansi16": "\x1b[32m"},
    "state_amber": {"hex": "#D29922", "ansi": "\x1b[38;2;210;153;34m", "ansi16": "\x1b[33m"},
    "state_red": {"hex": "#F85149", "ansi": "\x1b[38;2;248;81;73m", "ansi16": "\x1b[31m"},
    "bold": {"hex": "", "ansi": "\x1b[1m", "ansi16": "\x1b[1m"},
    "reset": {"hex": "", "ansi": "\x1b[0m", "ansi16": "\x1b[0m"},
}


@dataclass(frozen=True)
class RenderProfile:
    is_tty: bool
    color_mode: str  # "truecolor" | "ansi16" | "none"
    unicode_ok: bool
    is_termux: bool
    columns: int
    rows: int

    def style(self, token: str, text: str) -> str:
        if self.color_mode == "none":
            return text
        spec = HORUS_PALETTE.get(token)
        if not spec:
            return text
        code = spec["ansi"] if self.color_mode == "truecolor" else spec["ansi16"]
        if not code:
            return text
        return f"{code}{text}\x1b[0m"

    def state_badge(self, state: str) -> str:
        st = str(state or "").upper()
        if st in {"VERIFIED_SUCCESS", "QUALIFIED", "READY", "ENFORCED", "AVAILABLE", "ACCEPTANCE"}:
            glyph = "●" if self.unicode_ok else "[OK]"
            return self.style("state_green", f"{glyph} {st}")
        if st in {
            "EXECUTING", "VERIFYING", "PROPOSED", "AUTHORIZED", "LIMITED", "IDLE",
            "INTERNAL_CHECKS_PASSED", "INDEPENDENT_VERIFICATION_PENDING",
        }:
            glyph = "◆" if self.unicode_ok else "[..]"
            return self.style("state_amber", f"{glyph} {st}")
        if st in {"FAILED", "BLOCKED", "DENIED", "UNAVAILABLE", "CANCELLED", "REQUALIFICATION_REQUIRED"}:
            glyph = "✖" if self.unicode_ok else "[!!]"
            return self.style("state_red", f"{glyph} {st}")
        glyph = "·" if self.unicode_ok else "-"
        return self.style("fg_muted", f"{glyph} {st}")


def detect_render_profile(
    *,
    force_plain: bool = False,
    columns: int | None = None,
    rows: int | None = None,
) -> RenderProfile:
    is_tty = bool(sys.stdout.isatty()) and not force_plain
    term = os.environ.get("TERM", "")
    no_color = bool(os.environ.get("NO_COLOR")) or term == "dumb" or force_plain
    colorterm = os.environ.get("COLORTERM", "").lower()
    is_termux = bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")

    sz = shutil.get_terminal_size(fallback=(72 if is_termux else 100, 24))
    cols = max(40, int(columns if columns is not None else sz.columns))
    rws = max(12, int(rows if rows is not None else sz.lines))

    if not is_tty or no_color:
        color_mode = "none"
    elif colorterm in ("truecolor", "24bit"):
        color_mode = "truecolor"
    else:
        color_mode = "ansi16"

    enc = (getattr(sys.stdout, "encoding", None) or "utf-8").lower()
    unicode_ok = ("utf" in enc) and term != "dumb" and not bool(os.environ.get("HORUS_ASCII_ONLY"))
    return RenderProfile(
        is_tty=is_tty,
        color_mode=color_mode,
        unicode_ok=unicode_ok,
        is_termux=is_termux,
        columns=cols,
        rows=rws,
    )


def render_startup_banner(
    profile: RenderProfile,
    *,
    substrate_label: str,
    repo_name: str,
    branch: str,
    model: str,
    engine_id: str,
    mode: str,
) -> str:
    """Render compact HORUS startup identity scaling down cleanly to 40-column mobile screens."""
    cols = profile.columns
    eye = "◈" if profile.unicode_ok else "*"
    sep = "·" if profile.unicode_ok else "|"
    rule_ch = "─" if profile.unicode_ok else "-"

    if cols <= 56 or mode == "compact":
        l1 = clip_to_width(f"{eye} HORUS {sep} {substrate_label}", cols)
        l2 = clip_to_width(f"{repo_name}:{branch} {sep} {model}", cols)
        l3 = clip_to_width(f"eng:{engine_id} {sep} /help @file !sh", cols)
        return "\n".join(
            [
                profile.style("gold_accent", l1),
                profile.style("slate_blue", l2),
                profile.style("fg_muted", l3),
            ]
        )

    title = f"{eye} H O R U S  {sep}  Independent Agentic Workforce  {sep}  Agile Defense Systems LLC"
    sub = f"Educated by THOTH {sep} Qualified by Evidence {sep} Governed by Design"
    meta = f"{substrate_label} {sep} repo={repo_name} ({branch}) {sep} model={model} {sep} engine={engine_id} {sep} mode={mode}"
    rule = rule_ch * min(cols, 96)
    return "\n".join(
        [
            profile.style("gold_accent", clip_to_width(title, cols)),
            profile.style("fg_muted", clip_to_width(sub, cols)),
            profile.style("slate_blue", clip_to_width(meta, cols)),
            profile.style("fg_muted", rule),
        ]
    )
