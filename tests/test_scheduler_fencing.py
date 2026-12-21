# SPDX-License-Identifier: Apache-2.0
"""Exercise real scheduled work across processes, with deterministic barriers instead of sleeps."""

from __future__ import annotations

import multiprocessing
from pathlib import Path

import pytest
from test_s4_projects_scheduler import _seed_live_employee

from horus.db import connect, init_db
from horus.projects import (
    cancel_task,
    enqueue_operator_task,
    manual_assign_task,
    pause_project,
    pause_task,
    register_project,
    resume_project,
    tick_scheduler,
)

ORIGINAL = "def compute(x):\n    return 2*x\n"
NEW = ORIGINAL + "# accepted by replacement\n"
STALE = ORIGINAL + "# obsolete attempt\n"


def _reply(text):
    calls = (
        []
        if text is None
        else [
            {
                "id": "save",
                "function": {
                    "name": "write_file",
                    "arguments": {
                        "path": "calc.py",
                        "content": text,
                        "overwrite": True,
                    },
                },
            }
        ]
    )
    return {
        "content": "" if calls else "Done.",
        "tool_calls": calls,
        "prompt_eval_count": 9,
        "eval_count": 8,
    }


def _seed(root):
    repo = root / "sample"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text(ORIGINAL)
    (repo / "tests/test_calc.py").write_text(
        "from calc import compute\n\ndef test_compute():\n    assert compute(3) == 6\n"
    )
    init_db(root / "tasks.db")
    conn = connect(root / "tasks.db")
    register_project(conn, "calc", repo, required_competencies=["python-core"])
    agent, _ = _seed_live_employee(conn)
    task = enqueue_operator_task(
        conn,
        "calc",
        title="Edit",
        objective="Update calc.py",
        write_targets=["calc.py"],
    )
    return conn, task["task_id"], agent


def _task(conn, task_id):
    return dict(
        conn.execute(
            "SELECT * FROM scheduled_tasks WHERE task_id=?", (task_id,)
        ).fetchone()
    )


def _run(root, conn, chat, **options):
    return tick_scheduler(
        conn,
        project_ref="calc",
        chat_fn=chat,
        owner="same-owner",
        use_os_sandbox=False,
        candidate_base_dir=root / "candidates",
        **options,
    )


def _blocked_worker(root, tid, pipe, stage):
    conn = connect(root / "tasks.db")

    def barrier():
        row = _task(conn, tid)
        pipe.send(row)
        if not pipe.poll(60) or pipe.recv() != "resume":
            raise TimeoutError("successor did not resume old worker")
        if stage == "invalidate":
            from horus.task_fence import StaleAssignment, TaskFence

            prior = TaskFence(
                conn,
                tid,
                row["claim_owner"],
                row["assignment_id"],
                row["candidate_worktree"],
                row["claim_lease_expires_at"],
            )
            with pytest.raises(StaleAssignment):
                prior.fail_if_current()
            pipe.send("denied")

    turns = iter([STALE, None])

    def chat(**kw):
        text = next(turns, None)
        if stage in ("write", "invalidate") and text:
            barrier()
        return _reply(text)

    def review(**kw):
        barrier()
        return {
            "content": '{"verdict":"accepted","requirement_statuses":{"R1":"verified"},"findings":[]}'
        }

    try:
        result = _run(
            root, conn, chat, qca_chat_fn=review if stage == "review" else None
        )
        pipe.send(result["tasks"][0])
    except BaseException:
        import traceback

        pipe.send({"status": "error", "traceback": traceback.format_exc()})
        raise
    finally:
        conn.close()
        pipe.close()


@pytest.mark.parametrize("stage", ["write", "review", "invalidate"])
def test_expired_worker_cannot_edit_or_publish_over_newer_assignment(tmp_path, stage):
    conn, tid, _ = _seed(tmp_path)
    context = multiprocessing.get_context("spawn")
    parent, child = context.Pipe()
    proc = context.Process(target=_blocked_worker, args=(tmp_path, tid, child, stage))
    proc.start()
    child.close()
    try:
        assert parent.poll(35)
        old = parent.recv()
        assert old["status"] == "running", old.get("traceback")
        # Force expiration, no sleep or wall-clock race. Both workers use the
        # same employee and scheduler label so those alone cannot fence ABA.
        conn.execute(
            "UPDATE scheduled_tasks SET claim_lease_expires_at=? WHERE task_id=?",
            ("2001-01-01T00:00:00+00:00", tid),
        )
        conn.commit()
        turns = iter([NEW, None])

        def replacement(**kw):
            text = next(turns, None)
            if stage == "invalidate" and text:
                # Stale exception cleanup must also fail while the new
                # assignment is live, before its final proof is available.
                live = _task(conn, tid)
                assert live["status"] == "running"
                assert live["assigned_agent_id"] == old["assigned_agent_id"]
                assert live["assignment_id"] != old["assignment_id"]
                parent.send("resume")
                assert parent.poll(35) and parent.recv() == "denied"
                assert _task(conn, tid) == live
            return _reply(text)

        result = _run(tmp_path, conn, replacement)
        assert result["recovered_leases"] == [tid]
        assert result["tasks"][0]["passed"] is True, result
        new = _task(conn, tid)
        assert new["status"] == "completed"
        assert new["assignment_id"] != old["assignment_id"]
        from horus.task_fence import StaleAssignment
        from horus.workforce.service import (
            bind_assignment_execution,
            evaluate_assignment,
        )

        for protected in (old["assignment_id"], new["assignment_id"]):
            with pytest.raises(StaleAssignment):
                bind_assignment_execution(conn, protected, task_id="stale")
            with pytest.raises(StaleAssignment):
                evaluate_assignment(conn, protected, passed=False, score=0.0)
        assert new["verification_receipt_id"]
        assert new["candidate_worktree"] != old["candidate_worktree"]
        if stage != "invalidate":
            parent.send("resume")
        assert parent.poll(35)
        stale = parent.recv()
        proc.join(15)
        assert proc.exitcode == 0
        assert _task(conn, tid) == new
        assert stale["status"] == "superseded" and not stale["passed"]
        assert not stale.get("verifier_receipt_id")
        assert (Path(new["candidate_worktree"]) / "calc.py").read_text() == NEW
        assert (tmp_path / "sample/calc.py").read_text() == ORIGINAL
        if stage in ("write", "invalidate"):
            assert (Path(old["candidate_worktree"]) / "calc.py").read_text() == ORIGINAL
        issued = conn.execute(
            "SELECT receipt_id FROM verification_receipts WHERE task_id=?", (tid,)
        )
        assert [row[0] for row in issued] == [new["verification_receipt_id"]]
        reviews = conn.execute(
            "SELECT verifier_receipt_id FROM eqd_reviews WHERE task_id=?", (tid,)
        )
        assert [row[0] for row in reviews] == [new["verification_receipt_id"]]
        assert not conn.execute(
            "SELECT 1 FROM workforce_evaluations WHERE assignment_id=?",
            (old["assignment_id"],),
        ).fetchone()
    finally:
        if proc.is_alive():
            proc.terminate()
            proc.join(5)
        parent.close()
        conn.close()


@pytest.mark.parametrize(
    "action", ["pause", "reassign", "pause_resume", "cancel", "revoke"]
)
def test_revoke_while_edit_pending(tmp_path, action):
    conn, tid, agent = _seed(tmp_path)
    snapshot = {}

    def chat(**kw):
        snapshot.update(_task(conn, tid))
        if action == "pause":
            pause_task(conn, tid)
        elif action == "reassign":
            manual_assign_task(conn, tid, agent)
        elif action == "pause_resume":
            pause_project(conn, "calc")
            resume_project(conn, "calc")
        elif action == "cancel":
            cancel_task(conn, tid)
        else:
            conn.execute(
                "UPDATE workforce_execution_permissions SET is_active=0 WHERE agent_id=?",
                (agent,),
            )
            conn.commit()
        return _reply(STALE)

    try:
        result = _run(tmp_path, conn, chat)
        assert result["tasks"][0]["status"] == "superseded"
        assert (
            Path(snapshot["candidate_worktree"]) / "calc.py"
        ).read_text() == ORIGINAL
        assert not conn.execute(
            "SELECT 1 FROM verification_receipts WHERE task_id=?", (tid,)
        ).fetchone()
        if action != "revoke":
            assert _task(conn, tid)["assignment_id"] is None
            assert (
                conn.execute(
                    "SELECT status FROM workforce_assignments WHERE assignment_id=?",
                    (snapshot["assignment_id"],),
                ).fetchone()[0]
                == "superseded"
            )
    finally:
        conn.close()


def test_publication_failure_rolls_back_all_evidence(tmp_path, monkeypatch):
    conn, tid, _ = _seed(tmp_path)
    turns = iter([NEW, None])

    def fail_evaluation(*args, **kwargs):
        assert conn.execute(
            "SELECT 1 FROM verification_receipts WHERE task_id=?", (tid,)
        ).fetchone()
        assert conn.execute(
            "SELECT 1 FROM eqd_reviews WHERE task_id=?", (tid,)
        ).fetchone()
        raise ValueError("injected evaluation failure")

    monkeypatch.setattr("horus.projects.service.evaluate_assignment", fail_evaluation)
    try:
        with pytest.raises(ValueError, match="injected evaluation failure"):
            _run(tmp_path, conn, lambda **kw: _reply(next(turns, None)))
        assert _task(conn, tid)["status"] == "failed"
        assert _task(conn, tid)["verification_receipt_id"] is None
        assert not conn.execute(
            "SELECT 1 FROM verification_receipts WHERE task_id=?", (tid,)
        ).fetchone()
        assert not conn.execute(
            "SELECT 1 FROM eqd_reviews WHERE task_id=?", (tid,)
        ).fetchone()
        assert not conn.in_transaction
    finally:
        conn.close()


def test_eqd_cancel_during_qc_prevents_receipt(tmp_path):
    from horus.quality.service import run_eqd_pipeline
    from horus.task_fence import StaleAssignment

    conn, _, _ = _seed(tmp_path)

    def review(**kw):
        tid = conn.execute(
            "SELECT task_id FROM scheduled_tasks WHERE status='running'"
        ).fetchone()[0]
        cancel_task(conn, tid)
        return {
            "content": '{"verdict":"accepted","requirement_statuses":{"R1":"verified"},"findings":[]}'
        }

    try:
        with pytest.raises(StaleAssignment):
            run_eqd_pipeline(
                conn,
                project_ref="calc",
                title="Review",
                objective="Verify calc.py",
                requirements=[{"id": "R1", "behavior": "compute should double x"}],
                pqe_chat_fn=lambda **kw: _reply(None),
                qca_chat_fn=review,
                candidate_base_dir=tmp_path / "eqd",
                use_os_sandbox=False,
                max_iterations=1,
            )
        assert conn.execute(
            "SELECT 1 FROM scheduled_tasks WHERE status='cancelled'"
        ).fetchone()
        assert not conn.execute("SELECT 1 FROM verification_receipts").fetchone()
        assert not conn.execute("SELECT 1 FROM eqd_reviews").fetchone()
    finally:
        conn.close()


def test_memory_history_stays_in_fenced_database(tmp_path, monkeypatch):
    from horus.memory.service import add_memory
    from horus.task_fence import atomic

    monkeypatch.chdir(tmp_path)
    db = tmp_path / "memory.db"
    init_db(db)
    conn = connect(db)

    def record(tx, key):
        add_memory(
            tx,
            category="successful_solutions",
            title="EQD",
            content="Resolved",
            entry_id=key,
        )
        assert conn.execute(
            "SELECT 1 FROM memory_history WHERE entry_id=?", (key,)
        ).fetchone()

    try:
        with atomic(conn) as tx:
            record(tx, "committed")
        with pytest.raises(RuntimeError, match="rollback sentinel"), atomic(conn) as tx:
            record(tx, "rolled_back")
            raise RuntimeError("rollback sentinel")
        for table in ("memory_entries", "memory_history"):
            col = "id" if table == "memory_entries" else "entry_id"
            assert [row[0] for row in conn.execute(f"SELECT {col} FROM {table}")] == [
                "committed"
            ]
    finally:
        conn.close()
    assert list(tmp_path.iterdir()) == [db]
