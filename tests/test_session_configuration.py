# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-006 (#37): each session records what it runs under; a resume never quietly loosens it.

Acceptance bullets of #37, and the tests that cover them:

* sessions resume consistently: test_restart_resumes_the_same_session_with_its_record,
  test_rolling_the_profile_back_makes_the_session_consistent_again
* config changes require revalidation where needed:
  test_resume_keeps_the_restrictions_the_session_started_with,
  test_stricter_settings_apply_to_a_resumed_session_at_once
* old session records remain readable: test_old_session_records_remain_readable
* audit records redact secrets: test_audit_records_hold_no_secrets
* restart and rollback tests pass: the restart and rollback tests above
"""

from __future__ import annotations

import json
import sqlite3
import textwrap
from pathlib import Path

import pytest

from config_profile_fixture import BASE_PROFILE as _FIXTURE_PROFILE

from horus.configuration import enforcement
from horus.configuration.settings import update_settings
from horus.engine.tools import Toolbox, ToolError_
from horus.tui import runtime

PROFILE = _FIXTURE_PROFILE.replace('"**/*.key",', '"**/*.key",\n    "**/vault/**",')


@pytest.fixture(autouse=True)
def _no_session_floor():
    enforcement.set_session_floor(None)
    yield
    enforcement.set_session_floor(None)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    (r / "vault").mkdir(parents=True)
    (r / "app.py").write_text("x = 1\n")
    (r / "vault" / "notes.txt").write_text("vault text\n")
    (r / ".env").write_text("API_TOKEN=do-not-record-me\n")
    return r


def _open(tmp_path: Path, repo: Path, **kw) -> runtime.HorusRuntimeController:
    return runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                          chat_fn=lambda **_: {"content": "ok"}, use_os_sandbox=False, **kw)


def _profile(tmp_path: Path, text: str = PROFILE) -> Path:
    path = tmp_path / "horus-vibe.toml"
    path.write_text(textwrap.dedent(text), encoding="utf-8")
    update_settings({enforcement.SETTING_KEY: str(path)})
    return path


def _row(tmp_path: Path, session_id: str) -> dict:
    with sqlite3.connect(tmp_path / "s.db") as conn:
        conn.row_factory = sqlite3.Row
        return dict(conn.execute("SELECT * FROM tui_engineering_sessions WHERE session_id = ?",
                                 (session_id,)).fetchone())


def _scrollback(ctrl) -> str:
    return "\n".join(str(i.get("text")) for i in ctrl.state.scrollback)


def test_a_new_session_records_what_it_runs_under(tmp_path, repo):
    ctrl = _open(tmp_path, repo)
    sid = ctrl.state.session_id
    ctrl.close()
    record = json.loads(_row(tmp_path, sid)["configuration"])
    assert record["schema"] == "horus.session-configuration.v1"
    assert record["model"] == ctrl.model and record["provider"] == "ollama"
    assert len(record["settings_digest"]) == 64 and record["source_revision"]
    assert record["restrictions"] is None
    journal = Path(_row(tmp_path, sid)["journal_path"]).read_text()
    assert '"session.configuration"' in journal


def test_audit_records_hold_no_secrets(tmp_path, repo, monkeypatch):
    _profile(tmp_path)
    monkeypatch.delenv("HORUS_OLLAMA_HOST", raising=False)  # so the setting itself is what gets recorded
    update_settings({"models.ollama_url": "http://operator:s3cret-pass@127.0.0.1:11434/?token=abc123"})
    ctrl = _open(tmp_path, repo, host="http://operator:s3cret-pass@127.0.0.1:11434/?token=abc123")
    sid = ctrl.state.session_id
    ctrl.close()
    row = _row(tmp_path, sid)
    record = json.loads(row["configuration"])
    assert record["inference_host"] == "http://127.0.0.1:11434/"
    assert record["settings"]["models.ollama_url"] == "http://127.0.0.1:11434/"
    assert record["restrictions"]["tools"]["bash"]["sensitive_patterns"] == ["sudo", "env", "curl"]
    stored = row["configuration"] + Path(row["journal_path"]).read_text()
    for secret in ("s3cret-pass", "abc123", "do-not-record-me", "vault text"):
        assert secret not in stored, f"{secret!r} reached the session record"


def test_restart_resumes_the_same_session_with_its_record(tmp_path, repo):
    _profile(tmp_path)
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    started = _row(tmp_path, sid)["configuration"]
    first.close()
    again = _open(tmp_path, repo, session_id=sid)  # a new process, same database
    assert again.state.session_id == sid
    events = [json.loads(line) for line in Path(_row(tmp_path, sid)["journal_path"]).read_text().splitlines()]
    assert not [e for e in events if e.get("event_type") == "session.configuration_changed"]
    assert _row(tmp_path, sid)["configuration"] == started, "a resume rewrote the start record"
    again.close()


def test_resume_keeps_the_restrictions_the_session_started_with(tmp_path, repo):
    _profile(tmp_path)  # write_file denied, vault/ protected
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    first.close()

    update_settings({enforcement.SETTING_KEY: None})  # the operator turns the profile off
    resumed = _open(tmp_path, repo, session_id=sid)
    notice = _scrollback(resumed)
    assert "allow more than when this session started" in notice
    assert "the restrictions profile was turned off" in notice
    with pytest.raises(ToolError_, match=r"this session's start.*CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).read_file("vault/notes.txt")
    resumed.close()

    fresh = _open(tmp_path, repo)  # a new session works under the current settings
    assert "wrote" in Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)
    fresh.close()


def test_rolling_the_profile_back_makes_the_session_consistent_again(tmp_path, repo):
    path = _profile(tmp_path)
    original = path.read_bytes()
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    first.close()

    path.write_text(PROFILE.replace('    "**/vault/**",\n', ""), encoding="utf-8")  # loosened
    loosened = _open(tmp_path, repo, session_id=sid)
    assert "sensitive_file_patterns lost ['**/vault/**']" in _scrollback(loosened)
    with pytest.raises(ToolError_, match="this session's start"):
        Toolbox(repo, use_os_sandbox=False).read_file("vault/notes.txt")
    loosened.close()

    path.write_bytes(original)  # rollback: the profile as the session started with it
    restored = _open(tmp_path, repo, session_id=sid)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED") as refused:  # the profile itself, again
        Toolbox(repo, use_os_sandbox=False).read_file("vault/notes.txt")
    assert "this session's start" not in str(refused.value)
    events = [json.loads(line) for line in Path(_row(tmp_path, sid)["journal_path"]).read_text().splitlines()]
    last_change = [e for e in events if e.get("event_type") == "session.configuration_changed"]
    assert len(last_change) == 1, "the restored profile was still reported as a change"
    restored.close()


def test_stricter_settings_apply_to_a_resumed_session_at_once(tmp_path, repo):
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    first.close()
    _profile(tmp_path)
    resumed = _open(tmp_path, repo, session_id=sid)
    assert "Settings changed since this session last ran: security.restrictions_profile:" in _scrollback(resumed)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).write_file("app.py", "x = 2\n", overwrite=True)
    resumed.close()


def test_old_session_records_remain_readable(tmp_path, repo):
    old_schema = runtime.TUI_SESSIONS_SQL  # the table as it was before the configuration column
    with sqlite3.connect(tmp_path / "s.db") as conn:
        conn.executescript(old_schema)
        columns = {r[1] for r in conn.execute("PRAGMA table_info(tui_engineering_sessions)")}
        assert "configuration" not in columns
        journal = tmp_path / "old.protocol.jsonl"
        journal.write_text("")
        conn.execute(
            "INSERT INTO tui_engineering_sessions (session_id, workspace_path, baseline_tree_sha256, "
            "latest_tree_sha256, provider, model, engine_id, mode, journal_path, created_at, updated_at) "
            "VALUES ('hsess_old', ?, '', '', 'ollama', 'old-model:latest', 'native_horus', 'inline', ?, "
            "'2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
            (str(repo), str(journal)),
        )
    resumed = _open(tmp_path, repo, session_id="hsess_old")
    assert resumed.state.session_id == "hsess_old" and resumed.model == "old-model:latest"
    assert "recorded before HORUS kept each session's configuration" in _scrollback(resumed)
    resumed.close()
    assert _row(tmp_path, "hsess_old")["configuration"] is None  # read, never rewritten


def test_a_change_is_announced_once_not_on_every_resume(tmp_path, repo):
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    first.close()
    update_settings({"appearance.theme": "gruvbox"})
    for _ in range(3):  # the service runs every browser request as a resume of the session
        again = _open(tmp_path, repo, session_id=sid)
        again.close()
    events = [json.loads(line) for line in Path(_row(tmp_path, sid)["journal_path"]).read_text().splitlines()]
    notices = [e["payload"] for e in events if e.get("event_type") == "session.configuration_changed"]
    assert len(notices) == 1, notices
    assert any(d.startswith("appearance.theme: ") and d.endswith("-> gruvbox") for d in notices[0]["differences"])
    assert len([e for e in events if e.get("event_type") == "session.configuration"]) == 4  # start + 3 resumes


def _notices(tmp_path, sid) -> list[dict]:
    events = [json.loads(line) for line in Path(_row(tmp_path, sid)["journal_path"]).read_text().splitlines()]
    return [e["payload"] for e in events if e.get("event_type") == "session.configuration_changed"]


def test_a_profile_that_breaks_mid_session_is_reported_as_unusable_not_as_turned_off(tmp_path, repo):
    path = _profile(tmp_path)
    first = _open(tmp_path, repo)
    sid = first.state.session_id
    first.close()
    path.write_text("this is [not valid toml\n", encoding="utf-8")
    broken = _open(tmp_path, repo, session_id=sid)
    broken.close()
    message = _notices(tmp_path, sid)[-1]["message"]
    assert message.startswith("The restrictions profile cannot be used now:") and "turned off" not in message.split(";")[0]
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo, use_os_sandbox=False).read_file("app.py")  # fail closed: every file tool refused


def test_a_profile_edited_in_place_is_reported_once(tmp_path, repo):
    first = _open(tmp_path, repo)  # started with no profile
    sid = first.state.session_id
    first.close()
    path = _profile(tmp_path)
    _open(tmp_path, repo, session_id=sid).close()  # notice 1: the setting changed
    path.write_text(PROFILE.replace('"sudo",', '"sudo", "rm",'), encoding="utf-8")  # same path, stricter
    for _ in range(2):
        _open(tmp_path, repo, session_id=sid).close()
    notices = _notices(tmp_path, sid)
    assert len(notices) == 2, [n["message"] for n in notices]
    assert notices[1]["message"] == "Your restrictions changed since this session last ran; they apply now."
