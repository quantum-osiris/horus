# SPDX-License-Identifier: Apache-2.0
"""Durable session intake, shared by the service, console and headless worker.

A local mission groups work. Only an operator-configured S11 MissionStore can
confer mission authority. A dead worker is replaceable until its designated
route is recorded. Once dispatched, an unknown effect needs explicit resume with
a fresh request ID. Retrying the same ID can never start that work again.
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps

_SCHEMA = """
CREATE TABLE IF NOT EXISTS session_requests (
    session_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    request_sha256 TEXT NOT NULL,
    mission_id TEXT NOT NULL,
    mission_db TEXT NOT NULL,
    assignment_id TEXT NOT NULL UNIQUE,
    resumes TEXT NOT NULL,
    accept_current_files INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('launched', 'claimed', 'finished')),
    worker_pid INTEGER NOT NULL,
    routing_json TEXT,
    outcome TEXT,
    PRIMARY KEY (session_id, request_id)
)
"""


class RequestConflict(ValueError):
    """A reused key must identify exactly the operation first accepted."""


def request_digest(text: str, kind: str, tests: Sequence[str] = (), resumes: str = "",
                   accept_current_files: bool = False) -> str:
    return hashlib.sha256(jcs_dumps({
        "text": text, "kind": kind, "acceptance_tests": [str(t) for t in tests],
        "resumes": resumes, "accept_current_files": accept_current_files,
    })).hexdigest()


def _mission(session_id: str, env: Mapping[str, str]) -> tuple[str, str]:
    mid = env.get("HORUS_MISSION_ID", "").strip()
    db = env.get("HORUS_MISSION_DB", "").strip()
    if bool(mid) != bool(db):
        raise RequestConflict("A signed mission requires both HORUS_MISSION_ID and HORUS_MISSION_DB.")
    if not mid:
        return f"local_{session_id}", ""
    return mid, str(Path(db).resolve())


@dataclass(frozen=True)
class Assignment:
    request_sha256: str
    mission_id: str
    mission_db: str
    assignment_id: str

    def public(self) -> dict[str, str]:
        return {"request_sha256": self.request_sha256, "mission_id": self.mission_id,
                "assignment_id": self.assignment_id}

    def route(self, conn: sqlite3.Connection, routing: dict[str, Any]) -> None:
        with conn:
            updated = conn.execute(
                "UPDATE session_requests SET routing_json=? WHERE assignment_id=? AND state='claimed' "
                "AND worker_pid=? AND routing_json IS NULL",
                (json.dumps(routing, sort_keys=True), self.assignment_id, os.getpid()),
            )
            if updated.rowcount != 1:
                raise RequestConflict("The worker no longer holds this assignment.")

    def finish(self, conn: sqlite3.Connection, outcome: str) -> None:
        with conn:
            conn.execute(
                "UPDATE session_requests SET state='finished', outcome=? "
                "WHERE assignment_id=? AND state='claimed' AND worker_pid=?",
                (outcome, self.assignment_id, os.getpid()),
            )


def lookup(conn: sqlite3.Connection, sid: str, rid: str) -> sqlite3.Row | None:
    conn.execute(_SCHEMA)
    return conn.execute("SELECT * FROM session_requests WHERE session_id=? AND request_id=?", (sid, rid)).fetchone()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:
        status = Path(f"/proc/{pid}/stat").read_bytes().rpartition(b") ")[2]
        return not status.startswith((b"Z ", b"X "))
    except OSError:
        return True  # fail closed if process status is unavailable


def completed_or_live(row: sqlite3.Row) -> bool:
    return row["state"] == "finished" or row["routing_json"] is not None or _alive(row["worker_pid"])


def assignment(row: sqlite3.Row) -> Assignment:
    return Assignment(row["request_sha256"], row["mission_id"], row["mission_db"], row["assignment_id"])


def check_mission(row: sqlite3.Row, env: Mapping[str, str]) -> None:
    if (row["mission_id"], row["mission_db"]) != _mission(row["session_id"], env):
        raise RequestConflict("This request belongs to a different mission or store.")


def start_request(
    conn: sqlite3.Connection, *, sid: str, rid: str, digest: str, resumes: str, accept_current_files: bool,
    env: Mapping[str, str], launch: Callable[[], int] | None = None,
) -> tuple[Assignment, bool]:
    """Reserve and launch, or claim for execution. Return (binding, duplicate).

    BEGIN IMMEDIATE serializes separate servers. The service releases no stdin
    until this transaction commits. A death before commit leaves the waiting
    child with EOF and no objective. A death after commit leaves a replaceable
    launch until the designated worker durably claims it before any dispatch.
    """
    mission, db = _mission(sid, env)
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        prior = lookup(conn, sid, rid)
        if prior:
            bound = assignment(prior)
            if (bound.request_sha256, bound.mission_id, bound.mission_db) != (digest, mission, db):
                raise RequestConflict("This request ID is already bound to different content or a different mission.")
            if launch is not None:
                if completed_or_live(prior):
                    return bound, True
            elif not (prior["state"] == "launched" and prior["worker_pid"] == os.getpid()) and completed_or_live(prior):
                return bound, True
        else:
            if resumes:
                origin = lookup(conn, sid, resumes)
                if origin and (origin["mission_id"], origin["mission_db"]) != (mission, db):
                    raise RequestConflict("Resume requires the original mission and store.")
            bound = Assignment(digest, mission, db, f"task_{uuid.uuid4().hex}")
        pid = launch() if launch is not None else os.getpid()
        state = "launched" if launch is not None else "claimed"
        if prior:
            conn.execute("UPDATE session_requests SET state=?, worker_pid=? WHERE assignment_id=?",
                         (state, pid, bound.assignment_id))
        else:
            conn.execute(
                "INSERT INTO session_requests "
                "(session_id, request_id, request_sha256, mission_id, mission_db, assignment_id, "
                "resumes, accept_current_files, state, worker_pid) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (sid, rid, digest, mission, db, bound.assignment_id, resumes, accept_current_files, state, pid),
            )
        return bound, False
