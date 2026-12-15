# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Built-in THOTH course catalog (`python-foundations`) and declarative manifest loader."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from horus.thoth.catalog_data.python_foundations import (
    EXERCISM_ATTRIBUTION,
    PYTHON_FOUNDATIONS_EXERCISES,
)
from horus.thoth.compiler import compile_course_bundles, upsert_manifest

PYTHON_FOUNDATIONS_COURSE_SLUG = "python-foundations"
PYTHON_FOUNDATIONS_EXAM_SLUG = "python-foundations-final"

_KNOWLEDGE_CATALOG: tuple[dict[str, str], ...] = (
    {
        "slug": "python-functions-and-strings",
        "title": "Python Functions, Parameters, and String Operations",
        "domain": "programming",
        "content": (
            "Covers default arguments, f-string interpolation, deterministic character translation "
            "tables (str.maketrans / str.translate), and pure-function interface contracts."
        ),
    },
    {
        "slug": "python-control-flow-and-logic",
        "title": "Boolean Predicates and Modular Arithmetic",
        "domain": "programming",
        "content": (
            "Covers divisibility rules, short-circuit boolean expressions, and boundary verification "
            "for Gregorian calendar logic."
        ),
    },
    {
        "slug": "python-collections-and-sets",
        "title": "Sets, Alphabet Coverage, and Frequency Counters",
        "domain": "programming",
        "content": (
            "Covers set uniqueness, case normalization, regular expression tokenization with contractions, "
            "and collections.Counter aggregation."
        ),
    },
    {
        "slug": "python-exceptions-and-sequences",
        "title": "Sequence Alignment and Explicit Exception Contracts",
        "domain": "programming",
        "content": (
            "Covers parallel sequence traversal with zip(), length invariant enforcement, and raising "
            "ValueError with exact contract messages."
        ),
    },
    {
        "slug": "python-algorithms-and-search",
        "title": "Divide-and-Conquer Search Algorithms",
        "domain": "programming",
        "content": (
            "Covers binary search midpoint indexing, loop termination invariants on sorted sequences, "
            "and ValueError signaling for missing elements."
        ),
    },
)


def python_foundations_manifest() -> dict[str, Any]:
    """Build the declarative curriculum manifest for the MIT Exercism Python Foundations course."""
    skills: list[dict[str, Any]] = []
    lessons: list[dict[str, Any]] = []
    laboratories: list[dict[str, Any]] = []
    lab_slugs: list[str] = []

    for idx, ex in enumerate(PYTHON_FOUNDATIONS_EXERCISES, start=1):
        skills.append(
            {
                "slug": ex.skill_slug,
                "name": ex.skill_name,
                "knowledge_slug": ex.knowledge_slug,
                "level": ex.level,
                "description": ex.summary,
            }
        )
        lesson_slug = f"lesson-{idx:02d}-{ex.slug}"
        lessons.append(
            {
                "slug": lesson_slug,
                "title": f"Lesson {idx}: {ex.title}",
                "order_index": idx,
                "skill_slug": ex.skill_slug,
                "content": (
                    f"{ex.summary}\n\n"
                    f"Source: Exercism Python (`{ex.slug}`, MIT License, "
                    f"commit `{EXERCISM_ATTRIBUTION['commit_sha']}`).\n\n"
                    f"{ex.instruction_md}"
                ),
            }
        )
        lab_slug = f"lab-{ex.slug}"
        lab_slugs.append(lab_slug)
        laboratories.append(
            {
                "slug": lab_slug,
                "lesson_slug": lesson_slug,
                "title": f"{ex.title} Laboratory",
                "module_name": ex.module_name,
                "instruction_md": ex.instruction_md,
                "starter_code": ex.starter_code,
                "test_suite_code": ex.public_test_code,
                "held_out_test_code": ex.held_out_test_code,
                "reference_solution": ex.reference_solution,
            }
        )

    return {
        "schema_version": "horus.thoth.manifest.v1",
        "attribution": dict(EXERCISM_ATTRIBUTION),
        "knowledge": list(_KNOWLEDGE_CATALOG),
        "skills": skills,
        "course": {
            "slug": PYTHON_FOUNDATIONS_COURSE_SLUG,
            "title": "Python Foundations (Exercism Practical Curriculum)",
            "description": (
                "Practical Python engineering curriculum compiled from 8 MIT-licensed Exercism "
                "exercises with isolated public labs and held-out functional examinations."
            ),
        },
        "lessons": lessons,
        "laboratories": laboratories,
        "examinations": [
            {
                "slug": PYTHON_FOUNDATIONS_EXAM_SLUG,
                "title": "Python Foundations Comprehensive Functional Exam",
                "pass_threshold": 0.85,
                "lab_slugs": lab_slugs,
            }
        ],
    }


def seed_python_foundations(
    conn: sqlite3.Connection,
    *,
    compile_bundles: bool = True,
    bundle_root: Path | str | None = None,
) -> dict[str, Any]:
    """Idempotently register (and optionally compile) the built-in python-foundations course."""
    manifest = python_foundations_manifest()
    summary = upsert_manifest(conn, manifest)
    if compile_bundles:
        compile_res = compile_course_bundles(
            conn,
            PYTHON_FOUNDATIONS_COURSE_SLUG,
            bundle_root=bundle_root,
        )
        summary["compiled_digest"] = compile_res["compiled_digest"]
        summary["laboratories"] = compile_res["laboratories"]
    return summary


def load_manifest_file(path: Path | str) -> dict[str, Any]:
    """Load and validate a JSON curriculum manifest file."""
    manifest_path = Path(path).expanduser().resolve()
    if not manifest_path.is_file():
        raise FileNotFoundError(f"Curriculum manifest file not found: {manifest_path}")
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Curriculum manifest root must be a JSON object")
    return data


def list_catalog(conn: sqlite3.Connection, *, ensure_builtin: bool = True) -> dict[str, Any]:
    """Return all registered THOTH courses, lessons, laboratories, and examinations."""
    if ensure_builtin:
        exists = conn.execute(
            "SELECT 1 FROM thoth_courses WHERE slug = ?",
            (PYTHON_FOUNDATIONS_COURSE_SLUG,),
        ).fetchone()
        if exists is None:
            seed_python_foundations(conn, compile_bundles=False)

    courses = [
        dict(row)
        for row in conn.execute(
            "SELECT id, slug, title, description, compiled_digest, created_at FROM thoth_courses ORDER BY created_at ASC, slug ASC"
        ).fetchall()
    ]
    for course in courses:
        cid = course["id"]
        course["lessons"] = [
            dict(r)
            for r in conn.execute(
                """
                SELECT ls.id, ls.slug, ls.title, ls.order_index, s.slug AS skill_slug, s.name AS skill_name
                FROM thoth_lessons ls
                JOIN thoth_skills s ON s.id = ls.skill_id
                WHERE ls.course_id = ?
                ORDER BY ls.order_index ASC
                """,
                (cid,),
            ).fetchall()
        ]
        course["laboratories"] = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, slug, title, lesson_id, bundle_dir, bundle_digest
                FROM thoth_laboratories
                WHERE course_id = ?
                ORDER BY slug ASC
                """,
                (cid,),
            ).fetchall()
        ]
        course["examinations"] = [
            dict(r)
            for r in conn.execute(
                """
                SELECT id, slug, title, pass_threshold, held_out_lab_ids_json
                FROM thoth_examinations
                WHERE course_id = ?
                ORDER BY slug ASC
                """,
                (cid,),
            ).fetchall()
        ]

    return {
        "builtin_attribution": dict(EXERCISM_ATTRIBUTION),
        "courses": courses,
    }
