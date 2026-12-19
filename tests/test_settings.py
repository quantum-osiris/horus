# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""One authoritative settings system: layers, provenance, validation, persistence and readers."""

from __future__ import annotations

import importlib
import re
from pathlib import Path

import pytest

from horus.configuration import settings as st
from horus.configuration.settings import (
    SettingError,
    apply_profile,
    export_settings,
    import_settings_file,
    load_settings,
    parse_value,
    reset_settings,
    resolve_key,
    restore_previous,
    save_profile,
    settings_from_vibe,
    update_settings,
)
from tests.config_profile_fixture import write_profile

SRC = Path(__file__).resolve().parents[1] / "src" / "horus"


def test_defaults_without_files_and_stable_digest(tmp_path: Path) -> None:
    s = load_settings(environ={})
    assert s.get("models.default") == "qwen25c-7b-16k:latest"
    assert s.source("theme") == "default"
    assert s.problems == []
    assert s.digest() == load_settings(environ={}).digest()


def test_set_persists_across_restart_with_provenance(isolated_horus_env: Path) -> None:
    path = update_settings({"theme": "gruvbox", "models.temperature": 0.3})
    assert path == isolated_horus_env / "config.toml"
    fresh = load_settings(environ={})  # a new process reads the file again
    assert fresh.get("appearance.theme") == "gruvbox"
    assert fresh.get("temperature") == 0.3
    assert fresh.source("theme").startswith("user (")
    assert fresh.source("models.default") == "default"
    assert fresh.digest() != load_settings(home=isolated_horus_env / "nowhere", environ={}).digest()


def test_nothing_is_written_when_any_change_is_invalid(isolated_horus_env: Path) -> None:
    update_settings({"theme": "gruvbox"})
    before = (isolated_horus_env / "config.toml").read_text()
    with pytest.raises(SettingError, match="must be one of"):
        update_settings({"accent": "blue", "theme": "neon"})
    assert (isolated_horus_env / "config.toml").read_text() == before


def test_project_file_only_sets_project_safe_keys(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    (repo / ".horus").mkdir(parents=True)
    (repo / ".horus" / "config.toml").write_text(
        '[models]\ndefault = "qwen3-8b-16k:latest"\n[service]\nport = 9999\n', encoding="utf-8"
    )
    s = load_settings(repo, environ={})
    assert s.get("models.default") == "qwen3-8b-16k:latest"
    assert s.source("models.default").startswith("project (")
    assert s.get("service.port") == 8775  # a repository cannot move the service
    assert any("service.port" in p and "user settings" in p for p in s.problems)
    with pytest.raises(SettingError, match="user settings"):
        update_settings({"service.port": 9000}, scope="project", repo=repo)


def test_the_home_folder_project_file_is_the_user_file_and_is_read_once(tmp_path: Path) -> None:
    # Found live: `horus` started in the home folder read ~/.horus/config.toml a second time
    # as that folder's project file and warned that the user's own user-only keys were ignored.
    home = tmp_path / "home"
    (home / ".horus").mkdir(parents=True)
    (home / ".horus" / "config.toml").write_text(
        '[service]\nrepos = ["/src/a"]\nport = 9001\n[models]\ndefault = "qwen3-8b-16k:latest"\n',
        encoding="utf-8",
    )
    s = load_settings(home, home=home / ".horus", environ={})
    assert s.problems == []
    assert s.get("service.port") == 9001 and s.get("service.repos") == ("/src/a",)
    assert s.source("service.port").startswith("user (") and s.source("models.default").startswith("user (")
    # Saving a "project" setting there would really change the user file: refused with the reason.
    with pytest.raises(SettingError, match="your user settings file"):
        update_settings({"models.default": "x:latest"}, scope="project", repo=home, home=home / ".horus")
    # Another folder's project file is still a project file.
    repo = home / "src" / "repo"
    (repo / ".horus").mkdir(parents=True)
    (repo / ".horus" / "config.toml").write_text('[service]\nport = 9999\n', encoding="utf-8")
    s2 = load_settings(repo, home=home / ".horus", environ={})
    assert s2.get("service.port") == 9001
    assert any("service.port" in p and "user settings" in p for p in s2.problems)


def test_bad_files_and_values_fall_back_and_are_reported(isolated_horus_env: Path) -> None:
    isolated_horus_env.mkdir(parents=True, exist_ok=True)
    (isolated_horus_env / "config.toml").write_text(
        '[appearance]\ntheme = "neon"\nthme = "x"\n[models]\ntemperature = 7\n', encoding="utf-8"
    )
    s = load_settings(environ={})
    assert s.get("theme") == "horus-dark" and s.get("temperature") == 0.1
    joined = " | ".join(s.problems)
    assert "must be one of" in joined and "appearance.theme" in joined and "at most 1" in joined
    assert "unknown setting `appearance.thme`" in joined and "did you mean appearance.theme" in joined
    (isolated_horus_env / "config.toml").write_text("[models\nbroken", encoding="utf-8")
    assert "cannot be read" in " ".join(load_settings(environ={}).problems)
    with pytest.raises(SettingError, match="Fix or remove"):
        update_settings({"theme": "gruvbox"})  # never overwrite a file it cannot read


def test_short_names_suggestions_and_ambiguity() -> None:
    assert resolve_key("theme").key == "appearance.theme"
    assert resolve_key("APPEARANCE.ACCENT").key == "appearance.accent"
    with pytest.raises(SettingError, match="could mean"):
        resolve_key("port")  # service.port and ide.port
    with pytest.raises(SettingError, match="Did you mean"):
        resolve_key("temprature")


def test_typed_values_are_parsed_and_checked(tmp_path: Path) -> None:
    assert parse_value(resolve_key("plain_text"), "on") is True
    assert parse_value(resolve_key("service.port"), "8800") == 8800
    assert parse_value(resolve_key("temperature"), "0.25") == 0.25
    assert parse_value(resolve_key("context_tokens"), "0") == 0  # automatic
    with pytest.raises(SettingError):
        parse_value(resolve_key("context_tokens"), "1000")
    assert parse_value(resolve_key("service.repos"), f"{tmp_path}, {tmp_path}") == (str(tmp_path.resolve()),)
    with pytest.raises(SettingError, match="absolute"):
        parse_value(resolve_key("ide.path"), "relative/dir")
    assert parse_value(resolve_key("ollama_url"), "http://localhost:11434/") == "http://localhost:11434"
    with pytest.raises(SettingError, match="on this machine"):
        parse_value(resolve_key("ollama_url"), "http://10.0.0.5:11434")
    with pytest.raises(SettingError):
        parse_value(resolve_key("service.port"), "eighty")


def test_environment_overrides_files_with_provenance(isolated_horus_env: Path) -> None:
    update_settings({"models.ollama_url": "http://127.0.0.1:11434"})
    s = load_settings(environ={"HORUS_OLLAMA_HOST": "http://127.0.0.1:11500"})
    assert s.get("ollama_url") == "http://127.0.0.1:11500"
    assert s.source("ollama_url") == "environment (HORUS_OLLAMA_HOST)"
    bad = load_settings(environ={"HORUS_OLLAMA_HOST": "http://example.com"})
    assert bad.get("ollama_url") == "http://127.0.0.1:11434" and bad.problems


def test_flags_win_over_everything(isolated_horus_env: Path) -> None:
    update_settings({"models.default": "mistral:7b"})
    s = load_settings(flags={"models.default": "gemma3:4b"}, environ={})
    assert s.get("models.default") == "gemma3:4b" and s.source("models.default") == "command line"


def test_reset_category_and_undo(isolated_horus_env: Path) -> None:
    update_settings({"theme": "gruvbox", "accent": "cyan", "models.default": "mistral:7b"})
    assert reset_settings(category="Appearance") == [k.key for k in st.registry() if k.category == "Appearance"]
    s = load_settings(environ={})
    assert s.get("theme") == "horus-dark" and s.get("models.default") == "mistral:7b"
    restore_previous()
    assert load_settings(environ={}).get("accent") == "cyan"
    reset_settings(everything=True)
    assert all(v == "default" for v in load_settings(environ={}).sources.values())


def test_profiles_export_and_import(isolated_horus_env: Path, tmp_path: Path) -> None:
    update_settings({"theme": "high-contrast"})
    save_profile("night")
    update_settings({"theme": "horus-light"})
    apply_profile("night")
    assert load_settings(environ={}).get("theme") == "high-contrast"
    with pytest.raises(SettingError, match="No profile"):
        apply_profile("missing")
    with pytest.raises(SettingError):
        save_profile("../escape")
    exported = export_settings(load_settings(environ={}))
    assert 'theme = "high-contrast"' in exported and "service" not in exported
    other = tmp_path / "other.toml"
    other.write_text(exported.replace("high-contrast", "oled-black"), encoding="utf-8")
    import_settings_file(other)
    assert load_settings(environ={}).get("theme") == "oled-black"
    other.write_text("[appearance]\ntheme = 3\n", encoding="utf-8")
    with pytest.raises(SettingError, match="not valid"):
        import_settings_file(other)
    assert load_settings(environ={}).get("theme") == "oled-black"


def test_vibe_profile_maps_onto_settings_and_reports_the_rest(tmp_path: Path) -> None:
    profile = write_profile(tmp_path)
    result = settings_from_vibe(profile, installed_models=["qwen25c-7b-16k:latest"])
    assert result.changes["models.default"] == "qwen25c-7b-16k:latest"
    assert result.changes["appearance.theme"] == "gruvbox"
    assert result.changes["models.ollama_url"] == "http://127.0.0.1:11434"
    assert any("enable_mouse_capture" in u for u in result.unsupported)
    assert any("tool permissions" in u for u in result.unsupported)
    assert result.notes == []
    missing = settings_from_vibe(profile, installed_models=["mistral:7b"])
    assert any("not installed" in n for n in missing.notes)
    bad = tmp_path / "bad.toml"
    bad.write_text('active_model = "x"\nbypass_tool_permissions = true\n', encoding="utf-8")
    with pytest.raises(SettingError, match="rejected"):
        settings_from_vibe(bad)


def test_every_setting_has_a_real_reader() -> None:
    """A setting nobody reads would silently do nothing; the registry must not contain one."""
    sources = {
        p: p.read_text(encoding="utf-8")
        for p in SRC.rglob("*.py")
        if p.name != "settings.py" or p.parent.name != "configuration"
    }
    for setting in st.registry():
        module, _, qualname = setting.consumer.partition(":")
        obj = importlib.import_module(module)
        for part in qualname.split("."):
            obj = getattr(obj, part)
        readers = [p for p, text in sources.items() if re.search(rf"[\"']{re.escape(setting.key)}[\"']", text)]
        assert readers, f"{setting.key} is registered but no module reads it"


def test_cli_set_get_list_round_trip(isolated_horus_env: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from horus.cli import main

    assert main(["config", "set", "theme", "gruvbox"]) == 0
    assert "appearance.theme = gruvbox" in capsys.readouterr().out
    assert main(["config", "get", "theme"]) == 0
    assert capsys.readouterr().out.strip() == "gruvbox"
    assert main(["config", "list", "--category", "Appearance"]) == 0
    out = capsys.readouterr().out
    assert "theme" in out and "user" in out and "Models" not in out
    assert main(["config", "set", "theme", "neon"]) == 2
    assert "must be one of" in capsys.readouterr().err
    assert main(["config", "undo"]) == 0
    assert main(["config", "validate", "--json"]) in (0, 1)


def test_console_worker_uses_settings_unless_named(isolated_horus_env: Path) -> None:
    from horus.cli import _console_worker

    assert _console_worker(None, None) == ("native_horus", "qwen25c-7b-16k:latest")
    assert _console_worker("opencode", None) == ("opencode", "qwen3-8b-16k:latest")
    update_settings({"models.default": "mistral:7b", "engineering.engine": "aider"})
    assert _console_worker(None, None) == ("aider", "mistral:7b")
    assert _console_worker("opencode", None) == ("opencode", "mistral:7b")  # the operator's choice wins
    assert _console_worker(None, "gemma3:4b") == ("aider", "gemma3:4b")


def test_render_profile_follows_appearance_settings(isolated_horus_env: Path) -> None:
    from horus.tui.rendering.theme import detect_render_profile, palette_for

    assert detect_render_profile(force_plain=True).theme == "horus-dark"
    update_settings({"theme": "gruvbox", "accent": "violet"})
    prof = detect_render_profile(force_plain=True)
    assert (prof.theme, prof.accent) == ("gruvbox", "violet")
    assert palette_for("gruvbox", "violet")["gold_accent"]["hex"] == "#BC8CFF"
    assert palette_for("horus-light", "gold")["fg_high"]["ansi16"] == "\x1b[30m"  # dark text on light terminals
    update_settings({"plain_text": True})
    plain = detect_render_profile()
    assert plain.color_mode == "none" and not plain.unicode_ok
