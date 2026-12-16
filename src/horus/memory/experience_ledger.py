# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Persistent Engineering Experience Ledger with Strict 3-Partition Anti-Leakage.

Partitions:
  1. `diagnostic_fixture`: Offline unit/diagnostic fixtures (never promoted to professional memory).
  2. `professional_experience`: Verified live engineering trajectories & failure-repair strategies.
  3. `sealed_evaluation`: Held-out benchmark runs (strictly barred from entering retrievable memory).
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any, Sequence

from horus.db import utc_now_iso
from horus.memory.retrieval import retrieve_memories
from horus.memory.service import add_memory

VALID_EXPERIENCE_PARTITIONS: tuple[str, ...] = (
    "diagnostic_fixture",
    "professional_experience",
    "sealed_evaluation",
)

EXPERIENCE_LEDGER_SQL = """
CREATE TABLE IF NOT EXISTS engineering_experience_trajectories (
    trajectory_id TEXT PRIMARY KEY,
    dataset_partition TEXT NOT NULL CHECK (dataset_partition IN ('diagnostic_fixture','professional_experience','sealed_evaluation')),
    task_id TEXT NOT NULL,
    task_class TEXT NOT NULL,
    language TEXT NOT NULL,
    engine_id TEXT NOT NULL,
    model TEXT NOT NULL,
    model_digest TEXT NOT NULL DEFAULT '',
    procedure_id TEXT NOT NULL DEFAULT '',
    failure_mechanisms_json TEXT NOT NULL DEFAULT '[]',
    repair_strategy TEXT NOT NULL DEFAULT '',
    applicable_context TEXT NOT NULL DEFAULT '',
    outcome TEXT NOT NULL,
    verified INTEGER NOT NULL CHECK (verified IN (0,1)),
    verification_receipt_id TEXT,
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    promoted_memory_id TEXT,
    created_at TEXT NOT NULL,
    CHECK ((dataset_partition = 'sealed_evaluation' AND promoted_memory_id IS NULL) OR dataset_partition != 'sealed_evaluation'),
    CHECK ((dataset_partition = 'diagnostic_fixture' AND promoted_memory_id IS NULL) OR dataset_partition != 'diagnostic_fixture')
);
"""


class BenchmarkLeakageBlockedError(ValueError):
    """Raised when a sealed evaluation task or retired benchmark attempts promotion into active memory."""


def ensure_experience_trajectory_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(EXPERIENCE_LEDGER_SQL)
    conn.commit()


def is_sealed_or_retired_benchmark_task(task_id: str) -> bool:
    tid = str(task_id or "").strip().lower()
    return (
        tid.startswith(("heldout-", "s9-", "s10-sealed-", "sealed-"))
        or "sealed" in tid
        or "heldout" in tid
    )


def record_verified_trajectory(
    conn: sqlite3.Connection,
    *,
    dataset_partition: str,
    task_id: str,
    task_class: str,
    language: str,
    engine_id: str,
    model: str,
    model_digest: str = "",
    procedure_id: str = "",
    failure_mechanisms: Sequence[str] = (),
    repair_strategy: str = "",
    applicable_context: str = "",
    outcome: str,
    verified: bool,
    verification_receipt_id: str | None = None,
    capability_class: str = "live_inference",
    is_fixture: bool = False,
    promote_to_memory: bool = True,
) -> dict[str, Any]:
    """Persist an engineering trajectory while enforcing strict partition & benchmark-leakage isolation."""
    ensure_experience_trajectory_tables(conn)
    part = str(dataset_partition).strip()
    if part not in VALID_EXPERIENCE_PARTITIONS:
        raise ValueError(f"Invalid dataset_partition {part!r}; expected {VALID_EXPERIENCE_PARTITIONS}")

    if part == "professional_experience" and is_sealed_or_retired_benchmark_task(task_id):
        raise BenchmarkLeakageBlockedError(
            f"Blocked benchmark leakage: sealed/held-out task {task_id!r} cannot enter 'professional_experience'"
        )
    if part == "professional_experience" and (is_fixture or capability_class == "fixture_driven"):
        raise ValueError("Fixture-driven trajectory cannot enter 'professional_experience' partition")

    promoted_mem_id: str | None = None
    if promote_to_memory and part == "professional_experience":
        if verified and str(verification_receipt_id or "").strip() and capability_class in {"live_inference", "deterministic_verification"}:
            cat = "successful_solutions" if outcome == "VERIFIED_SUCCESS" else "failed_approaches"
            entry = add_memory(
                conn,
                category=cat,
                title=f"[{task_class}/{language}] {repair_strategy[:72] or task_id}",
                content=(
                    f"Context: {applicable_context}\n"
                    f"Failure Mechanisms: {list(failure_mechanisms)}\n"
                    f"Verified Strategy: {repair_strategy}\n"
                    f"Provenance: engine={engine_id}, model={model}, receipt={verification_receipt_id}"
                ),
                source_ref=f"procedure:{procedure_id or task_id}:receipt:{verification_receipt_id}",
                tags=[task_class, language, engine_id, "s10_verified_experience"],
                confidence=0.95 if outcome == "VERIFIED_SUCCESS" else 0.75,
                capability_class=capability_class,
                is_fixture=False,
                actor_id=engine_id,
                role="engineer",
            )
            promoted_mem_id = entry.id
    elif promote_to_memory and part == "sealed_evaluation":
        raise BenchmarkLeakageBlockedError(
            f"Blocked promotion of sealed_evaluation trajectory {task_id!r} into institutional memory"
        )

    tr_id = f"traj_{uuid.uuid4().hex[:14]}"
    now = utc_now_iso()
    eff_fixture = bool(is_fixture or capability_class == "fixture_driven" or part == "diagnostic_fixture")
    eff_cap = "fixture_driven" if (is_fixture or capability_class == "fixture_driven") else capability_class

    conn.execute(
        """
        INSERT INTO engineering_experience_trajectories (
            trajectory_id, dataset_partition, task_id, task_class, language,
            engine_id, model, model_digest, procedure_id, failure_mechanisms_json,
            repair_strategy, applicable_context, outcome, verified,
            verification_receipt_id, capability_class, is_fixture,
            promoted_memory_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            tr_id,
            part,
            str(task_id),
            str(task_class),
            str(language),
            str(engine_id),
            str(model),
            str(model_digest),
            str(procedure_id),
            json.dumps(list(failure_mechanisms), sort_keys=True),
            str(repair_strategy),
            str(applicable_context),
            str(outcome),
            1 if verified else 0,
            str(verification_receipt_id) if verification_receipt_id else None,
            eff_cap,
            1 if eff_fixture else 0,
            promoted_mem_id,
            now,
        ),
    )
    conn.commit()
    return {
        "trajectory_id": tr_id,
        "dataset_partition": part,
        "task_id": str(task_id),
        "verified": bool(verified),
        "promoted_memory_id": promoted_mem_id,
        "created_at": now,
    }


def retrieve_verified_experience(
    conn: sqlite3.Connection,
    query: str,
    *,
    task_class: str = "",
    language: str = "python",
    limit: int = 4,
) -> list[dict[str, Any]]:
    """Retrieve applicable `professional_experience` trajectories & memories, strictly excluding fixtures and sealed benchmarks."""
    ensure_experience_trajectory_tables(conn)
    results: list[dict[str, Any]] = []

    rows = conn.execute(
        """
        SELECT trajectory_id, task_id, task_class, language, engine_id, model,
               failure_mechanisms_json, repair_strategy, applicable_context,
               outcome, verification_receipt_id, created_at
        FROM engineering_experience_trajectories
        WHERE dataset_partition = 'professional_experience'
          AND is_fixture = 0
          AND verified = 1
          AND (? = '' OR task_class = ?)
          AND (? = '' OR language = ?)
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (task_class, task_class, language, language, max(1, limit)),
    ).fetchall()
    for r in rows:
        if is_sealed_or_retired_benchmark_task(str(r["task_id"])):
            continue
        results.append(
            {
                "source": "trajectory_ledger",
                "id": str(r["trajectory_id"]),
                "task_class": str(r["task_class"]),
                "language": str(r["language"]),
                "failure_mechanisms": json.loads(str(r["failure_mechanisms_json"] or "[]")),
                "repair_strategy": str(r["repair_strategy"]),
                "applicable_context": str(r["applicable_context"]),
                "outcome": str(r["outcome"]),
                "verification_receipt_id": r["verification_receipt_id"],
            }
        )

    if len(results) < limit and query.strip():
        hits = retrieve_memories(
            conn,
            f"{task_class} {language} {query}".strip(),
            limit=limit - len(results),
            token_budget=800,
            include_stale=False,
            include_fixtures=False,
        )
        for h in hits:
            if "sealed" in (h.source_ref or "").lower():
                continue
            results.append(
                {
                    "source": "institutional_memory",
                    "id": h.id,
                    "category": h.category,
                    "title": h.title,
                    "content": h.content[:300],
                }
            )
    return results[:limit]
