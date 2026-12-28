# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Console framing: the header card, the status bar, the context gauge and notices.

Everything shown here is a value the runtime already holds (settings, git, the session, the
model's context window). Nothing is filled in: a value HORUS does not know is left out or shown
as ``n/a``. The context figure is the runtime's own estimate, so it is marked with ``~``.

The layout degrades instead of breaking:
- by width: whole segments are shortened or dropped before anything is clipped, and prose wraps
  at word boundaries;
- by encoding: ASCII frames and an ASCII gauge when Unicode is off (``HORUS_ASCII_ONLY``, a
  non-UTF-8 stdout or ``appearance.plain_text``);
- by output: no colour under ``NO_COLOR``, and no frames when stdout is not a terminal, so
  piped output and logs stay plain text.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Callable, Sequence

from horus.tui.rendering.ansi import clip_to_width, display_width, strip_ansi
from horus.tui.rendering.banner import horus_banner

if TYPE_CHECKING:  # pragma: no cover
    from horus.tui.rendering.theme import RenderProfile


# Frames


@dataclass(frozen=True)
class BoxChars:
    tl: str
    tr: str
    bl: str
    br: str
    h: str
    v: str
    lt: str
    rt: str


UNICODE_BOX = BoxChars("╭", "╮", "╰", "╯", "─", "│", "├", "┤")
ASCII_BOX = BoxChars("+", "+", "+", "+", "-", "|", "+", "+")


def box_chars(profile: RenderProfile) -> BoxChars:
    return UNICODE_BOX if profile.unicode_ok else ASCII_BOX


def _sep(profile: RenderProfile) -> str:
    return " · " if profile.unicode_ok else " | "


def _ell(profile: RenderProfile) -> str:
    return "…" if profile.unicode_ok else "..."


# Text fitting


def clip_words(text: str, width: int, *, ellipsis: str = "…") -> str:
    """Shorten `text` to `width` columns, cutting at a space when one is near the end."""
    if display_width(text) <= width:
        return text
    ell = display_width(ellipsis)
    if width <= ell:
        return "." * max(0, width)
    cut = clip_to_width(text, width - ell, ellipsis="")
    space = cut.rfind(" ")
    if space >= max(1, (width * 3) // 5):
        cut = cut[:space].rstrip(" ·|,;:")
    return cut + ellipsis


def wrap_words(text: str, width: int) -> list[str]:
    """Wrap prose at spaces. A single word wider than the line is split, never dropped."""
    width = max(1, int(width))
    lines: list[str] = []
    cur = ""
    for word in text.split():
        candidate = f"{cur} {word}" if cur else word
        if display_width(candidate) <= width:
            cur = candidate
            continue
        if cur:
            lines.append(cur)
        while display_width(word) > width:
            piece = clip_to_width(word, width, ellipsis="")
            lines.append(piece)
            word = word[len(piece) :]
        cur = word
    if cur or not lines:
        lines.append(cur)
    return lines


def wrap_parts(parts: Sequence[str], width: int, sep: str) -> list[str]:
    """Join `parts` with `sep`, starting a new line between parts rather than inside one."""
    lines: list[str] = []
    cur = ""
    for part in parts:
        if not part:
            continue
        candidate = f"{cur}{sep}{part}" if cur else part
        if display_width(candidate) <= width:
            cur = candidate
            continue
        if cur:
            lines.append(cur)
        if display_width(part) <= width:
            cur = part
        else:
            pieces = wrap_words(part, width)
            lines.extend(pieces[:-1])
            cur = pieces[-1]
    if cur or not lines:
        lines.append(cur)
    return lines


@dataclass(frozen=True)
class Segment:
    """One item of a bar. Priority 0 is never dropped; higher numbers go first."""

    text: str
    priority: int = 0
    short: str | None = None  # tried before the segment is dropped
    short_priority: int | None = None  # when to try `short`; defaults to `priority`


def fit_segments(
    segments: Sequence[Segment],
    width: int,
    measure: Callable[[list[str | None]], int],
) -> list[str | None]:
    """Shorten, then drop, the least important segments until `measure` fits in `width`.

    Returns one entry per segment: its text as shown, or None when it was dropped. Within one
    priority the rightmost segment gives way first; a short form is tried before dropping. Once it
    fits, the steps are undone newest first wherever the line still fits, so dropping a long item
    gives its room back to the ones that gave way before it.
    """
    forms: list[str | None] = [s.text for s in segments]
    steps: list[tuple[int, int, int, str]] = []
    for i, seg in enumerate(segments):
        if seg.short is not None and seg.short != seg.text:
            steps.append((seg.priority if seg.short_priority is None else seg.short_priority, 1, i, "short"))
        if seg.priority > 0:
            steps.append((seg.priority, 0, i, "drop"))
    steps.sort(key=lambda s: (-s[0], -s[1], -s[2]))
    applied: list[tuple[int, str | None]] = []  # (index, form before the step)
    for _prio, _order, i, action in steps:
        if measure(forms) <= width:
            break
        if forms[i] is None:
            continue
        applied.append((i, forms[i]))
        forms[i] = segments[i].short if action == "short" else None
    for i, before in reversed(applied):
        trial = list(forms)
        trial[i] = before
        if measure(trial) <= width:
            forms = trial
    return forms


# Numbers


def format_tokens(n: int) -> str:
    """830, 1.2k, 16k, 1.2M: short enough for a status bar, exact below a thousand."""
    n = max(0, int(n))
    if n < 1000:
        return str(n)
    if n < 10_000:
        return f"{n / 1000:.1f}".rstrip("0").rstrip(".") + "k"
    if n < 1_000_000:
        return f"{n // 1000}k"
    return f"{n / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"


# Context gauge. The bar, its thresholds and the "unknown window" dash come from
# horus.tui.rendering.callout, so the console has one gauge; this adds the token label and the
# high-water mark.

CONTEXT_WARN_PERCENT = 50  # amber from here (callout.render_context_gauge)
CONTEXT_HIGH_PERCENT = 80  # red above this


@dataclass(frozen=True)
class ContextUsage:
    """How much of the model's context window the next message would take.

    `used` is the runtime's estimate (`HorusRuntimeController.context_tokens`), `limit` the
    window the session runs with. `estimated` keeps that honest on screen with a `~`.
    """

    used: int
    limit: int
    estimated: bool = True

    @property
    def known(self) -> bool:
        return self.limit > 0

    @property
    def percent(self) -> int:
        """Whole percent in use, rounded down (as the console always showed it); may pass 100."""
        if not self.known:
            return 0
        return max(0, self.used) * 100 // self.limit

    @property
    def level(self) -> str:
        """ok below 50%, warn from 50% to 80%, high above 80% (the callout gauge's colours)."""
        p = self.percent
        if p > CONTEXT_HIGH_PERCENT:
            return "high"
        if p >= CONTEXT_WARN_PERCENT:
            return "warn"
        return "ok"

    def label(self) -> str:
        mark = "~" if self.estimated else ""
        return f"{mark}{format_tokens(self.used)}/{format_tokens(self.limit)}"


def render_context_gauge(usage: ContextUsage, profile: RenderProfile, *, compact: bool = False) -> str:
    """`ctx 42% ■■■■□□□□□□ ~4.2k/10k`, `ctx 42%` when compact, `ctx —` when the window is unknown.

    Above 80% a warning mark follows the red figure, so the state still reads without colour.
    """
    from horus.tui.rendering.callout import render_context_gauge as callout_gauge

    gauge = callout_gauge(usage.used, usage.limit, profile, bar=not compact)
    if not usage.known:
        return gauge
    if usage.level == "high":
        gauge += profile.style("state_red", " ▲" if profile.unicode_ok else " !")
    if compact:
        return gauge
    return f"{gauge} {profile.style('fg_muted', usage.label())}"


# Status bar


def render_status_bar(
    profile: RenderProfile,
    *,
    repo_name: str,
    branch: str,
    model: str,
    engine: str,
    usage: ContextUsage,
    badge: str,
    procedure: str = "IDLE",
    width: int | None = None,
) -> str:
    """One line above the prompt: where, which model, how full, what state.

    On a terminal it is drawn as a rule with the facts set into it; elsewhere it is plain text.
    """
    width = max(20, int(width if width is not None else profile.columns - 1))
    sep = _sep(profile)
    short_model = model.removesuffix(":latest")
    left = [
        Segment(profile.style("fg_high", f"{repo_name} ({branch})"), 0, profile.style("fg_high", repo_name), short_priority=1),
        # The model is also in the header and changes only by /model, so it gives way before the gauge.
        Segment(profile.style("slate_blue", model), 2, profile.style("slate_blue", short_model), short_priority=9),
        Segment(profile.style("fg_muted", engine), 4),
    ]
    if procedure and procedure != "IDLE":
        left.append(Segment(profile.style("state_amber", procedure), 1))
    label = profile.style("fg_muted", usage.label()) if usage.known else ""
    right = [
        # gauge, its token label (joined by a space, not a separator), then the acceptance badge
        Segment(render_context_gauge(usage, profile, compact=False).removesuffix(f" {label}") if label else
                render_context_gauge(usage, profile), 1, render_context_gauge(usage, profile, compact=True),
                short_priority=5),
        Segment(label, 6) if label else Segment("", 6),
        Segment(badge, 0),
    ]
    segments = [*left, *right]
    n_left = len(left)
    framed = profile.is_tty
    rule = "─" if profile.unicode_ok else "-"

    def groups(forms: list[str | None]) -> tuple[str, str]:
        lpart = sep.join(f for f in forms[:n_left] if f)
        gauge, tokens, state = forms[n_left:]
        lead = " ".join(f for f in (gauge, tokens) if f)
        rpart = sep.join(f for f in (lead, state) if f)
        return lpart, rpart

    def measure(forms: list[str | None]) -> int:
        lpart, rpart = groups(forms)
        if not framed:
            return display_width(lpart) + display_width(sep) + display_width(rpart)
        return display_width(lpart) + display_width(rpart) + 5  # "─ " left " ─ " right, at the least

    forms = fit_segments(segments, width, measure)
    lpart, rpart = groups(forms)
    if not framed:
        line = f"{lpart}{sep}{rpart}" if lpart and rpart else lpart or rpart
        return line if display_width(line) <= width else clip_words(line, width, ellipsis=_ell(profile))
    room = width - display_width(lpart) - display_width(rpart)
    if room < 5:  # still too wide: the badge stays whole, the left side is clipped at a word or goes
        avail = width - display_width(rpart) - 5
        lpart = profile.style("fg_high", clip_words(lpart, avail, ellipsis=_ell(profile))) if avail >= 4 else ""
        room = width - display_width(lpart) - display_width(rpart)
    if not lpart:
        lead = f"{profile.style('fg_muted', rule)} "
        return f"{lead}{rpart}" if display_width(rpart) + 2 <= width else rpart
    return f"{profile.style('fg_muted', rule)} {lpart} {profile.style('fg_muted', rule * max(1, room - 4))} {rpart}"


def context_warning(usage: ContextUsage) -> str | None:
    """What to say once the next message would take most of the window; None below that."""
    if not usage.known or usage.level != "high":
        return None
    return (
        f"Context is about {usage.percent}% full ({usage.label()} tokens, estimated). "
        "/compact shortens older tool output; /context shows what is using it."
    )


# Key hints under an empty prompt. Only keys the composer handles (horus.tui.input.composer).
KEY_HINTS: tuple[tuple[str, str, int], ...] = (
    # (key, what it does, priority: 0 stays longest)
    ("/", "commands", 0),
    ("@", "files", 2),
    ("!", "shell", 2),
    ("Tab", "complete", 1),
    ("^P", "palette", 1),
    ("^O", "details", 3),
    ("^R", "history", 3),
    ("^D", "exit", 0),
)


def render_key_hints(profile: RenderProfile, columns: int | None = None) -> str:
    """One muted line of real keybindings, fitted to the width by dropping the least used."""
    width = max(10, int(columns if columns is not None else profile.columns) - 1)
    sep = _sep(profile)
    segments = [
        Segment(f"{profile.style('gold_accent', key)} {profile.style('fg_muted', what)}", prio)
        for key, what, prio in KEY_HINTS
    ]

    def measure(forms: list[str | None]) -> int:
        return 2 + display_width(sep.join(f for f in forms if f))

    forms = fit_segments(segments, width, measure)
    line = "  " + profile.style("fg_muted", sep).join(f for f in forms if f)
    return line if display_width(line) <= width else clip_words(strip_ansi(line), width, ellipsis=_ell(profile))


# Notices

# Notice kinds map onto the callout kinds (horus.tui.rendering.callout): one set of glyphs.
_NOTICE_KINDS = {"info": "info", "ok": "info", "note": "note", "warn": "warning", "warning": "warning",
                 "error": "danger", "danger": "danger"}  # fmt: skip


def render_notice(profile: RenderProfile, text: str, *, kind: str = "info") -> str:
    """A system message as a callout: its glyph, then the text wrapped under a hanging indent.

    Off a terminal it is the one-line callout, so logs keep one line per notice.
    """
    from horus.tui.rendering.callout import callout_glyph, render_callout

    ckind = _NOTICE_KINDS.get(kind, "info")
    if not profile.is_tty:
        return render_callout(ckind, text, profile)
    glyph, tok = callout_glyph(ckind, profile)
    indent = " " * (display_width(glyph) + 1)
    lines = wrap_words(text, max(10, profile.columns - 1 - len(indent)))
    out = [f"{profile.style(tok, glyph)} {profile.style(tok, lines[0])}"]
    out.extend(f"{indent}{profile.style(tok, ln)}" for ln in lines[1:])
    return "\n".join(out)


def render_turn_note(profile: RenderProfile, *, acceptance: str, elapsed_s: float | None = None) -> str:
    """What follows every answer: it is a proposal until `/verify` accepts it."""
    parts = ["proposal recorded", f"acceptance={acceptance}"]
    if elapsed_s is not None:  # wall time of this turn, measured by the console
        parts.append(f"{elapsed_s:.1f}s")
    parts.append("run `/verify` for independent QCA acceptance")
    return render_notice(profile, _sep(profile).join(parts), kind="note")


# Header card


@dataclass(frozen=True)
class HeaderFacts:
    substrate: str
    repo_name: str
    branch: str
    model: str
    engine_id: str
    mode: str
    context_window: int | None = None
    policy: str | None = None
    session_id: str | None = None


TITLE_WIDE = "H O R U S"
# The HORUS wordmark, drawn only on a Unicode terminal with room for it (WORDMARK_MIN_*).
WORDMARK = (
    "██╗  ██╗ ██████╗ ██████╗ ██╗   ██╗███████╗",
    "██║  ██║██╔═══██╗██╔══██╗██║   ██║██╔════╝",
    "███████║██║   ██║██████╔╝██║   ██║███████╗",
    "██╔══██║██║   ██║██╔══██╗██║   ██║╚════██║",
    "██║  ██║╚██████╔╝██║  ██║╚██████╔╝███████║",
    "╚═╝  ╚═╝ ╚═════╝ ╚═╝  ╚═╝ ╚═════╝ ╚══════╝",
)
WORDMARK_MIN_COLUMNS = 90
WORDMARK_MIN_ROWS = 30
TITLE_LINE = "Independent Agentic Workforce · Agile Defense Systems LLC"
TAGLINE = "Educated by THOTH · Qualified by Evidence · Governed by Design"
HEADER_MAX_WIDTH = 96


def _fields(facts: HeaderFacts, sep: str = " · ") -> list[tuple[str, str]]:
    engine = facts.engine_id + (f"{sep}{facts.policy}" if facts.policy and facts.policy != "single" else "")
    fields = [
        ("node", facts.substrate),
        ("repo", f"{facts.repo_name} ({facts.branch})"),
        ("model", facts.model),
        ("engine", engine),
        ("mode", facts.mode),
    ]
    if facts.context_window:
        fields.append(("context", f"{format_tokens(facts.context_window)} window"))
    if facts.session_id:
        fields.append(("session", facts.session_id))
    return fields


def _ascii(profile: RenderProfile, text: str) -> str:
    return text if profile.unicode_ok else text.replace(" · ", " | ")


def render_header(profile: RenderProfile, facts: HeaderFacts) -> str:
    """The launch header: a framed card on a terminal, compact lines on a phone, plain text in logs."""
    if not profile.unicode_ok:
        facts = HeaderFacts(**{k: _ascii(profile, v) if isinstance(v, str) else v for k, v in vars(facts).items()})
    ell = _ell(profile)
    cols = profile.columns
    eye = "◈" if profile.unicode_ok else "*"
    sep = _sep(profile)
    rule = "─" if profile.unicode_ok else "-"

    if cols <= 56 or facts.mode == "compact":
        width = cols
        line1 = clip_words(f"{eye} HORUS{sep}{facts.substrate}", width, ellipsis=ell)
        repo = f"{facts.repo_name} ({facts.branch})"
        line2 = wrap_parts([repo, facts.model], width, sep)
        ctx = f"{format_tokens(facts.context_window)} window" if facts.context_window else ""
        line3 = wrap_parts([facts.engine_id, ctx, "/help @file !sh"], width, sep)
        out = [profile.style("gold_accent", profile.style("bold", line1))]
        out += [profile.style("slate_blue", clip_words(ln, width, ellipsis=ell)) for ln in line2]
        out += [profile.style("fg_muted", clip_words(ln, width, ellipsis=ell)) for ln in line3]
        if profile.is_tty:
            out.append(profile.style("fg_muted", rule * min(width - 1, HEADER_MAX_WIDTH)))
        return "\n".join(out)

    if not profile.is_tty:  # piped or logged: plain lines that wrap between facts
        width = min(cols, HEADER_MAX_WIDTH)
        title = wrap_parts([f"{eye} {TITLE_WIDE}", *_ascii(profile, TITLE_LINE).split(sep)], width, sep)
        tag = wrap_parts(_ascii(profile, TAGLINE).split(sep), width, sep)
        meta = wrap_parts([f"{k}={v}" for k, v in _fields(facts, sep)], width, sep)
        out = [profile.style("gold_accent", ln) for ln in title]
        out += [profile.style("fg_muted", ln) for ln in tag]
        out += [profile.style("slate_blue", ln) for ln in meta]
        out.append(profile.style("fg_muted", rule * width))
        return "\n".join(out)

    b = box_chars(profile)
    width = min(cols - 1, HEADER_MAX_WIDTH)
    inner = width - 4
    m = lambda s: profile.style("fg_muted", s)  # noqa: E731

    def row(content: str) -> str:
        pad = inner - display_width(content)
        return f"{m(b.v)} {content}{' ' * max(0, pad)} {m(b.v)}"

    title = f"{eye} {TITLE_WIDE}"
    top = f"{m(b.tl + b.h)} {profile.style('gold_accent', profile.style('bold', title))} "
    top += m(b.h * max(1, width - display_width(title) - 5) + b.tr)
    lines = [top]
    # Keep the six-row Unicode lettering on large screens. Common 80x24
    # terminals and ASCII TTYs have room for the lighter line art instead.
    heading = _ascii(profile, TITLE_LINE).split(sep)
    motto = _ascii(profile, TAGLINE).split(sep)
    available = inner - max(map(display_width, heading + motto)) - 4
    if profile.unicode_ok and cols >= WORDMARK_MIN_COLUMNS and profile.rows >= WORDMARK_MIN_ROWS:
        mark = list(WORDMARK)
    elif profile.rows >= 22 and inner >= 72:
        mark = horus_banner(available).splitlines()
    else:
        mark = []
    if mark:
        side = [profile.style("fg_high", t) for t in heading] + [m(t) for t in motto]
        mark_width = max(map(display_width, mark))
        for i, line in enumerate(mark):
            text = side[i] if i < len(side) else ""
            gap = " " * (4 + mark_width - display_width(line))
            lines.append(row(f"{profile.style('gold_accent', line)}{gap}{text}".rstrip()))
    else:
        for ln in wrap_parts(heading, inner, sep):
            lines.append(row(profile.style("fg_high", ln)))
        for ln in wrap_parts(motto, inner, sep):
            lines.append(row(profile.style("fg_muted", ln)))
    lines.append(m(b.lt + b.h * (width - 2) + b.rt))

    fields = _fields(facts, sep)
    label_w = max(len(k) for k, _ in fields) + 1
    two_cols = inner >= 72
    col_w = (inner - 3) // 2 if two_cols else inner

    def cell(key: str, value: str) -> str:
        shown = clip_words(value, max(4, col_w - label_w), ellipsis=ell)
        text = f"{profile.style('fg_muted', key.ljust(label_w))}{profile.style('slate_blue', shown)}"
        return text + " " * max(0, col_w - display_width(text))

    if two_cols:
        half = (len(fields) + 1) // 2
        for i in range(half):
            left = cell(*fields[i])
            right = cell(*fields[i + half]) if i + half < len(fields) else ""
            lines.append(row(f"{left}   {right}".rstrip()))
    else:
        for key, value in fields:
            lines.append(row(cell(key, value).rstrip()))
    lines.append(m(b.bl + b.h * (width - 2) + b.br))
    return "\n".join(lines)
