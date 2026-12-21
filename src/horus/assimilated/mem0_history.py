# SPDX-FileCopyrightText: Copyright (c) 2023 Taranjeet Singh / Mem0 Contributors
# SPDX-FileCopyrightText: Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
#
# Adapted for Project HORUS from mem0ai/mem0 (commit 50d6f4435b39a94fcc410fc25b45e237849d3bc5):
#   - mem0/memory/storage.py (SQLiteManager history table creation, safe migration, audit records)
# Modifications for HORUS:
#   - Bound directly to HORUS's canonical `memory_history` schema (`entry_id`, `old_content`,
#     `new_content`, `event`, `actor_id`, `role`, `is_deleted`, `created_at`).
#   - Supports shared `sqlite3.Connection` (from `horus.db.connect()`) or standalone DB path.

"""Mem0-derived SQLite memory mutation audit history store."""

from __future__ import annotations

import sqlite3
import threading
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from os import PathLike
from pathlib import Path
from typing import Any

MEMORY_HISTORY_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS memory_history (
    id TEXT PRIMARY KEY,
    entry_id TEXT NOT NULL,
    old_content TEXT,
    new_content TEXT,
    event TEXT NOT NULL,
    actor_id TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL DEFAULT '',
    is_deleted INTEGER NOT NULL DEFAULT 0 CHECK (is_deleted IN (0,1)),
    created_at TEXT NOT NULL
);
"""


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class MemoryHistoryEvent:
    """Single audit record for an institutional memory mutation."""

    id: str
    entry_id: str
    old_content: str | None
    new_content: str | None
    event: str
    actor_id: str
    role: str
    is_deleted: bool
    created_at: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class MemoryHistoryStore:
    """Thread-safe SQLite audit store wrapping HORUS `memory_history`."""

    def __init__(
        self,
        db_path_or_conn: str | Path | sqlite3.Connection = ":memory:",
    ) -> None:
        self._lock = threading.RLock()
        # Transaction wrappers are shared connections too. Never stringify a
        # caller's connection as a filesystem path or split its audit trail.
        if not isinstance(db_path_or_conn, (str, PathLike)):
            self._conn: sqlite3.Connection | None = db_path_or_conn
            self._owns_conn = False
        else:
            target = str(db_path_or_conn)
            if target != ":memory:":
                Path(target).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
            self._conn = sqlite3.connect(target, check_same_thread=False, timeout=30.0)
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA busy_timeout = 5000;")
            self._owns_conn = True
        self._ensure_schema()

    def _require_conn(self) -> sqlite3.Connection:
        if self._conn is None:
            raise RuntimeError("MemoryHistoryStore connection is closed")
        return self._conn

    def _ensure_schema(self) -> None:
        with self._lock:
            conn = self._require_conn()
            conn.execute(MEMORY_HISTORY_TABLE_SQL)
            # Safe forward migration if an older table omitted actor_id/role/is_deleted.
            cur = conn.execute("PRAGMA table_info(memory_history)")
            existing_cols = {row[1] for row in cur.fetchall()}
            if "actor_id" not in existing_cols:
                conn.execute("ALTER TABLE memory_history ADD COLUMN actor_id TEXT NOT NULL DEFAULT ''")
            if "role" not in existing_cols:
                conn.execute("ALTER TABLE memory_history ADD COLUMN role TEXT NOT NULL DEFAULT ''")
            if "is_deleted" not in existing_cols:
                conn.execute(
                    "ALTER TABLE memory_history ADD COLUMN is_deleted INTEGER NOT NULL DEFAULT 0"
                )
            if self._owns_conn:
                conn.commit()

    def add_history(
        self,
        entry_id: str,
        old_content: str | None,
        new_content: str | None,
        event: str,
        *,
        actor_id: str = "",
        role: str = "",
        is_deleted: bool | int = 0,
        created_at: str | None = None,
    ) -> MemoryHistoryEvent:
        """Append an audit history event for `entry_id`."""
        record_id = str(uuid.uuid4())
        timestamp = created_at or _utc_now_iso()
        deleted_int = 1 if is_deleted else 0
        with self._lock:
            conn = self._require_conn()
            conn.execute(
                """
                INSERT INTO memory_history (
                    id, entry_id, old_content, new_content, event,
                    actor_id, role, is_deleted, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    entry_id,
                    old_content,
                    new_content,
                    event,
                    actor_id,
                    role,
                    deleted_int,
                    timestamp,
                ),
            )
            if self._owns_conn:
                conn.commit()
        return MemoryHistoryEvent(
            id=record_id,
            entry_id=entry_id,
            old_content=old_content,
            new_content=new_content,
            event=event,
            actor_id=actor_id,
            role=role,
            is_deleted=bool(deleted_int),
            created_at=timestamp,
        )

    def batch_add_history(self, records: list[dict[str, Any]]) -> int:
        """Append multiple audit records atomically; returns inserted row count."""
        if not records:
            return 0
        rows = [
            (
                str(uuid.uuid4()),
                str(rec["entry_id"]),
                rec.get("old_content"),
                rec.get("new_content"),
                str(rec["event"]),
                str(rec.get("actor_id") or ""),
                str(rec.get("role") or ""),
                1 if rec.get("is_deleted", 0) else 0,
                str(rec.get("created_at") or _utc_now_iso()),
            )
            for rec in records
        ]
        with self._lock:
            conn = self._require_conn()
            conn.executemany(
                """
                INSERT INTO memory_history (
                    id, entry_id, old_content, new_content, event,
                    actor_id, role, is_deleted, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            if self._owns_conn:
                conn.commit()
        return len(rows)

    def get_history(self, entry_id: str) -> list[MemoryHistoryEvent]:
        """Return chronological audit trail for a given `entry_id`."""
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                """
                SELECT id, entry_id, old_content, new_content, event,
                       actor_id, role, is_deleted, created_at
                FROM memory_history
                WHERE entry_id = ?
                ORDER BY created_at ASC, rowid ASC
                """,
                (entry_id,),
            )
            rows = cur.fetchall()
        return [
            MemoryHistoryEvent(
                id=row[0],
                entry_id=row[1],
                old_content=row[2],
                new_content=row[3],
                event=row[4],
                actor_id=row[5] or "",
                role=row[6] or "",
                is_deleted=bool(row[7]),
                created_at=row[8],
            )
            for row in rows
        ]

    def list_recent(self, limit: int = 50) -> list[MemoryHistoryEvent]:
        """Return most recent audit records across all memory entries."""
        with self._lock:
            conn = self._require_conn()
            cur = conn.execute(
                """
                SELECT id, entry_id, old_content, new_content, event,
                       actor_id, role, is_deleted, created_at
                FROM memory_history
                ORDER BY created_at DESC, rowid DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            )
            rows = cur.fetchall()
        return [
            MemoryHistoryEvent(
                id=row[0],
                entry_id=row[1],
                old_content=row[2],
                new_content=row[3],
                event=row[4],
                actor_id=row[5] or "",
                role=row[6] or "",
                is_deleted=bool(row[7]),
                created_at=row[8],
            )
            for row in rows
        ]

    def close(self) -> None:
        with self._lock:
            if self._owns_conn and self._conn is not None:
                self._conn.close()
            self._conn = None
