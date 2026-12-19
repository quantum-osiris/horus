# SPDX-License-Identifier: Apache-2.0
"""S11 enforcement on the transactional edit path (engine/transaction.py).

Regression: the S9/S10 procedure engine applies edits through
``EditTransaction``, not the Toolbox. Before this coverage, that path
wrote files with NO mission enforcement or records — violating the
single-boundary doctrine ("every mutating operation passes through
authorize_action()"). The first test below is the fail-before.
"""

from __future__ import annotations

import sqlite3
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.transaction import EditTransaction, TransactionError
from horus.missions.authorization import MissionStore, sign_manifest
from horus.missions.capabilities import ActionRequest, authorize_action

MISSION_ID = "c0ffee00-0000-4000-8000-000000000001"
KEY = b"t" * 32


def _manifest(**over) -> dict:
    now = datetime.now(timezone.utc)
    m = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": MISSION_ID,
        "operator_id": "horus:operator:devin",
        "objective": "transactional edit enforcement test",
        "deliverables": [{"id": "D1", "description": "enforced edit",
                          "verification": "independent",
                          "acceptance_criteria": ["receipt"]}],
        "scope": {
            "repositories": [{"repo": "tx/demo", "branches": ["main"],
                              "actions": ["read", "edit", "test"]}],
            "devices": [],
            "explicitly_denied": ["force_push"],
        },
        "limits": {"max_spend_usd": 0, "max_runtime_s": 3600, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": ["revert_commit"]},
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nonce": uuid.uuid4().hex + uuid.uuid4().hex[:16],
    }
    m.update(over)
    return m


@pytest.fixture
def mission_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    db = tmp_path / "missions.db"
    store = MissionStore(db)
    m = sign_manifest(_manifest(), KEY)
    store.activate(m["mission_id"], m, KEY)
    store.close()
    monkeypatch.setenv("HORUS_MISSION_ID", MISSION_ID)
    monkeypatch.setenv("HORUS_MISSION_DB", str(db))
    monkeypatch.setenv("HORUS_MISSION_REPO", "tx/demo")
    monkeypatch.setenv("HORUS_MISSION_BRANCH", "main")
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "a.py").write_text("x = 1\n", encoding="utf-8")
    return tmp_path


def _counts(db_path: Path) -> tuple[int, int]:
    con = sqlite3.connect(db_path)
    try:
        return (
            con.execute("SELECT COUNT(*) FROM actions").fetchone()[0],
            con.execute("SELECT COUNT(*) FROM action_requests").fetchone()[0],
        )
    finally:
        con.close()


class TestTransactionalEditsPassTheBoundary:
    def test_commit_records_mission_action(self, mission_env: Path):
        """FAIL-BEFORE: the transactional edit path must record mission actions."""
        db = Path(mission_env, "missions.db")
        tx = EditTransaction(mission_env / "demo")
        tx.write(mission_env / "demo" / "a.py", "x = 2\n")
        changed = tx.commit()
        assert changed == ["a.py"]
        assert (mission_env / "demo" / "a.py").read_text(encoding="utf-8") == "x = 2\n"
        actions, bindings = _counts(db)
        assert actions == 1, "EditTransaction.commit() must record the authorized action"
        assert bindings == 1

    def test_commit_denied_out_of_scope_writes_nothing(self, mission_env: Path,
                                                       monkeypatch: pytest.MonkeyPatch):
        db = Path(mission_env, "missions.db")
        monkeypatch.setenv("HORUS_MISSION_REPO", "tx/NOT-IN-SCOPE")
        before = _counts(db)
        tx = EditTransaction(mission_env / "demo")
        tx.write(mission_env / "demo" / "a.py", "x = 999\n")
        with pytest.raises(TransactionError) as ei:
            tx.commit()
        assert "CAPABILITY_DENIED" in str(ei.value)
        assert (mission_env / "demo" / "a.py").read_text(encoding="utf-8") == "x = 1\n"
        assert _counts(db) == before, "a denied commit must leave no records"

    def test_identical_commit_replays_without_second_write(self, mission_env: Path):
        db = Path(mission_env, "missions.db")
        tx1 = EditTransaction(mission_env / "demo")
        tx1.write(mission_env / "demo" / "a.py", "x = 2\n")
        assert tx1.commit() == ["a.py"]
        first = _counts(db)
        # identical edit batch -> identical idempotency key -> replay, no new records
        tx2 = EditTransaction(mission_env / "demo")
        tx2.write(mission_env / "demo" / "a.py", "x = 2\n")
        changed = tx2.commit()
        assert changed == [], "a replayed identical commit must not write again"
        assert _counts(db) == first
        assert (mission_env / "demo" / "a.py").read_text(encoding="utf-8") == "x = 2\n"

    def test_no_mission_env_keeps_legacy_behavior(self, tmp_path: Path,
                                                  monkeypatch: pytest.MonkeyPatch):
        for var in ("HORUS_MISSION_ID", "HORUS_MISSION_DB", "HORUS_MISSION_REPO",
                    "HORUS_MISSION_BRANCH"):
            monkeypatch.delenv(var, raising=False)
        demo = tmp_path / "demo"
        demo.mkdir()
        (demo / "a.py").write_text("x = 1\n", encoding="utf-8")
        tx = EditTransaction(demo)
        tx.write(demo / "a.py", "x = 2\n")
        assert tx.commit() == ["a.py"]
        assert (demo / "a.py").read_text(encoding="utf-8") == "x = 2\n"

    def test_replayed_key_with_changed_payload_is_rejected(self, mission_env: Path):
        db = Path(mission_env, "missions.db")
        tx1 = EditTransaction(mission_env / "demo")
        tx1.write(mission_env / "demo" / "a.py", "x = 2\n")
        assert tx1.commit() == ["a.py"]
        first = _counts(db)
        # same idempotency key, different payload: drive the boundary directly
        import hashlib

        from horus.engine.bridge_receipts import jcs_dumps

        detail = {"paths": ["a.py"], "content_sha256": {"a.py": "0" * 64}}
        idem = hashlib.sha256(
            jcs_dumps({"mission": MISSION_ID, "op": "edit", "detail": detail})
        ).hexdigest()
        con = sqlite3.connect(db)
        prior_key = con.execute("SELECT idempotency_key FROM actions LIMIT 1").fetchone()[0]
        con.close()
        store = MissionStore(db)
        req = ActionRequest(
            mission_id=MISSION_ID, action_id=str(uuid.uuid4()),
            idempotency_key=prior_key, op="edit", repo="tx/demo", branch="main",
            detail={"paths": ["a.py"], "content_sha256": {"a.py": "1" * 64}},
        )
        res = authorize_action(store, req)
        store.close()
        assert res.allowed is False
        assert res.code == "IDEMPOTENCY_CONFLICT"
        assert _counts(db) == first, "a conflicting replay must not write or bind"
