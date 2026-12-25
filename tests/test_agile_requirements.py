# SPDX-License-Identifier: Apache-2.0
"""HA-01. Exercise the SQLite boundary independently of the planning witness."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Barrier

import pytest

from horus.db import SCHEMA_SQL
from horus.projects.service import enqueue_operator_task
from horus.quality.service import (
    bind_task_requirements,
    get_task_requirements,
    run_independent_qc_review,
    update_requirement_status,
)
from horus.task_fence import atomic

R1 = {"id": "R1", "behavior": "original"}
R2 = {"id": "R2", "behavior": "optional", "mandatory": False}
R3 = {"id": "R3", "behavior": "additional"}


def _open(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


@pytest.fixture
def task(tmp_path):
    db = tmp_path / "fixture.db"
    with closing(_open(db)) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute("""
            INSERT INTO managed_projects(project_id, slug, repo_path, status, created_at, updated_at)
            VALUES ('p', 'fixture', '/fixture', 'active', 't0', 't0')
        """)
        queued = enqueue_operator_task(
            conn, "p", title="example", objective="repair", write_targets=["example.py"], dedup_key="key"
        )
        yield db, conn, queued["task_id"]


@pytest.mark.parametrize(
    "change",
    [
        [{**R1, "behavior": "revised"}, R2],
        [R1, {**R2, "mandatory": True}],
        [R1],
        [],
        [R1, R2, R3],
    ],
)
def test_full_set_is_immutable_and_exact_replay_keeps_all_metadata(task, change):
    db, writer, tid = task
    bind_task_requirements(writer, tid, [R1, R2])
    with closing(_open(db)) as reviewer:
        update_requirement_status(reviewer, tid, "R1", "verified", evidence_receipt_id="original-only")
        frozen = get_task_requirements(reviewer, tid)
        with pytest.raises(ValueError):
            bind_task_requirements(writer, tid, change)
        assert get_task_requirements(reviewer, tid) == frozen
        assert bind_task_requirements(writer, tid, [R2, R1]) == frozen


def test_stale_reviewer_cannot_certify_new_text_or_a_subset(task):
    db, writer, tid = task
    bind_task_requirements(writer, tid, [R1, R2])
    with closing(_open(db)) as reviewer:
        original = get_task_requirements(reviewer, tid)
        with pytest.raises(ValueError):
            bind_task_requirements(writer, tid, [{**R1, "behavior": "revised"}])
        update_requirement_status(reviewer, tid, "R1", "verified", evidence_receipt_id="original-only")
        first, second = get_task_requirements(writer, tid)
        assert first["req_id"] == original[0]["req_id"]
        assert (first["behavior"], first["mandatory"], first["status"], first["evidence_receipt_id"]) == (
            "original",
            True,
            "verified",
            "original-only",
        )
        assert second == original[1]


@pytest.mark.parametrize(
    "invalid",
    [
        {"id": " R1 ", "behavior": "duplicate"},
        {"id": "R2", "behavior": " "},
        {"id": "R2", "behavior": "bad flag", "mandatory": "false"},
        {"id": "", "req_key": "R2", "behavior": "ambiguous"},
        {"id": "0", "req_key": 0, "behavior": "ambiguous"},
        {"id": "R2", "req_key": "R3", "behavior": "ambiguous"},
    ],
)
def test_invalid_batch_leaves_no_rows(task, invalid):
    _, conn, tid = task
    with pytest.raises(ValueError):
        bind_task_requirements(conn, tid, [R1, invalid])
    assert get_task_requirements(conn, tid) == []


@pytest.mark.parametrize("mode", ["ABORT", "ROLLBACK"])
def test_interrupted_first_binding_in_autocommit_rolls_back(task, mode):
    _, conn, tid = task
    conn.execute(f"""
        CREATE TEMP TRIGGER interrupt BEFORE INSERT ON eqd_requirements
        WHEN NEW.req_key = 'R2' BEGIN SELECT RAISE({mode}, 'interrupt'); END
    """)
    with pytest.raises(sqlite3.IntegrityError, match="interrupt"):
        bind_task_requirements(conn, tid, [R1, R2])
    assert not conn.in_transaction
    assert get_task_requirements(conn, tid) == []


def test_outer_scheduler_transaction_owns_commit(task):
    db, conn, tid = task
    with closing(_open(db)) as observer, pytest.raises(RuntimeError, match="abort"), atomic(conn) as tx:
        assert len(bind_task_requirements(tx, tid, [R1, R2])) == 2
        assert get_task_requirements(observer, tid) == []
        raise RuntimeError("abort")
    assert get_task_requirements(conn, tid) == []


def test_competing_first_bindings_have_one_winner_and_no_union(task):
    db, observer, tid = task
    barrier = Barrier(2)

    def bind(extra):
        with closing(_open(db)) as conn:
            barrier.wait(timeout=5)
            try:
                return bind_task_requirements(conn, tid, [R1, extra])
            except ValueError:
                return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = list(pool.map(bind, [R2, R3]))
    assert outcomes.count(None) == 1
    expected = outcomes[0] or outcomes[1]
    assert [r["id"] for r in expected] == ["R1", "R2" if outcomes[0] else "R3"]
    assert get_task_requirements(observer, tid) == expected


@pytest.mark.parametrize("deferred", [False, True])
def test_foreign_review_payload_cannot_publish_acceptance(task, tmp_path, deferred):
    db, writer, tid = task
    frozen = bind_task_requirements(writer, tid, [R1, R2])
    repo = tmp_path / "repo"
    repo.mkdir()
    writes = [] if deferred else None
    payload = [{**R1, "behavior": "other text"}, R2]
    with closing(_open(db)) as reviewer:
        result = run_independent_qc_review(
            reviewer,
            workspace=repo,
            task_id=tid,
            project_id="p",
            objective="repair",
            requirements=payload,
            deferred_writes=writes,
            deterministic_report={
                "all_passed": True,
                "receipt": {"receipt_id": "other-only", "outcome_class": "passed", "collected_tests": 1},
            },
        )
        if deferred:
            # The writer must compare the actual reviewed text, even if the caller edits its input.
            payload[0] = R1
            with pytest.raises(ValueError), atomic(reviewer) as tx:
                writes[0](tx)
        else:
            assert result["requirement_conflict"] and not result["published"]
            assert result["review_id"] is None
    assert get_task_requirements(writer, tid) == frozen
    assert not writer.execute("SELECT 1 FROM eqd_reviews WHERE task_id = ?", (tid,)).fetchone()
