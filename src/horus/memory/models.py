# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Dataclasses and domain validation for HORUS institutional memory and experience."""

from __future__ import annotations

import math
from dataclasses import dataclass, field

MEMORY_CATEGORIES: tuple[str, ...] = (
    "repository_architecture",
    "operator_objectives",
    "engineering_decisions",
    "successful_solutions",
    "failed_approaches",
    "scientific_knowledge",
    "educational_material",
    "professional_experience",
)

MEMORY_STATUSES: tuple[str, ...] = (
    "active",
    "stale",
    "superseded",
    "deleted",
)


def validate_memory_category(category: str) -> str:
    """Validate that category is one of the 8 canonical HORUS memory categories."""
    clean = (category or "").strip()
    if clean not in MEMORY_CATEGORIES:
        raise ValueError(
            f"Unsupported memory category {category!r}; must be one of {MEMORY_CATEGORIES}"
        )
    return clean


def validate_memory_status(status: str) -> str:
    """Validate that status is one of the allowed lifecycle states."""
    clean = (status or "").strip()
    if clean not in MEMORY_STATUSES:
        raise ValueError(
            f"Unsupported memory status {status!r}; must be one of {MEMORY_STATUSES}"
        )
    return clean


def validate_confidence(confidence: float) -> float:
    """Validate normalized confidence score in [0.0, 1.0]."""
    val = float(confidence)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"confidence must be finite and within [0.0, 1.0], got {confidence!r}")
    return val


@dataclass(frozen=True)
class MemoryEntry:
    """Persistent institutional memory entry stored in SQLite `memory_entries`."""

    id: str
    category: str
    title: str
    content: str
    source_ref: str = ""
    tags: list[str] = field(default_factory=list)
    confidence: float = 1.0
    status: str = "active"
    stale_after_s: int | None = None
    revalidated_at: str | None = None
    created_at: str = ""
    updated_at: str = ""
    is_stale: bool = False
    capability_class: str = "unverified"
    is_fixture: bool = False


@dataclass(frozen=True)
class MemorySearchHit:
    """Ranked institutional memory search hit fused via BM25F + FTS5 + RRF."""

    id: str
    category: str
    title: str
    content: str
    source_ref: str
    tags: list[str]
    confidence: float
    status: str
    is_stale: bool
    score: float
    bm25f_score: float
    fts5_rank: float | None
    rrf_score: float
    stale_after_s: int | None
    revalidated_at: str | None
    created_at: str
    updated_at: str
    capability_class: str = "unverified"
    is_fixture: bool = False

    def to_pre_work_dict(self) -> dict[str, object]:
        """Serialize into the dictionary contract expected by PreWorkRetriever callers."""
        return {
            "id": self.id,
            "category": self.category,
            "title": self.title,
            "content": self.content,
            "source_ref": self.source_ref,
            "tags": list(self.tags),
            "confidence": self.confidence,
            "status": self.status,
            "is_stale": self.is_stale,
            "score": self.score,
            "bm25f_score": self.bm25f_score,
            "fts5_rank": self.fts5_rank,
            "rrf_score": self.rrf_score,
            "stale_after_s": self.stale_after_s,
            "revalidated_at": self.revalidated_at,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "capability_class": self.capability_class,
            "is_fixture": self.is_fixture,
        }


@dataclass(frozen=True)
class ExperienceRecord:
    """Structured agent task outcome stored in `experience_records`."""

    id: str
    agent_id: str
    task_type: str
    context_summary: str
    action_summary: str
    outcome: str
    score: float
    capability_class: str
    lesson_learned: str
    promoted_memory_id: str | None = None
    created_at: str = ""
