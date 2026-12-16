# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI rendering primitives: escape sanitization, Unicode width, theme, and diff renderer."""

from horus.tui.rendering.ansi import (
    TERMINAL_CLEANUP_SEQUENCE,
    TerminalStateGuard,
    clip_to_width,
    display_width,
    redact_secrets,
    sanitize_terminal_output,
    strip_ansi,
    usable_content_width,
    wrap_to_width,
)
from horus.tui.rendering.diff_view import render_diff_lines
from horus.tui.rendering.theme import HORUS_PALETTE, RenderProfile, detect_render_profile, render_startup_banner

__all__ = [
    "HORUS_PALETTE",
    "RenderProfile",
    "TERMINAL_CLEANUP_SEQUENCE",
    "TerminalStateGuard",
    "clip_to_width",
    "detect_render_profile",
    "display_width",
    "redact_secrets",
    "render_diff_lines",
    "render_startup_banner",
    "sanitize_terminal_output",
    "strip_ansi",
    "usable_content_width",
    "wrap_to_width",
]
