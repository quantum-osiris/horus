# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Institutional memory CRUD, staleness revalidation, Mem0-style audit history, and experience recording."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from typing import Any, Sequence

from horus.assimilated.mem0_history import MemoryHistoryEvent, MemoryHistoryStore
from horus.config import register_pre_work_retriever
from horus.db import utc_now_iso
from horus.inference.base import VALID_CAPABILITY_CLASSES
from horus.memory.models import (
    ExperienceRecord,
    MemoryEntry,
    MemorySearchHit,
    validate_confidence,
    validate_memory_category,
    validate_memory_status,
)
from horus.memory.retrieval import (
    is_row_stale,
    parse_tags_json,
    pre_work_retriever,
    retrieve_memories,
)

_UNSET = object()


def register_memory_pre_work_retriever() -> None:
    """Register the M5 BM25F + FTS5 + RRF retriever on horus.config."""
    register_pre_work_retriever(pre_work_retriever)


def _row_to_entry(row: sqlite3.Row, *, now: datetime | None = None) -> MemoryEntry:
    stale_flag = is_row_stale(row, now)
    raw_status = str(row["status"])
    effective_status = "stale" if (stale_flag and raw_status == "active") else raw_status
    return MemoryEntry(
        id=str(row["id"]),
        category=str(row["category"]),
        title=str(row["title"]),
        content=str(row["content"]),
        source_ref=str(row["source_ref"] or ""),
        tags=parse_tags_json(row["tags_json"]),
        confidence=float(row["confidence"]),
        status=effective_status,
        stale_after_s=int(row["stale_after_s"]) if row["stale_after_s"] is not None else None,
        revalidated_at=str(row["revalidated_at"]) if row["revalidated_at"] is not None else None,
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
        is_stale=stale_flag,
        capability_class=str(row["capability_class"]) if "capability_class" in row.keys() else "unverified",
        is_fixture=bool(int(row["is_fixture"])) if "is_fixture" in row.keys() else False,
    )


def _normalize_tags(tags: Sequence[str] | str | None) -> list[str]:
    if tags is None:
        return []
    if isinstance(tags, str):
        raw = tags.strip()
        if not raw:
            return []
        if raw.startswith("["):
            parsed = json.loads(raw)
            if not isinstance(parsed, list):
                raise ValueError("tags JSON must be a list of strings")
            return [str(t).strip() for t in parsed if str(t).strip()]
        return [part.strip() for part in raw.split(",") if part.strip()]
    return [str(t).strip() for t in tags if str(t).strip()]


def add_memory(
    conn: sqlite3.Connection,
    *,
    category: str,
    title: str,
    content: str,
    source_ref: str = "",
    tags: Sequence[str] | str | None = None,
    confidence: float = 1.0,
    status: str = "active",
    stale_after_s: int | None = None,
    capability_class: str = "unverified",
    is_fixture: bool = False,
    actor_id: str = "operator",
    role: str = "user",
    created_at: str | None = None,
    entry_id: str | None = None,
) -> MemoryEntry:
    """Insert a new institutional memory entry and record a Mem0-style ADD audit event."""
    clean_cat = validate_memory_category(category)
    clean_status = validate_memory_status(status)
    clean_conf = validate_confidence(confidence)
    clean_cap = (capability_class or "unverified").strip()
    if clean_cap not in VALID_CAPABILITY_CLASSES:
        raise ValueError(
            f"Unsupported capability_class {capability_class!r}; must be one of {sorted(VALID_CAPABILITY_CLASSES)}"
        )
    effective_fixture = bool(is_fixture) or clean_cap == "fixture_driven"
    if effective_fixture:
        clean_cap = "fixture_driven"
    if clean_cat == "professional_experience" and effective_fixture:
        raise ValueError("Fixture-derived experience cannot be stored as 'professional_experience'")
    clean_title = (title or "").strip()
    clean_content = (content or "").strip()
    if not clean_title:
        raise ValueError("Memory 'title' must be non-empty")
    if not clean_content:
        raise ValueError("Memory 'content' must be non-empty")
    if stale_after_s is not None and int(stale_after_s) < 0:
        raise ValueError(f"stale_after_s must be >= 0, got {stale_after_s!r}")

    clean_tags = _normalize_tags(tags)
    tags_json = json.dumps(clean_tags)
    mem_id = entry_id or f"mem_{uuid.uuid4().hex[:14]}"
    ts = created_at or utc_now_iso()
    reval_ts = ts if clean_status == "active" else None
    stale_val = int(stale_after_s) if stale_after_s is not None else None

    conn.execute(
        """
        INSERT INTO memory_entries (
            id, category, title, content, source_ref, tags_json,
            confidence, status, stale_after_s, revalidated_at,
            capability_class, is_fixture, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            mem_id,
            clean_cat,
            clean_title,
            clean_content,
            (source_ref or "").strip(),
            tags_json,
            clean_conf,
            clean_status,
            stale_val,
            reval_ts,
            clean_cap,
            1 if effective_fixture else 0,
            ts,
            ts,
        ),
    )

    history_store = MemoryHistoryStore(conn)
    history_store.add_history(
        mem_id,
        None,
        clean_content,
        "ADD",
        actor_id=actor_id,
        role=role,
        is_deleted=(clean_status == "deleted"),
        created_at=ts,
    )
    conn.commit()

    row = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (mem_id,)).fetchone()
    assert row is not None
    return _row_to_entry(row)


def update_memory(
    conn: sqlite3.Connection,
    entry_id: str,
    *,
    category: str | None = None,
    title: str | None = None,
    content: str | None = None,
    source_ref: str | None = None,
    tags: Sequence[str] | str | None = None,
    confidence: float | None = None,
    status: str | None = None,
    stale_after_s: Any = _UNSET,
    actor_id: str = "operator",
    role: str = "user",
) -> MemoryEntry:
    """Update an existing institutional memory entry and record an UPDATE audit event."""
    row = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown memory entry id: {entry_id!r}")

    old_content = str(row["content"])
    new_cat = validate_memory_category(category) if category is not None else str(row["category"])
    row_is_fixture = bool(row["is_fixture"]) or str(row["capability_class"]) == "fixture_driven"
    if new_cat == "professional_experience" and row_is_fixture:
        raise ValueError("Fixture-derived experience cannot be updated to 'professional_experience'")
    new_title = title.strip() if title is not None else str(row["title"])
    new_content = content.strip() if content is not None else old_content
    if not new_title:
        raise ValueError("Memory 'title' must be non-empty")
    if not new_content:
        raise ValueError("Memory 'content' must be non-empty")

    new_source = source_ref.strip() if source_ref is not None else str(row["source_ref"] or "")
    new_tags_json = (
        json.dumps(_normalize_tags(tags)) if tags is not None else str(row["tags_json"] or "[]")
    )
    new_conf = (
        validate_confidence(confidence) if confidence is not None else float(row["confidence"])
    )
    new_status = validate_memory_status(status) if status is not None else str(row["status"])

    if stale_after_s is _UNSET:
        new_stale = row["stale_after_s"]
    elif stale_after_s is None:
        new_stale = None
    else:
        if int(stale_after_s) < 0:
            raise ValueError(f"stale_after_s must be >= 0, got {stale_after_s!r}")
        new_stale = int(stale_after_s)

    ts = utc_now_iso()
    conn.execute(
        """
        UPDATE memory_entries
        SET category = ?, title = ?, content = ?, source_ref = ?, tags_json = ?,
            confidence = ?, status = ?, stale_after_s = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            new_cat,
            new_title,
            new_content,
            new_source,
            new_tags_json,
            new_conf,
            new_status,
            new_stale,
            ts,
            entry_id,
        ),
    )

    history_store = MemoryHistoryStore(conn)
    history_store.add_history(
        entry_id,
        old_content,
        new_content,
        "UPDATE",
        actor_id=actor_id,
        role=role,
        is_deleted=(new_status == "deleted"),
        created_at=ts,
    )
    conn.commit()

    updated = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    assert updated is not None
    return _row_to_entry(updated)


def delete_memory(
    conn: sqlite3.Connection,
    entry_id: str,
    *,
    hard_delete: bool = False,
    actor_id: str = "operator",
    role: str = "user",
) -> bool:
    """Soft-delete (default) or hard-delete a memory entry and record a DELETE audit event."""
    row = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown memory entry id: {entry_id!r}")

    old_content = str(row["content"])
    ts = utc_now_iso()
    if hard_delete:
        conn.execute("DELETE FROM memory_entries WHERE id = ?", (entry_id,))
    else:
        conn.execute(
            "UPDATE memory_entries SET status = 'deleted', updated_at = ? WHERE id = ?",
            (ts, entry_id),
        )

    history_store = MemoryHistoryStore(conn)
    history_store.add_history(
        entry_id,
        old_content,
        None,
        "DELETE",
        actor_id=actor_id,
        role=role,
        is_deleted=True,
        created_at=ts,
    )
    conn.commit()
    return True


def search_memory(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    limit: int = 5,
    token_budget: int = 1200,
    include_stale: bool = True,
    include_fixtures: bool = False,
) -> list[MemorySearchHit]:
    """Search institutional memory via BM25F + SQLite FTS5 + RRF."""
    if categories is not None:
        for cat in categories:
            validate_memory_category(cat)
    return retrieve_memories(
        conn,
        query,
        categories=categories,
        limit=limit,
        token_budget=token_budget,
        include_stale=include_stale,
        include_fixtures=include_fixtures,
    )


def list_stale_memories(
    conn: sqlite3.Connection,
    *,
    categories: Sequence[str] | None = None,
) -> list[MemoryEntry]:
    """Return all institutional memory entries currently flagged stale or past stale_after_s."""
    sql = "SELECT * FROM memory_entries WHERE status IN ('active', 'stale')"
    params: list[Any] = []
    if categories:
        validated = [validate_memory_category(c) for c in categories]
        placeholders = ", ".join("?" for _ in validated)
        sql += f" AND category IN ({placeholders})"
        params.extend(validated)
    sql += " ORDER BY updated_at ASC, id ASC"

    rows = conn.execute(sql, params).fetchall()
    now = datetime.now(timezone.utc)
    stale_entries: list[MemoryEntry] = []
    for row in rows:
        if is_row_stale(row, now):
            stale_entries.append(_row_to_entry(row, now=now))
    return stale_entries


def revalidate_memory(
    conn: sqlite3.Connection,
    entry_id: str,
    *,
    note: str = "",
    content: str | None = None,
    stale_after_s: Any = _UNSET,
    confidence: float | None = None,
    actor_id: str = "operator",
    role: str = "user",
) -> MemoryEntry:
    """Revalidate a stale memory entry, restoring status='active' and recording an audit note."""
    row = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown memory entry id: {entry_id!r}")
    if str(row["status"]) == "deleted":
        raise ValueError(f"Cannot revalidate deleted memory entry {entry_id!r}")

    old_content = str(row["content"])
    new_content = content.strip() if content is not None else old_content
    if not new_content:
        raise ValueError("Memory 'content' must be non-empty")

    new_conf = (
        validate_confidence(confidence) if confidence is not None else float(row["confidence"])
    )
    if stale_after_s is _UNSET:
        new_stale = row["stale_after_s"]
    elif stale_after_s is None:
        new_stale = None
    else:
        if int(stale_after_s) < 0:
            raise ValueError(f"stale_after_s must be >= 0, got {stale_after_s!r}")
        new_stale = int(stale_after_s)

    ts = utc_now_iso()
    conn.execute(
        """
        UPDATE memory_entries
        SET status = 'active',
            content = ?,
            confidence = ?,
            stale_after_s = ?,
            revalidated_at = ?,
            updated_at = ?
        WHERE id = ?
        """,
        (new_content, new_conf, new_stale, ts, ts, entry_id),
    )

    clean_note = (note or "").strip()
    audit_new_content = (
        f"{new_content}\n\n[revalidation_note: {clean_note}]" if clean_note else new_content
    )
    history_store = MemoryHistoryStore(conn)
    history_store.add_history(
        entry_id,
        old_content,
        audit_new_content,
        "REVALIDATE",
        actor_id=actor_id,
        role=role,
        is_deleted=False,
        created_at=ts,
    )
    conn.commit()

    refreshed = conn.execute("SELECT * FROM memory_entries WHERE id = ?", (entry_id,)).fetchone()
    assert refreshed is not None
    return _row_to_entry(refreshed)


def record_experience(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    task_type: str,
    context_summary: str,
    action_summary: str,
    outcome: str,
    score: float,
    capability_class: str = "deterministic_verification",
    lesson_learned: str,
    promote_to_memory: bool = False,
    memory_category: str = "professional_experience",
    memory_title: str | None = None,
    tags: Sequence[str] | str | None = None,
    actor_id: str | None = None,
) -> ExperienceRecord:
    """Record an experience episode and optionally promote its lesson to `memory_entries`."""
    clean_cap = (capability_class or "").strip()
    if clean_cap not in VALID_CAPABILITY_CLASSES:
        raise ValueError(
            f"Unsupported capability_class {capability_class!r}; must be one of {sorted(VALID_CAPABILITY_CLASSES)}"
        )
    norm_score = validate_confidence(score)
    clean_agent = (agent_id or "").strip()
    clean_task = (task_type or "").strip()
    clean_lesson = (lesson_learned or "").strip()
    if not clean_agent:
        raise ValueError("agent_id must be non-empty")
    if not clean_task:
        raise ValueError("task_type must be non-empty")
    if not clean_lesson:
        raise ValueError("lesson_learned must be non-empty")

    is_fixture = clean_cap == "fixture_driven"
    promoted_id: str | None = None
    if promote_to_memory:
        if memory_category == "professional_experience" and clean_cap in ("fixture_driven", "unverified"):
            from horus.thoth.service import FixtureCredentialBlockedError

            raise FixtureCredentialBlockedError(
                f"Blocked promoting {clean_cap!r} experience into 'professional_experience' memory"
            )
        resolved_tags = _normalize_tags(tags)
        for auto_tag in (clean_task, clean_agent, clean_cap):
            if auto_tag not in resolved_tags:
                resolved_tags.append(auto_tag)
        mem_entry = add_memory(
            conn,
            category=memory_category,
            title=memory_title or f"[{clean_task}] {clean_agent} experience",
            content=(
                f"Task: {clean_task}\n"
                f"Context: {context_summary}\n"
                f"Action: {action_summary}\n"
                f"Outcome: {outcome} (score={norm_score:.4f}, capability_class={clean_cap})\n"
                f"Lesson: {clean_lesson}"
            ),
            source_ref=f"experience:{clean_agent}:{clean_task}",
            tags=resolved_tags,
            confidence=norm_score,
            capability_class=clean_cap,
            is_fixture=is_fixture,
            actor_id=actor_id or clean_agent,
            role="agent",
        )
        promoted_id = mem_entry.id

    rec_id = f"xrec_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO experience_records (
            id, agent_id, task_type, context_summary, action_summary,
            outcome, score, capability_class, lesson_learned,
            promoted_memory_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rec_id,
            clean_agent,
            clean_task,
            context_summary,
            action_summary,
            outcome,
            norm_score,
            clean_cap,
            clean_lesson,
            promoted_id,
            ts,
        ),
    )
    conn.commit()
    return ExperienceRecord(
        id=rec_id,
        agent_id=clean_agent,
        task_type=clean_task,
        context_summary=context_summary,
        action_summary=action_summary,
        outcome=outcome,
        score=norm_score,
        capability_class=clean_cap,
        lesson_learned=clean_lesson,
        promoted_memory_id=promoted_id,
        created_at=ts,
    )


def record_engineering_episode(
    conn: sqlite3.Connection,
    *,
    agent_id: str,
    task_type: str,
    context_summary: str,
    failure_mechanism: str = "",
    tool_sequence: Sequence[str] = (),
    corrective_intervention: str = "",
    verified_outcome: str = "failed",
    score: float = 0.0,
    capability_class: str = "deterministic_verification",
    model_digest: str = "",
    receipt_sha256: str = "",
    source_hash: str = "",
    is_sealed_benchmark: bool = False,
    promote_to_memory: bool = False,
) -> ExperienceRecord:
    """Persist structured S8 engineering trajectory while blocking sealed benchmark leakage."""
    action_summary = (
        f"tools={list(tool_sequence)[:25]}; "
        f"intervention={corrective_intervention or 'none'}; "
        f"model_digest={model_digest or 'unknown'}; "
        f"receipt_sha256={receipt_sha256 or 'none'}; "
        f"source_hash={source_hash or 'none'}; "
        f"sealed_benchmark={str(bool(is_sealed_benchmark)).lower()}"
    )
    lesson = (
        f"mechanism={failure_mechanism or 'none'} | "
        f"intervention={corrective_intervention or 'none'} | "
        f"verified_outcome={verified_outcome}"
        + (" | sealed_benchmark:true" if is_sealed_benchmark else "")
    )
    eff_promote = bool(promote_to_memory and not is_sealed_benchmark)
    tags = [task_type, f"outcome:{verified_outcome}"]
    if is_sealed_benchmark:
        tags.append("sealed_benchmark:true")
    if failure_mechanism:
        tags.append(f"mech:{failure_mechanism}")
    return record_experience(
        conn,
        agent_id=agent_id,
        task_type=task_type,
        context_summary=context_summary,
        action_summary=action_summary,
        outcome=verified_outcome,
        score=score,
        capability_class="unverified" if is_sealed_benchmark else capability_class,
        lesson_learned=lesson,
        promote_to_memory=eff_promote,
        tags=tags,
    )


def get_history(
    conn: sqlite3.Connection,
    entry_id: str | None = None,
    *,
    limit: int = 50,
) -> list[MemoryHistoryEvent]:
    """Return Mem0-style audit history for a specific entry_id or recent mutations."""
    store = MemoryHistoryStore(conn)
    if entry_id is not None and entry_id.strip():
        return store.get_history(entry_id.strip())
    return store.list_recent(limit=limit)


# Register the upgraded BM25F + FTS5 + RRF pre-work retriever when module loads.
register_memory_pre_work_retriever()
