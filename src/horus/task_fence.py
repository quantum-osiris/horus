# SPDX-License-Identifier: Apache-2.0
"""Cross-process write ownership for SQLite-backed scheduled tasks."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast


class StaleAssignment(RuntimeError):
    """An attempt lost ownership. It may no longer publish or invalidate work."""


class _Batch:
    """Give commit-on-return repository helpers a single caller-owned transaction."""

    def __init__(self, conn: sqlite3.Connection, fence: TaskFence | None):
        self.fence = fence
        self.execute = conn.execute
        self.executemany = conn.executemany

    def commit(self) -> None:
        # The outer immediate transaction is the only commit boundary.
        pass

    def __enter__(self) -> "_Batch":
        # `with conn:` in a commit-on-return helper joins the caller's transaction.
        return self

    def __exit__(self, *exc_info: object) -> bool:
        # Never commit or roll back here; atomic() owns both and re-raises errors.
        return False


@contextmanager
def atomic(
    conn: sqlite3.Connection, *, fence: TaskFence | None = None
) -> Iterator[sqlite3.Connection]:
    """Take the SQLite writer lock before checking ownership, even across processes."""
    if conn.in_transaction:
        raise RuntimeError("Scheduler requires an idle SQLite connection")
    conn.execute("BEGIN IMMEDIATE")
    try:
        if fence is not None:
            if fence.conn is not conn:
                raise ValueError("Fence must use the writer connection")
            fence.require_current()
        yield cast(sqlite3.Connection, _Batch(conn, fence))
        conn.commit()
    except BaseException:
        conn.rollback()
        raise


@dataclass(frozen=True)
class TaskFence:
    conn: sqlite3.Connection
    task_id: str
    owner: str
    assignment_id: str | None
    workspace: str
    lease: str | None

    def require_current(self) -> None:
        # Call only under atomic() for mutations. The assignment ID is fresh for
        # each attempt, even if the human, employee and scheduler labels repeat.
        row = self.conn.execute(
            """
            SELECT t.task_id FROM scheduled_tasks t
            JOIN managed_projects p ON p.project_id = t.project_id
            LEFT JOIN workforce_assignments a ON t.assignment_id = a.assignment_id
            WHERE t.task_id = ? AND t.status = 'running'
                AND p.status = 'active' AND t.authorization_state = 'standing_authorized'
                AND t.claim_owner = ? AND t.assignment_id IS ?
                AND t.candidate_worktree = ? AND t.claim_lease_expires_at IS ?
                AND (t.assignment_id IS NULL OR (
                    a.agent_id = t.assigned_agent_id AND a.task_id = t.task_id
                    AND a.candidate_workspace = t.candidate_worktree
                    AND a.status IN ('assigned', 'sandbox_assigned')
                    AND EXISTS (
                        SELECT 1 FROM workforce_hires h
                        JOIN workforce_execution_permissions x ON x.hire_id=h.hire_id
                        WHERE h.hire_id=a.hire_id AND h.agent_id=a.agent_id
                            AND h.status='active' AND x.agent_id=a.agent_id
                            AND x.is_active=1 AND x.revoked_at IS NULL
                            AND ((a.status='assigned' AND h.hire_tier='production_qualified'
                                    AND x.scope='execute_assignment')
                                OR (a.status='sandbox_assigned' AND x.scope='run_lab_sandbox'))
                    )))
            """,
            (self.task_id, self.owner, self.assignment_id, self.workspace, self.lease),
        ).fetchone()
        if row is None:
            raise StaleAssignment(f"Superseded task {self.task_id}")
        if self.lease is not None and datetime.fromisoformat(
            self.lease
        ) <= datetime.now(UTC):
            raise StaleAssignment(f"Expired lease for task {self.task_id}")

    @contextmanager
    def guard(self) -> Iterator[sqlite3.Connection]:
        with atomic(self.conn, fence=self) as tx:
            yield tx

    def fail_if_current(self) -> None:
        """Release after an exception. Never release a successor's assignment."""
        with self.guard() as tx:
            invalidate_running(tx, self.task_id, self.assignment_id, "failed")


def invalidate_running(
    tx: sqlite3.Connection, task_id: str, assignment_id: str | None, status: str
) -> None:
    """Invalidate a specific attempt under the writer lock. Keep its audit history."""
    cursor = tx.execute(
        """
        UPDATE scheduled_tasks
        SET status = ?, claim_owner = NULL, claim_lease_expires_at = NULL,
            assignment_id = NULL, candidate_worktree = '', verification_receipt_id = NULL,
            result_json = '{}', updated_at = ?
        WHERE task_id = ? AND assignment_id IS ? AND status IN ('claimed', 'running')
        """,
        (status, datetime.now(UTC).isoformat(), task_id, assignment_id),
    )
    if cursor.rowcount != 1:
        raise StaleAssignment(f"Cannot invalidate superseding assignment on {task_id}")
    if assignment_id is not None:
        tx.execute(
            """
            UPDATE workforce_assignments SET status = 'superseded'
            WHERE assignment_id = ? AND task_id = ? AND status IN ('assigned','sandbox_assigned')
            """,
            (assignment_id, task_id),
        )


def require_workforce_fence(conn: sqlite3.Connection, assignment_id: str) -> None:
    """Keep direct workforce APIs from bypassing a scheduled attempt's owner."""
    if (
        isinstance(conn, _Batch)
        and conn.fence is not None
        and conn.fence.assignment_id == assignment_id
    ):
        conn.fence.require_current()
        return
    # A single snapshot must see either the task binding or its revocation.
    # Independent, unscheduled workforce activities retain their existing API.
    protected = conn.execute(
        """
        SELECT 1 FROM workforce_assignments a
        WHERE a.assignment_id = ? AND (
            a.status = 'superseded' OR EXISTS (
                SELECT 1 FROM scheduled_tasks t
                WHERE t.task_id = a.task_id AND t.assignment_id = a.assignment_id
            )
        )
        """,
        (assignment_id,),
    ).fetchone()
    if protected is not None:
        raise StaleAssignment(
            f"Assignment {assignment_id} requires its scheduler fence"
        )
