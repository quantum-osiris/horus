# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for qualified engineering-experience store/retrieval (horus.memory.experience)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from horus.db import connect, init_db
from horus.memory.experience import (
    LESSON_SCHEMA,
    failure_signature,
    render_experience_for_prompt,
    retrieve_qualified_experience,
    store_lesson,
    validate_lesson,
)
from horus.memory.service import add_memory, update_memory


def _lesson(**overrides) -> dict:
    lesson = {
        "schema": LESSON_SCHEMA,
        "lesson_id": "lesson-x-1",
        "source_provenance": {
            "ref": "thoth exam attempt attempt_5455f9d8b96247 (/tmp/horus_qe01/thoth.db)",
            "attempt_id": "attempt_5455f9d8b96247",
            "receipt_ids": ["rcpt_742306a"],
            "repo_head": "d0345eece66cbfb0af8412d984c1cd663368d6f4",
            "evidence_path": "/tmp/horus_qe01/exam_attempt3.json",
        },
        "task_family": "qec-data-pipeline",
        "failure_signature": failure_signature("KeyError instead of ValueError on missing register"),
        "corrected_engineering_principle": "Fail closed: validate lookups and raise ValueError with an explicit contract message; never leak bare KeyError.",
        "reproducible_validation": {
            "kind": "pytest_nodeids",
            "nodeids": ["tests/test_engineering_lessons.py::test_lesson_fail_closed_lookup"],
        },
        "applicable_constraints": ["requires:python3", "forbids:post_hoc_endpoint_redefinition"],
        "evidence_digest": "a" * 64,
    }
    lesson.update(overrides)
    return lesson


def test_validate_lesson_rejects_bad_shapes() -> None:
    with pytest.raises(ValueError, match="missing required fields"):
        validate_lesson({"schema": LESSON_SCHEMA})
    bad = _lesson(evidence_digest="xyz")
    with pytest.raises(ValueError, match="evidence_digest"):
        validate_lesson(bad)
    bad2 = _lesson(corrected_engineering_principle="mentions the held-out test answers")
    with pytest.raises(ValueError, match="held-out"):
        validate_lesson(bad2)


def test_store_and_retrieve_roundtrip(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "exp.db"))
    try:
        entry = store_lesson(conn, _lesson())
        assert entry.category == "failed_approaches"
        hits = retrieve_qualified_experience(
            conn,
            task_requirements="implement register mapping by name with fail-closed validation",
            failure_signatures=[_lesson()["failure_signature"]],
            competencies=["qec-ingestion"],
            constraints=["python3"],
        )
        assert len(hits) == 1
        assert hits[0]["lesson_id"] == "lesson-x-1"
        assert hits[0]["matched_failure_signatures"] == [_lesson()["failure_signature"]]
        assert hits[0]["capability_class"] == "deterministic_verification"
    finally:
        conn.close()


def test_retrieval_rejects_unverified_fixture_stale_and_incompatible(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "exp.db"))
    try:
        good = store_lesson(conn, _lesson())
        # unverified capability class cannot even be stored as a qualified lesson
        with pytest.raises(ValueError, match="qualified capability_class"):
            store_lesson(conn, _lesson(lesson_id="lesson-bad-1"), capability_class="unverified")
        # fixture entry with lesson shape is rejected at retrieval
        fixture_entry = add_memory(
            conn,
            category="failed_approaches",
            title="fixture lesson",
            content=json.dumps(_lesson(lesson_id="lesson-fix-1"), sort_keys=True),
            tags=["engineering-lesson", "qec-data-pipeline", "sig-" + "b" * 16, "lesson-fix-1"],
            capability_class="fixture_driven",
            is_fixture=True,
        )
        # stale entry
        stale_entry = store_lesson(conn, _lesson(lesson_id="lesson-stale-1"))
        update_memory(conn, stale_entry.id, status="stale")
        # incompatible constraints (requires a constraint the task does not have)
        incompat = store_lesson(conn, _lesson(lesson_id="lesson-inc-1", applicable_constraints=["requires:quantum_backend"]))

        hits = retrieve_qualified_experience(
            conn,
            task_requirements="qec data pipeline register mapping validation",
            constraints=["python3"],
            limit=10,
        )
        ids = {h["lesson_id"] for h in hits}
        assert "lesson-x-1" in ids
        assert fixture_entry.id not in {h["entry_id"] for h in hits}
        assert "lesson-fix-1" not in ids
        assert "lesson-stale-1" not in ids  # stale rejected
        assert "lesson-inc-1" not in ids  # incompatible constraints rejected
    finally:
        conn.close()


def test_prompt_rendering_excludes_held_out_and_truncates(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "exp.db"))
    try:
        store_lesson(conn, _lesson())
        hits = retrieve_qualified_experience(
            conn, task_requirements="register mapping fail-closed", constraints=["python3"]
        )
        text = render_experience_for_prompt(hits, max_chars=4000)
        assert "Principle:" in text and "Validation: pytest" in text
        assert "held_out" not in text.lower()
        short = render_experience_for_prompt(hits, max_chars=200)
        assert short.endswith("…[truncated]")
    finally:
        conn.close()
