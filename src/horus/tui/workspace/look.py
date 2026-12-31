# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Colours, glyphs and one-line bars of the workspace.

Colour only ever repeats what a glyph or a word already says, so `NO_COLOR` loses nothing. With
`HORUS_ASCII_ONLY` every glyph HORUS draws is plain ASCII.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from typing import Any, Sequence

from rich.text import Text

from horus.tui.rendering.callout import context_percent
from horus.tui.rendering.theme import RenderProfile, palette_for
from horus.tui.workspace.engine import Snapshot

# The default theme's colours on the full screen. The other themes keep the console's own colours.
_WORKSPACE_DARK = {"bg": "#1E1E24", "fg": "#D7DAE0", "muted": "#8F96A3", "rail": "#5C6370", "gold": "#E5C07B",
                   "cyan": "#56B6C2", "green": "#98C379", "amber": "#D19A66", "red": "#E06C75"}
_TOKENS = {"obsidian_bg": "bg", "gold_accent": "gold", "slate_blue": "cyan", "fg_high": "fg", "fg_muted": "muted",
           "state_green": "green", "state_amber": "amber", "state_red": "red"}

_UNICODE = {"brand": "◈", "prompt": "❯", "open": "▾", "closed": "▸", "rule": "─", "dot": "·", "bar": "│", "ok": "✓",
            "bad": "✖", "warn": "⚠", "info": "ℹ", "full": "▰", "empty": "▱", "unknown": "—", "more": "…",
            "on": "●", "off": "○", "newline": "↵"}
_ASCII = {"brand": "*", "prompt": ">", "open": "v", "closed": ">", "rule": "-", "dot": "-", "bar": "|", "ok": "OK",
          "bad": "[x]", "warn": "[!]", "info": "[i]", "full": "#", "empty": ".", "unknown": "-", "more": "...",
          "on": "*", "off": "o", "newline": "\\n"}
SPINNER = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"
SPINNER_ASCII = "|/-\\"
GAUGE_CELLS = 10

MODE_LABELS = {"chat": "CHAT", "plan": "PLAN", "agent": "AGENT · AUTO", "swarm": "SWARM"}

# What the acceptance state means to the operator. Only an independent check with a receipt is "verified".
_ACCEPTANCE = {
    "VERIFIED_SUCCESS": ("ok", "Tier-1 Verified", "green"),
    "INTERNAL_CHECKS_PASSED": ("dot", "Own checks passed", "amber"),
    "INDEPENDENT_VERIFICATION_PENDING": ("dot", "Verification pending", "amber"),
    "IMPLEMENTING": ("dot", "Working", "cyan"),
    "CANDIDATE_READY": ("dot", "Candidate ready", "amber"),
    "AUTHORIZED": ("dot", "Working", "cyan"),
    "EXECUTING": ("dot", "Working", "cyan"),
    "VERIFYING": ("dot", "Verifying", "cyan"),
    "REJECTED": ("bad", "Rejected", "red"),
    "FAILED": ("bad", "Failed", "red"),
    "BLOCKED": ("bad", "Blocked", "red"),
    "EXECUTION_TIMEOUT": ("bad", "Timed out", "red"),
    "ENVIRONMENT_FAILURE": ("bad", "Environment failure", "red"),
}


class _WorkspaceProfile(RenderProfile):
    """A render profile whose colours are the ones on this screen."""

    def style(self, token: str, text: str) -> str:
        colour = _WORKSPACE_DARK.get(_TOKENS.get(token, ""))
        if self.color_mode == "none" or colour is None:
            return super().style(token, text)
        r, g, b = (int(colour[i : i + 2], 16) for i in (1, 3, 5))
        return f"\x1b[38;2;{r};{g};{b}m{text}\x1b[0m"


@dataclass(frozen=True)
class Look:
    bg: str
    fg: str
    muted: str
    rail: str
    gold: str
    cyan: str
    green: str
    amber: str
    red: str
    dark: bool
    colour: bool
    unicode: bool
    profile: RenderProfile  # for text that commands render themselves

    @classmethod
    def of(cls, profile: RenderProfile) -> Look:
        default = (profile.theme, profile.accent) == ("horus-dark", "gold")
        if default:
            colours = dict(_WORKSPACE_DARK)
        else:
            palette = palette_for(profile.theme, profile.accent)
            colours = {name: palette[token]["hex"] for token, name in _TOKENS.items()}
            colours["rail"] = _blend(colours["muted"], colours["bg"], 0.35)
        # Commands draw for the terminal; here the screen maps colours, so they always get full ones.
        colour = profile.color_mode != "none"
        fields = {f.name: getattr(profile, f.name) for f in dataclasses.fields(profile)}
        fields["color_mode"] = "truecolor" if colour else "none"
        shown = (_WorkspaceProfile if default else RenderProfile)(**fields)
        dark = sum(int(colours["bg"][i : i + 2], 16) for i in (1, 3, 5)) < 384
        return cls(**colours, dark=dark, colour=colour, unicode=profile.unicode_ok, profile=shown)

    def glyph(self, name: str) -> str:
        return (_UNICODE if self.unicode else _ASCII)[name]

    def plain(self, text: str) -> str:
        """HORUS's own wording without the separators ASCII lacks. Never used on what others wrote."""
        if self.unicode:
            return text
        for fancy, simple in (("·", "-"), ("—", "-"), ("…", "..."), ("“", '"'), ("”", '"'), ("’", "'"), ("❯", ">")):
            text = text.replace(fancy, simple)
        return text

    def spinner(self, now: float) -> str:
        frames = SPINNER if self.unicode else SPINNER_ASCII
        return frames[int(now * 10) % len(frames)]

    def profile_for(self, columns: int) -> RenderProfile:
        return dataclasses.replace(self.profile, columns=columns)


def _blend(a: str, b: str, share: float) -> str:
    parts = [round(int(a[i : i + 2], 16) * (1 - share) + int(b[i : i + 2], 16) * share) for i in (1, 3, 5)]
    return "#" + "".join(f"{p:02X}" for p in parts)


def seconds(value: float | None) -> str:
    """`0.34s`, `12s`, `3m 05s`."""
    if value is None:
        return ""
    if value < 10:
        return f"{value:.2f}s" if value < 1 else f"{value:.1f}s"
    if value < 60:
        return f"{value:.0f}s"
    return f"{int(value) // 60}m {int(value) % 60:02d}s"


def tokens(n: int) -> str:
    return f"{n / 1000:.1f}k" if n >= 1000 else str(n)


# Bars: items with a priority, where the highest number leaves first when the width runs out.

Item = tuple[int, Text]


def bar(left: Sequence[Item], right: Sequence[Item], width: int, separator: Text) -> Text:
    """One line of exactly `width` cells: `left` items at the start, `right` items at the end."""
    left, right = list(left), list(right)

    def joined(items: Sequence[Item]) -> Text:
        return separator.join([text for _, text in items])

    def needed() -> int:
        both = 2 if left and right else 0
        return joined(left).cell_len + joined(right).cell_len + both

    while needed() > width:
        worst = max((p for p, _ in [*left, *right]), default=0)
        if worst <= 0:
            break
        for items in (left, right):  # the last of the least important goes first
            index = next((i for i in range(len(items) - 1, -1, -1) if items[i][0] == worst), None)
            if index is not None:
                del items[index]
                break
    start, end = joined(left), joined(right)
    room = max(0, width - end.cell_len - (2 if right else 0))
    if start.cell_len > room:
        start.truncate(room, overflow="crop")
    line = Text(no_wrap=True, end="")
    line.append_text(start)
    line.append(" " * max(0, width - start.cell_len - end.cell_len))
    line.append_text(end)
    line.truncate(width)
    return line


def gauge(used: int, window: int, look: Look, *, cells: int = GAUGE_CELLS) -> Text:
    """`ctx: 4.6k/16.4k ▰▰▰▱▱▱▱▱▱▱ 28%`: cyan below 50%, amber to 80%, red with a warning above."""
    pct = context_percent(used, window)
    if pct is None:
        return Text(f"ctx: {look.glyph('unknown')}", style=look.muted)
    colour = look.cyan if pct < 50 else (look.amber if pct <= 80 else look.red)
    filled = min(cells, round(pct * cells / 100))
    out = Text(f"ctx: {tokens(used)}/{tokens(window)} " if cells else "ctx:", style=look.muted)
    out.append(look.glyph("full") * filled, style=colour)
    out.append(look.glyph("empty") * (cells - filled), style=look.rail)
    out.append(f" {pct}%", style=f"bold {colour}" if pct > 80 else colour)
    if pct > 80:
        out.append(f" {look.glyph('warn')}", style=look.red)
    return out


def _pill(text: str, colour: str) -> Text:
    return Text(f"[{text}]", style=colour)


def shorten(text: Text, width: int, look: Look) -> None:
    """Cut a line to its width, with a sign that something is missing."""
    if text.cell_len > width:
        more = look.glyph("more") if look.unicode else ".."
        text.truncate(max(0, width - len(more)))
        text.append(more)


def acceptance_pill(snap: Snapshot, look: Look) -> Text:
    glyph, label, colour = _ACCEPTANCE.get(snap.acceptance, ("dot", "Not verified", "muted"))
    if snap.waiting:
        glyph, label, colour = "warn", "Needs approval", "amber"
    return _pill(f"{look.glyph(glyph).strip('[]')} {label}", getattr(look, colour))


def header_lines(snap: Snapshot, look: Look, width: int, *, memory: tuple[float, float] | None = None) -> tuple[Text, Text]:
    """The two header lines. A value nobody measured shows as unknown."""
    unknown = look.glyph("unknown")
    gap = Text("  ")
    place = Text()
    if snap.chat_only or not snap.repo:
        place.append("[no project]", style=look.amber)
    else:
        place.append(snap.repo.rstrip("/").rsplit("/", 1)[-1], style=f"bold {look.fg}")
        if snap.branch:
            place.append(f":{snap.branch}", style=look.cyan)
    if snap.reconcile_required:
        place.append(f" {look.glyph('warn')} files changed", style=look.amber)
    qca = ("QCA: no project", look.muted) if snap.chat_only else (
        ("QCA: Armed", look.green) if snap.can_verify else ("QCA: no sandbox", look.amber))
    right: list[Item] = []
    if snap.proposal_armed is not None:
        _pid, prev, pdig = snap.proposal_armed
        right.append((0, _pill(look.plain(f"F6 Approve rev {prev} · {pdig}"), look.amber)))
    if snap.interaction == "swarm":
        right.append((0, _pill("Swarm Active", look.cyan)))
    if not snap.chat_only:
        right.append((1, acceptance_pill(snap, look)))
    right.append((4, _pill(f"THOTH: {snap.thoth[0]}/{snap.thoth[1]} qualified" if snap.thoth else f"THOTH: {unknown}",
                           look.gold if snap.thoth and snap.thoth[0] else look.muted)))
    right.append((3, _pill(*qca)))
    if snap.phones:
        right.append((5, _pill(f"Phone link: {'on' if snap.link_on else 'off'}", look.cyan if snap.link_on else look.muted)))
    first = bar([(0, Text(f" {look.glyph('brand')} H O R U S", style=f"bold {look.gold}")), (0, place)],
                [(p, t) for p, t in right], width - 1, gap)

    speed, latency = snap.telemetry.get("gen_tok_s"), snap.telemetry.get("latency_ms")
    vram_mib = snap.telemetry.get("vram_mib")
    has_speed = speed is not None and not isinstance(speed, bool)
    has_latency = latency is not None and not isinstance(latency, bool)
    has_vram = vram_mib is not None and not isinstance(vram_mib, bool)
    engine = Text("   ")
    engine.append(snap.engine_id or unknown, style=look.cyan)
    model = Text(snap.model or unknown, style=look.fg)
    numbers: list[Item] = [
        (3, Text(f"{float(speed):.1f} tok/s" if has_speed else f"{unknown} tok/s", style=look.muted)),
        (4, Text(f"{latency} ms" if has_latency else f"{unknown} ms", style=look.muted)),
    ]
    if has_vram:
        numbers.append((5, Text(f"VRAM {float(vram_mib):.0f} MiB", style=look.muted)))
    if memory:
        numbers.append((5, Text(f"RAM {memory[0]:.1f}/{memory[1]:.0f} GB", style=look.muted)))
    numbers.append((1, gauge(snap.ctx_used, snap.ctx_window, look, cells=GAUGE_CELLS if width >= 65 else 0)))
    second = bar([(2, engine), (0, model if width >= 60 else Text("   ").append_text(model))], numbers, width - 1,
                 Text(f" {look.glyph('dot')} ", style=look.rail))
    return first, second


def footer_line(snap: Snapshot, look: Look, width: int, *, agents: int, busy: bool) -> Text:
    """Keys on the left; session, agents and the receipt behind a verified state on the right."""
    def key(name: str, what: str, priority: int) -> Item:
        return priority, Text.assemble((name, f"bold {look.gold}"), (f" {what}", look.muted))

    left = [key("?", "Help", 3), key("^P", "Command Palette" if width >= 130 else "Palette", 2),
            key("Shift+Tab", "Cycle Mode" if width >= 130 else "Mode", 4),
            key("^O", "Toggle Thoughts/Tools" if width >= 130 else "Details", 5), key("^B", "Inspector", 7),
            (0 if busy else 6, Text.assemble(("Esc", f"bold {look.amber if busy else look.gold}"),
                                             (" Interrupt", look.amber if busy else look.muted)))]
    if busy:
        left = [left[-1], *left[:-1]]
    right: list[Item] = [
        (6, Text(snap.session_id or look.glyph("unknown"), style=look.muted)),
        (1, Text(f"AGENTS: {agents} active" if agents else ("Working" if busy else "Idle"),
                 style=look.cyan if agents or busy else look.muted)),
        (5, Text(f"QCA {look.glyph('ok')} {snap.receipt}" if snap.receipt else "QCA: unverified",
                 style=look.green if snap.receipt else look.muted)),
    ]
    return bar([(p, t) for p, t in left], right, width, Text(f" {look.glyph('bar')} ", style=look.rail))


def read_memory() -> tuple[float, float] | None:
    """(used, total) system memory in GB, or None where the system does not say."""
    try:
        with open("/proc/meminfo", encoding="ascii") as f:
            kb = {k: int(v.split()[0]) for k, _, v in (line.partition(":") for line in f) if v.split()}
        total = kb["MemTotal"]
        return (total - kb["MemAvailable"]) / 1048576, total / 1048576
    except (OSError, KeyError, ValueError):
        return None


def textual_theme(look: Look) -> Any:
    from textual.theme import Theme

    raised = _blend(look.bg, look.fg, 0.06)
    return Theme(
        name="horus-workspace",
        primary=look.gold, secondary=look.cyan, accent=look.gold, warning=look.amber, error=look.red, success=look.green,
        foreground=look.fg, background=look.bg, surface=look.bg, panel=raised, dark=look.dark,
        variables={
            "rail": look.rail, "muted": look.muted, "gold": look.gold, "cyan": look.cyan,
            "border": look.gold, "border-blurred": look.rail,
            "scrollbar": look.rail, "scrollbar-hover": look.muted, "scrollbar-active": look.gold,
            "scrollbar-background": look.bg, "scrollbar-background-hover": look.bg,
            "scrollbar-background-active": look.bg, "scrollbar-corner-color": look.bg,
        },
    )
