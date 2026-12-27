# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10-TUI — Sovereign Interactive Engineering Runtime."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.compact import run_compact_console
from horus.tui.views.dashboard import run_dashboard_console
from horus.tui.views.headless import run_headless_json
from horus.tui.views.inline import run_inline_console
from horus.tui.workspace import run_workspace_console, workspace_problem


# Below this width plain `horus` opens the inline console, which is laid out for narrow screens. A folded
# phone is narrower than this and an unfolded Fold is wider, Termux or not.
INLINE_BELOW_COLUMNS = 65


def select_auto_tui_mode(*, explicit_mode: str | None = None) -> tuple[str, bool]:
    """Select `(mode, force_plain)`.

    An interactive terminal 65 columns or wider gets the full-screen workspace, Termux included; a narrower
    one gets the inline console, and `--mode=workspace` still opens the workspace there. The choice is made
    once, at launch: either console then follows the terminal when it is resized. Pipes, scripts and
    `TERM=dumb` get the plain inline console, also when the workspace was asked for: it needs a real terminal.
    """
    plain = not sys.stdout.isatty() or os.environ.get("TERM") == "dumb"
    if explicit_mode in {"inline", "dashboard", "compact", "headless"}:
        return explicit_mode, plain
    if plain or not sys.stdin.isatty():
        return "inline", plain
    if explicit_mode != "workspace" and shutil.get_terminal_size(fallback=(80, 24)).columns < INLINE_BELOW_COLUMNS:
        return "inline", False
    return "workspace", False


def launch_horus_tui(
    *,
    mode: str | None = None,
    repo: str | Path = ".",
    model: str = "qwen25c-7b-16k:latest",
    provider: str = "ollama",
    engine_id: str = "native_horus",
    policy: str = "single",
    db_path: str | Path | None = None,
    session_id: str | None = None,
    resume_last: bool = False,
    host: str | None = None,
    use_os_sandbox: bool = True,
    scripted_inputs: Sequence[str] | None = None,
    output_fn: Callable[[str], None] | None = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    temperature: float | None = None,
    num_ctx: int | None = None,
    num_predict: int | None = None,
    task_timeout_s: int | None = None,
    tool_details: bool = False,
) -> dict[str, Any]:
    """Launch the HORUS console: the full-screen `workspace`, or `inline`, `dashboard` or `compact`.

    `temperature`, `num_ctx`, `num_predict` and `task_timeout_s` come from the operator's settings
    (`horus config`); None keeps the runtime default (for `num_ctx`: the model's measured profile).
    """
    eff_mode, force_plain = select_auto_tui_mode(explicit_mode=mode)
    if eff_mode == "workspace":
        problem = workspace_problem()
        if scripted_inputs is not None or output_fn is not None:
            eff_mode = "inline"
        elif problem:
            print(problem, file=sys.stderr)
            eff_mode = "inline"

    def open_controller() -> HorusRuntimeController:
        ctrl = HorusRuntimeController(
            repo=repo,
            model=model,
            provider=provider,
            engine_id=engine_id,
            policy=policy,
            mode=eff_mode,
            db_path=db_path,
            session_id=session_id,
            resume_last=resume_last,
            host=host,
            use_os_sandbox=use_os_sandbox,
            chat_fn=chat_fn,
            num_ctx=num_ctx,
            **{
                k: v
                for k, v in (("temperature", temperature), ("num_predict", num_predict), ("task_timeout_s", task_timeout_s))
                if v is not None
            },
        )
        if tool_details:
            ctrl.state.details_expanded = True
        return ctrl

    if eff_mode == "workspace":
        return run_workspace_console(open_controller)
    ctrl = open_controller()
    try:
        if eff_mode == "dashboard":
            return run_dashboard_console(
                ctrl,
                force_plain=force_plain,
                scripted_inputs=scripted_inputs,
                output_fn=output_fn,
            )
        if eff_mode == "compact":
            return run_compact_console(
                ctrl,
                force_plain=force_plain,
                scripted_inputs=scripted_inputs,
                output_fn=output_fn,
            )
        return run_inline_console(
            ctrl,
            force_plain=force_plain,
            scripted_inputs=scripted_inputs,
            output_fn=output_fn,
        )
    finally:
        ctrl.close()


__all__ = [
    "HorusRuntimeController",
    "launch_horus_tui",
    "run_compact_console",
    "run_dashboard_console",
    "run_headless_json",
    "run_inline_console",
    "run_workspace_console",
    "select_auto_tui_mode",
]
