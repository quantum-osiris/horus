# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Qualified engineering-experience store and retrieval on top of HORUS institutional memory.

Lessons are stored as structured `memory_entries` (category `failed_approaches` for the
failure mode, with the corrected principle embedded) under schema `horus.engineering-lesson.v1`.
Retrieval is retrieval-only: it never claims model training or weight-level learning; it returns
verified lesson records that a caller may inject as context.

Fail-closed rules:
- Lessons without a valid evidence digest or a reproducible validation spec are rejected at store time.
- Retrieval rejects stale, deleted, fixture, or unverified entries and entries whose applicable
  constraints are incompatible with the current task constraints.
- Held-out examination material (test names, expected outputs, exam-specific solutions) must never
  be placed in a lesson; `store_lesson` refuses content containing held-out markers.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from typing import Any, Sequence

from horus.memory.models import MemoryEntry
from horus.memory.service import add_memory, search_memory

LESSON_SCHEMA = "horus.engineering-lesson.v1"

LESSON_CATEGORY = "failed_approaches"

LESSON_FIELDS: tuple[str, ...] = (
    "schema",
    "lesson_id",
    "source_provenance",
    "task_family",
    "failure_signature",
    "corrected_engineering_principle",
    "reproducible_validation",
    "applicable_constraints",
    "evidence_digest",
)

VALIDATION_KINDS: tuple[str, ...] = ("pytest_nodeids",)

# Capability classes allowed for a *qualified* lesson. Unverified/fixture lessons are never
# returned by retrieve_qualified_experience.
QUALIFIED_CAPABILITY_CLASSES: tuple[str, ...] = ("deterministic_verification", "live_inference")

_HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
_IDENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")

# Markers that must never appear in lesson content (held-out examination material).
_HELD_OUT_MARKERS: tuple[str, ...] = ("held_out_test", "held-out test", "test_heldout", "expected output of the held-out")

RETRIEVAL_CATEGORIES: tuple[str, ...] = (
    "failed_approaches",
    "engineering_decisions",
    "successful_solutions",
    "professional_experience",
)


def _sha256_text(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def failure_signature(normalized_signature_text: str) -> str:
    """Deterministic failure-signature digest (SHA-256 of whitespace-normalized text)."""
    norm = " ".join((normalized_signature_text or "").split())
    if not norm:
        raise ValueError("failure signature text must be non-empty")
    return _sha256_text(norm)


def _validate_digest(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _HEX64_RE.match(value):
        raise ValueError(f"lesson field {field!r} must be a lowercase 64-char SHA-256 hex digest")
    return value


def validate_lesson(lesson: dict[str, Any]) -> dict[str, Any]:
    """Validate the lesson schema fail-closed; returns the lesson unchanged when valid."""
    if not isinstance(lesson, dict):
        raise ValueError("lesson must be an object")
    missing = [f for f in LESSON_FIELDS if f not in lesson]
    unknown = [k for k in lesson if k not in LESSON_FIELDS]
    if missing:
        raise ValueError(f"lesson missing required fields: {missing}")
    if unknown:
        raise ValueError(f"lesson has unknown fields: {unknown}")
    if lesson["schema"] != LESSON_SCHEMA:
        raise ValueError(f"lesson schema must be {LESSON_SCHEMA!r}")
    if not isinstance(lesson["lesson_id"], str) or not _IDENT_RE.match(lesson["lesson_id"]):
        raise ValueError("lesson_id must be a valid identifier")
    prov = lesson["source_provenance"]
    if not isinstance(prov, dict) or not isinstance(prov.get("ref"), str) or not prov["ref"].strip():
        raise ValueError("source_provenance must be an object with a non-empty 'ref'")
    for key in ("attempt_id", "receipt_ids", "repo_head", "evidence_path"):
        if key not in prov:
            raise ValueError(f"source_provenance missing {key!r}")
    if not isinstance(prov["receipt_ids"], list):
        raise ValueError("source_provenance.receipt_ids must be a list")
    if not isinstance(lesson["task_family"], str) or not _IDENT_RE.match(lesson["task_family"]):
        raise ValueError("task_family must be a valid identifier")
    _validate_digest(lesson["failure_signature"], "failure_signature")
    principle = lesson["corrected_engineering_principle"]
    if not isinstance(principle, str) or not principle.strip():
        raise ValueError("corrected_engineering_principle must be non-empty text")
    validation = lesson["reproducible_validation"]
    if not isinstance(validation, dict) or validation.get("kind") not in VALIDATION_KINDS:
        raise ValueError(f"reproducible_validation.kind must be one of {VALIDATION_KINDS}")
    if validation["kind"] == "pytest_nodeids":
        nodeids = validation.get("nodeids")
        if not isinstance(nodeids, list) or not nodeids or not all(isinstance(n, str) and n for n in nodeids):
            raise ValueError("reproducible_validation.nodeids must be a non-empty list of strings")
    constraints = lesson["applicable_constraints"]
    if not isinstance(constraints, list) or not all(isinstance(c, str) and c for c in constraints):
        raise ValueError("applicable_constraints must be a list of strings")
    _validate_digest(lesson["evidence_digest"], "evidence_digest")
    blob = json.dumps(lesson, sort_keys=True)
    for marker in _HELD_OUT_MARKERS:
        if marker.lower() in blob.lower():
            raise ValueError(f"lesson content contains held-out examination marker {marker!r}; refusing to store")
    return lesson


def store_lesson(
    conn: sqlite3.Connection,
    lesson: dict[str, Any],
    *,
    confidence: float = 0.9,
    capability_class: str = "deterministic_verification",
    actor_id: str = "operator",
) -> MemoryEntry:
    """Validate and persist a lesson as a structured memory entry. Fail-closed."""
    lesson = validate_lesson(dict(lesson))
    cap = (capability_class or "").strip()
    if cap not in QUALIFIED_CAPABILITY_CLASSES:
        raise ValueError(
            f"lessons must be stored with a qualified capability_class (one of "
            f"{QUALIFIED_CAPABILITY_CLASSES}); got {cap!r} — unverified lessons are rejected"
        )
    content = json.dumps(lesson, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    tags = [
        "engineering-lesson",
        lesson["task_family"],
        "sig-" + lesson["failure_signature"][:16],
        lesson["lesson_id"],
    ]
    for c in lesson["applicable_constraints"]:
        tag = "constraint:" + c
        if tag not in tags:
            tags.append(tag)
    return add_memory(
        conn,
        category=LESSON_CATEGORY,
        title=f"[lesson:{lesson['task_family']}] {lesson['corrected_engineering_principle'][:80]}",
        content=content,
        source_ref=lesson["source_provenance"]["ref"],
        tags=tags,
        confidence=confidence,
        status="active",
        capability_class=cap,
        is_fixture=False,
        actor_id=actor_id,
        role="user",
    )


def load_lesson_from_entry(entry: MemoryEntry) -> dict[str, Any] | None:
    """Parse a memory entry back into a lesson dict, or None if it is not a lesson."""
    if "engineering-lesson" not in (entry.tags or []):
        return None
    try:
        lesson = json.loads(entry.content)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(lesson, dict) or lesson.get("schema") != LESSON_SCHEMA:
        return None
    return lesson


def _constraints_compatible(lesson_constraints: Sequence[str], current_constraints: Sequence[str] | None) -> bool:
    """A lesson applies only if every 'requires:X' is satisfied and no 'forbids:Y' is violated."""
    current = set(current_constraints or [])
    for c in lesson_constraints:
        if c.startswith("requires:") and c[len("requires:"):] not in current:
            return False
        if c.startswith("forbids:") and c[len("forbids:"):] in current:
            return False
    return True


_TERM_STOPWORDS = frozenset(
    "with from that this must each into when then than have only every never always return returns "
    "implement function value values input given task python python3 module code file".split()
)


def _content_terms(text: str) -> set[str]:
    return {t for t in re.findall(r"[a-z][a-z0-9]{3,}", text.lower()) if t not in _TERM_STOPWORDS}


def _shared_terms(task_requirements: str, lesson: dict[str, Any]) -> set[str]:
    """Content words the task and the lesson's principle have in common."""
    return _content_terms(task_requirements) & _content_terms(lesson["corrected_engineering_principle"])


def retrieve_qualified_experience(
    conn: sqlite3.Connection,
    *,
    task_requirements: str,
    failure_signatures: Sequence[str] | None = None,
    competencies: Sequence[str] | None = None,
    methods: Sequence[str] | None = None,
    verification_requirements: Sequence[str] | None = None,
    constraints: Sequence[str] | None = None,
    limit: int = 5,
    min_confidence: float = 0.5,
    allowed_capability_classes: Sequence[str] = QUALIFIED_CAPABILITY_CLASSES,
    min_shared_terms: int = 0,
) -> list[dict[str, Any]]:
    """Retrieve qualified, applicable engineering experience relevant to the current task.

    Ranked search always returns its best hits, however poor. When injecting lessons into a
    prompt, pass the actual task text and `min_shared_terms=2`: a lesson is then kept only if it
    shares that many content words with the task or matches a requested failure signature, and
    returning nothing is a normal outcome.

    Rejects unverified, fixture, stale, or constraint-incompatible entries. This is context
    retrieval over verified records — it is NOT model training and changes no weights.
    """
    if not (task_requirements or "").strip():
        raise ValueError("task_requirements must be non-empty")
    query_parts = [task_requirements.strip()]
    for label, values in (
        ("failure signature", failure_signatures),
        ("competency", competencies),
        ("method", methods),
        ("verification", verification_requirements),
    ):
        for v in values or []:
            query_parts.append(f"{label} {v}")
    query = " | ".join(query_parts)

    hits = search_memory(
        conn,
        query,
        categories=list(RETRIEVAL_CATEGORIES),
        limit=max(limit * 3, limit),
        token_budget=4000,
        include_stale=False,   # stale lessons are rejected
        include_fixtures=False,  # fixture lessons are rejected
    )

    wanted_sigs = set(failure_signatures or [])
    out: list[dict[str, Any]] = []
    for hit in hits:
        if hit.status != "active" or hit.is_stale or hit.is_fixture:
            continue
        if hit.capability_class not in set(allowed_capability_classes):
            continue  # unverified experience is rejected
        if hit.confidence < min_confidence:
            continue
        lesson = load_lesson_from_entry(_entry_from_hit(hit))
        if lesson is None:
            continue
        if not _constraints_compatible(lesson["applicable_constraints"], constraints):
            continue  # incompatible experience is rejected
        matched = [s for s in wanted_sigs if s == lesson["failure_signature"]]
        shared = _shared_terms(task_requirements, lesson)
        if not matched and len(shared) < min_shared_terms:
            continue  # irrelevant experience is rejected
        out.append(
            {
                "entry_id": hit.id,
                "lesson_id": lesson["lesson_id"],
                "task_family": lesson["task_family"],
                "failure_signature": lesson["failure_signature"],
                "matched_failure_signatures": matched,
                "corrected_engineering_principle": lesson["corrected_engineering_principle"],
                "applicable_constraints": lesson["applicable_constraints"],
                "reproducible_validation": lesson["reproducible_validation"],
                "source_provenance": lesson["source_provenance"],
                "evidence_digest": lesson["evidence_digest"],
                "capability_class": hit.capability_class,
                "confidence": hit.confidence,
                "relevance_score": hit.score,
                "shared_terms": sorted(shared),
            }
        )
        if len(out) >= limit:
            break
    # Rank: signature matches first, then semantic score.
    out.sort(key=lambda r: (len(r["matched_failure_signatures"]), r["relevance_score"]), reverse=True)
    return out[:limit]


def _entry_from_hit(hit: Any) -> MemoryEntry:
    return MemoryEntry(
        id=hit.id,
        category=hit.category,
        title=hit.title,
        content=hit.content,
        source_ref=hit.source_ref,
        tags=list(hit.tags),
        confidence=hit.confidence,
        status=hit.status,
        stale_after_s=hit.stale_after_s,
        revalidated_at=hit.revalidated_at,
        created_at=hit.created_at,
        updated_at=hit.updated_at,
        is_stale=hit.is_stale,
        capability_class=hit.capability_class,
        is_fixture=hit.is_fixture,
    )


def render_experience_for_prompt(
    hits: Sequence[dict[str, Any]], *, max_chars: int = 4000, principles_only: bool = False
) -> str:
    """Render retrieved lessons as prompt context; "" when there are none and `principles_only`.

    `principles_only` omits signatures, digests and provenance. Those are for auditing the
    retrieval (they stay on the hits) and only cost context in a small model's prompt.

    Only principles, constraints, provenance refs, and validation pointers are rendered.
    Held-out examination material is never present in lessons by construction, and this
    renderer additionally refuses to emit any field named like held-out content.
    """
    if principles_only and not hits:
        return ""
    lines = ["# Verified engineering experience (retrieved, read-only context — not training)"]
    for h in hits:
        if principles_only:
            lines.append(f"- {h['corrected_engineering_principle']}")
            continue
        lines.append(f"- [{h['lesson_id']} | family={h['task_family']} | sig={h['failure_signature'][:12]}…]")
        lines.append(f"  Principle: {h['corrected_engineering_principle']}")
        if h["applicable_constraints"]:
            lines.append(f"  Constraints: {', '.join(h['applicable_constraints'])}")
        val = h["reproducible_validation"]
        if val.get("kind") == "pytest_nodeids":
            lines.append(f"  Validation: pytest {' '.join(val['nodeids'])}")
        lines.append(f"  Provenance: {h['source_provenance']['ref']} (evidence {h['evidence_digest'][:12]}…)")
    text = "\n".join(lines)
    if len(text) > max_chars:
        text = text[:max_chars] + "\n…[truncated]"
    for marker in _HELD_OUT_MARKERS:
        if marker.lower() in text.lower():
            raise ValueError("refusing to render held-out marker into prompt context")
    return text
