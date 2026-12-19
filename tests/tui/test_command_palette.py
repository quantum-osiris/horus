# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Ctrl+P helps with the line being typed instead of burying it under the whole registry.

Found live: with `/plan [paste #2 +30 lines]` in the input, Ctrl+P printed all 40 commands twice.
The line stayed in the input, unsubmitted, so it looked as if `/plan` had answered with help.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

from horus.tui import launch_horus_tui
from horus.tui.commands.registry import COMMAND_SPECS, palette_text
from horus.tui.rendering.theme import detect_render_profile


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "app.py").write_text("def main() -> int:\n    return 0\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    return repo


def test_palette_lists_the_matching_commands_and_says_the_line_is_kept() -> None:
    profile = detect_render_profile(force_plain=True)
    text = palette_text("/plan [paste #2 +30 lines]", None, profile)
    assert "/plan <objective>" in text
    assert "/model" not in text and "HORUS S10 Command Registry" not in text
    assert "still in the input" in text and "Enter runs it" in text
    # A prefix lists every command it could be.
    prefix = palette_text("/re", None, profile)
    assert "/research" in prefix and "/resume" in prefix
    assert "/route" not in prefix and "/plan" not in prefix


def test_palette_with_nothing_typed_or_no_match_shows_every_command() -> None:
    profile = detect_render_profile(force_plain=True)
    for typed in ("", "/nosuchcommand", "fix the failing test"):
        text = palette_text(typed, None, profile)
        assert all(spec.name in text for spec in COMMAND_SPECS)
    assert "still in the input" not in palette_text("", None, profile)
    assert "still in the input" in palette_text("fix the failing test", None, profile)


def test_ctrl_p_in_the_console_shows_the_typed_command_then_enter_runs_it(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    paste = "\n".join(f"line {i} of the objective" for i in range(30))
    captured: list[str] = []
    launch_horus_tui(
        mode="inline",
        repo=repo,
        db_path=tmp_path / "horus.db",
        use_os_sandbox=False,
        # Type `/plan `, paste 30 lines, press Ctrl+P, then Enter (the script adds it).
        scripted_inputs=[f"/plan \x1b[200~{paste}\x1b[201~\x10", "/exit"],
        output_fn=captured.append,
        chat_fn=lambda *a, **k: {"message": {"content": "ok"}},
    )
    out = "\n".join(captured)
    palette_at = out.index("still in the input")
    assert "HORUS S10 Command Registry" not in out[:palette_at]
    assert "Deterministic S10 Plan" in out[palette_at:]  # Enter then ran /plan with the pasted objective
