# SPDX-License-Identifier: Apache-2.0
"""Acceptance tests for the native HORUS mission-authorization system (S11 §13 core)."""

from __future__ import annotations

import copy
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.missions import (
    CAPABILITY_DENIED,
    ActionRequest,
    MissionState,
    MissionStore,
    activate_mission,
    authorize_action,
    cancel_mission,
    canonical_manifest_digest,
    revoke_mission,
    sign_manifest,
    validate_manifest,
    verify_signature,
)
from horus.missions.authorization import AuthorizationError, load_operator_key
from horus.missions.manifest import ManifestError

KEY = b"k" * 32
OTHER_KEY = b"j" * 32
MISSION_ID = "550e8400-e29b-41d4-a716-446655440000"


def _manifest(**over):
    now = datetime.now(timezone.utc)
    m = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": MISSION_ID,
        "operator_id": "horus:operator:devin",
        "objective": "Deliver the qualified HORUS S11 implementation",
        "deliverables": [{"id": "D1", "description": "mission auth", "verification": "independent",
                          "acceptance_criteria": ["tests pass"]}],
        "scope": {
            "repositories": [{"repo": "quantum-osiris/horus",
                              "branches": ["main", "feat/*"],
                              "actions": ["read", "edit", "test", "commit", "push", "pr_open", "pr_merge"]}],
            "devices": [{"node": "node-beta", "actions": ["local_inference", "build", "test"]}],
            "explicitly_denied": ["force_push", "secret_export", "qpu_submit", "paid_api"],
        },
        "limits": {"max_spend_usd": 0, "max_runtime_s": 14400, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": []},
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(hours=4)).isoformat(),
        "nonce": "a" * 24,
    }
    m.update(over)
    return m


@pytest.fixture
def store(tmp_path):
    s = MissionStore(tmp_path / "missions.db")
    yield s
    s.close()


def _activated(store, **over):
    m = sign_manifest(_manifest(**over), KEY)
    activate_mission(store, m, KEY)
    return m


def _req(op="push", **over):
    d = dict(mission_id=MISSION_ID, action_id="act-1", idempotency_key="ik-1",
             op=op, repo="quantum-osiris/horus", branch="feat/s11-mission-authorization")
    d.update(over)
    return ActionRequest(**d)


# --- manifest validation ---

def test_manifest_schema_valid():
    m = validate_manifest(_manifest())
    assert m.mission_id == MISSION_ID


@pytest.mark.parametrize("bad,mut", [
    ("schema", {"schema": "horus.other.v1"}),
    ("mission_id", {"mission_id": "not-a-uuid"}),
    ("expires before created", {"expires_at": "2020-01-01T00:00:00Z"}),
    ("unknown action", {"scope": {"repositories": [{"repo": "a/b", "branches": ["main"], "actions": ["nuke"]}]}}),
    ("unknown deniable", {"scope": {"explicitly_denied": ["magic"]}}),
])
def test_manifest_rejects_bad(bad, mut, store):
    m = _manifest()
    for k, v in mut.items():
        m[k] = v
    with pytest.raises(ManifestError):
        validate_manifest(m)


# --- signature / activation ---

def test_activation_consumes_nonce_once(store):
    m = sign_manifest(_manifest(), KEY)
    activate_mission(store, m, KEY)
    with pytest.raises(AuthorizationError, match="duplicate activation|nonce"):
        activate_mission(store, m, KEY)


def test_signature_tamper_rejected(store):
    m = sign_manifest(_manifest(), KEY)
    m["objective"] = "tampered objective"
    with pytest.raises(AuthorizationError, match="tampered"):
        activate_mission(store, m, KEY)


def test_wrong_signer_rejected(store):
    m = sign_manifest(_manifest(), OTHER_KEY)
    with pytest.raises(AuthorizationError, match="wrong signer"):
        activate_mission(store, m, KEY)


def test_canonical_digest_stable_and_key_order_independent():
    m1 = _manifest()
    m2 = dict(reversed(list(m1.items())))
    assert canonical_manifest_digest(m1) == canonical_manifest_digest(m2)


# --- enforcement boundary ---

def test_in_scope_action_allowed_without_reprompt(store):
    _activated(store)
    r = authorize_action(store, _req("push"))
    assert r.allowed and r.code == "ALLOW"


def test_repeated_valid_actions_under_one_activation(store):
    _activated(store)
    for i in range(5):
        r = authorize_action(store, _req(op="push", action_id=f"act-{i}", idempotency_key=f"ik-{i}"))
        assert r.allowed


def test_unauthorized_repo_denied(store):
    _activated(store)
    r = authorize_action(store, _req(repo="other-org/other-repo"))
    assert not r.allowed and r.code == CAPABILITY_DENIED


def test_unauthorized_branch_denied(store):
    _activated(store)
    r = authorize_action(store, _req(branch="release/v1"))
    assert not r.allowed and r.code == CAPABILITY_DENIED


def test_explicitly_denied_always_loses(store):
    _activated(store)
    r = authorize_action(store, _req("force_push", detail={"capability": "force_push"}))
    assert not r.allowed and r.code == CAPABILITY_DENIED
    r2 = authorize_action(store, _req("qpu_submit"))
    assert not r2.allowed


def test_spend_limit_enforced(store):
    _activated(store)
    r = authorize_action(store, _req("paid_api", device="node-beta", repo=None, cost_usd=1.0,
                                       detail={"capability": "paid_api"}))
    assert not r.allowed


def test_expired_mission_denied(store):
    now = time.time()
    past = datetime.fromtimestamp(now - 3600, tz=timezone.utc).isoformat()
    _activated(store, created_at=datetime.fromtimestamp(now - 7200, tz=timezone.utc).isoformat(),
               expires_at=past)
    r = authorize_action(store, _req(), now=now)
    assert not r.allowed and r.code == "EXPIRED"


def test_revoked_mission_denied(store):
    _activated(store)
    revoke_mission(store, MISSION_ID)
    r = authorize_action(store, _req())
    assert not r.allowed and r.code == "REVOKED"


def test_cancelled_mission_denied(store):
    _activated(store)
    cancel_mission(store, MISSION_ID)
    r = authorize_action(store, _req())
    assert not r.allowed and r.code == "NOT_ACTIVE"


def test_idempotent_replay(store):
    _activated(store)
    req = _req()
    assert authorize_action(store, req).allowed
    store.record_action(MISSION_ID, req.action_id, req.op, req.idempotency_key, "DONE", {"ok": True})
    r2 = authorize_action(store, req)
    assert r2.allowed and r2.replayed and r2.recorded_result["status"] == "DONE"


def test_duplicate_action_id_rejected(store):
    _activated(store)
    req = _req()
    assert store.record_action(MISSION_ID, req.action_id, req.op, req.idempotency_key, "DONE", {})
    assert not store.record_action(MISSION_ID, req.action_id, req.op, "other-key", "DONE", {})


# --- durability / ledger ---

def test_state_survives_restart(tmp_path):
    p = tmp_path / "missions.db"
    s1 = MissionStore(p)
    _activated(s1)
    s1.close()
    s2 = MissionStore(p)  # reopen = process restart
    assert authorize_action(s2, _req()).allowed
    assert s2.verify_ledger_chain()
    s2.close()


def test_ledger_tamper_detected(tmp_path):
    p = tmp_path / "missions.db"
    s = MissionStore(p)
    _activated(s)
    s._db.execute("UPDATE events SET payload_json='{}' WHERE seq=1")
    s._db.commit()
    assert not s.verify_ledger_chain()
    s.close()


def test_key_file_must_be_0600(tmp_path):
    kf = tmp_path / "op.key"
    kf.write_bytes(b"k" * 32)
    kf.chmod(0o644)
    with pytest.raises(AuthorizationError, match="chmod 600"):
        load_operator_key(kf)
    kf.chmod(0o600)
    assert load_operator_key(kf) == b"k" * 32
