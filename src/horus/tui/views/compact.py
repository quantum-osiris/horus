# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Compact Mobile Console (`horus --compact`) for Node Alpha ARM64 Termux & OSIRIS NEXUS IME."""

from __future__ import annotations

from typing import Any, Callable, Sequence

from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.inline import run_interactive_session


def run_compact_console(
    controller: HorusRuntimeController,
    *,
    force_plain: bool = False,
    scripted_inputs: Sequence[str] | None = None,
    output_fn: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Launch compact >=40-column Termux/NEXUS-compatible HORUS console (`horus --compact`)."""
    controller.mode = "compact"
    controller.state.mode = "compact"
    return run_interactive_session(
        controller,
        mode="compact",
        force_plain=force_plain,
        scripted_inputs=scripted_inputs,
        output_fn=output_fn,
    )
