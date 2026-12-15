# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Manifest-driven THOTH curriculum compiler with Skill2Env anti-leakage verification."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from horus.assimilated.harbor_verifier import TaskDirectory
from horus.assimilated.skill2env_bundle import (
    PostCheckError,
    TaskPostChecker,
    load_skill_bundle,
)
from horus.config import get_horus_home
from horus.db import utc_now_iso
from horus.security import SafePathGuard
from horus.thoth.models import (
    Course,
    Examination,
    Knowledge,
    Laboratory,
    Lesson,
    Skill,
)

_FROM_IMPORT_RE = re.compile(r"^\s*from\s+([A-Za-z_][A-Za-z0-9_]*)\s+import\b", re.MULTILINE)
_IMPORT_RE = re.compile(r"^\s*import\s+([A-Za-z_][A-Za-z0-9_]*)\b", re.MULTILINE)
_DEF_TEST_RE = re.compile(r"^\s*def\s+(test_[A-Za-z0-9_]+)\s*\(", re.MULTILINE)


def infer_lab_module_name(
    lab_slug: str,
    test_suite_code: str = "",
    held_out_test_code: str = "",
    manifest_json: str = "",
) -> str:
    """Resolve the Python module name imported by a laboratory's test suites."""
    if manifest_json:
        try:
            manifest = json.loads(manifest_json)
            for item in manifest.get("laboratories", []):
                if item.get("slug") == lab_slug and item.get("module_name"):
                    return str(item["module_name"]).strip()
        except (json.JSONDecodeError, TypeError, AttributeError):
            pass

    for code in (test_suite_code, held_out_test_code):
        for match in _FROM_IMPORT_RE.finditer(code or ""):
            mod = match.group(1)
            if mod not in {"unittest", "typing", "collections", "math", "string", "re"}:
                return mod
        for match in _IMPORT_RE.finditer(code or ""):
            mod = match.group(1)
            if mod not in {"unittest", "typing", "collections", "math", "string", "re"}:
                return mod

    cleaned = lab_slug.strip()
    if cleaned.startswith("lab-"):
        cleaned = cleaned[4:]
    return re.sub(r"[^A-Za-z0-9_]", "_", cleaned.replace("-", "_"))


def _extract_forbidden_leak_tokens(
    *,
    instruction_md: str,
    starter_code: str,
    public_test_code: str,
    held_out_test_code: str,
    reference_solution: str,
) -> list[str]:
    """Identify held-out test names and reference-solution tokens that must never appear in lab dir."""
    del starter_code
    tokens: list[str] = []
    public_tests = set(_DEF_TEST_RE.findall(public_test_code or ""))

    for test_name in _DEF_TEST_RE.findall(held_out_test_code or ""):
        if (
            test_name not in public_tests
            and test_name not in (instruction_md or "")
            and test_name not in (public_test_code or "")
        ):
            tokens.append(test_name)

    for raw_line in (reference_solution or "").splitlines():
        stripped = raw_line.strip()
        if (
            len(stripped) >= 12
            and not stripped.startswith(("def ", "#"))
            and stripped not in (instruction_md or "")
        ):
            tokens.append(stripped)

    return list(dict.fromkeys(tokens))


def default_bundles_root() -> Path:
    """Return default directory under HORUS_HOME where compiled student lab bundles live."""
    return (get_horus_home() / "thoth_bundles").resolve()


def upsert_manifest(conn: sqlite3.Connection, manifest: dict[str, Any]) -> dict[str, Any]:
    """Persist Knowledge, Skills, Course, Lessons, Laboratories, and Examinations from manifest."""
    if "course" not in manifest or not isinstance(manifest["course"], dict):
        raise ValueError("Manifest must contain a 'course' object")

    ts = utc_now_iso()
    knowledge_ids: dict[str, str] = {}
    skill_ids: dict[str, str] = {}
    lesson_ids: dict[str, str] = {}
    lab_ids: dict[str, str] = {}

    for k_item in manifest.get("knowledge", []):
        slug = str(k_item["slug"]).strip()
        existing = conn.execute("SELECT id FROM thoth_knowledge WHERE slug = ?", (slug,)).fetchone()
        kid = str(existing["id"]) if existing else f"know_{uuid.uuid4().hex[:12]}"
        if existing:
            conn.execute(
                "UPDATE thoth_knowledge SET title = ?, domain = ?, content = ? WHERE id = ?",
                (k_item["title"], k_item.get("domain", "general"), k_item["content"], kid),
            )
        else:
            conn.execute(
                """
                INSERT INTO thoth_knowledge (id, slug, title, domain, content, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (kid, slug, k_item["title"], k_item.get("domain", "general"), k_item["content"], ts),
            )
        knowledge_ids[slug] = kid

    for s_item in manifest.get("skills", []):
        slug = str(s_item["slug"]).strip()
        k_slug = str(s_item["knowledge_slug"]).strip()
        if k_slug not in knowledge_ids:
            row = conn.execute("SELECT id FROM thoth_knowledge WHERE slug = ?", (k_slug,)).fetchone()
            if row is None:
                raise ValueError(f"Skill {slug!r} references unknown knowledge_slug {k_slug!r}")
            knowledge_ids[k_slug] = str(row["id"])
        kid = knowledge_ids[k_slug]

        existing = conn.execute("SELECT id FROM thoth_skills WHERE slug = ?", (slug,)).fetchone()
        sid = str(existing["id"]) if existing else f"skill_{uuid.uuid4().hex[:12]}"
        if existing:
            conn.execute(
                """
                UPDATE thoth_skills
                SET name = ?, knowledge_id = ?, level = ?, description = ?
                WHERE id = ?
                """,
                (s_item["name"], kid, s_item.get("level", "foundations"), s_item["description"], sid),
            )
        else:
            conn.execute(
                """
                INSERT INTO thoth_skills (id, slug, name, knowledge_id, level, description)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (sid, slug, s_item["name"], kid, s_item.get("level", "foundations"), s_item["description"]),
            )
        skill_ids[slug] = sid

    c_item = manifest["course"]
    c_slug = str(c_item["slug"]).strip()
    manifest_str = json.dumps(manifest, sort_keys=True)
    existing_course = conn.execute("SELECT id FROM thoth_courses WHERE slug = ?", (c_slug,)).fetchone()
    course_id = str(existing_course["id"]) if existing_course else f"course_{uuid.uuid4().hex[:12]}"
    if existing_course:
        conn.execute(
            """
            UPDATE thoth_courses
            SET title = ?, description = ?, manifest_json = ?
            WHERE id = ?
            """,
            (c_item["title"], c_item.get("description", ""), manifest_str, course_id),
        )
    else:
        conn.execute(
            """
            INSERT INTO thoth_courses (id, slug, title, description, compiled_digest, manifest_json, created_at)
            VALUES (?, ?, ?, ?, '', ?, ?)
            """,
            (course_id, c_slug, c_item["title"], c_item.get("description", ""), manifest_str, ts),
        )

    for idx, l_item in enumerate(manifest.get("lessons", []), start=1):
        l_slug = str(l_item["slug"]).strip()
        s_slug = str(l_item["skill_slug"]).strip()
        if s_slug not in skill_ids:
            row = conn.execute("SELECT id FROM thoth_skills WHERE slug = ?", (s_slug,)).fetchone()
            if row is None:
                raise ValueError(f"Lesson {l_slug!r} references unknown skill_slug {s_slug!r}")
            skill_ids[s_slug] = str(row["id"])
        sid = skill_ids[s_slug]
        order_index = int(l_item.get("order_index", idx))

        existing_lesson = conn.execute(
            "SELECT id FROM thoth_lessons WHERE course_id = ? AND slug = ?",
            (course_id, l_slug),
        ).fetchone()
        lid = str(existing_lesson["id"]) if existing_lesson else f"lesson_{uuid.uuid4().hex[:12]}"
        if existing_lesson:
            conn.execute(
                """
                UPDATE thoth_lessons
                SET title = ?, order_index = ?, skill_id = ?, content = ?
                WHERE id = ?
                """,
                (l_item["title"], order_index, sid, l_item["content"], lid),
            )
        else:
            conn.execute(
                """
                INSERT INTO thoth_lessons (id, course_id, slug, title, order_index, skill_id, content)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (lid, course_id, l_slug, l_item["title"], order_index, sid, l_item["content"]),
            )
        lesson_ids[l_slug] = lid

    for lab_item in manifest.get("laboratories", []):
        lab_slug = str(lab_item["slug"]).strip()
        l_slug = str(lab_item["lesson_slug"]).strip()
        if l_slug not in lesson_ids:
            row = conn.execute(
                "SELECT id FROM thoth_lessons WHERE course_id = ? AND slug = ?",
                (course_id, l_slug),
            ).fetchone()
            if row is None:
                raise ValueError(f"Laboratory {lab_slug!r} references unknown lesson_slug {l_slug!r}")
            lesson_ids[l_slug] = str(row["id"])
        lid = lesson_ids[l_slug]

        existing_lab = conn.execute("SELECT id FROM thoth_laboratories WHERE slug = ?", (lab_slug,)).fetchone()
        lab_id = str(existing_lab["id"]) if existing_lab else f"lab_{uuid.uuid4().hex[:12]}"
        if existing_lab:
            conn.execute(
                """
                UPDATE thoth_laboratories
                SET course_id = ?, lesson_id = ?, title = ?, instruction_md = ?,
                    starter_code = ?, test_suite_code = ?, held_out_test_code = ?,
                    reference_solution = ?
                WHERE id = ?
                """,
                (
                    course_id,
                    lid,
                    lab_item["title"],
                    lab_item["instruction_md"],
                    lab_item["starter_code"],
                    lab_item["test_suite_code"],
                    lab_item["held_out_test_code"],
                    lab_item["reference_solution"],
                    lab_id,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO thoth_laboratories (
                    id, course_id, lesson_id, slug, title, instruction_md,
                    starter_code, test_suite_code, held_out_test_code,
                    reference_solution, bundle_dir, bundle_digest
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', '')
                """,
                (
                    lab_id,
                    course_id,
                    lid,
                    lab_slug,
                    lab_item["title"],
                    lab_item["instruction_md"],
                    lab_item["starter_code"],
                    lab_item["test_suite_code"],
                    lab_item["held_out_test_code"],
                    lab_item["reference_solution"],
                ),
            )
        lab_ids[lab_slug] = lab_id

    for ex_item in manifest.get("examinations", []):
        ex_slug = str(ex_item["slug"]).strip()
        target_lab_ids: list[str] = []
        for target_slug in ex_item.get("lab_slugs", []):
            if target_slug in lab_ids:
                target_lab_ids.append(lab_ids[target_slug])
            else:
                row = conn.execute(
                    "SELECT id FROM thoth_laboratories WHERE slug = ?",
                    (target_slug,),
                ).fetchone()
                if row is None:
                    raise ValueError(f"Examination {ex_slug!r} references unknown lab {target_slug!r}")
                target_lab_ids.append(str(row["id"]))

        pass_threshold = float(ex_item.get("pass_threshold", 0.8))
        if pass_threshold < 0.0 or pass_threshold > 1.0:
            raise ValueError(f"Examination pass_threshold must be in [0.0, 1.0], got {pass_threshold}")

        existing_exam = conn.execute("SELECT id FROM thoth_examinations WHERE slug = ?", (ex_slug,)).fetchone()
        ex_id = str(existing_exam["id"]) if existing_exam else f"exam_{uuid.uuid4().hex[:12]}"
        labs_json = json.dumps(target_lab_ids)
        if existing_exam:
            conn.execute(
                """
                UPDATE thoth_examinations
                SET course_id = ?, title = ?, pass_threshold = ?, held_out_lab_ids_json = ?
                WHERE id = ?
                """,
                (course_id, ex_item["title"], pass_threshold, labs_json, ex_id),
            )
        else:
            conn.execute(
                """
                INSERT INTO thoth_examinations (id, course_id, slug, title, pass_threshold, held_out_lab_ids_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (ex_id, course_id, ex_slug, ex_item["title"], pass_threshold, labs_json),
            )

    conn.commit()
    return {
        "course_id": course_id,
        "course_slug": c_slug,
        "knowledge_count": len(knowledge_ids),
        "skill_count": len(skill_ids),
        "lesson_count": len(lesson_ids),
        "laboratory_count": len(lab_ids),
        "examination_count": len(manifest.get("examinations", [])),
    }


def compile_course_bundles(
    conn: sqlite3.Connection,
    course_slug: str,
    *,
    bundle_root: Path | str | None = None,
) -> dict[str, Any]:
    """Compile all laboratories for a course into anti-leakage Harbor/Skill2Env lab directories."""
    course_row = conn.execute(
        "SELECT id, slug, title, manifest_json FROM thoth_courses WHERE slug = ?",
        (course_slug,),
    ).fetchone()
    if course_row is None:
        raise ValueError(f"Unknown THOTH course slug: {course_slug!r}")

    course_id = str(course_row["id"])
    manifest_json = str(course_row["manifest_json"] or "")
    lab_rows = conn.execute(
        """
        SELECT l.id, l.slug, l.title, l.instruction_md, l.starter_code,
               l.test_suite_code, l.held_out_test_code, l.reference_solution,
               s.slug AS skill_slug, s.description AS skill_description
        FROM thoth_laboratories l
        JOIN thoth_lessons ls ON ls.id = l.lesson_id
        JOIN thoth_skills s ON s.id = ls.skill_id
        WHERE l.course_id = ?
        ORDER BY ls.order_index ASC, l.slug ASC
        """,
        (course_id,),
    ).fetchall()
    if not lab_rows:
        raise ValueError(f"Course {course_slug!r} has no laboratories to compile")

    root = Path(bundle_root).expanduser().resolve() if bundle_root else default_bundles_root()
    root.mkdir(parents=True, exist_ok=True)
    guard = SafePathGuard(root)
    checker = TaskPostChecker()

    compiled_labs: list[dict[str, Any]] = []
    course_hasher = hashlib.sha256()
    course_hasher.update(course_slug.encode("utf-8"))

    for row in lab_rows:
        lab_slug = str(row["slug"])
        module_name = infer_lab_module_name(
            lab_slug,
            str(row["test_suite_code"]),
            str(row["held_out_test_code"]),
            manifest_json,
        )
        lab_dir = guard.resolve_safe(f"{course_slug}/{lab_slug}", allow_nonexistent=True)
        if lab_dir.exists():
            shutil.rmtree(lab_dir)
        lab_dir.mkdir(parents=True, exist_ok=True)

        td = TaskDirectory(lab_dir)
        td.tests_dir.mkdir(parents=True, exist_ok=True)

        # Write strictly student-safe materials (NEVER held_out_test_code or reference_solution).
        td.instruction_path.write_text(str(row["instruction_md"]), encoding="utf-8")
        (lab_dir / "SKILL.md").write_text(
            "---\n"
            f"name: {row['skill_slug']}\n"
            f"description: {row['skill_description']}\n"
            "license: MIT\n"
            "---\n\n"
            f"# {row['title']}\n",
            encoding="utf-8",
        )
        (lab_dir / f"{module_name}.py").write_text(str(row["starter_code"]), encoding="utf-8")
        (td.tests_dir / f"test_{module_name}.py").write_text(
            str(row["test_suite_code"]), encoding="utf-8"
        )
        td.test_script_path.write_text(
            f"#!/bin/sh\nset -e\npython3 -m unittest discover -s tests\n",
            encoding="utf-8",
        )

        forbidden_tokens = _extract_forbidden_leak_tokens(
            instruction_md=str(row["instruction_md"]),
            starter_code=str(row["starter_code"]),
            public_test_code=str(row["test_suite_code"]),
            held_out_test_code=str(row["held_out_test_code"]),
            reference_solution=str(row["reference_solution"]),
        )
        post_report = checker.check_agent_lab_dir(
            lab_dir,
            forbidden_substrings=forbidden_tokens,
        )
        if not post_report.ok:
            raise PostCheckError(post_report.errors)

        bundle = load_skill_bundle(lab_dir)
        conn.execute(
            "UPDATE thoth_laboratories SET bundle_dir = ?, bundle_digest = ? WHERE id = ?",
            (str(lab_dir), bundle.digest, row["id"]),
        )
        course_hasher.update(b"\0")
        course_hasher.update(lab_slug.encode("utf-8"))
        course_hasher.update(b":")
        course_hasher.update(bundle.digest.encode("utf-8"))

        compiled_labs.append(
            {
                "lab_id": str(row["id"]),
                "lab_slug": lab_slug,
                "module_name": module_name,
                "bundle_dir": str(lab_dir),
                "bundle_digest": bundle.digest,
                "file_count": len(bundle.files),
                "anti_leakage_ok": post_report.ok,
            }
        )

    course_digest = course_hasher.hexdigest()
    conn.execute(
        "UPDATE thoth_courses SET compiled_digest = ? WHERE id = ?",
        (course_digest, course_id),
    )
    conn.commit()

    return {
        "course_id": course_id,
        "course_slug": course_slug,
        "compiled_digest": course_digest,
        "laboratories": compiled_labs,
    }


def row_to_knowledge(row: sqlite3.Row) -> Knowledge:
    return Knowledge(
        id=str(row["id"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        domain=str(row["domain"]),
        content=str(row["content"]),
        created_at=str(row["created_at"]),
    )


def row_to_skill(row: sqlite3.Row) -> Skill:
    return Skill(
        id=str(row["id"]),
        slug=str(row["slug"]),
        name=str(row["name"]),
        knowledge_id=str(row["knowledge_id"]),
        level=str(row["level"]),
        description=str(row["description"]),
    )


def row_to_lesson(row: sqlite3.Row) -> Lesson:
    return Lesson(
        id=str(row["id"]),
        course_id=str(row["course_id"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        order_index=int(row["order_index"]),
        skill_id=str(row["skill_id"]),
        content=str(row["content"]),
    )


def row_to_course(row: sqlite3.Row) -> Course:
    return Course(
        id=str(row["id"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        description=str(row["description"]),
        compiled_digest=str(row["compiled_digest"]),
        manifest_json=str(row["manifest_json"]),
        created_at=str(row["created_at"]),
    )


def row_to_laboratory(row: sqlite3.Row) -> Laboratory:
    return Laboratory(
        id=str(row["id"]),
        course_id=str(row["course_id"]),
        lesson_id=str(row["lesson_id"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        instruction_md=str(row["instruction_md"]),
        starter_code=str(row["starter_code"]),
        test_suite_code=str(row["test_suite_code"]),
        held_out_test_code=str(row["held_out_test_code"]),
        reference_solution=str(row["reference_solution"]),
        bundle_dir=str(row["bundle_dir"]),
        bundle_digest=str(row["bundle_digest"]),
    )


def row_to_examination(row: sqlite3.Row) -> Examination:
    return Examination(
        id=str(row["id"]),
        course_id=str(row["course_id"]),
        slug=str(row["slug"]),
        title=str(row["title"]),
        pass_threshold=float(row["pass_threshold"]),
        held_out_lab_ids_json=str(row["held_out_lab_ids_json"]),
    )
