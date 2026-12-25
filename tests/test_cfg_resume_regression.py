# SPDX-License-Identifier: Apache-2.0
"""CFG-005/006 regressions for actual console import, input, and session boundaries."""

import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace

import pytest

from config_profile_fixture import BASE_PROFILE, effective_profile
from horus.configuration import enforcement
from horus.configuration.session import configuration_identity, verify_session_config_consistency
from horus.configuration.settings import load_settings, settings_from_vibe, update_settings
from horus.tui import runtime
from horus.tui.input.completion import complete_at_cursor, expand_safe_file_references
from horus.tui.input.composer import ComposerState


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in ("HORUS_MISSION_ID", "HORUS_MISSION_DB"):
        monkeypatch.delenv(key, raising=False)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("private = 29\n")
    return repo


def _open(repo, **options):
    return runtime.HorusRuntimeController(
        repo=repo, mode="headless", db_path=repo.parent / "test.db",
        chat_fn=lambda **_: {"content": "ok"}, **options,
    )


def _profile(repo):
    path = repo.parent / "profile.toml"
    path.write_text(BASE_PROFILE.replace('"**/*.key",', '"**/*.key", "**/app.py",'))
    update_settings({enforcement.SETTING_KEY: str(path)})


def _record(controller):
    row = controller.conn.execute(
        "SELECT configuration, journal_path FROM tui_engineering_sessions WHERE session_id=?",
        (controller.state.session_id,),
    ).fetchone()
    return json.loads(row[0]), Path(row[1])


def test_vibe_file_preference_controls_real_tab_completion_and_reports_deferred(repo):
    path = repo.parent / "vibe.toml"
    path.write_text(BASE_PROFILE.replace("enable_file_autocomplete = true", "enable_file_autocomplete = false"))
    mapping = settings_from_vibe(path)
    update_settings(mapping.changes)
    assert load_settings().values.get("appearance.file_autocomplete") is False
    assert load_settings().get("appearance.theme") == "gruvbox"
    notices = " ".join(mapping.unsupported)
    assert "theme" not in notices and "enable_file_autocomplete" not in notices
    assert all(key in notices for key in ("enable_mouse_capture", "enable_sticky_prompt",
                                           "enable_notifications", "max_concurrent_subagents"))
    controller = SimpleNamespace(repo=repo)
    composer = ComposerState(buffer=["@ap"], col=3)
    assert complete_at_cursor(composer, controller) == ("@ap", [])
    assert "/model" in complete_at_cursor(ComposerState(buffer=["/mo"], col=3), controller)[1]
    update_settings({"appearance.file_autocomplete": True})
    assert "@app.py" in complete_at_cursor(composer, controller)[1]
    path.write_text(BASE_PROFILE.replace("enable_file_autocomplete = true", ""))
    assert "appearance.file_autocomplete" not in settings_from_vibe(path).changes


def test_file_completion_and_explicit_references_respect_restrictions(repo):
    _profile(repo)
    suggestions = complete_at_cursor(ComposerState(buffer=["@ap"], col=3), SimpleNamespace(repo=repo))[1]
    text, attached, blocked = expand_safe_file_references("Read @app.py", repo)
    assert "@app.py" not in suggestions
    assert not attached and blocked and "private = 29" not in text


def test_effective_context_and_redacted_host_survive_restart(repo, monkeypatch):
    monkeypatch.setattr(runtime, "get_profile", lambda model: {"context": {"num_ctx": 8192}})
    ctrl = _open(repo, host="http://user:pass@[::1]:11434/secret-path/?key=private")
    try:
        record, journal = _record(ctrl)
        assert record["context_tokens"] == ctrl.num_ctx == 8192
        assert record["config_version"] == 1
        assert record["inference_host"] == "http://[::1]:11434"
        assert "secret-path" not in journal.read_text()
    finally:
        ctrl.close()


def test_profile_digest_alone_does_not_validate_a_different_mission():
    before = configuration_identity(effective_profile(), mission_id="old")
    after = configuration_identity(effective_profile(), mission_id="new")
    assert verify_session_config_consistency(before, after) == (False, True)


@pytest.mark.parametrize("change", ["removed", "replaced", "different-store"])
def test_mission_bound_session_cannot_lose_or_exchange_mission(repo, monkeypatch, change):
    monkeypatch.setenv("HORUS_MISSION_ID", "original")
    monkeypatch.setenv("HORUS_MISSION_DB", str(repo.parent / "first.db"))
    ctrl = _open(repo)
    ctrl.close()
    if change == "removed":
        monkeypatch.delenv("HORUS_MISSION_ID")
        monkeypatch.delenv("HORUS_MISSION_DB")
    elif change == "replaced":
        monkeypatch.setenv("HORUS_MISSION_ID", "other")
    else:
        monkeypatch.setenv("HORUS_MISSION_DB", str(repo.parent / "second.db"))
    with pytest.raises(ValueError, match="mission"):
        _open(repo, session_id=ctrl.state.session_id).close()


@pytest.mark.parametrize("damage", ["invalid-json", "empty-object", "modified-tool", "deleted-tools", "null-row"])
def test_invalid_start_configuration_never_falls_back_to_legacy(repo, damage):
    _profile(repo)
    ctrl = _open(repo)
    record, _ = _record(ctrl)
    ctrl.close()
    record["restrictions"]["tools"]["write_file"]["permission"] = "allow"
    if damage == "deleted-tools":
        record["restrictions"] = None
    damaged = {"invalid-json": "{", "empty-object": "{}", "null-row": None}.get(damage, json.dumps(record))
    with sqlite3.connect(repo.parent / "test.db") as connection:
        connection.execute("UPDATE tui_engineering_sessions SET configuration=?", (damaged,))
    update_settings({enforcement.SETTING_KEY: None})
    with pytest.raises(ValueError, match="configuration"):
        _open(repo, session_id=ctrl.state.session_id).close()


def test_second_controller_cannot_clear_the_first_session_restrictions(repo):
    _profile(repo)
    first = _open(repo)
    try:
        update_settings({enforcement.SETTING_KEY: None})
        second = _open(repo)
        second.close()
        assert first.toolbox.restrictions.refusal(tool="write_file", path="app.py")
    finally:
        first.close()
    assert not enforcement.active_restrictions().active


@pytest.mark.parametrize("data", [
    b"[security", b"[security]\nrestrictions_profile = false", b"[security]\nbypass = true",
    b"schema_version = true", b"security = 'off'", b"\xff",
])
def test_unreadable_or_invalid_user_security_config_denies_tools(isolated_horus_env, data):
    isolated_horus_env.mkdir(parents=True, exist_ok=True)
    (isolated_horus_env / "config.toml").write_bytes(data)
    assert enforcement.active_restrictions().refusal(tool="write_file", path="app.py")


def test_nonsecurity_preference_typos_and_project_settings_cannot_change_user_boundary(repo):
    update_settings({"appearance.theme": "gruvbox"})
    user = load_settings().user_path
    user.write_text('[appearance]\ntheme = "not-a-theme"\n')
    (repo / ".horus").mkdir()
    (repo / ".horus" / "config.toml").write_text("[security]\nrestrictions_profile = false")
    settings = load_settings(repo)
    assert settings.problems and not enforcement.current_restrictions(settings).active


@pytest.mark.parametrize("damage", ["missing-import", "unsupported-version", "malformed-section", "escaped-profile"])
def test_invalid_native_settings_never_clear_user_restrictions(repo, damage):
    from horus.configuration.settings import SettingError, apply_profile, import_settings_file

    _profile(repo)
    user = load_settings().user_path
    source = user.parent / "replacement.toml"
    if damage == "malformed-section":
        user.write_text('security = "broken"\n')
    elif damage == "unsupported-version":
        source.write_text("schema_version = 99\n")
    elif damage == "escaped-profile":
        (user.parent / "profiles").mkdir()
        source.write_text('[appearance]\ntheme = "gruvbox"\n')
    before = user.read_bytes()
    with pytest.raises(SettingError):
        if damage == "malformed-section":
            update_settings({"appearance.theme": "gruvbox"})
        elif damage == "escaped-profile":
            apply_profile("../replacement")
        else:
            import_settings_file(source)
    assert user.read_bytes() == before
    assert enforcement.active_restrictions().refusal(tool="write_file", path="app.py")


@pytest.mark.parametrize("deny", ["journal", "mission"])
def test_denied_switch_never_recovers_or_disturbs_the_open_session(repo, monkeypatch, deny):
    target = _open(repo, model="other:latest")
    sid = target.state.session_id
    target.close()
    if deny == "journal":
        # A NULL SQL record is legal for a legacy session, but not when the journal has a start.
        with sqlite3.connect(repo.parent / "test.db") as conn:
            conn.execute("UPDATE tui_engineering_sessions SET configuration=NULL WHERE session_id=?", (sid,))
    else:
        # Started unbound, then resumed under a narrower mission recorded only in the journal.
        with monkeypatch.context() as scoped:
            scoped.setenv("HORUS_MISSION_ID", "bound")
            scoped.setenv("HORUS_MISSION_DB", str(repo.parent / "missions.db"))
            _open(repo, session_id=sid).close()

    current = _open(repo)
    try:
        state, journal, model = current.state, current.journal, current.model
        original = journal.path.read_bytes()
        recovered = []
        monkeypatch.setattr(runtime, "recover_incomplete_transactions", recovered.append)
        with pytest.raises(ValueError, match="configuration|mission"):
            current.switch_session(sid)
        assert not recovered
        assert current.state is state and current.journal is journal and current.model == model
        assert journal.path.read_bytes() == original
    finally:
        current.close()
