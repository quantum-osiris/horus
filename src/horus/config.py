# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Configuration, HORUS_HOME resolution, and pre-work memory retrieval hooks."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, Sequence

DEFAULT_SERVE_HOST = "127.0.0.1"
DEFAULT_SERVE_PORT = 8775

_FTS_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")


class PreWorkRetriever(Protocol):
    """Protocol implemented by pre-work institutional memory retrievers."""

    def __call__(
        self,
        conn: sqlite3.Connection,
        query: str,
        *,
        categories: Sequence[str] | None = None,
        limit: int = 5,
        token_budget: int = 1200,
    ) -> list[dict[str, Any]]: ...


_registered_retriever: PreWorkRetriever | None = None


def get_horus_home() -> Path:
    """Resolve HORUS_HOME from environment or fall back to ~/.horus."""
    raw = os.environ.get("HORUS_HOME", "").strip()
    if raw:
        return Path(raw).expanduser().resolve()
    return (Path.home() / ".horus").resolve()


def default_db_path() -> Path:
    """Return the default SQLite database path inside HORUS_HOME."""
    return get_horus_home() / "horus.db"


def ensure_horus_home() -> Path:
    """Create HORUS_HOME and standard subdirectories if absent."""
    home = get_horus_home()
    home.mkdir(parents=True, exist_ok=True)
    return home


def quote_fts5_query(query: str) -> str:
    """Tokenize and FTS5-quote a raw query string to prevent syntax injection."""
    tokens = _FTS_TOKEN_RE.findall(query or "")
    if not tokens:
        return ""
    seen: set[str] = set()
    unique_tokens: list[str] = []
    for tok in tokens:
        lowered = tok.lower()
        if lowered not in seen:
            seen.add(lowered)
            unique_tokens.append(tok)
    return " OR ".join(f'"{tok}"' for tok in unique_tokens)


def _parse_iso_utc(value: str | None) -> datetime | None:
    if not value:
        return None
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(normalized)
    except ValueError:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_entry_stale(row: sqlite3.Row, now: datetime) -> bool:
    if row["status"] == "stale":
        return True
    stale_after_s = row["stale_after_s"]
    if stale_after_s is None:
        return False
    ref_ts = _parse_iso_utc(row["revalidated_at"] or row["updated_at"] or row["created_at"])
    if ref_ts is None:
        return False
    return (now - ref_ts).total_seconds() > float(stale_after_s)


def _default_fts5_retriever(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    limit: int = 5,
    token_budget: int = 1200,
) -> list[dict[str, Any]]:
    """M1 SQL/FTS5 fallback retriever with safe quoting and staleness demotion."""
    if limit <= 0 or token_budget <= 0:
        return []
    fts_query = quote_fts5_query(query)
    if not fts_query:
        return []

    sql = """
        SELECT
            m.id,
            m.category,
            m.title,
            m.content,
            m.source_ref,
            m.tags_json,
            m.confidence,
            m.status,
            m.stale_after_s,
            m.revalidated_at,
            m.created_at,
            m.updated_at,
            bm25(memory_fts) AS fts_rank
        FROM memory_fts
        JOIN memory_entries m ON m.id = memory_fts.entry_id
        WHERE memory_fts MATCH ?
          AND m.status IN ('active', 'stale')
          AND m.is_fixture = 0
          AND m.capability_class != 'fixture_driven'
          AND NOT EXISTS (
              SELECT 1 FROM provenance_quarantine pq
              WHERE pq.target_table = 'memory_entries' AND pq.target_id = m.id
          )
    """
    params: list[Any] = [fts_query]
    if categories:
        cat_list = list(categories)
        placeholders = ", ".join("?" for _ in cat_list)
        sql += f" AND m.category IN ({placeholders})"
        params.extend(cat_list)

    sql += " ORDER BY fts_rank ASC LIMIT ?"
    params.append(max(limit * 4, 20))

    rows = conn.execute(sql, params).fetchall()
    now = datetime.now(timezone.utc)
    scored: list[dict[str, Any]] = []
    for row in rows:
        is_stale = _is_entry_stale(row, now)
        # SQLite FTS5 bm25() returns negative values for better matches.
        raw_rank = float(row["fts_rank"]) if row["fts_rank"] is not None else 0.0
        base_score = 1.0 / (1.0 + max(0.0, 1.0 + raw_rank)) if raw_rank < 0 else 1.0 / (1.0 + raw_rank)
        base_score = max(base_score, abs(raw_rank)) if raw_rank < 0 else 1.0 / (1.0 + raw_rank)
        score = base_score * (0.35 if is_stale else 1.0) * float(row["confidence"])
        try:
            tags = json.loads(row["tags_json"] or "[]")
            if not isinstance(tags, list):
                tags = []
        except json.JSONDecodeError:
            tags = []

        scored.append(
            {
                "id": row["id"],
                "category": row["category"],
                "title": row["title"],
                "content": row["content"],
                "source_ref": row["source_ref"],
                "tags": tags,
                "confidence": float(row["confidence"]),
                "status": "stale" if is_stale else row["status"],
                "is_stale": is_stale,
                "score": round(score, 6),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }
        )

    scored.sort(key=lambda item: item["score"], reverse=True)

    selected: list[dict[str, Any]] = []
    used_tokens = 0
    for item in scored:
        if len(selected) >= limit:
            break
        est_tokens = max(1, (len(item["title"]) + len(item["content"]) + 3) // 4)
        if selected and used_tokens + est_tokens > token_budget:
            continue
        if not selected and est_tokens > token_budget:
            # Trim preview content to fit token_budget if the top hit alone exceeds budget.
            max_chars = max(32, token_budget * 4)
            item = {**item, "content": item["content"][:max_chars]}
            est_tokens = max(1, (len(item["title"]) + len(item["content"]) + 3) // 4)
        selected.append(item)
        used_tokens += est_tokens

    return selected


def register_pre_work_retriever(fn: PreWorkRetriever | None) -> None:
    """Register (or reset when None) the active PreWorkRetriever hook."""
    global _registered_retriever
    _registered_retriever = fn


def get_pre_work_retriever() -> PreWorkRetriever:
    """Return the currently registered retriever or the M1 SQL/FTS5 fallback."""
    if _registered_retriever is not None:
        return _registered_retriever
    return _default_fts5_retriever


def retrieve_pre_work_context(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    limit: int = 5,
    token_budget: int = 1200,
) -> list[dict[str, Any]]:
    """Invoke the registered pre-work retriever hook against SQLite memory."""
    retriever = get_pre_work_retriever()
    return retriever(
        conn,
        query,
        categories=categories,
        limit=limit,
        token_budget=token_budget,
    )
