# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-004 (#35): an operator-activated restrictions profile on HORUS's real tool paths.

Each test drives the real Toolbox, EditTransaction, job-card actions or external-engine runner
with a profile switched on through the real settings file, and checks what reached the disk or
the shell. Acceptance bullets of #35, and the tests that cover them:

* all mutating paths are governed, no unrestricted shell fallback:
  test_every_write_path_is_checked, test_a_restricted_command_never_runs_on_the_host,
  test_external_engines_do_not_run_under_a_profile, test_job_cards_do_not_lift_the_profile
* unauthorized files, links, network, expired/revoked missions denied:
  test_protected_files_are_refused_for_reading_writing_and_searching,
  test_a_link_inside_the_repository_cannot_reach_a_protected_file,
  test_the_network_stays_off_whatever_the_profile_allows,
  test_a_revoked_or_expired_mission_still_denies_under_a_permissive_profile
* replay cannot cross a revocation or restriction boundary:
  test_a_recorded_write_cannot_be_replayed_past_a_new_restriction
* missing isolation blocks execution: test_a_restricted_command_never_runs_on_the_host
* no setting elevates privilege:
  test_allow_in_the_profile_never_widens_horus_protections,
  test_a_profile_that_cannot_be_read_or_validated_blocks_tools,
  test_a_repository_cannot_turn_the_profile_off
"""

from __future__ import annotations

import shutil
import textwrap
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config_profile_fixture import BASE_PROFILE as _FIXTURE_PROFILE

from horus.configuration import enforcement
from horus.configuration.settings import load_settings, update_settings
from horus.engine.tools import Toolbox, ToolError_
from horus.engine.transaction import EditTransaction, TransactionError

KEY = b"k" * 32
# The fixture's own patterns (.env, .ssh, *.key) are files HORUS refuses anyway; vault/ is protected
# only by the profile, so these tests show the profile's effect.
BASE_PROFILE = _FIXTURE_PROFILE.replace('"**/*.key",', '"**/*.key",\n    "**/vault/**",')

EDIT_FRIENDLY = """
version = 1
active_model = "qwen25c-7b-16k:latest"

[[providers]]
name = "ollama"
api_base = "http://127.0.0.1:11434/v1"
api_style = "openai"
backend = "generic"

[[models]]
name = "qwen25c-7b-16k:latest"
provider = "ollama"
alias = "qwen25c-7b-16k:latest"
max_context_length = 16384
auto_compact_threshold = 12288
"""


@pytest.fixture(autouse=True)
def _no_session_floor():
    enforcement.set_session_floor(None)
    yield
    enforcement.set_session_floor(None)


def _turn_on(tmp_path: Path, text: str = BASE_PROFILE, name: str = "horus-vibe.toml") -> Path:
    profile = tmp_path / name
    profile.write_text(textwrap.dedent(text), encoding="utf-8")
    update_settings({enforcement.SETTING_KEY: str(profile)})
    return profile


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "vault").mkdir(parents=True)
    (repo / "app.py").write_text("x = 1\n")
    (repo / "vault" / "notes.txt").write_text("vault text\n")
    return repo


def test_nothing_is_restricted_until_the_operator_turns_a_profile_on(tmp_path):
    repo = _repo(tmp_path)
    (tmp_path / "horus-vibe.toml").write_text(BASE_PROFILE)  # on disk, never configured
    assert enforcement.active_restrictions().active is False
    box = Toolbox(repo, use_os_sandbox=False)
    assert "wrote" in box.write_file("app.py", "x = 2\n", overwrite=True)
    assert "vault text" in box.read_file("vault/notes.txt")


def test_every_write_path_is_checked(tmp_path):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)  # write_file = deny; edit has no entry
    box = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match=r"CONFIG_RESTRICTED.*write_file.*Nothing was written"):
        box.write_file("app.py", "x = 2\n", overwrite=True)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.write_file("new.py", "y = 1\n")  # creating a file is write_file whichever tool does it
    assert (repo / "app.py").read_text() == "x = 1\n" and not (repo / "new.py").exists()
    assert "app.py" in box.apply_edit("app.py", "x = 1", "x = 3")  # edit is not denied
    assert (repo / "app.py").read_text() == "x = 3\n"
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.apply_edit("vault/notes.txt", "vault text", "changed")
    assert (repo / "vault" / "notes.txt").read_text() == "vault text\n"

    tx = EditTransaction(repo)  # free-standing batches (PQE, procedure engines)
    tx.write(repo / "app.py", "x = 4\n")
    tx.write(repo / "vault" / "notes.txt", "changed\n")
    with pytest.raises(TransactionError, match="CONFIG_RESTRICTED"):
        tx.commit()
    assert (repo / "app.py").read_text() == "x = 3\n", "a refused batch wrote part of itself"


def test_protected_files_are_refused_for_reading_writing_and_searching(tmp_path):
    repo = _repo(tmp_path)
    (repo / "private").mkdir()
    (repo / "public").mkdir()
    (repo / "private" / "notes.txt").write_text("needle private\n")
    (repo / "public" / "notes.txt").write_text("needle public\n")
    _turn_on(tmp_path, EDIT_FRIENDLY + textwrap.dedent("""
        [tools.read_file]
        permission = "ask"
        sensitive_file_patterns = ["**/private/**", "**/vault/**"]
    """))
    box = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match=r"CONFIG_RESTRICTED.*Nothing was read"):
        box.read_file("vault/notes.txt")
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.read_file("private/notes.txt")
    hits = box.grep("needle")
    assert "public/notes.txt" in hits and "private" not in hits
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.grep("needle", "private")


def test_a_link_inside_the_repository_cannot_reach_a_protected_file(tmp_path):
    repo = _repo(tmp_path)
    (repo / "docs").mkdir()
    (repo / "docs" / "readme.txt").symlink_to(repo / "vault" / "notes.txt")
    _turn_on(tmp_path)
    box = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match=r"\*\*/vault/\*\*"):
        box.read_file("docs/readme.txt")


def test_commands_outside_the_allowlist_sensitive_or_chained_are_refused(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)  # allowlist: pwd, ls, git status, ollama list, echo; never sudo, env, curl
    from horus.engine import tools

    ran: list[str] = []
    monkeypatch.setattr(tools, "run_in_os_sandbox",
                        lambda cmd, *a, **k: (ran.append(cmd), (0, "ok", "", {"sandbox_mode": "fake"}))[1])
    box = Toolbox(repo, use_os_sandbox=True)
    for command, why in [
        ("python3 app.py", "allowlist"),
        ("curl http://example.invalid", "sensitive pattern 'curl'"),
        ("ls; touch made.txt", "metacharacters"),
        ("ls $(touch made.txt)", "metacharacters"),
        ("ls vault/notes.txt", r"\*\*/vault/\*\*"),
    ]:
        with pytest.raises(ToolError_, match=why):
            box.run_command(command)
    assert ran == [], f"a refused command reached the shell: {ran}"
    assert box.run_command("ls").startswith("exit=0")
    assert ran == ["ls"]


def test_a_restricted_command_never_runs_on_the_host(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    unsandboxed = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match="CONTAINMENT_REQUIRED"):
        unsandboxed.run_command("ls")

    from horus.engine import tools

    seen: dict = {}

    def fake_sandbox(cmd, workspace, **kw):
        seen.update(kw)
        raise tools.SandboxUnavailableError("bubblewrap is not installed")

    monkeypatch.setattr(tools, "run_in_os_sandbox", fake_sandbox)
    with pytest.raises(ToolError_, match="bubblewrap is not installed"):
        Toolbox(repo, use_os_sandbox=True).run_command("ls")
    assert seen["require_os_sandbox"] is True, "a restricted command was allowed to fall back to the host"
    assert seen["allow_network"] is False


@pytest.mark.skipif(shutil.which("bwrap") is None, reason="needs bubblewrap")
def test_the_network_stays_off_whatever_the_profile_allows(tmp_path):
    repo = _repo(tmp_path)
    _turn_on(tmp_path, EDIT_FRIENDLY + textwrap.dedent("""
        [tools.bash]
        permission = "allow"
        allowlist = ["python3 -c"]

        [tools.web_fetch]
        permission = "allow"

        [tools.web_search]
        permission = "allow"
    """))
    box = Toolbox(repo, use_os_sandbox=True)
    assert not {"web_fetch", "web_search"} & {s["function"]["name"] for s in box.schemas()}
    # 192.0.2.1 is a documentation address; inside the sandbox there is no route to anything.
    out = box.run_command("python3 -c \"__import__('socket').create_connection(('192.0.2.1', 80), 3)\"")
    assert not out.startswith("exit=0"), out
    assert "unreachable" in out.lower() or "errno" in out.lower(), out


def test_a_profile_that_cannot_be_read_or_validated_blocks_tools(tmp_path):
    repo = _repo(tmp_path)
    update_settings({enforcement.SETTING_KEY: str(tmp_path / "missing.toml")})
    box = Toolbox(repo, use_os_sandbox=False)
    for call in (lambda: box.read_file("app.py"), lambda: box.write_file("app.py", "x = 2\n", overwrite=True),
                 lambda: box.run_command("ls"), lambda: box.apply_edit("app.py", "x = 1", "x = 2")):
        with pytest.raises(ToolError_, match="cannot be read"):
            call()
    _turn_on(tmp_path, "version = 1\nactive_model = [\n", name="broken.toml")
    with pytest.raises(ToolError_, match="is not valid"):
        box.read_file("app.py")
    _turn_on(tmp_path, BASE_PROFILE.replace("bypass_tool_permissions = false", "bypass_tool_permissions = true"),
             name="bypass.toml")
    with pytest.raises(ToolError_, match="bypass"):
        box.write_file("app.py", "x = 2\n", overwrite=True)
    assert (repo / "app.py").read_text() == "x = 1\n"


def test_allow_in_the_profile_never_widens_horus_protections(tmp_path):
    repo = _repo(tmp_path)
    (repo / "tests").mkdir()
    (repo / "tests" / "test_app.py").write_text("def test_x():\n    assert True\n")
    _turn_on(tmp_path, EDIT_FRIENDLY.replace('version = 1', 'version = 1\noutside_workdir = "allow"\n'
                                             'default_approval_policy = "allow"') + textwrap.dedent("""
        [tools.write_file]
        permission = "allow"

        [tools.read_file]
        permission = "allow"
    """))
    box = Toolbox(repo, use_os_sandbox=False, permitted_files=["app.py"])
    with pytest.raises(ToolError_, match="test files"):
        box.write_file("tests/test_app.py", "def test_x():\n    assert False\n", overwrite=True)
    with pytest.raises(ToolError_):
        box.write_file("../outside.py", "x = 1\n")
    with pytest.raises(ToolError_, match="permitted_files"):
        box.write_file("other.py", "x = 1\n")
    with pytest.raises(ToolError_):
        box.read_file(str(tmp_path / "horus-vibe.toml"))  # outside the repository
    assert not (tmp_path / "outside.py").exists() and not (repo / "other.py").exists()


def test_a_repository_cannot_turn_the_profile_off(tmp_path):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    (repo / ".horus").mkdir()
    (repo / ".horus" / "config.toml").write_text('[security]\nrestrictions_profile = ""\n')
    settings = load_settings(repo)
    assert settings.values[enforcement.SETTING_KEY].endswith("horus-vibe.toml")
    assert enforcement.active_restrictions(settings).active
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)


# --- the mission boundary still decides -------------------------------------------------------

def _mission(tmp_path: Path, monkeypatch, **over) -> tuple[Path, str]:
    from horus.missions.authorization import MissionStore, sign_manifest

    now = datetime.now(timezone.utc)
    manifest = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": str(uuid.uuid4()),
        "operator_id": "horus:operator:test",
        "objective": "restrictions profile qualification",
        "deliverables": [{"id": "D1", "description": "x", "verification": "independent",
                          "acceptance_criteria": ["receipt"]}],
        "scope": {"repositories": [{"repo": "demo/repo", "branches": ["main"],
                                    "actions": ["read", "edit", "test", "commit"]}],
                  "devices": [], "explicitly_denied": ["force_push"]},
        "limits": {"max_spend_usd": 0, "max_runtime_s": 3600, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions", "restore_points": [],
                            "allowed_actions": []},
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nonce": uuid.uuid4().hex + uuid.uuid4().hex[:16],
    }
    manifest.update(over)
    db = tmp_path / "missions.db"
    store = MissionStore(db)
    signed = sign_manifest(manifest, KEY)
    store.activate(signed["mission_id"], signed, KEY)
    store.close()
    monkeypatch.setenv("HORUS_MISSION_ID", signed["mission_id"])
    monkeypatch.setenv("HORUS_MISSION_DB", str(db))
    monkeypatch.setenv("HORUS_MISSION_REPO", "demo/repo")
    monkeypatch.setenv("HORUS_MISSION_BRANCH", "main")
    return db, signed["mission_id"]


def test_a_revoked_or_expired_mission_still_denies_under_a_permissive_profile(tmp_path, monkeypatch):
    from horus.missions.authorization import MissionStore, revoke_mission

    repo = _repo(tmp_path)
    _turn_on(tmp_path, EDIT_FRIENDLY + '\n[tools.write_file]\npermission = "allow"\n')
    db, mission_id = _mission(tmp_path, monkeypatch)
    box = Toolbox(repo, use_os_sandbox=False)
    assert "wrote" in box.write_file("app.py", "x = 2\n", overwrite=True)  # the mission allows edits
    store = MissionStore(db)
    revoke_mission(store, mission_id)
    store.close()
    with pytest.raises(ToolError_, match="REVOKED"):
        Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 3\n", overwrite=True)
    assert (repo / "app.py").read_text() == "x = 2\n"


def test_a_recorded_write_cannot_be_replayed_past_a_new_restriction(tmp_path, monkeypatch):
    from unittest.mock import patch
    from horus.engine import tools

    repo = _repo(tmp_path)
    _mission(tmp_path, monkeypatch)
    Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)  # DONE recorded
    (repo / "app.py").write_text("x = 1\n")  # the operator puts the old text back
    _turn_on(tmp_path)  # now write_file is denied
    with patch.object(tools, "_atomic_write", wraps=tools._atomic_write) as writer:
        with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
            Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)
        writer.assert_not_called()
    assert (repo / "app.py").read_text() == "x = 1\n"


# --- paths outside the Toolbox -----------------------------------------------------------------

def test_external_engines_do_not_run_under_a_profile(tmp_path):
    from horus.engines.base import (EngineCapabilities, EngineOutcome, EngineTaskSpec,
                                    run_contained_external_engine)

    repo = _repo(tmp_path)
    _turn_on(tmp_path, EDIT_FRIENDLY)
    marker = repo / "engine-ran.txt"
    result = run_contained_external_engine(
        engine_id="fake_engine",
        caps=EngineCapabilities(engine_id="fake_engine", display_name="Fake", available=True, status="AVAILABLE"),
        spec=EngineTaskSpec(task_id="t1", workspace=repo, objective="write a file"),
        argv=["touch", str(marker)],
        env={},
        parse_tokens_fn=lambda out, err: (0, 0),
    )
    assert result.outcome == EngineOutcome.BLOCKED
    assert "restrictions profile" in (result.error or "")
    assert not marker.exists(), "the engine ran"


def test_job_cards_do_not_lift_the_profile(tmp_path):
    from horus.job.card import Card
    from horus.job.run import Violation, _act

    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    card = Card(job="change the notes", change=("vault/notes.txt", "app.py"), run=("curl http://example.invalid",),
                check="true")
    with pytest.raises(Violation, match="CONFIG_RESTRICTED"):
        _act(card, repo, "write", {"path": "vault/notes.txt", "content": "changed\n"})
    with pytest.raises(Violation, match="CONFIG_RESTRICTED"):
        _act(card, repo, "run", {"command": "curl http://example.invalid"})
    assert (repo / "vault" / "notes.txt").read_text() == "vault text\n"


def test_the_report_says_what_is_restricted_and_what_is_never_honored(tmp_path):
    _turn_on(tmp_path)
    text = "\n".join(enforcement.describe(enforcement.active_restrictions()))
    assert "write_file: denied" in text
    assert "only pwd, ls, git status, ollama list, echo" in text
    for never in ("bypass_tool_permissions", "outside_workdir", "smart_approve", "network"):
        assert never in text
