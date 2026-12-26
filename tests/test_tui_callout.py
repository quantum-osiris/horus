# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Callouts and the context gauge: glyphs, ASCII and NO_COLOR fallbacks, thresholds, widths."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from horus.protocol.events import AcceptanceState
from horus.tui.rendering.ansi import display_width, strip_ansi
from horus.tui.rendering.callout import CALLOUT_KINDS, context_percent, render_callout, render_context_gauge
from horus.tui.rendering.theme import RenderProfile
from horus.tui.views.inline import render_status_line


def _profile(*, color_mode: str = "truecolor", unicode_ok: bool = True, columns: int = 100) -> RenderProfile:
    return RenderProfile(is_tty=True, color_mode=color_mode, unicode_ok=unicode_ok, is_termux=False, columns=columns, rows=24)


def _code(profile: RenderProfile, token: str) -> str:
    """The escape sequence `profile.style` opens `token` with."""
    styled = profile.style(token, "x")
    return styled[: styled.index("x")]


@pytest.mark.parametrize(
    ("kind", "glyph", "ascii_glyph", "token"),
    [
        ("info", "ℹ", "[i]", "slate_blue"),
        ("note", "ℹ", "[i]", "fg_muted"),
        ("warning", "⚠", "[!]", "state_amber"),
        ("danger", "✖", "[x]", "state_red"),
    ],
)
def test_callout_glyph_colour_and_fallbacks(kind: str, glyph: str, ascii_glyph: str, token: str) -> None:
    text = "Interrupted · input cleared · /exit or Ctrl+D leaves HORUS"
    styled = render_callout(kind, text, _profile())
    assert strip_ansi(styled) == f"{glyph} {text}"
    assert styled.startswith(_code(_profile(), token))
    assert "[" not in strip_ansi(styled).split(" ", 1)[0]  # no bracket notice left in Unicode mode

    assert strip_ansi(render_callout(kind, text, _profile(unicode_ok=False))) == f"{ascii_glyph} {text}"

    plain = render_callout(kind, text, _profile(color_mode="none"))
    assert plain == f"{glyph} {text}"  # NO_COLOR keeps the glyph and drops every escape
    assert "\x1b" not in plain


def test_callout_rejects_unknown_kind() -> None:
    assert set(CALLOUT_KINDS) == {"info", "note", "warning", "danger"}
    with pytest.raises(ValueError, match="unknown callout kind"):
        render_callout("success", "done", _profile())


@pytest.mark.parametrize(
    ("used", "window", "expected", "token"),
    [
        (4_300, 10_000, "ctx 43% ■■■■□□□□□□", "slate_blue"),
        (4_999, 10_000, "ctx 49% ■■■■■□□□□□", "slate_blue"),
        (5_000, 10_000, "ctx 50% ■■■■■□□□□□", "state_amber"),
        (8_000, 10_000, "ctx 80% ■■■■■■■■□□", "state_amber"),
        (8_100, 10_000, "ctx 81% ■■■■■■■■□□", "state_red"),
        (13_000, 10_000, "ctx 130% ■■■■■■■■■■", "state_red"),
        (0, 10_000, "ctx 0% □□□□□□□□□□", "slate_blue"),
    ],
)
def test_gauge_fill_and_threshold_colour(used: int, window: int, expected: str, token: str) -> None:
    gauge = render_context_gauge(used, window, _profile())
    assert strip_ansi(gauge) == expected
    assert gauge.startswith(_code(_profile(), token))


def test_gauge_unknown_window_is_a_dash_not_a_number() -> None:
    assert context_percent(1_234, 0) is None
    assert strip_ansi(render_context_gauge(1_234, 0, _profile())) == "ctx —"
    assert strip_ansi(render_context_gauge(1_234, 0, _profile(unicode_ok=False))) == "ctx -"
    assert render_context_gauge(1_234, -1, _profile(color_mode="none")) == "ctx —"


def test_gauge_ascii_plain_and_numeric_only() -> None:
    assert strip_ansi(render_context_gauge(4_200, 10_000, _profile(unicode_ok=False))) == "ctx 42% ####......"
    assert render_context_gauge(4_200, 10_000, _profile(color_mode="none")) == "ctx 42% ■■■■□□□□□□"
    assert strip_ansi(render_context_gauge(4_200, 10_000, _profile(), bar=False)) == "ctx 42%"


def _controller(*, num_ctx: int = 10_000, used: int = 4_200, state: str = "PROPOSED") -> SimpleNamespace:
    st = SimpleNamespace(
        acceptance_state=SimpleNamespace(value=state),
        policy="single",
        team_parts={},
        mode="inline",
        repo_path="/work/horus",
        repo_branch="main",
        model="qwen2.5-coder:7b",
        engine_id="native_horus",
        procedure_state="IDLE",
    )
    return SimpleNamespace(state=st, num_ctx=num_ctx, context_tokens=lambda: used, chat_only=False)


# The status line itself is the inline console's ruled status bar (horus.tui.rendering.chrome),
# which draws this gauge. Merged with that bar on Dec 26, 2026: these checks keep what this file
# asked of the line (fits, no escapes under NO_COLOR, the gauge by width, a dash for an unknown
# window, a long model name or badge cannot push the gauge off, native_horus is not clipped at 80)
# against the bar's layout, where whole items give way instead of being cut.


@pytest.mark.parametrize("columns", [40, 60, 61, 79, 80, 100, 120])
@pytest.mark.parametrize(
    "kw", [{}, {"color_mode": "none"}, {"unicode_ok": False}], ids=["truecolor", "no-color", "ascii"]
)
def test_status_line_fits_and_shows_the_gauge_by_width(columns: int, kw: dict) -> None:
    profile = _profile(columns=columns, **kw)
    line = render_status_line(_controller(), profile)
    shown = strip_ansi(line)
    assert display_width(shown) <= columns - 1, shown
    if kw.get("color_mode") == "none":
        assert "\x1b" not in line
    bar = "####......" if kw.get("unicode_ok") is False else "■■■■□□□□□□"
    assert shown.startswith(("─ horus", "- horus"))
    if columns < 100:  # the number only: the bar needs the room
        assert "ctx 42%" in shown and bar not in shown
    else:
        assert f"ctx 42% {bar} ~4.2k/10k" in shown
    if columns >= 79:
        assert "native_horus" in shown  # whole, never clipped
    assert "…" not in shown
    badge = "[..] PROPOSED" if kw.get("unicode_ok") is False else "◆ PROPOSED"
    assert shown.endswith(badge)


def test_status_line_unknown_window_shows_dash() -> None:
    shown = strip_ansi(render_status_line(_controller(num_ctx=0), _profile(columns=100)))
    assert shown.endswith("ctx — · ◆ PROPOSED")
    assert "%" not in shown


def test_status_line_long_model_keeps_the_gauge() -> None:
    controller = _controller()
    controller.state.model = "a-very-long-local-model-name-that-would-push-everything-off:latest-q4_K_M"
    shown = strip_ansi(render_status_line(controller, _profile(columns=80)))
    assert display_width(shown) <= 79
    assert shown.endswith("ctx 42% ■■■■□□□□□□ ~4.2k/10k · ◆ PROPOSED")  # the model gives way, the gauge stays
    assert "native_horus" in shown and "…" not in shown


def test_status_line_at_80_keeps_engine_and_a_long_badge() -> None:
    shown = strip_ansi(render_status_line(_controller(), _profile(columns=80)))
    assert shown.startswith("─ horus (main) · qwen2.5-coder:7b · native_horus ─")
    assert shown.endswith(" ctx 42% · ◆ PROPOSED")

    long_badge = strip_ansi(render_status_line(_controller(state="INDEPENDENT_VERIFICATION_PENDING"), _profile(columns=80)))
    assert display_width(long_badge) <= 79
    assert long_badge.endswith(" ctx 42% · ◆ INDEPENDENT_VERIFICATION_PENDING")
    assert "native_horus" in long_badge


@pytest.mark.parametrize("columns", [40, 60, 61, 70, 76, 80])
@pytest.mark.parametrize("unicode_ok", [False, True])
def test_status_line_reserves_space_for_every_acceptance_state(columns: int, unicode_ok: bool) -> None:
    profile = _profile(columns=columns, unicode_ok=unicode_ok)
    for state in AcceptanceState:
        shown = strip_ansi(render_status_line(_controller(state=state.value), profile))
        assert display_width(shown) <= columns, shown
        assert shown.endswith(strip_ansi(profile.state_badge(state.value)))
        if columns > 60:
            assert "ctx 42%" in shown


@pytest.mark.parametrize("columns", [40, 60, 61, 80])
def test_status_line_reserves_space_for_the_chat_badge(columns: int) -> None:
    controller = _controller()
    controller.chat_only = True
    shown = strip_ansi(render_status_line(controller, _profile(columns=columns)))
    assert display_width(shown) <= columns and shown.endswith("CHAT · no project")
