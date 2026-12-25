# SPDX-License-Identifier: Apache-2.0
"""Exercise the public operator paths with private settings and a loopback test server."""

import pytest

from horus.cli import main
from horus.configuration.activation import activate_config, backup_active_config, restore_backup
from horus.configuration.settings import load_settings, settings_from_vibe, update_settings
from horus.inference.ollama import OllamaInferenceProvider
from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from tests.config_profile_fixture import BASE_PROFILE, write_profile

MODEL = "qwen25c-7b-16k:latest"


def _profile(tmp_path, endpoint):
    text = BASE_PROFILE.replace("http://127.0.0.1:11434", endpoint)
    return write_profile(tmp_path, text.replace(f'"{MODEL}"', '"edge"', 1)
                         .replace(f'alias = "{MODEL}"', 'alias = "edge"'))


def test_alias_resolves_to_installed_tag(tmp_path):
    result = settings_from_vibe(_profile(tmp_path, "http://localhost:11434"), installed_models=[MODEL])
    assert result.changes["models.default"] == MODEL
    assert result.notes == []
    assert result.changes.get("models.auto_compact_threshold") == 12288


def test_native_client_normalizes_openai_suffix():
    assert OllamaInferenceProvider(base_url="http://localhost:11434/v1/").base_url == "http://localhost:11434"


@pytest.mark.parametrize("available", [None, [], ["unrelated:7b"]])
def test_unconfirmed_inventory_preserves_config_and_backup(tmp_path, monkeypatch, available, capsys):
    monkeypatch.delenv("HORUS_OLLAMA_HOST")
    settings = update_settings({"theme": "gruvbox"})
    before = {p.name: p.read_bytes() for p in settings.parent.glob("config.toml*")}
    seen = []

    def inventory(candidate):
        seen.append(candidate.get("models.ollama_url"))
        return available

    monkeypatch.setattr("horus.configuration.cli.installed_ollama_models", inventory)
    result = main(["config", "import-vibe", str(_profile(tmp_path, "http://localhost:11555")), "--apply"])
    assert result != 0
    assert "Ollama" in capsys.readouterr().err
    assert seen == ["http://localhost:11555"]
    assert before == {p.name: p.read_bytes() for p in settings.parent.glob("config.toml*")}


def test_environment_override_must_not_validate_wrong_server(tmp_path, isolated_horus_env, capsys):
    # conftest sets the environment endpoint to port 9.
    path = _profile(tmp_path, "http://127.0.0.1:11555")
    assert main(["config", "import-vibe", str(path), "--apply"]) != 0
    assert "HORUS_OLLAMA_HOST" in capsys.readouterr().err
    assert not (isolated_horus_env / "config.toml").exists()


def test_invalid_input_is_rejected_before_any_probe(tmp_path, monkeypatch):
    seen = []
    monkeypatch.setattr("horus.configuration.cli.installed_ollama_models", lambda s: seen.append(s))
    assert main(["config", "import-vibe", str(write_profile(tmp_path, "invalid"))]) != 0
    assert not seen


def test_import_restart_context_and_rollback(tmp_path, monkeypatch, mock_ollama_factory):
    monkeypatch.delenv("HORUS_OLLAMA_HOST")
    active = update_settings({"theme": "oled-black", "models.default": "before:1"})
    before = active.read_bytes()
    with mock_ollama_factory(tags=[MODEL]) as server:
        path = _profile(tmp_path, server.base_url)
        assert main(["config", "import-vibe", str(path)]) == 0
        assert active.read_bytes() == before
        assert main(["config", "import-vibe", str(path), "--apply"]) == 0
        assert ("GET", "/api/tags") in server.requests_seen
        assert set(server.requests_seen) <= {("GET", "/api/tags"), ("GET", "/api/ps"), ("POST", "/api/show")}
        effective = load_settings()
        assert effective.get("models.default") == MODEL
        assert effective.get("models.ollama_url") == server.base_url
        assert effective.get("models.auto_compact_threshold") == 12288
        assert not effective.get("security.restrictions_profile")
        from horus.cli import _generation_settings

        opts = _generation_settings(effective)
        opts.pop("tool_details")
        repo = tmp_path / "repo"
        repo.mkdir()
        calls = []
        loop = runtime.run_loop

        def capture(**kwargs):
            calls.append(kwargs)
            return loop(**kwargs)

        monkeypatch.setattr(runtime, "run_loop", capture)
        ctrl = runtime.HorusRuntimeController(
            repo=repo, model=MODEL, host=server.base_url, mode="headless",
            chat_fn=lambda **kw: {"content": "Hello."}, **opts,
        )
        try:
            ctrl.run_conversational_objective("What is a file?")
            assert calls[0].get("auto_compact_threshold") == 12288
            assert calls[0].get("max_context_length") == 16384
        finally:
            ctrl.close()
        assert main(["config", "undo"]) == 0
        assert active.read_bytes() == before


def test_rollback_and_staging_never_follow_sibling_links(tmp_path):
    active = tmp_path / "active.json"
    active.write_bytes(b'{"version": 1}\n')
    unrelated = tmp_path / "other"
    unrelated.write_bytes(b"preserve")
    for name in ("active.json.backup", "active.json.tmp"):
        (tmp_path / name).symlink_to(unrelated)
    saved = backup_active_config(active)
    activate_config({"version": 2}, active, backup=saved)
    restore_backup(saved, active)
    assert active.read_bytes() == b'{"version": 1}\n'
    assert unrelated.read_bytes() == b"preserve"
    assert saved.path.stat().st_mode & 0o077 == 0


def test_operator_shell_and_undo_cannot_bypass_denial(tmp_path, monkeypatch):
    p = write_profile(tmp_path, BASE_PROFILE.replace('[tools.bash]\npermission = "ask"',
                                                      '[tools.bash]\npermission = "deny"'))
    update_settings({"security.restrictions_profile": str(p)})
    repo = tmp_path / "repo"
    repo.mkdir()
    ctrl = runtime.HorusRuntimeController(repo=repo, mode="headless", use_os_sandbox=False)
    try:
        result = ctrl.execute_governed_shell("pwd")
        assert not result["ok"] and "refus" in result["output"].lower()
        profile = detect_render_profile(force_plain=True, columns=80, rows=25)
        calls = []
        monkeypatch.setattr(ctrl.checkpointer, "undo_last", lambda: calls.append(1) or {"label": "c", "restored": []})
        monkeypatch.setattr(type(ctrl.checkpointer), "count", property(lambda self: 1))
        assert not execute_slash_command("/undo", ctrl, profile).ok
        assert not calls
    finally:
        ctrl.close()


def test_denied_command_never_launches_verifier_or_baseline(tmp_path, monkeypatch):
    import sys
    from horus.quality.procedures import run_baseline_reproduction
    from horus.quality.pqe import _run_pytest_targets
    from horus.verifier import run_independent_verification

    p = write_profile(tmp_path, BASE_PROFILE.replace('[tools.bash]\npermission = "ask"',
                                                      '[tools.bash]\npermission = "deny"'))
    update_settings({"security.restrictions_profile": str(p)})
    repo = tmp_path / "repo"
    repo.mkdir()
    marker = repo / "ran"
    (repo / "test_target.py").write_text("from pathlib import Path\nPath('ran').touch()\ndef test_ok(): pass\n")
    baseline = run_baseline_reproduction(repo, use_os_sandbox=False)
    assert not marker.exists() and not baseline["passed"]
    assert _run_pytest_targets(repo, use_os_sandbox=False)[0] is False
    assert not marker.exists()
    run_independent_verification(repo, task_id="verify", use_os_sandbox=False,
                                 command_argv=[sys.executable, "-c", "open('ran', 'w').close()"])
    assert not marker.exists()


def test_explicit_mission_reaches_transactions_even_without_environment(tmp_path, monkeypatch):
    from horus.engine.transaction import EditTransaction, TransactionError
    from horus.missions.authorization import MissionStore, revoke_mission
    from horus.missions.enforcement import mission_binding, worker_mission
    from tests.test_restrictions_profile import _mission

    db, mid = _mission(tmp_path, monkeypatch)
    for key in ("ID", "DB", "REPO", "BRANCH"):
        monkeypatch.delenv("HORUS_MISSION_" + key)
    store = MissionStore(db)
    try:
        context = {"mission_id": mid, "store": store, "repo": "demo/repo", "branch": "main"}
        with worker_mission(context):
            path = tmp_path / "sample.py"
            tx = EditTransaction(tmp_path)
            tx.write(path, "x = 42\n")
            revoke_mission(store, mid)
            with pytest.raises(TransactionError, match="REVOKED"):
                tx.commit()
            assert not path.exists()
        assert mission_binding() == (None, None)
    finally:
        store.close()


def test_toolbox_losing_its_original_mission_must_not_stage_edits(tmp_path, monkeypatch):
    from horus.engine.tools import Toolbox, ToolError_
    from tests.test_restrictions_profile import _mission

    repo = tmp_path / "repo"
    repo.mkdir()
    path = repo / "module.py"
    path.write_text("x = 1\n")
    _mission(tmp_path, monkeypatch)
    box = Toolbox(repo)
    monkeypatch.delenv("HORUS_MISSION_ID")
    monkeypatch.delenv("HORUS_MISSION_DB")
    with pytest.raises(ToolError_, match="binding changed"):
        box.apply_edit("module.py", "x = 1", "x = 2")
    assert path.read_text() == "x = 1\n"


@pytest.mark.parametrize("info", [{"remote_host": "cloud.invalid"}, {"model_info": {"fixture.context_length": 4096}}])
def test_profile_preflight_rejects_remote_alias_and_insufficient_context(
    tmp_path, monkeypatch, mock_ollama_factory, info,
):
    from horus.engine.ollama_chat import OllamaChat

    monkeypatch.delenv("HORUS_OLLAMA_HOST")
    active = update_settings({"models.default": "known-good:latest"})
    before = active.read_bytes()
    request = OllamaChat._request_with_headers

    def metadata(self, method, path, **kwargs):
        if path == "/api/show":
            return info, {}
        return request(self, method, path, **kwargs)

    monkeypatch.setattr(OllamaChat, "_request_with_headers", metadata)
    with mock_ollama_factory(tags=[MODEL]) as server:
        path = _profile(tmp_path, server.base_url)
        assert main(["config", "import-vibe", str(path), "--apply"]) != 0
        assert active.read_bytes() == before


def test_native_undo_restores_exact_crlf_bytes(isolated_horus_env):
    isolated_horus_env.mkdir(exist_ok=True)
    active = isolated_horus_env / "config.toml"
    before = b'# custom\r\n[appearance]\r\ntheme = "gruvbox"\r\n'
    active.write_bytes(before)
    update_settings({"theme": "oled-black"})
    assert main(["config", "undo"]) == 0
    assert active.read_bytes() == before


@pytest.mark.parametrize("authority", ["localhost:bogus", "[::1"])
def test_invalid_native_url_has_safe_diagnostic(authority):
    from horus.configuration.settings import SettingError

    with pytest.raises(SettingError, match="models.ollama_url") as err:
        update_settings({"models.ollama_url": f"http://user:secret@{authority}"})
    assert "secret" not in str(err.value)
