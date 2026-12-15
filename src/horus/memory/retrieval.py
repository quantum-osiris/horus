# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Clean-room BM25F + SQLite FTS5 + Reciprocal Rank Fusion (RRF) memory retriever."""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Sequence

from horus.config import quote_fts5_query
from horus.db import get_quarantined_ids
from horus.memory.models import MemorySearchHit

_TOKEN_RE = re.compile(r"[A-Za-z0-9_]+")

BM25F_K1 = 1.5
BM25F_B = 0.75
TITLE_WEIGHT = 2.5
CONTENT_WEIGHT = 1.0
TAGS_WEIGHT = 1.5
RRF_K = 60
STALENESS_PENALTY = 0.35


def tokenize(text: str) -> list[str]:
    """Extract normalized alphanumeric/underscore tokens."""
    return [tok.lower() for tok in _TOKEN_RE.findall(text or "")]


def parse_tags_json(raw: str | None) -> list[str]:
    """Parse stored tags JSON safely into a list of strings."""
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(parsed, list):
        return []
    return [str(item) for item in parsed if str(item).strip()]


def parse_iso_utc(value: str | None) -> datetime | None:
    """Parse an ISO-8601 timestamp string into a UTC-aware datetime."""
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


def is_row_stale(row: sqlite3.Row, now: datetime | None = None) -> bool:
    """Return True if status is 'stale' or elapsed time exceeds stale_after_s."""
    if str(row["status"]) == "stale":
        return True
    stale_after_s = row["stale_after_s"]
    if stale_after_s is None:
        return False
    check_now = now or datetime.now(timezone.utc)
    ref_ts = parse_iso_utc(row["revalidated_at"] or row["updated_at"] or row["created_at"])
    if ref_ts is None:
        return False
    return (check_now - ref_ts).total_seconds() > float(stale_after_s)


def _compute_bm25f_scores(
    rows: list[sqlite3.Row],
    query_tokens: list[str],
    *,
    k1: float = BM25F_K1,
    b: float = BM25F_B,
    title_weight: float = TITLE_WEIGHT,
    content_weight: float = CONTENT_WEIGHT,
    tags_weight: float = TAGS_WEIGHT,
) -> dict[str, float]:
    """Compute pure-Python BM25F relevance scores across title, content, and tags."""
    if not rows or not query_tokens:
        return {}

    unique_q = list(dict.fromkeys(query_tokens))
    n_docs = len(rows)

    doc_fields: list[tuple[str, Counter[str], Counter[str], Counter[str], int, int, int]] = []
    total_title_len = 0
    total_content_len = 0
    total_tags_len = 0
    df: Counter[str] = Counter()

    for row in rows:
        entry_id = str(row["id"])
        t_toks = tokenize(str(row["title"]))
        c_toks = tokenize(str(row["content"]))
        tags_text = " ".join(parse_tags_json(row["tags_json"]))
        g_toks = tokenize(tags_text)

        t_cnt = Counter(t_toks)
        c_cnt = Counter(c_toks)
        g_cnt = Counter(g_toks)

        t_len = len(t_toks)
        c_len = len(c_toks)
        g_len = len(g_toks)

        total_title_len += t_len
        total_content_len += c_len
        total_tags_len += g_len

        present = set(t_cnt.keys()) | set(c_cnt.keys()) | set(g_cnt.keys())
        for tok in unique_q:
            if tok in present:
                df[tok] += 1

        doc_fields.append((entry_id, t_cnt, c_cnt, g_cnt, t_len, c_len, g_len))

    avg_title = max(1.0, total_title_len / n_docs)
    avg_content = max(1.0, total_content_len / n_docs)
    avg_tags = max(1.0, total_tags_len / n_docs)

    scores: dict[str, float] = {}
    for entry_id, t_cnt, c_cnt, g_cnt, t_len, c_len, g_len in doc_fields:
        doc_score = 0.0
        for tok in unique_q:
            doc_freq = df.get(tok, 0)
            if doc_freq == 0:
                continue
            tf_t = t_cnt.get(tok, 0)
            tf_c = c_cnt.get(tok, 0)
            tf_g = g_cnt.get(tok, 0)
            if tf_t == 0 and tf_c == 0 and tf_g == 0:
                continue

            norm_t = (1.0 - b) + b * (t_len / avg_title) if t_len > 0 else 1.0
            norm_c = (1.0 - b) + b * (c_len / avg_content) if c_len > 0 else 1.0
            norm_g = (1.0 - b) + b * (g_len / avg_tags) if g_len > 0 else 1.0

            weighted_tf = (
                (title_weight * (tf_t / norm_t))
                + (content_weight * (tf_c / norm_c))
                + (tags_weight * (tf_g / norm_g))
            )
            if weighted_tf <= 0.0:
                continue

            idf = math.log(1.0 + ((n_docs - doc_freq + 0.5) / (doc_freq + 0.5)))
            doc_score += idf * ((weighted_tf * (k1 + 1.0)) / (weighted_tf + k1))

        if doc_score > 0.0:
            scores[entry_id] = doc_score

    return scores


def _query_fts5_ranks(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    include_fixtures: bool = False,
    limit: int = 50,
) -> dict[str, tuple[int, float]]:
    """Query SQLite FTS5 safely with quoted tokens; returns {entry_id: (1-based rank, raw bm25)}."""
    fts_query = quote_fts5_query(query)
    if not fts_query:
        return {}

    sql = """
        SELECT
            m.id AS entry_id,
            bm25(memory_fts) AS fts_rank
        FROM memory_fts
        JOIN memory_entries m ON m.id = memory_fts.entry_id
        WHERE memory_fts MATCH ?
          AND m.status IN ('active', 'stale')
    """
    if not include_fixtures:
        sql += " AND m.is_fixture = 0 AND m.capability_class != 'fixture_driven'"
    params: list[Any] = [fts_query]
    if categories:
        cat_list = [str(c) for c in categories]
        placeholders = ", ".join("?" for _ in cat_list)
        sql += f" AND m.category IN ({placeholders})"
        params.extend(cat_list)

    sql += " ORDER BY fts_rank ASC LIMIT ?"
    params.append(max(20, int(limit)))

    rows = conn.execute(sql, params).fetchall()
    quarantined = get_quarantined_ids(conn, "memory_entries")
    ranks: dict[str, tuple[int, float]] = {}
    rank_idx = 0
    for row in rows:
        entry_id = str(row["entry_id"])
        if entry_id in quarantined:
            continue
        rank_idx += 1
        raw_bm25 = float(row["fts_rank"]) if row["fts_rank"] is not None else 0.0
        ranks[entry_id] = (rank_idx, raw_bm25)
    return ranks


def retrieve_memories(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    limit: int = 5,
    token_budget: int = 1200,
    include_stale: bool = True,
    include_fixtures: bool = False,
    rrf_k: int = RRF_K,
) -> list[MemorySearchHit]:
    """Search institutional memory using BM25F + SQLite FTS5 fused via RRF with staleness demotion."""
    if limit <= 0 or token_budget <= 0:
        return []
    query_tokens = tokenize(query)
    if not query_tokens:
        return []

    sql = """
        SELECT id, category, title, content, source_ref, tags_json,
               confidence, status, stale_after_s, revalidated_at,
               capability_class, is_fixture, created_at, updated_at
        FROM memory_entries
        WHERE status IN ('active', 'stale')
    """
    if not include_fixtures:
        sql += " AND is_fixture = 0 AND capability_class != 'fixture_driven'"
    params: list[Any] = []
    if categories:
        cat_list = [str(c) for c in categories]
        placeholders = ", ".join("?" for _ in cat_list)
        sql += f" AND category IN ({placeholders})"
        params.extend(cat_list)

    candidate_rows = conn.execute(sql, params).fetchall()
    if not candidate_rows:
        return []

    quarantined = get_quarantined_ids(conn, "memory_entries")
    now = datetime.now(timezone.utc)
    rows_by_id: dict[str, sqlite3.Row] = {}
    stale_by_id: dict[str, bool] = {}
    filtered_rows: list[sqlite3.Row] = []
    for row in candidate_rows:
        entry_id = str(row["id"])
        if entry_id in quarantined:
            continue
        stale_flag = is_row_stale(row, now)
        if not include_stale and stale_flag:
            continue
        rows_by_id[entry_id] = row
        stale_by_id[entry_id] = stale_flag
        filtered_rows.append(row)

    if not filtered_rows:
        return []

    bm25f_scores = _compute_bm25f_scores(filtered_rows, query_tokens)
    bm25f_sorted = sorted(
        bm25f_scores.items(),
        key=lambda item: (-item[1], str(rows_by_id[item[0]]["updated_at"]), item[0]),
    )
    bm25f_ranks = {entry_id: rank for rank, (entry_id, _) in enumerate(bm25f_sorted, start=1)}

    fts5_ranks = _query_fts5_ranks(
        conn,
        query,
        categories=categories,
        include_fixtures=include_fixtures,
        limit=max(len(filtered_rows), limit * 6),
    )

    matched_ids = set(bm25f_ranks.keys()) | (set(fts5_ranks.keys()) & set(rows_by_id.keys()))
    if not matched_ids:
        return []

    scored_hits: list[MemorySearchHit] = []
    for entry_id in matched_ids:
        row = rows_by_id[entry_id]
        is_stale = stale_by_id[entry_id]
        rrf_score = 0.0
        if entry_id in bm25f_ranks:
            rrf_score += 1.0 / (rrf_k + bm25f_ranks[entry_id])
        fts_raw: float | None = None
        if entry_id in fts5_ranks:
            fts_rank_pos, fts_raw = fts5_ranks[entry_id]
            rrf_score += 1.0 / (rrf_k + fts_rank_pos)

        confidence = float(row["confidence"])
        penalty = STALENESS_PENALTY if is_stale else 1.0
        final_score = rrf_score * confidence * penalty

        scored_hits.append(
            MemorySearchHit(
                id=entry_id,
                category=str(row["category"]),
                title=str(row["title"]),
                content=str(row["content"]),
                source_ref=str(row["source_ref"] or ""),
                tags=parse_tags_json(row["tags_json"]),
                confidence=confidence,
                status="stale" if is_stale else str(row["status"]),
                is_stale=is_stale,
                score=round(final_score, 8),
                bm25f_score=round(bm25f_scores.get(entry_id, 0.0), 6),
                fts5_rank=round(fts_raw, 6) if fts_raw is not None else None,
                rrf_score=round(rrf_score, 8),
                stale_after_s=int(row["stale_after_s"]) if row["stale_after_s"] is not None else None,
                revalidated_at=str(row["revalidated_at"]) if row["revalidated_at"] is not None else None,
                created_at=str(row["created_at"]),
                updated_at=str(row["updated_at"]),
                capability_class=str(row["capability_class"]),
                is_fixture=bool(int(row["is_fixture"])),
            )
        )

    scored_hits.sort(
        key=lambda h: (h.score, h.bm25f_score, h.updated_at, h.id),
        reverse=True,
    )

    selected: list[MemorySearchHit] = []
    used_tokens = 0
    for hit in scored_hits:
        if len(selected) >= limit:
            break
        est_tokens = max(1, (len(hit.title) + len(hit.content) + 3) // 4)
        if selected and used_tokens + est_tokens > token_budget:
            continue
        if not selected and est_tokens > token_budget:
            max_chars = max(32, token_budget * 4)
            hit = MemorySearchHit(
                id=hit.id,
                category=hit.category,
                title=hit.title,
                content=hit.content[:max_chars],
                source_ref=hit.source_ref,
                tags=hit.tags,
                confidence=hit.confidence,
                status=hit.status,
                is_stale=hit.is_stale,
                score=hit.score,
                bm25f_score=hit.bm25f_score,
                fts5_rank=hit.fts5_rank,
                rrf_score=hit.rrf_score,
                stale_after_s=hit.stale_after_s,
                revalidated_at=hit.revalidated_at,
                created_at=hit.created_at,
                updated_at=hit.updated_at,
                capability_class=hit.capability_class,
                is_fixture=hit.is_fixture,
            )
            est_tokens = max(1, (len(hit.title) + len(hit.content) + 3) // 4)
        selected.append(hit)
        used_tokens += est_tokens

    return selected


def pre_work_retriever(
    conn: sqlite3.Connection,
    query: str,
    *,
    categories: Sequence[str] | None = None,
    limit: int = 5,
    token_budget: int = 1200,
) -> list[dict[str, Any]]:
    """PreWorkRetriever hook adapter returning non-fixture BM25F + FTS5 + RRF hits."""
    hits = retrieve_memories(
        conn,
        query,
        categories=categories,
        limit=limit,
        token_budget=token_budget,
        include_stale=True,
        include_fixtures=False,
    )
    return [hit.to_pre_work_dict() for hit in hits]
