# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The full-screen HORUS workspace, the console's default on an interactive terminal.

Textual draws it. Nothing outside this package imports Textual, so the runtime, the inline console
and headless runs work without it.
"""

from __future__ import annotations

import importlib.util
import sys
from typing import TYPE_CHECKING, Any, Callable

if TYPE_CHECKING:
    from horus.tui.rendering.theme import RenderProfile
    from horus.tui.runtime import HorusRuntimeController

TEXTUAL_REQUIREMENT = "textual>=8.2,<9"


def workspace_problem() -> str:
    """Why the workspace cannot open here, with the way out, or ""."""
    if importlib.util.find_spec("textual") is None:
        return (f"The full-screen workspace needs Textual: {sys.executable} -m pip install '{TEXTUAL_REQUIREMENT}'. "
                "Opening the inline console instead.")
    return ""


def run_workspace_console(
    controller_factory: Callable[[], HorusRuntimeController], *, profile: RenderProfile | None = None
) -> dict[str, Any]:
    """Run the workspace until the operator leaves. The controller lives on the workspace's engine thread."""
    from horus.tui.rendering.theme import detect_render_profile
    from horus.tui.workspace.app import HorusWorkspaceApp

    app = HorusWorkspaceApp(controller_factory, profile or detect_render_profile())
    ended: dict[str, Any] = {}
    try:
        app.run()
    finally:
        ended = app.engine.close()
    if app.failure is not None:
        raise app.failure
    if ended:
        print(f"Session {ended['session_id']} saved. Continue it: horus --session {ended['session_id']}")
    return {"mode": "workspace", "turns_executed": app.turns, **ended}


__all__ = ["TEXTUAL_REQUIREMENT", "run_workspace_console", "workspace_problem"]
