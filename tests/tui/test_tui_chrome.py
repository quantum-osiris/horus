# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Console framing: header, status bar, context gauge, notices and code colour.

Checks widths from a 40-column phone to a wide desktop, ASCII and NO_COLOR fallbacks, plain output
when stdout is not a terminal, and the gauge arithmetic. Every value rendered here is passed in;
nothing in the framing may add a reading of its own.
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from screen import Console  # noqa: E402

from horus.tui.commands.registry import COMMAND_SPECS  # noqa: E402
from horus.tui.components.cards import render_tool_card  # noqa: E402
from horus.tui.input.composer import ComposerState, parse_input_chunk  # noqa: E402
from horus.tui.rendering import prompt as prompt_mod  # noqa: E402
from horus.tui.rendering.ansi import clip_to_width, display_width, strip_ansi  # noqa: E402
from horus.tui.rendering.chrome import (  # noqa: E402
    KEY_HINTS,
    WORDMARK,
    ContextUsage,
    Segment,
    clip_words,
    context_warning,
    fit_segments,
    format_tokens,
    render_context_gauge,
    render_key_hints,
    render_notice,
    render_status_bar,
    render_turn_note,
    wrap_words,
)
from horus.tui.rendering.stream import StreamFormatter, highlight_code_line  # noqa: E402
from horus.tui.rendering.theme import RenderProfile, detect_render_profile, render_startup_banner  # noqa: E402
from horus.tui.state.store import ToolCardState  # noqa: E402
from horus.tui.views.inline import render_status_line  # noqa: E402

WIDTHS = (40, 48, 56, 60, 64, 72, 80, 100, 120, 160)
PHONE_NOTE = "Another HORUS is already serving the phone link; it will accept this code."


def _profile(
    cols: int, *, tty: bool = True, colour: str = "truecolor", unicode_ok: bool = True, rows: int = 24
) -> RenderProfile:
    return RenderProfile(
        is_tty=tty,
        color_mode=colour if tty else "none",
        unicode_ok=unicode_ok,
        is_termux=False,
        columns=cols,
        rows=rows,
    )


def _banner(profile: RenderProfile, mode: str = "inline") -> str:
    return render_startup_banner(
        profile,
        substrate_label="Node Beta · WSL2",
        repo_name="osiris",
        branch="untracked",
        model="qwen25c-7b-16k:latest",
        engine_id="native_horus",
        mode=mode,
        context_window=16384,
        policy="single",
        session_id="hsess_0123456789ab",
    )


def _bar(profile: RenderProfile, used: int = 3900, limit: int = 16384, procedure: str = "IDLE") -> str:
    return render_status_bar(
        profile,
        repo_name="osiris",
        branch="untracked",
        model="qwen25c-7b-16k:latest",
        engine="native_horus",
        usage=ContextUsage(used, limit),
        badge=profile.state_badge("PROPOSED"),
        procedure=procedure,
    )


# Numbers and the gauge


@pytest.mark.parametrize(
    ("n", "shown"),
    [(0, "0"), (830, "830"), (999, "999"), (1000, "1k"), (1234, "1.2k"), (9999, "10k"),
     (16384, "16k"), (131072, "131k"), (1_250_000, "1.2M"), (-5, "0")],
)  # fmt: skip
def test_token_counts_are_short_and_exact_below_a_thousand(n: int, shown: str) -> None:
    assert format_tokens(n) == shown


@pytest.mark.parametrize(
    ("used", "limit", "percent", "level"),
    [(0, 16384, 0, "ok"), (8191, 16384, 49, "ok"), (8192, 16384, 50, "warn"), (13107, 16384, 79, "warn"),
     (13271, 16384, 80, "warn"), (13435, 16384, 82, "high"), (16383, 16384, 99, "high"),
     (16384, 16384, 100, "high"), (20000, 16384, 122, "high")],
)  # fmt: skip
def test_context_percent_rounds_down_like_before_and_may_pass_100(used: int, limit: int, percent: int, level: str) -> None:
    usage = ContextUsage(used, limit)
    assert usage.percent == percent == used * 100 // limit  # the old status line's arithmetic
    assert usage.level == level  # the callout gauge's colours: amber from 50%, red above 80%


def test_gauge_is_the_callout_gauge_plus_the_estimate() -> None:
    p = _profile(100, colour="none")
    assert render_context_gauge(ContextUsage(3900, 16384), p) == "ctx 23% ■■□□□□□□□□ ~3.9k/16k"
    assert render_context_gauge(ContextUsage(3900, 16384, estimated=False), p).endswith(" 3.9k/16k")
    assert render_context_gauge(ContextUsage(3900, 16384), p, compact=True) == "ctx 23%"
    assert render_context_gauge(ContextUsage(3900, 0), p) == "ctx —"
    ascii_gauge = render_context_gauge(ContextUsage(3900, 16384), _profile(100, colour="none", unicode_ok=False))
    assert ascii_gauge == "ctx 23% ##........ ~3.9k/16k"
    assert ascii_gauge.isascii()
    for used in (0, 1, 500, 4096, 8191, 12000, 16384, 99999):
        bar = render_context_gauge(ContextUsage(used, 16384), p).split()[2]
        assert len(bar) == 10, (used, bar)


def test_high_context_is_marked_without_colour_and_warned_with_real_commands() -> None:
    high, low = ContextUsage(14100, 16384), ContextUsage(13107, 16384)
    assert render_context_gauge(high, _profile(100, colour="none")) == "ctx 86% ■■■■■■■■■□ ▲ ~14k/16k"
    assert render_context_gauge(high, _profile(100, colour="none", unicode_ok=False), compact=True) == "ctx 86% !"
    assert "▲" not in render_context_gauge(low, _profile(100, colour="none"))
    assert context_warning(low) is None and context_warning(ContextUsage(9000, 0)) is None
    warning = context_warning(high) or ""
    assert "86%" in warning and "estimated" in warning
    named = set(re.findall(r"/[a-z]+", warning))
    assert named == {"/compact", "/context"} and named <= {spec.name for spec in COMMAND_SPECS}


# Status bar


@pytest.mark.parametrize("cols", WIDTHS)
@pytest.mark.parametrize("tty", [True, False])
@pytest.mark.parametrize("unicode_ok", [True, False])
def test_status_bar_fits_every_width_and_keeps_repo_and_state(cols: int, tty: bool, unicode_ok: bool) -> None:
    p = _profile(cols, tty=tty, unicode_ok=unicode_ok)
    line = _bar(p)
    assert "\n" not in line
    assert display_width(line) <= cols - 1  # never the last column, so it cannot wrap
    plain = strip_ansi(line)
    assert "osiris" in plain and "PROPOSED" in plain
    if not unicode_ok:
        assert plain.isascii()


def test_status_bar_gives_way_by_importance_not_mid_word() -> None:
    wide = strip_ansi(_bar(_profile(140)))
    assert "osiris (untracked)" in wide and "qwen25c-7b-16k:latest" in wide and "native_horus" in wide
    assert "ctx 23% ■■□□□□□□□□ ~3.9k/16k" in wide
    hundred = strip_ansi(_bar(_profile(100)))
    assert "qwen25c-7b-16k" in hundred and "native_horus" in hundred and "~3.9k/16k" in hundred
    sixty = strip_ansi(_bar(_profile(60)))
    assert "osiris (untracked)" in sixty and "ctx 23%" in sixty and "■" not in sixty
    forty = strip_ansi(_bar(_profile(40)))
    assert "osiris" in forty and "ctx 23%" in forty and "PROPOSED" in forty
    for line in (wide, hundred, sixty, forty):
        assert "…" not in line  # segments are dropped whole before anything is clipped


def test_status_bar_is_a_rule_on_a_terminal_and_plain_text_elsewhere() -> None:
    framed = strip_ansi(_bar(_profile(100)))
    assert framed.startswith("─ osiris (untracked) ") and "──" in framed and framed.endswith("PROPOSED")
    plain = _bar(_profile(100, tty=False))
    assert "─" not in plain and "\x1b" not in plain
    assert plain.startswith("osiris (untracked) · ")


def test_status_bar_shows_a_running_procedure() -> None:
    assert "EXECUTING" in strip_ansi(_bar(_profile(100), procedure="EXECUTING"))
    assert "IDLE" not in strip_ansi(_bar(_profile(100)))


def test_fit_drops_least_important_rightmost_first_and_never_priority_zero() -> None:
    segs = [Segment("aaaa", 0, "a"), Segment("bbbb", 2), Segment("cccc", 1, "c"), Segment("dddd", 2)]

    def measure(forms: list[str | None]) -> int:
        return len(" ".join(f for f in forms if f))

    assert fit_segments(segs, 100, measure) == ["aaaa", "bbbb", "cccc", "dddd"]
    assert fit_segments(segs, 14, measure) == ["aaaa", "bbbb", "cccc", None]
    assert fit_segments(segs, 9, measure) == ["aaaa", None, "cccc", None]
    assert fit_segments(segs, 6, measure) == ["aaaa", None, "c", None]
    assert fit_segments(segs, 1, measure) == ["a", None, None, None]
    # room freed by a later drop goes back to what gave way earlier
    long_first = [Segment("x" * 30, 1), Segment("bb", 2, "b"), Segment("cc", 0)]
    assert fit_segments(long_first, 10, measure) == [None, "bb", "cc"]


def test_status_line_reads_the_controllers_estimate_against_its_window() -> None:
    state = SimpleNamespace(
        repo_path="/home/osiris/src/horus", repo_branch="main", model="qwen25c-7b-16k:latest",
        engine_id="native_horus", policy="team", team_parts={"p1": {"status": "RUNNING", "engine": "aider"}},
        procedure_state="IDLE", acceptance_state=SimpleNamespace(value="PROPOSED"), mode="inline",
    )  # fmt: skip
    ctrl = SimpleNamespace(state=state, chat_only=False, num_ctx=16384, context_tokens=lambda: 8192)
    line = strip_ansi(render_status_line(ctrl, _profile(140)))
    assert "horus (main)" in line and "native_horus/team [p1:aider]" in line
    assert "50%" in line and "~8.2k/16k" in line


# Header


@pytest.mark.parametrize("cols", WIDTHS)
@pytest.mark.parametrize("tty", [True, False])
@pytest.mark.parametrize("unicode_ok", [True, False])
def test_header_fits_every_width(cols: int, tty: bool, unicode_ok: bool) -> None:
    for mode in ("inline", "compact"):
        banner = _banner(_profile(cols, tty=tty, unicode_ok=unicode_ok), mode)
        assert all(display_width(ln) <= cols for ln in banner.splitlines()), (cols, mode, banner)
        if not unicode_ok:
            assert strip_ansi(banner).isascii()


def test_wordmark_only_where_there_is_room_and_unicode() -> None:
    tall = strip_ansi(_banner(_profile(100, rows=40)))
    assert all(mark in tall for mark in WORDMARK)
    assert len({display_width(ln) for ln in tall.splitlines()}) == 1
    assert "Agile Defense Systems LLC" in tall and "Governed by Design" in tall
    assert WORDMARK[0] not in strip_ansi(_banner(_profile(100, rows=24)))  # a short window keeps it compact
    assert WORDMARK[0] not in strip_ansi(_banner(_profile(80, rows=40)))
    assert WORDMARK[0] not in strip_ansi(_banner(_profile(100, rows=40, unicode_ok=False)))
    assert WORDMARK[0] not in strip_ansi(_banner(_profile(100, rows=40, tty=False)))


def test_header_is_a_card_on_a_terminal_with_the_facts_it_was_given() -> None:
    banner = strip_ansi(_banner(_profile(100)))
    lines = banner.splitlines()
    assert lines[0].startswith("╭─ ◈ H O R U S ") and lines[0].endswith("╮")
    assert lines[-1].startswith("╰") and lines[-1].endswith("╯")
    assert len({display_width(ln) for ln in lines}) == 1  # a closed box
    for fact in ("Node Beta · WSL2", "osiris (untracked)", "qwen25c-7b-16k:latest", "native_horus",
                 "16k window", "hsess_0123456789ab", "Educated by THOTH"):  # fmt: skip
        assert fact in banner
    # nothing that the runtime did not hand over
    for invented in ("Latency", "tok/s", "GB", "Integrity", "Tier-1", "Operational"):
        assert invented not in banner


def test_header_wraps_between_facts_instead_of_cutting_one() -> None:
    narrow = strip_ansi(_banner(_profile(70)))
    assert "Agile Defense Systems LLC" in narrow and "…" not in narrow
    logged = strip_ansi(_banner(_profile(70, tty=False)))
    assert "╭" not in logged and "│" not in logged
    assert "H O R U S" in logged and "model=qwen25c-7b-16k:latest" in logged and "…" not in logged
    assert all(not ln.startswith("·") for ln in logged.splitlines())


def test_compact_header_still_fits_forty_columns_on_termux(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TERMUX_VERSION", "0.118.1")
    banner = render_startup_banner(
        detect_render_profile(columns=40, rows=20),
        substrate_label="Node Alpha · Termux ARM64", repo_name="horus", branch="feat/s10-production-tui",
        model="qwen25c-7b-16k", engine_id="native_horus", mode="compact",
    )  # fmt: skip
    assert all(display_width(ln) <= 40 for ln in banner.splitlines())
    assert "feat/s10-production-tui" in strip_ansi(banner)


# NO_COLOR and non-terminal output


def test_no_color_drops_every_escape_but_keeps_the_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("COLORTERM", "truecolor")
    monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
    p = replace(detect_render_profile(columns=100, rows=24), is_tty=True)
    assert p.color_mode == "none"
    for text in (_banner(p), _bar(p), render_notice(p, PHONE_NOTE), render_turn_note(p, acceptance="PROPOSED")):
        assert "\x1b" not in text
    assert "╭" in _banner(p)


def test_colour_is_only_added_never_changes_the_text() -> None:
    coloured, plain = _profile(100), _profile(100, colour="none")
    assert strip_ansi(_banner(coloured)) == _banner(plain)
    assert strip_ansi(_bar(coloured)) == _bar(plain)
    assert "\x1b[" in _bar(coloured)


# Notices


@pytest.mark.parametrize("cols", WIDTHS)
def test_notices_wrap_at_words_with_a_hanging_indent(cols: int) -> None:
    lines = strip_ansi(render_notice(_profile(cols), PHONE_NOTE)).splitlines()
    assert lines[0].startswith("ℹ ")
    assert all(ln.startswith("  ") for ln in lines[1:])
    assert all(display_width(ln) <= cols - 1 for ln in lines)
    assert " ".join(ln[2:] for ln in lines) == PHONE_NOTE  # every word, none split


def test_notices_are_callouts_one_line_off_a_terminal() -> None:
    assert render_notice(_profile(80, tty=False), PHONE_NOTE) == f"ℹ {PHONE_NOTE}"
    assert strip_ansi(render_notice(_profile(80, unicode_ok=False), "x", kind="warn")) == "[!] x"
    assert strip_ansi(render_notice(_profile(80), "x", kind="error")) == "✖ x"
    assert strip_ansi(render_notice(_profile(80), "x", kind="warn")) == "⚠ x"
    wrapped = strip_ansi(render_notice(_profile(30, unicode_ok=False), PHONE_NOTE)).splitlines()
    assert wrapped[0].startswith("[i] ") and all(ln.startswith("    ") for ln in wrapped[1:])


def test_turn_note_keeps_its_words_and_shows_only_measured_time() -> None:
    logged = render_turn_note(_profile(80, tty=False), acceptance="PROPOSED")
    assert logged == "ℹ proposal recorded · acceptance=PROPOSED · run `/verify` for independent QCA acceptance"
    shown = strip_ansi(render_turn_note(_profile(120), acceptance="PROPOSED", elapsed_s=2.25))
    assert shown == "ℹ proposal recorded · acceptance=PROPOSED · 2.2s · run `/verify` for independent QCA acceptance"
    assert "s ·" not in strip_ansi(render_turn_note(_profile(120), acceptance="PROPOSED"))
    narrow = strip_ansi(render_turn_note(_profile(48), acceptance="PROPOSED", elapsed_s=2.25))
    assert all(display_width(ln) <= 47 for ln in narrow.splitlines())
    assert " ".join(ln[2:] for ln in narrow.splitlines()) == shown[2:]  # wrapped, nothing dropped


# Text fitting


def test_clip_and_wrap_prefer_word_boundaries() -> None:
    assert clip_words("Independent Agentic Workforce", 22) == "Independent Agentic…"
    assert clip_words("qwen25c-7b-16k:latest", 10) == "qwen25c-7…"
    assert clip_words("abc", 3) == "abc"
    assert clip_words("abcdef", 4, ellipsis="...") == "a..."
    assert wrap_words("one two three four", 9) == ["one two", "three", "four"]
    assert wrap_words("abcdefghij", 4) == ["abcd", "efgh", "ij"]
    assert wrap_words("", 10) == [""]


# Key hints


@pytest.mark.parametrize("cols", WIDTHS)
@pytest.mark.parametrize("unicode_ok", [True, False])
def test_key_hints_fit_and_keep_the_essentials(cols: int, unicode_ok: bool) -> None:
    line = render_key_hints(_profile(cols, unicode_ok=unicode_ok))
    plain = strip_ansi(line)
    assert display_width(line) <= cols - 1
    assert "/ commands" in plain and "^D exit" in plain
    if not unicode_ok:
        assert plain.isascii()


def test_key_hints_name_only_keys_the_composer_handles() -> None:
    expected = {"^P": "palette", "^O": "toggle_details", "^R": "reverse_search", "Tab": "complete", "^D": "eof"}
    keys = {"^P": "\x10", "^O": "\x0f", "^R": "\x12", "Tab": "\t", "^D": "\x04"}
    hinted = {key for key, _what, _prio in KEY_HINTS}
    assert hinted - {"/", "@", "!"} == set(expected)
    for key, kind in expected.items():
        events = parse_input_chunk(ComposerState(), keys[key])
        assert [e.kind for e in events] == [kind], key
    assert strip_ansi(render_key_hints(_profile(160))) == (
        "  / commands · @ files · ! shell · Tab complete · ^P palette · ^O details · ^R history · ^D exit"
    )


def test_painter_draws_hints_only_under_an_empty_prompt_and_wipes_them_on_leave(monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.StringIO()
    monkeypatch.setattr(prompt_mod.sys, "stdout", out)
    monkeypatch.setattr(prompt_mod, "_screen_size", lambda: (80, 24))
    painter = prompt_mod.PromptPainter("❯ ", hint_fn=lambda cols: f"HINT{cols}")
    painter.paint([""], 0, 0)
    assert "\r\nHINT80\x1b[1A" in out.getvalue()  # drawn below, cursor back on the prompt
    out.truncate(0), out.seek(0)
    painter.paint(["a"], 0, 1)
    assert "HINT" not in out.getvalue() and "\x1b[J" in out.getvalue()  # repaint clears it
    painter.paint([""], 0, 0)
    out.truncate(0), out.seek(0)
    painter.leave()
    assert out.getvalue() == "\r\n\x1b[J"
    monkeypatch.setattr(prompt_mod, "_screen_size", lambda: (80, 2))
    out.truncate(0), out.seek(0)
    painter.paint([""], 0, 0)
    assert "HINT" not in out.getvalue()  # no room: the prompt comes first


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "math_util.py").write_text("X = 1\n")
    for args in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "i"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def test_console_shows_hints_under_the_empty_prompt_only(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path, cols=100) as con:
        con.wait("^D exit")
        assert con.screen.line() == "❯"
        con.type("hi", "❯ hi")
        assert "^D exit" not in con.screen.text()
        con.keys("\x15")  # Ctrl+U empties the line again
        con.wait(lambda: "^D exit" in con.screen.text())
        con.keys("/help\r")
        con.wait("Keybindings")
        con.wait(lambda: con.screen.line() == "❯" and "^D exit" in con.screen.text())
        assert con.screen.everything().count("^D exit") == 1  # never left behind in the scrollback


# Tool stream


@pytest.mark.parametrize("cols", WIDTHS)
def test_tool_call_header_is_a_rule_with_status_at_the_edge(cols: int) -> None:
    card = ToolCardState(
        call_id="c2", tool_name="exec_bash", target="git status --short", status="OK", duration_ms=340,
        authorization_state="AUTHORIZED", summary="exit 0",
    )  # fmt: skip
    line = render_tool_card(card, _profile(cols))
    plain = strip_ansi(line)
    assert display_width(line) <= cols - 1
    assert plain.startswith("▸ exec_bash") and plain.rstrip().split()[-1] in {"OK", "340ms", "auth:AUTHORIZED"}
    assert " OK" in plain and "─" in plain
    logged = render_tool_card(card, _profile(cols, tty=False))
    assert logged == clip_to_width("▸ exec_bash · git status --short · OK · 340ms · auth:AUTHORIZED · exit 0", cols)


def test_expanded_tool_details_hang_on_a_gutter() -> None:
    card = ToolCardState(
        call_id="c1", tool_name="read_file", target="src/x.py", status="OK", duration_ms=12,
        authorization_state="AUTHORIZED", sanitized_args="path=src/x.py", receipt_id="rcpt_1",
        sanitized_output="\n".join(f"line {i}" for i in range(20)), expanded=True,
    )  # fmt: skip
    for unicode_ok, bar in ((True, "│"), (False, "|")):
        out = strip_ansi(render_tool_card(card, _profile(60, unicode_ok=unicode_ok)))
        lines = out.splitlines()
        assert lines[0].startswith(("▾", "[-]")) and "read_file" in lines[0] and "OK" in lines[0]
        assert all(ln.startswith(f"  {bar} ") for ln in lines[1:])
        assert all(display_width(ln) <= 60 for ln in lines)
        assert "args: path=src/x.py" in out and "receipt: rcpt_1" in out and "(10 earlier lines)" in out


# Streamed output

ANSWER = (
    "Here is the fix:\n"
    "```python\n"
    "def clamp(x, lo, hi):  # keep x inside\n"
    "    return max(lo, min(x, \"hi\" and hi))\n"
    "```\n"
    "And the diff:\n"
    "~~~diff\n"
    "-old\n"
    "+new\n"
    "~~~\n"
    "`inline` code and ``` not a fence ``` stay prose.\n"
    "Done"
)


def _feed(fmt: StreamFormatter, chunks: list[str]) -> tuple[str, list[str]]:
    pieces = [fmt.feed(c) for c in chunks]
    return "".join(pieces) + fmt.flush(), pieces


@pytest.mark.parametrize("size", [1, 2, 3, 5, 7, 13, len(ANSWER)])
def test_stream_colour_never_changes_a_character_however_it_is_split(size: int) -> None:
    chunks = [ANSWER[i : i + size] for i in range(0, len(ANSWER), size)]
    out, _ = _feed(StreamFormatter(_profile(100)), chunks)
    assert strip_ansi(out) == ANSWER
    assert re.search(r"\x1b\[[0-9;]*mdef\x1b\[0m", out)  # the keyword is coloured
    assert "\x1b[38;2;63;185;80m+new\x1b[0m" in out  # an added diff line is green


def test_prose_streams_at_once_and_code_a_line_at_a_time() -> None:
    fmt = StreamFormatter(_profile(100))
    assert fmt.feed("X is") == "X is"
    assert fmt.feed(" one.\n") == " one.\n"
    assert fmt.feed("``") == ""  # could still open a fence
    assert fmt.feed("`py\n").endswith("\n") and fmt.in_code
    assert fmt.feed("x = 1") == ""  # held until the line ends, to colour it
    assert strip_ansi(fmt.feed("\n")) == "x = 1\n"
    assert strip_ansi(fmt.feed("```\nok")) == "```\nok"
    assert not fmt.in_code


def test_stream_colour_is_off_without_colour() -> None:
    fmt = StreamFormatter(_profile(100, colour="none"))
    assert fmt.feed(ANSWER) == ANSWER and fmt.flush() == ""
    assert highlight_code_line("def f(): pass", _profile(100, colour="none")) == "def f(): pass"
