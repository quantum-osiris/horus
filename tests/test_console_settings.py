# SPDX-License-Identifier: Apache-2.0
"""The console's /settings and /theme use the same settings as `horus config` (directive 15, 27)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from horus.configuration.settings import load_settings, user_config_path
from horus.tui import runtime
from horus.tui.commands.registry import COMMAND_SPECS, command_arguments, execute_slash_command
from horus.tui.rendering.theme import detect_render_profile


@pytest.fixture()
def ctrl(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    c = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                       chat_fn=lambda **_k: {"content": "x"})
    yield c
    c.close()


def _run(text: str, ctrl):
    return execute_slash_command(text, ctrl, detect_render_profile(force_plain=True, columns=100, rows=30))


def test_settings_lists_searches_and_explains(ctrl) -> None:
    all_rows = _run("/settings", ctrl)
    assert all_rows.ok and "appearance.theme = horus-dark" in all_rows.text and "models.default" in all_rows.text
    found = _run("/settings theme", ctrl)
    assert found.ok and "choices: horus-dark, horus-light" in found.text
    assert _run("/settings no-such-thing-at-all", ctrl).code == "NOT_FOUND"


def test_settings_change_is_saved_where_horus_config_reads_it(ctrl) -> None:
    res = _run("/settings theme gruvbox", ctrl)
    assert res.ok and res.data["appearance_changed"] and str(user_config_path()) in res.text
    assert load_settings().get("appearance.theme") == "gruvbox"
    assert _run("/settings theme reset", ctrl).ok and load_settings().is_default("appearance.theme")


def test_temperature_is_saved_and_applies_now(ctrl) -> None:
    assert _run("/settings temperature=0.3", ctrl).ok
    assert ctrl.temperature == pytest.approx(0.3) and load_settings().get("models.temperature") == pytest.approx(0.3)


def test_bad_values_are_refused_and_nothing_is_written(ctrl) -> None:
    res = _run("/settings theme neon-pink", ctrl)
    assert not res.ok and res.code == "INVALID_ARGS" and "must be one of" in res.text
    assert not user_config_path().exists()


def test_console_view_toggles_still_work(ctrl) -> None:
    assert _run("/settings details=true", ctrl).ok and ctrl.state.details_expanded


def test_theme_previews_every_theme_and_switches(ctrl) -> None:
    preview = _run("/theme", ctrl)
    assert preview.ok and all(name in preview.text for name in ("horus-dark", "horus-light", "high-contrast", "oled-black", "gruvbox"))
    assert _run("/theme oled-black", ctrl).ok and load_settings().get("appearance.theme") == "oled-black"
    assert detect_render_profile(force_plain=False, columns=100, rows=30).theme == "oled-black"
    assert command_arguments("/theme", ctrl)[:2] == ["horus-dark", "horus-light"]
    assert "/theme" in {s.name for s in COMMAND_SPECS}
