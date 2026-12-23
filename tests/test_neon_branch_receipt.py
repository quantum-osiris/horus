# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase F Neon workflow + 8-stage failure-injection & orphan cleanup tests (offline)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from horus.integrations.neon_branch_receipt import (
    EPHEMERAL_BRANCH_PREFIX,
    NeonBranchReceiptRunner,
    NeonPolicyError,
    NeonWorkflowError,
    redact_secrets,
    run_schema_and_acceptance_sql,
    sweep_orphan_branches,
)
from horus.research.contracts import ExecutionTier, ExperimentManifest, ProvenanceArchive


def _manifest() -> ExperimentManifest:
    return ExperimentManifest(
        manifest_id="exp_neon_001",
        source_hash="a" * 64,
        compiler_revision="65a5e5a0",
        circuit_hash="b" * 64,
        backend="qiskit-aer",
        shots=100,
        seed=420,
        tier=ExecutionTier.IDEAL_SIM,
        cost_estimate_cents=0,
        approval_ref="dry_run",
        analysis_plan_hash="c" * 64,
    )


class _FakeNeonClient:
    def __init__(self, *, fail_stage: str | None = None) -> None:
        self.fail_stage = fail_stage
        self.branches: dict[str, dict[str, Any]] = {
            "br-main": {"id": "br-main", "name": "main", "default": True, "protected": True},
        }
        self._counter = 0
        self._delete_calls = 0

    def list_branches(self, _project_id: str) -> list[dict[str, Any]]:
        return list(self.branches.values())

    def create_branch(self, _project_id: str, name: str, parent_id: str | None, expires_at: str) -> dict[str, Any]:
        if self.fail_stage == "create_branch":
            raise NeonWorkflowError("injected create_branch error")
        self._counter += 1
        bid = f"br-ephem-{self._counter}"
        rec = {"id": bid, "name": name, "parent_id": parent_id or "br-main", "expires_at": expires_at}
        self.branches[bid] = rec
        return {"branch": rec, "operations": [{"id": f"op-create-{self._counter}"}]}

    def wait_for_operations(self, _project_id: str, _operation_ids: list[str]) -> None:
        if self.fail_stage == "wait_operations":
            raise NeonWorkflowError("injected endpoint wait timeout")

    def connection_uri(self, _project_id: str, branch_id: str, database: str, role: str) -> str:
        if self.fail_stage == "connection_uri":
            raise NeonWorkflowError("injected connection_uri failure with secret postgresql://user:secretpass@host/db")
        return f"postgresql://{role}:npg_supersecret123@ep-test.neon.tech/{database}?branch={branch_id}"

    def delete_branch(self, _project_id: str, branch_id: str) -> dict[str, Any]:
        self._delete_calls += 1
        if self.fail_stage == "delete_branch_once" and self._delete_calls == 1:
            raise NeonWorkflowError("transient delete HTTP 500")
        if self.fail_stage == "delete_branch_always":
            raise NeonWorkflowError("permanent delete failure")
        self.branches.pop(branch_id, None)
        return {"operations": [{"id": f"op-del-{branch_id}"}]}

    def get_branch_status(self, _project_id: str, branch_id: str) -> int:
        if self.fail_stage == "confirm_404":
            return 200  # simulates branch still present!
        return 200 if branch_id in self.branches else 404


def _active_ephemeral_branches(client: _FakeNeonClient) -> list[dict[str, Any]]:
    return [b for b in client.branches.values() if str(b["name"]).startswith(EPHEMERAL_BRANCH_PREFIX)]


def test_dry_run_default_executes_idempotent_sql_and_writes_signed_archive(tmp_path: Path) -> None:
    runner = NeonBranchReceiptRunner(
        audit_log_path=tmp_path / "audit.jsonl",
        archive_root=tmp_path / "archive",
    )
    res = runner.run_ephemeral_check(
        task_id="task_dry_01",
        project_id="proj-test",
        manifest=_manifest(),
        raw_counts={"00": 48, "11": 52},
    )
    assert res["status"] == "DRY_RUN"
    assert res["spent_cents"] == 0
    assert res["sql_verification"]["negative_cost_constraint_rejected"] is True
    assert res["sql_verification"]["row_counts"]["horus_experiment_manifests"] == 1
    idx = ProvenanceArchive.verify_bundle(Path(res["archive_dir"]))
    assert idx["tier"] == "IDEAL SIM"


def test_idempotent_replay_and_policy_refusals(tmp_path: Path) -> None:
    conn = sqlite3.connect(":memory:")
    m = _manifest()
    stub = {"receipt_id": "r1", "payload_sha256": "e" * 64, "key_id": "k", "signature_hex": "s"}
    r1 = run_schema_and_acceptance_sql(conn, manifest=m, raw_counts={"00": 100}, receipt_stub=stub)
    r2 = run_schema_and_acceptance_sql(conn, manifest=m, raw_counts={"00": 100}, receipt_stub=stub)
    assert r1["row_counts"] == r2["row_counts"]
    conn.close()

    runner = NeonBranchReceiptRunner(audit_log_path=tmp_path / "a.jsonl", archive_root=tmp_path / "arch")
    for bad_branch in ("main", "production", "prod-branch", "custom-no-prefix"):
        with pytest.raises(NeonPolicyError):
            runner.run_ephemeral_check(task_id="t", project_id="p", manifest=m, raw_counts={"00": 1}, branch_name=bad_branch)
    with pytest.raises(NeonPolicyError, match="high-privilege"):
        runner.run_ephemeral_check(task_id="t", project_id="p", manifest=m, raw_counts={"00": 1}, role_name="postgres")
    with pytest.raises(NeonPolicyError, match="ttl_minutes"):
        runner.run_ephemeral_check(task_id="t", project_id="p", manifest=m, raw_counts={"00": 1}, ttl_minutes=0)
    with pytest.raises(NeonPolicyError, match="production database"):
        runner.run_ephemeral_check(
            task_id="t", project_id="p", manifest=m, raw_counts={"00": 1}, target_dsn_hint="postgresql://prod-db.neon.tech/neondb"
        )


@pytest.mark.parametrize(
    "stage",
    [
        "create_branch",
        "wait_operations",
        "connection_uri",
        "sql_migration",
        "sql_acceptance",
        "receipt_signing",
        "delete_branch_once",
        "confirm_404",
        "delete_branch_always",
    ],
)
def test_failure_injection_leaves_zero_orphan_branches_and_redacts_secrets(
    tmp_path: Path, stage: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = _FakeNeonClient(fail_stage=stage)

    def _pg_connect(uri: str):
        assert "npg_supersecret123" in uri
        conn = sqlite3.connect(":memory:")
        if stage == "sql_migration":
            conn.close()
            raise RuntimeError("injected migration failure postgresql://user:secret_pwd@host/db")
        if stage == "sql_acceptance":
            class _BrokenConn:
                def execute(self, sql: str, params=()):
                    if "SELECT COUNT" in sql:
                        raise RuntimeError("injected acceptance check error")
                    return conn.execute(sql, params)
                def close(self):
                    conn.close()
            return _BrokenConn()
        return conn

    if stage == "receipt_signing":
        import horus.integrations.neon_branch_receipt as nbr_mod

        monkeypatch.setattr(nbr_mod.SignedReceipt, "create", staticmethod(lambda **_kw: (_ for _ in ()).throw(RuntimeError("injected signing crash"))))

    runner = NeonBranchReceiptRunner(
        audit_log_path=tmp_path / "audit.jsonl",
        archive_root=tmp_path / "archive",
        client=client,
        pg_connect_fn=_pg_connect,
    )

    if stage == "delete_branch_once":
        # Retries delete once and succeeds with 0 orphans
        res = runner.run_ephemeral_check(
            task_id=f"inj_{stage}",
            project_id="proj-1",
            manifest=_manifest(),
            raw_counts={"00": 100},
            dry_run=False,
        )
        assert res["status"] == "COMPLETED"
        assert res["teardown"]["ok"] is True
        assert _active_ephemeral_branches(client) == []
    elif stage in {"confirm_404", "delete_branch_always"}:
        # Teardown failure fails closed and refuses silent success
        with pytest.raises((NeonWorkflowError, RuntimeError)):
            runner.run_ephemeral_check(
                task_id=f"inj_{stage}",
                project_id="proj-1",
                manifest=_manifest(),
                raw_counts={"00": 100},
                dry_run=False,
            )
    elif stage == "receipt_signing":
        # Signing crash still leaves branch deleted before exception escapes
        with pytest.raises(RuntimeError, match="injected signing crash"):
            runner.run_ephemeral_check(
                task_id=f"inj_{stage}",
                project_id="proj-1",
                manifest=_manifest(),
                raw_counts={"00": 100},
                dry_run=False,
            )
        assert _active_ephemeral_branches(client) == []
    else:
        with pytest.raises(NeonWorkflowError):
            runner.run_ephemeral_check(
                task_id=f"inj_{stage}",
                project_id="proj-1",
                manifest=_manifest(),
                raw_counts={"00": 100},
                dry_run=False,
            )
        assert _active_ephemeral_branches(client) == []

    audit_txt = (tmp_path / "audit.jsonl").read_text(encoding="utf-8") if (tmp_path / "audit.jsonl").exists() else ""
    assert "npg_supersecret123" not in audit_txt
    assert "secret_pwd" not in audit_txt


def test_orphan_branch_sweeper_ignores_protected_and_deletes_expired(tmp_path: Path) -> None:
    client = _FakeNeonClient()
    client.branches["br-orphan-1"] = {
        "id": "br-orphan-1",
        "name": f"{EPHEMERAL_BRANCH_PREFIX}stale",
        "expires_at": "2020-01-01T00:00:00Z",
    }
    client.branches["br-orphan-nottl"] = {
        "id": "br-orphan-nottl",
        "name": f"{EPHEMERAL_BRANCH_PREFIX}missing-ttl",
    }
    dry = sweep_orphan_branches(client, "proj-1", dry_run=True)
    assert len(dry["candidates"]) == 2
    assert len(client.branches) == 3

    swept = sweep_orphan_branches(client, "proj-1", dry_run=False)
    assert set(swept["confirmed_404"]) == {"br-orphan-1", "br-orphan-nottl"}
    assert list(client.branches.keys()) == ["br-main"]
    assert "postgresql://u:p@h/db" not in json.dumps(redact_secrets({"uri": "postgresql://u:p@h/db", "msg": "Bearer napi_abcdef123456"}))
