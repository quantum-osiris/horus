# SPDX-License-Identifier: Apache-2.0
"""CFG-004 regressions on the actual tools. All profiles and grants live under tmp_path."""

import os
from unittest.mock import Mock

import pytest

from horus.configuration import enforcement
from horus.engine import tools
from horus.engine.structured_tools import register_structured_tools
from horus.engine.tools import Toolbox, ToolError_
from horus.engine.transaction import EditTransaction, TransactionError
from horus.job import run
from horus.job.card import Card
from horus.missions.authorization import MissionStore
from test_restrictions_profile import EDIT_FRIENDLY, _mission, _repo, _turn_on


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in ("ID", "DB", "REPO", "BRANCH"):
        monkeypatch.delenv("HORUS_MISSION_" + key, raising=False)
    enforcement.set_session_floor(None)


@pytest.mark.parametrize("key", ["ID", "DB"])
def test_incomplete_mission_does_not_enable_legacy_mode(tmp_path, monkeypatch, key):
    repo = _repo(tmp_path)
    monkeypatch.setenv("HORUS_MISSION_" + key, str(tmp_path / "invalid"))
    tx = EditTransaction(repo)
    tx.write(repo / "note.txt", "draft")
    with pytest.raises(TransactionError, match="INCOMPLETE_MISSION"):
        tx.commit()
    with pytest.raises(ToolError_, match="INCOMPLETE_MISSION"):
        Toolbox(repo).write_file("note.txt", "draft")
    assert not (repo / "note.txt").exists()


def test_transaction_revalidates_paths_before_commit(tmp_path):
    repo = _repo(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    tx = EditTransaction(repo)
    tx.write(repo / "app.py", "x = 2\n")
    tx.write(repo / "target" / "note.txt", "draft")
    (repo / "target").symlink_to(outside, target_is_directory=True)
    with pytest.raises(TransactionError, match="path"):
        tx.commit()
    assert not (outside / "note.txt").exists()
    assert (repo / "app.py").read_text() == "x = 1\n"


def test_legacy_batch_flag_cannot_override_revocation(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)
    tx = EditTransaction(repo, enforce_mission=False)
    tx.write(repo / "app.py", "x = 2\n")
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    with pytest.raises(TransactionError, match="REVOKED"):
        tx.commit()
    assert (repo / "app.py").read_text() == "x = 1\n"


@pytest.mark.parametrize("cmd", ["ls\npwd", "echo x > file.txt", "ls < input.txt"])
def test_allowlist_cannot_chain_or_redirect(tmp_path, monkeypatch, cmd):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    sandbox = Mock(return_value=(0, "", "", {}))
    monkeypatch.setattr(tools, "run_in_os_sandbox", sandbox)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo).run_command(cmd)
    sandbox.assert_not_called()


def test_active_mission_forces_containment_and_no_false_completion(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, _ = _mission(tmp_path, monkeypatch)
    host = Mock(return_value=(0, "", "", {}))
    monkeypatch.setattr(tools, "run_process_bounded", host)
    with pytest.raises(ToolError_, match="CONTAINMENT_REQUIRED"):
        Toolbox(repo, use_os_sandbox=False).run_command("pytest")
    host.assert_not_called()
    sandbox = Mock(side_effect=tools.SandboxUnavailableError("no isolation"))
    monkeypatch.setattr(tools, "run_in_os_sandbox", sandbox)
    with pytest.raises(ToolError_, match="no isolation"):
        Toolbox(repo).run_command("pytest")
    assert sandbox.call_args.kwargs["require_os_sandbox"] is True
    assert sandbox.call_args.kwargs["allow_network"] is False
    store = MissionStore(db)
    assert store._db.execute("SELECT COUNT(*) FROM actions").fetchone()[0] == 0
    store.close()


def test_profile_applies_to_engine_checks_and_extension_dispatch(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    sandbox = Mock(return_value=(0, "", "", {}))
    monkeypatch.setattr(tools, "run_in_os_sandbox", sandbox)
    box = Toolbox(repo)
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        box.run_check("python3 check.py", 1)
    sandbox.assert_not_called()
    handler = Mock(return_value="ok")
    box.register_tool({"function": {"name": "inspect_test_failures"}}, handler)
    with pytest.raises(ToolError_, match="governed"):
        box.dispatch("inspect_test_failures", {})
    handler.assert_not_called()


def test_mission_revocation_blocks_structured_tests_and_engine_checks(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)
    sandbox = Mock(return_value=(0, "", "", {}))
    monkeypatch.setattr(tools, "run_in_os_sandbox", sandbox)
    box = Toolbox(repo)
    register_structured_tools(box)
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    with pytest.raises(ToolError_, match="REVOKED"):
        box.dispatch("inspect_test_failures", {"target": "app.py"})
    with pytest.raises(ToolError_, match="REVOKED"):
        box.run_check("python3 check.py", 1)
    sandbox.assert_not_called()


def test_job_card_cannot_replace_a_revoked_mission(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)
    store = MissionStore(db)
    store.revoke(mid)
    store.close()
    card = Card("change app", ("app.py",), ("pytest",), "pytest")
    with pytest.raises(run.Violation, match="REVOKED"):
        run._act(card, repo, "write", {"path": "app.py", "content": "x = 2\n"})
    assert (repo / "app.py").read_text() == "x = 1\n"


def test_job_planner_and_supervisor_must_follow_profile(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    _turn_on(tmp_path)
    with pytest.raises(run.Violation, match="CONFIG_RESTRICTED"):
        run._read(repo, "vault/notes.txt")
    locked = Mock(return_value=(1, ""))
    monkeypatch.setattr(run, "run_locked", locked)
    card = Card("check", (), ("pytest",), "pytest")
    with pytest.raises(run.Violation, match="CONFIG_RESTRICTED"):
        run._work(repo, card, repo, "example", lambda *_: {}, [], 1)
    locked.assert_not_called()


def test_profile_replacement_same_size_and_timestamp_is_rechecked(tmp_path):
    repo = _repo(tmp_path)
    profile = _turn_on(tmp_path, EDIT_FRIENDLY + '\n[tools.read_file]\npermission = "ask" \n')
    assert "vault text" in Toolbox(repo).read_file("vault/notes.txt")
    before = profile.stat()
    replacement = tmp_path / "replacement.toml"
    replacement.write_text(profile.read_text().replace('"ask" ', '"deny"'))
    os.utime(replacement, ns=(before.st_atime_ns, before.st_mtime_ns))
    replacement.replace(profile)
    assert profile.stat().st_size == before.st_size
    with pytest.raises(ToolError_, match="CONFIG_RESTRICTED"):
        Toolbox(repo).read_file("vault/notes.txt")


def test_partial_binding_cannot_replay_across_missions(tmp_path, monkeypatch):
    from horus.missions.capabilities import ActionRequest, authorize_action

    db, mid = _mission(tmp_path, monkeypatch)
    store = MissionStore(db)
    store._db.execute("INSERT INTO action_requests VALUES ('unbound', '{}')")
    store._db.commit()
    req = ActionRequest(mid, "next-action", "unbound", "edit", repo="demo/repo", branch="main")
    decision = authorize_action(store, req)
    store.close()
    assert not decision.allowed and decision.code == "IDEMPOTENCY_CONFLICT"


def test_failed_isolation_retry_reuses_exact_binding_once(tmp_path, monkeypatch):
    repo = _repo(tmp_path)
    db, _ = _mission(tmp_path, monkeypatch)
    sandbox = Mock(side_effect=[tools.SandboxUnavailableError("offline"), (0, "ok", "", {})])
    monkeypatch.setattr(tools, "run_in_os_sandbox", sandbox)
    box = Toolbox(repo)
    with pytest.raises(ToolError_, match="offline"):
        box.run_command("pytest")
    assert box.run_command_result("pytest") == (0, "ok")
    assert "DONE" in box.run_command("pytest")
    assert sandbox.call_count == 2
    store = MissionStore(db)
    receipt = store._db.execute("SELECT a.action_id, a.request_json, r.request_json "
                                "FROM actions a JOIN action_requests r USING(idempotency_key)").fetchall()
    store.close()
    assert len(receipt) == 1 and receipt[0][1] == receipt[0][2]


def test_worker_job_cannot_close_shared_grant_or_lose_it_during_staging(tmp_path, monkeypatch):
    from horus.missions import enforcement as mission_api

    worker_mission = getattr(mission_api, "worker_mission", None)
    assert callable(worker_mission), "the dispatcher must bind its mission to nested operations"
    repo = _repo(tmp_path)
    db, mid = _mission(tmp_path, monkeypatch)
    for key in ("ID", "DB", "REPO", "BRANCH"):
        monkeypatch.delenv("HORUS_MISSION_" + key)
    store = MissionStore(db)
    card = Card("change app", ("app.py",), ("pytest",), "pytest")
    with worker_mission({"mission_id": mid, "store": store, "repo": "demo/repo", "branch": "main"}):
        run._act(card, repo, "write", {"path": "app.py", "content": "x = 2\n"})
        tx = EditTransaction(repo)
        tx.write(repo / "app.py", "x = 3\n")
        assert store.get(mid) is not None
    store.close()
    with pytest.raises(TransactionError, match="MISSION_MISMATCH"):
        tx.commit()
    assert (repo / "app.py").read_text() == "x = 2\n"
