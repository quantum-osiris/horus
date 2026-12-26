# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""One-line notices and the context gauge for the inline console.

A callout puts a glyph saying what kind of notice it is in front of the runtime's own words, in
place of the `[bracketed]` notices. The gauge shows how full the model's context window is, and
`ctx —` when the window size is not known, never a made-up number.
"""

from __future__ import annotations

from horus.tui.rendering.theme import RenderProfile

# kind -> (unicode glyph, ascii glyph, theme token)
_CALLOUT_KINDS: dict[str, tuple[str, str, str]] = {
    "info": ("ℹ", "[i]", "slate_blue"),
    "note": ("ℹ", "[i]", "fg_muted"),
    "warning": ("⚠", "[!]", "state_amber"),
    "danger": ("✖", "[x]", "state_red"),
}
CALLOUT_KINDS: tuple[str, ...] = tuple(_CALLOUT_KINDS)

GAUGE_CELLS = 10


def callout_glyph(kind: str, profile: RenderProfile) -> tuple[str, str]:
    """(glyph, theme token) for `kind`, so a caller can wrap long text under the glyph."""
    if kind not in _CALLOUT_KINDS:
        raise ValueError(f"unknown callout kind {kind!r}; expected one of {', '.join(CALLOUT_KINDS)}")
    glyph_u, glyph_a, token = _CALLOUT_KINDS[kind]
    return (glyph_u if profile.unicode_ok else glyph_a), token


def render_callout(kind: str, text: str, profile: RenderProfile) -> str:
    """`<glyph> <text>` styled for `kind` (info, note, warning, danger); ASCII glyphs when Unicode is off."""
    if kind not in _CALLOUT_KINDS:
        raise ValueError(f"unknown callout kind {kind!r}; expected one of {', '.join(CALLOUT_KINDS)}")
    glyph_u, glyph_a, token = _CALLOUT_KINDS[kind]
    glyph = glyph_u if profile.unicode_ok else glyph_a
    return profile.style(token, f"{glyph} {text}")


def context_percent(used_tokens: int, window_tokens: int) -> int | None:
    """Whole percent of the window in use, or None when the window size is unknown (0 or less)."""
    if window_tokens <= 0:
        return None
    return max(0, int(used_tokens)) * 100 // int(window_tokens)


def render_context_gauge(used_tokens: int, window_tokens: int, profile: RenderProfile, *, bar: bool = True) -> str:
    """`ctx 42% ■■■■□□□□□□`, coloured by fill (<50 info, 50-80 warning, >80 danger); `ctx —` if unknown."""
    pct = context_percent(used_tokens, window_tokens)
    if pct is None:
        return profile.style("fg_muted", "ctx —" if profile.unicode_ok else "ctx -")
    token = "slate_blue" if pct < 50 else ("state_amber" if pct <= 80 else "state_red")
    text = f"ctx {pct}%"
    if bar:
        filled = min(GAUGE_CELLS, (pct + 5) // 10)
        full, empty = ("■", "□") if profile.unicode_ok else ("#", ".")
        text += " " + full * filled + empty * (GAUGE_CELLS - filled)
    return profile.style(token, text)
