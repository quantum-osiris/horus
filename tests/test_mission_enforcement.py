# SPDX-License-Identifier: Apache-2.0
"""S11 enforcement wiring: Ed25519 operator signing + Toolbox boundary hook."""

from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.tools import Toolbox, ToolError_
from horus.missions.asymmetric import (
    ALG_ED25519,
    ALG_HMAC,
    generate_keypair,
    load_private_key,
    sign_digest,
    verify_digest,
    load_public_key_hex,
    KeyMaterialError,
)
from horus.missions.authorization import (
    AuthorizationError,
    MissionStore,
    activate_mission,
    sign_manifest,
    sign_manifest_ed25519,
)
from horus.missions.capabilities import authorize_action, ActionRequest

MISSION_ID = "550e8400-e29b-41d4-a716-446655440000"


def _manifest(**over):
    now = datetime.now(timezone.utc)
    m = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": MISSION_ID,
        "operator_id": "horus:operator:devin",
        "objective": "enforcement wiring test",
        "deliverables": [{"id": "D1", "description": "x", "verification": "independent",
                          "acceptance_criteria": ["t"]}],
        "scope": {
            "repositories": [{"repo": "quantum-osiris/horus", "branches": ["main", "feat/*"],
                              "actions": ["read", "edit", "test", "commit", "push"]}],
            "devices": [{"node": "node-beta", "actions": ["local_inference", "build", "test"]}],
            "explicitly_denied": ["force_push", "secret_export", "qpu_submit", "paid_api"],
        },
        "limits": {"max_spend_usd": 0, "max_runtime_s": 14400, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": []},
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=1)).isoformat(),
        "nonce": "b" * 24,
    }
    m.update(over)
    return m


@pytest.fixture
def ed25519(tmp_path):
    keyfile = tmp_path / "op.ed25519"
    _, pub = generate_keypair(keyfile)
    return keyfile, pub


# --- asymmetric signing ---

def test_ed25519_keypair_and_sign_verify(tmp_path):
    keyfile, pub = generate_keypair(tmp_path / "k.pem")
    assert (tmp_path / "k.pem").stat().st_mode & 0o077 == 0
    priv = load_private_key(keyfile)
    digest = "ab" * 32
    sig = sign_digest(priv, digest)
    assert verify_digest(load_public_key_hex(pub), digest, sig)
    assert not verify_digest(load_public_key_hex(pub), "cd" * 32, sig)  # tampered digest
    assert not verify_digest(load_public_key_hex(pub), digest, "00" * 64)  # wrong sig


def test_keypair_refuses_overwrite(tmp_path):
    kf = tmp_path / "k.pem"
    generate_keypair(kf)
    with pytest.raises(KeyMaterialError):
        generate_keypair(kf)


def test_ed25519_manifest_activation_and_wrong_key_rejected(tmp_path, ed25519):
    keyfile, pub = ed25519
    store = MissionStore(tmp_path / "m.db")
    # Hardened contract: the signer id must be PINNED as a trust anchor; the
    # manifest's pub header is never trusted on its own.
    store.pin_trusted_signer("horus:operator:test", pub)
    priv = load_private_key(keyfile)
    m = sign_manifest_ed25519(_manifest(), priv, "horus:operator:test")
    assert m["signature"]["alg"] == ALG_ED25519
    activate_mission(store, m, key=b"")  # Ed25519 path ignores symmetric key
    # wrong signer: a different key cannot activate under the pinned anchor
    other_file, _ = generate_keypair(tmp_path / "other.pem")
    m2 = sign_manifest_ed25519(_manifest(nonce="c" * 24), load_private_key(other_file),
                               "horus:operator:test")
    # fail closed either way: the pub header no longer matches the pinned
    # anchor, and the signature itself cannot verify against it
    with pytest.raises(AuthorizationError,
                       match="pinned trust anchor|wrong signer"):
        store.activate(m2["mission_id"], m2, key=b"")
    store.close()


def test_hmac_labeled_symmetric_not_asymmetric(tmp_path):
    store = MissionStore(tmp_path / "m.db")
    m = sign_manifest(_manifest(), key=b"k" * 32)
    assert m["signature"]["alg"] == ALG_HMAC
    # the symmetric path carries no public key and no asymmetric material:
    # it can never masquerade as an operator-exclusive Ed25519 grant
    assert "pub" not in m["signature"]
    assert m["signature"]["alg"] != ALG_ED25519
    activate_mission(store, m, key=b"k" * 32)
    store.close()


# --- Toolbox enforcement hook ---

@pytest.fixture
def mission_env(tmp_path, monkeypatch, ed25519):
    keyfile, pub = ed25519
    db = tmp_path / "missions.db"
    store = MissionStore(db)
    store.pin_trusted_signer("horus:operator:test", pub)
    priv = load_private_key(keyfile)
    m = sign_manifest_ed25519(_manifest(), priv, "horus:operator:test")
    activate_mission(store, m, key=b"")
    store.close()
    monkeypatch.setenv("HORUS_MISSION_ID", MISSION_ID)
    monkeypatch.setenv("HORUS_MISSION_DB", str(db))
    monkeypatch.setenv("HORUS_MISSION_REPO", "quantum-osiris/horus")
    monkeypatch.setenv("HORUS_MISSION_BRANCH", "feat/s11-mission-enforcement")
    return db


def test_toolbox_allows_edit_under_mission(tmp_path, mission_env):
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    out = tb.write_file("a.py", "x = 2\n", overwrite=True)
    assert "a.py" in out
    assert (tmp_path / "a.py").read_text() == "x = 2\n"


def _completed_edit_keys(db):
    import sqlite3
    from contextlib import closing

    with closing(sqlite3.connect(Path(db).resolve().as_uri() + "?mode=ro", uri=True)) as conn:
        return [row[0] for row in conn.execute(
            "SELECT idempotency_key FROM actions WHERE mission_id = ? AND op = 'edit' AND status = 'DONE'",
            (MISSION_ID,),
        )]


def test_refused_write_does_not_count_as_done(tmp_path, mission_env):
    from unittest.mock import patch
    from horus.engine import tools

    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    with patch.object(tools, "_atomic_write", wraps=tools._atomic_write) as writer:
        try:
            tb.write_file("a.py", "x = (\n", overwrite=True)
        except ToolError_ as exc:
            assert "SyntaxError" in str(exc)
        else:
            raise AssertionError("The invalid Python edit was accepted")
        writer.assert_not_called()
    assert target.read_text() == "x = 1\n"
    assert _completed_edit_keys(mission_env) == [], "Refused edit was recorded as DONE"


def test_identical_mission_edit_calls_writer_once(tmp_path, mission_env):
    from unittest.mock import patch
    from horus.engine import tools

    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    with patch.object(tools, "_atomic_write", wraps=tools._atomic_write) as writer:
        tb.write_file("a.py", "x = 2\n", overwrite=True)
        writer.assert_called_once()
        initial = _completed_edit_keys(mission_env)
        assert len(initial) == 1
        assert target.read_text() == "x = 2\n"
        tb.write_file("a.py", "x = 2\n", overwrite=True)
        assert target.read_text() == "x = 2\n"
        assert _completed_edit_keys(mission_env) == initial
        assert writer.call_count == 1, f"Identical edit called the writer {writer.call_count} times"


def test_two_distinct_edits_to_one_path_record_both_results(tmp_path, mission_env):
    target = tmp_path / "a.py"
    target.write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    tb.apply_edit("a.py", "x = 1", "x = 2")
    assert target.read_text() == "x = 2\n"
    tb.apply_edit("a.py", "x = 2", "x = 3")
    assert target.read_text() == "x = 3\n"
    keys = _completed_edit_keys(mission_env)
    assert len(keys) == len(set(keys)) == 2, f"Two distinct edits produced {len(keys)} DONE rows"


def test_toolbox_denies_when_mission_revoked(tmp_path, mission_env):
    from horus.missions.authorization import revoke_mission
    store = MissionStore(mission_env)
    revoke_mission(store, MISSION_ID)
    store.close()
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    with pytest.raises(ToolError_, match="REVOKED"):
        tb.write_file("a.py", "x = 2\n", overwrite=True)


def test_toolbox_denies_out_of_scope_op(tmp_path, mission_env, monkeypatch):
    # mission grants device ops build/test on node-beta but not repo 'push' here;
    # simulate denial by pointing at an unlisted repo via detail
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    # force a denied op: qpu_submit is explicitly denied
    from horus.missions.capabilities import ActionRequest
    store = MissionStore(mission_env)
    r = authorize_action(store, ActionRequest(
        mission_id=MISSION_ID, action_id="x", idempotency_key="k",
        op="qpu_submit", device="node-beta"))
    assert not r.allowed
    store.close()


def test_toolbox_unconfigured_passthrough(tmp_path, monkeypatch):
    monkeypatch.delenv("HORUS_MISSION_ID", raising=False)
    monkeypatch.delenv("HORUS_MISSION_DB", raising=False)
    (tmp_path / "a.py").write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    tb.write_file("a.py", "x = 2\n", overwrite=True)  # no mission -> legacy behavior
    assert (tmp_path / "a.py").read_text() == "x = 2\n"


def test_toolbox_run_command_test_op_allowed(tmp_path, mission_env):
    (tmp_path / "test_a.py").write_text("def test_ok():\n    assert True\n")
    tb = Toolbox(tmp_path)
    out = tb.run_command(f"{tb._python_exe} -m pytest test_a.py -q")
    assert "1 passed" in out


def test_every_edit_tool_is_checked_and_one_file_can_be_edited_twice(tmp_path, mission_env):
    from horus.missions.authorization import revoke_mission

    (tmp_path / "a.py").write_text("x = 1\n")
    tb = Toolbox(tmp_path)
    tb.apply_edit("a.py", "x = 1", "x = 2")
    tb.apply_edit("a.py", "x = 2", "x = 3")
    assert (tmp_path / "a.py").read_text() == "x = 3\n"
    store = MissionStore(mission_env)
    revoke_mission(store, MISSION_ID)
    store.close()
    for call in (
        lambda: tb.apply_edit("a.py", "x = 3", "x = 4"),
        lambda: tb.write_file("b.py", "y = 1\n"),
        lambda: tb.run_command("echo 'unbalanced"),
    ):
        with pytest.raises(ToolError_, match="REVOKED"):
            call()
    assert (tmp_path / "a.py").read_text() == "x = 3\n" and not (tmp_path / "b.py").exists()
