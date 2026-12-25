# SPDX-License-Identifier: Apache-2.0
"""HA-02 operator task admission against a disposable, file-backed HORUS database."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from multiprocessing import get_context
from threading import Barrier

import pytest

from horus.db import SCHEMA_SQL, connect
from horus.projects.service import enqueue_operator_task


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "queue.sqlite"
    with closing(connect(path)) as conn:
        conn.executescript(SCHEMA_SQL)
        conn.execute(
            """INSERT INTO managed_projects(project_id, slug, repo_path, status, created_at, updated_at)
            VALUES ('p', 'horus', '/fixture/only', 'active', 't0', 't0')"""
        )
        conn.commit()
    return path


def submit(conn, **changes):
    payload = {
        "title": "repair",
        "objective": "test replay",
        "write_targets": ["a.py", "b.py"],
        "required_competencies": ["python", "sql"],
        "dedup_key": "decision-1",
    }
    return enqueue_operator_task(conn, "p", **(payload | changes))


def rows(conn):
    return conn.execute("SELECT * FROM scheduled_tasks").fetchall()


def submit_without_reply(path):
    with closing(connect(path)) as conn:
        submit(conn)


def test_lost_acknowledgement_survives_process_exit(database):
    process = get_context("spawn").Process(target=submit_without_reply, args=(database,))
    process.start()
    process.join(timeout=15)
    if process.is_alive():
        process.kill()
        process.join()
        pytest.fail("writer did not exit")
    assert process.exitcode == 0
    with closing(connect(database)) as conn:
        conn.execute("UPDATE scheduled_tasks SET status = 'claimed'")
        conn.commit()
        [original] = rows(conn)
        replay = submit(conn, required_competencies=["sql", "python"], write_targets=["b.py", "a.py", "a.py"])
        assert replay == {"task_id": original["task_id"], "status": "claimed", "deduplicated": True}
        assert rows(conn) == [original]


@pytest.mark.parametrize("second_priority", [10, 27])
def test_racing_clients_observe_one_decision(database, second_priority):
    # Synchronize immediately before SQLite arbitrates the two INSERTs, so
    # both clients have already passed any initial read of the empty queue.
    ready = Barrier(2)

    def send(priority):
        with closing(connect(database)) as conn:

            def synchronize(sql):
                if "INSERT INTO scheduled_tasks" in sql:
                    ready.wait(timeout=5)

            conn.set_trace_callback(synchronize)
            try:
                result = submit(conn, priority=priority)
            except ValueError as exc:
                assert "Conflicting task payload" in str(exc)
                result = None
            assert not conn.in_transaction
            return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(send, [10, second_priority]))
    assert not ready.broken
    with closing(connect(database)) as conn:
        [winner] = rows(conn)
    inserted = [i for i, r in enumerate(results) if r and not r["deduplicated"]]
    assert len(inserted) == 1
    index = inserted[0]
    assert results[index]["task_id"] == winner["task_id"]
    assert winner["priority"] == [10, second_priority][index]
    other = results[1 - index]
    if second_priority == 10:
        assert other == {"task_id": winner["task_id"], "deduplicated": True, "status": "queued"}
    else:
        assert other is None


@pytest.mark.parametrize(
    "change",
    [
        {"priority": 99},
        {"required_competencies": ["sql"]},
        {"intent_class": "change_impact"},
        {"authorization_state": "operator_required"},
        {"authorization_state": "denied"},
        {"title": "other"},
        {"objective": "other"},
        {"write_targets": ["another.py"]},
    ],
)
def test_key_reuse_rejects_changed_payload_without_changes(database, change):
    with closing(connect(database)) as conn:
        submit(conn)
        before = rows(conn)
        with pytest.raises(ValueError, match="Conflicting task payload"):
            submit(conn, **change)
        assert not conn.in_transaction
        assert rows(conn) == before


@pytest.mark.parametrize("intent", ["draft", "inferred_proposal"])
def test_operator_admission_cannot_authorize_a_draft(database, intent):
    with closing(connect(database)) as conn:
        with pytest.raises(ValueError):
            submit(conn, intent_class=intent)
        assert rows(conn) == []


def test_replay_does_not_commit_or_discard_caller_edits(database):
    with closing(connect(database)) as conn:
        submit(conn)
        conn.execute("UPDATE managed_projects SET updated_at = 'private'")
        assert submit(conn)["deduplicated"]
        with pytest.raises(ValueError, match="Conflicting task payload"):
            submit(conn, priority=77)
        assert conn.in_transaction
        assert conn.execute("SELECT updated_at FROM managed_projects").fetchone()[0] == "private"
        with closing(connect(database)) as reader:
            assert reader.execute("SELECT updated_at FROM managed_projects").fetchone()[0] == "t0"


def test_legacy_implicit_key_and_distinct_new_decision(database):
    with closing(connect(database)) as conn:
        # Pin the pre-HA-02 fingerprint for this fixture. Priority was absent
        # from the hash and can have any integer value in the original queue.
        old = submit(conn, dedup_key="p:op:a2f751f946e5193e173ff3d2", priority=943)
        same = submit(conn, dedup_key=None, priority=943)
        assert same["task_id"] == old["task_id"] and same["deduplicated"]
        new = submit(conn, dedup_key="decision-2", priority=943)
        assert new["task_id"] != old["task_id"] and not new["deduplicated"]
        assert len(rows(conn)) == 2


def test_new_admission_preserves_the_callers_transaction(database):
    with closing(connect(database)) as conn:
        conn.execute("UPDATE managed_projects SET updated_at = 'private'")
        with pytest.raises(sqlite3.IntegrityError):
            submit(conn, authorization_state="invalid")
        assert conn.in_transaction and not rows(conn)
        assert conn.execute("SELECT updated_at FROM managed_projects").fetchone()[0] == "private"
        submit(conn)
        assert conn.in_transaction
        with closing(connect(database)) as reader:
            assert not rows(reader)
        conn.rollback()
        assert not rows(conn)


def test_inferred_replay_never_confers_authority(database):
    with closing(connect(database)) as conn:
        submit(conn)
        conn.execute("UPDATE scheduled_tasks SET intent_class = 'inferred_proposal'")
        conn.commit()
        with pytest.raises(ValueError):
            submit(conn, intent_class="inferred_proposal")
