# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI Restrained Design System (Obsidian / Muted Gold / Slate-Blue / ASCII Fallback)."""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from functools import lru_cache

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


# Each theme fills the same semantic tokens, so every view works with every theme.
# (bg, accent, secondary, fg, muted, green, amber, red) as hex; light themes need dark text.
_THEME_COLOURS: dict[str, dict[str, str]] = {
    "horus-dark": {"bg": "#0D1117", "accent": "#C9A24D", "secondary": "#5E81AC", "fg": "#E6EDF3",
                   "muted": "#8B949E", "green": "#3FB950", "amber": "#D29922", "red": "#F85149"},
    "horus-light": {"bg": "#FFFFFF", "accent": "#8A5A00", "secondary": "#0550AE", "fg": "#1F2328",
                    "muted": "#59636E", "green": "#1A7F37", "amber": "#9A6700", "red": "#CF222E"},
    "high-contrast": {"bg": "#000000", "accent": "#FFD700", "secondary": "#00BFFF", "fg": "#FFFFFF",
                      "muted": "#D0D0D0", "green": "#00FF5F", "amber": "#FFAF00", "red": "#FF5F5F"},
    "oled-black": {"bg": "#000000", "accent": "#C9A24D", "secondary": "#6C8EBF", "fg": "#D8DEE4",
                   "muted": "#6E7681", "green": "#2EA043", "amber": "#BB8009", "red": "#DA3633"},
    "gruvbox": {"bg": "#282828", "accent": "#FABD2F", "secondary": "#83A598", "fg": "#EBDBB2",
                "muted": "#A89984", "green": "#B8BB26", "amber": "#FE8019", "red": "#FB4934"},
}
_LIGHT_THEMES = frozenset({"horus-light"})
# accent name -> (hex on dark themes, hex on light themes, 16-colour code)
_ACCENT_COLOURS: dict[str, tuple[str, str, str]] = {
    "blue": ("#58A6FF", "#0550AE", "\x1b[34m"),
    "green": ("#3FB950", "#1A7F37", "\x1b[32m"),
    "violet": ("#BC8CFF", "#6639BA", "\x1b[35m"),
    "cyan": ("#39C5CF", "#1B7C83", "\x1b[36m"),
}
THEME_NAMES: tuple[str, ...] = tuple(_THEME_COLOURS)
ACCENT_NAMES: tuple[str, ...] = ("gold", *_ACCENT_COLOURS)


def _fg(hex_colour: str) -> str:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[38;2;{r};{g};{b}m"


def _bg(hex_colour: str) -> str:
    r, g, b = (int(hex_colour[i : i + 2], 16) for i in (1, 3, 5))
    return f"\x1b[48;2;{r};{g};{b}m"


@lru_cache(maxsize=32)
def palette_for(theme: str = "horus-dark", accent: str = "gold") -> dict[str, dict[str, str]]:
    """Token table for `theme` with `accent` (unknown names fall back to horus-dark / gold)."""
    if theme == "horus-dark" and accent == "gold":
        return HORUS_PALETTE
    c = dict(_THEME_COLOURS.get(theme, _THEME_COLOURS["horus-dark"]))
    light = theme in _LIGHT_THEMES
    bright = theme == "high-contrast"
    accent16 = "\x1b[93m" if bright else "\x1b[33m"
    if accent in _ACCENT_COLOURS:
        dark_hex, light_hex, accent16 = _ACCENT_COLOURS[accent]
        c["accent"] = light_hex if light else dark_hex
    return {
        "obsidian_bg": {"hex": c["bg"], "ansi": _bg(c["bg"]), "ansi16": ""},
        "gold_accent": {"hex": c["accent"], "ansi": _fg(c["accent"]), "ansi16": accent16},
        "slate_blue": {"hex": c["secondary"], "ansi": _fg(c["secondary"]), "ansi16": "\x1b[96m" if bright else "\x1b[36m"},
        "fg_high": {"hex": c["fg"], "ansi": _fg(c["fg"]), "ansi16": "\x1b[30m" if light else ("\x1b[97m" if bright else "\x1b[37m")},
        "fg_muted": {"hex": c["muted"], "ansi": _fg(c["muted"]), "ansi16": "\x1b[37m" if bright else "\x1b[90m"},
        "state_green": {"hex": c["green"], "ansi": _fg(c["green"]), "ansi16": "\x1b[92m" if bright else "\x1b[32m"},
        "state_amber": {"hex": c["amber"], "ansi": _fg(c["amber"]), "ansi16": "\x1b[93m" if bright else "\x1b[33m"},
        "state_red": {"hex": c["red"], "ansi": _fg(c["red"]), "ansi16": "\x1b[91m" if bright else "\x1b[31m"},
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
    theme: str = "horus-dark"
    accent: str = "gold"

    def style(self, token: str, text: str) -> str:
        if self.color_mode == "none":
            return text
        spec = palette_for(self.theme, self.accent).get(token)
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


def _appearance_settings() -> tuple[str, str, bool]:
    """(theme, accent, plain_text) from the operator's settings; defaults if they cannot be read."""
    try:
        from horus.configuration.settings import load_settings, user_config_path

        path = user_config_path()
        stamp = path.stat().st_mtime_ns if path.is_file() else 0
        return _appearance_cached(str(path), stamp)
    except Exception:  # noqa: BLE001 - appearance must never stop the console
        return ("horus-dark", "gold", False)


@lru_cache(maxsize=4)
def _appearance_cached(_path: str, _stamp: int) -> tuple[str, str, bool]:
    from horus.configuration.settings import load_settings

    s = load_settings()
    return (str(s.get("appearance.theme")), str(s.get("appearance.accent")), bool(s.get("appearance.plain_text")))


def detect_render_profile(
    *,
    force_plain: bool = False,
    columns: int | None = None,
    rows: int | None = None,
    theme: str | None = None,
    accent: str | None = None,
) -> RenderProfile:
    set_theme, set_accent, plain_text = _appearance_settings()
    theme = theme or set_theme
    accent = accent or set_accent
    force_plain = force_plain or plain_text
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
    unicode_ok = (
        ("utf" in enc) and term != "dumb" and not bool(os.environ.get("HORUS_ASCII_ONLY")) and not plain_text
    )
    return RenderProfile(
        is_tty=is_tty,
        color_mode=color_mode,
        unicode_ok=unicode_ok,
        is_termux=is_termux,
        columns=cols,
        rows=rws,
        theme=theme,
        accent=accent,
    )


def render_theme_preview(profile: RenderProfile, *, current: tuple[str, str] | None = None) -> str:
    """One sample block per theme, in that theme's colours, so the operator can choose by looking."""
    from dataclasses import replace

    lines: list[str] = []
    for name in THEME_NAMES:
        p = replace(profile, theme=name, accent=profile.accent if current is None else current[1])
        mark = "*" if current and current[0] == name else " "
        lines.append(f"{mark} {p.style('gold_accent', p.style('bold', name))}")
        lines.append("    " + p.style("fg_high", "def repair(total): return sum(total)") + "  " + p.style("fg_muted", "# muted note"))
        lines.append(
            "    " + p.state_badge("VERIFIED_SUCCESS") + "  " + p.state_badge("EXECUTING") + "  "
            + p.state_badge("FAILED") + "  " + p.style("slate_blue", "repo:main · qwen25c-7b")
        )
    return "\n".join(lines)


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
