# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""THOTH progression service: courses, labs, exams, qualifications, degrees, experience."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from horus.config import retrieve_pre_work_context
from horus.db import record_inference_receipt, sha256_text, utc_now_iso
from horus.inference.base import InferenceRequest
from horus.inference.router import InferenceRouter
from horus.thoth.catalog import load_manifest_file
from horus.thoth.compiler import (
    compile_course_bundles,
    infer_lab_module_name,
    row_to_course,
    upsert_manifest,
)
from horus.thoth.grader import (
    extract_python_code,
    grade_examination,
    resolve_authoritative_provenance,
    verify_receipt_attestation,
)
from horus.thoth.models import (
    Course,
    Degree,
    ExamAttempt,
    LabRun,
    ProfessionalExperience,
    Qualification,
)
from horus.thoth.sandbox import DEFAULT_SANDBOX_TIMEOUT_S, run_in_sandbox

class FixtureCredentialBlockedError(ValueError):
    """Raised when non-model-authored (fixture/unverified) provenance attempts to earn a credential."""


def _is_credential_eligible(
    conn: sqlite3.Connection,
    attempt_row: sqlite3.Row,
) -> tuple[bool, str]:
    """Verify full attestation chain before issuing any verified_credential."""
    cap = str(attempt_row["capability_class"])
    is_fix = bool(int(attempt_row["is_fixture"]))
    if cap != "live_inference" or is_fix:
        return False, f"capability_class={cap!r}, is_fixture={is_fix}"
    rrow = conn.execute(
        """
        SELECT receipt_id, provider, model, capability_class, is_fixture,
               response_text, response_sha256, metadata_json
        FROM inference_receipts
        WHERE receipt_id = ?
        """,
        (str(attempt_row["receipt_id"]),),
    ).fetchone()
    if rrow is None:
        return False, "missing_inference_receipt"
    if str(rrow["provider"]) not in ("ollama", "litert_lm") or str(rrow["capability_class"]) != "live_inference" or int(rrow["is_fixture"]) != 0:
        return False, f"non_live_receipt_provider={rrow['provider']!r}"
    att_ok, reasons, _ = verify_receipt_attestation(rrow)
    if not att_ok:
        return False, f"unattested_receipt:{','.join(reasons)}"
    return True, "ok"


def create_course(
    conn: sqlite3.Connection,
    *,
    manifest: dict[str, Any] | None = None,
    manifest_path: Path | str | None = None,
    slug: str | None = None,
    title: str | None = None,
    description: str = "",
) -> Course:
    """Create or update a THOTH course from a declarative manifest or direct metadata."""
    if manifest_path is not None:
        manifest = load_manifest_file(manifest_path)

    if manifest is not None:
        summary = upsert_manifest(conn, manifest)
        row = conn.execute(
            "SELECT * FROM thoth_courses WHERE id = ?",
            (summary["course_id"],),
        ).fetchone()
        assert row is not None
        return row_to_course(row)

    if not slug or not title:
        raise ValueError("create_course requires either a manifest or both 'slug' and 'title'")

    clean_slug = slug.strip()
    skeleton_manifest = {
        "schema_version": "horus.thoth.manifest.v1",
        "knowledge": [],
        "skills": [],
        "course": {"slug": clean_slug, "title": title.strip(), "description": description},
        "lessons": [],
        "laboratories": [],
        "examinations": [],
    }
    upsert_manifest(conn, skeleton_manifest)
    row = conn.execute("SELECT * FROM thoth_courses WHERE slug = ?", (clean_slug,)).fetchone()
    assert row is not None
    return row_to_course(row)


def compile_course(
    conn: sqlite3.Connection,
    course_slug: str,
    *,
    bundle_root: Path | str | None = None,
) -> dict[str, Any]:
    """Compile a THOTH course into anti-leakage Harbor-compatible laboratory bundles."""
    return compile_course_bundles(conn, course_slug, bundle_root=bundle_root)


def run_lab(
    conn: sqlite3.Connection,
    lab_slug: str,
    *,
    subject_id: str,
    code: str | None = None,
    code_file: Path | str | None = None,
    provider: str | None = None,
    model: str | None = None,
    allow_gpu_contend: bool | None = None,
    inference_router: InferenceRouter | None = None,
    timeout_s: int = DEFAULT_SANDBOX_TIMEOUT_S,
    submission_is_fixture: bool = False,
) -> LabRun:
    """Execute a laboratory submission in the isolated sandbox and persist thoth_lab_runs.

    Operator-supplied ``code``/``code_file`` has no authorship receipt and is recorded as
    ``unverified`` (or ``fixture_driven`` when ``submission_is_fixture`` labels it a test fixture).
    """
    lab_row = conn.execute(
        """
        SELECT l.*, c.manifest_json
        FROM thoth_laboratories l
        JOIN thoth_courses c ON c.id = l.course_id
        WHERE l.slug = ?
        """,
        (lab_slug,),
    ).fetchone()
    if lab_row is None:
        raise ValueError(f"Unknown THOTH laboratory slug: {lab_slug!r}")

    pre_work_hits = retrieve_pre_work_context(
        conn,
        f"{lab_row['title']} {lab_slug} {str(lab_row['instruction_md'])[:240]}",
        limit=5,
    )
    pre_work_ids = [str(h["id"]) for h in pre_work_hits]

    module_name = infer_lab_module_name(
        lab_slug,
        str(lab_row["test_suite_code"]),
        str(lab_row["held_out_test_code"]),
        str(lab_row["manifest_json"] or ""),
    )

    if code_file is not None:
        code = Path(code_file).expanduser().resolve().read_text(encoding="utf-8")

    if code is not None:
        submission_code = code
        cap_class = "fixture_driven" if submission_is_fixture else "unverified"
        is_fixture = bool(submission_is_fixture)
        receipt_id = record_inference_receipt(
            conn,
            provider="fixture" if is_fixture else "deterministic",
            model="fixture-submission" if is_fixture else "operator-submission",
            capability_class=cap_class,
            is_fixture=is_fixture,
            request_payload={
                "kind": "thoth_lab_run",
                "lab_slug": lab_slug,
                "subject_id": subject_id,
                "submission_authorship": cap_class,
            },
            response_text=submission_code,
            latency_ms=0,
            metadata={"pre_work_memory_ids": pre_work_ids},
        )
    elif provider is not None:
        router = inference_router or InferenceRouter(conn, allow_gpu_contend=allow_gpu_contend)
        req = InferenceRequest(
            prompt=(
                f"Implement Python module `{module_name}.py` for laboratory `{lab_slug}`.\n\n"
                f"Instructions:\n{lab_row['instruction_md']}\n\n"
                f"Starter Code:\n{lab_row['starter_code']}\n\n"
                "Return ONLY the complete Python module code (no prose)."
            ),
            model=model,
            max_tokens=2048,
            metadata={
                "lab_slug": lab_slug,
                "subject_id": subject_id,
                "think": False,
                "fixture_key": lab_slug,
            },
        )
        resp = router.infer(req, provider=provider, with_memory=True)
        submission_code = extract_python_code(resp.text)
        receipt_id = resp.receipt_id
        cap_class, is_fixture, verified_rid = resolve_authoritative_provenance(
            conn,
            receipt_id=receipt_id,
            claimed_capability_class=resp.capability_class,
            claimed_is_fixture=resp.is_fixture,
        )
        assert verified_rid is not None
        receipt_id = verified_rid
    else:
        raise ValueError("run_lab requires one of: code, code_file, or provider")

    sbx = run_in_sandbox(
        submission_code,
        str(lab_row["test_suite_code"]),
        module_name=module_name,
        timeout_s=timeout_s,
    )

    run_id = f"labrun_{uuid.uuid4().hex[:14]}"
    created_at = utc_now_iso()
    meta_json = json.dumps(
        {
            "module_name": module_name,
            "score": sbx.score,
            "reward": sbx.reward,
            "reward_source": sbx.reward_source,
            "timed_out": sbx.timed_out,
            "ast_violations": sbx.ast_violations,
            "pre_work_memory_ids": pre_work_ids,
        },
        sort_keys=True,
    )

    conn.execute(
        """
        INSERT INTO thoth_lab_runs (
            id, lab_id, subject_id, submission_code, submission_sha256,
            passed, tests_passed, tests_total, stdout, stderr, duration_ms,
            capability_class, is_fixture, receipt_id, metadata_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            str(lab_row["id"]),
            subject_id,
            submission_code,
            sha256_text(submission_code),
            1 if sbx.passed else 0,
            sbx.tests_passed,
            sbx.tests_total,
            sbx.stdout,
            sbx.stderr,
            sbx.duration_ms,
            cap_class,
            1 if is_fixture else 0,
            receipt_id,
            meta_json,
            created_at,
        ),
    )
    conn.commit()

    return LabRun(
        id=run_id,
        lab_id=str(lab_row["id"]),
        subject_id=subject_id,
        submission_code=submission_code,
        submission_sha256=sha256_text(submission_code),
        passed=sbx.passed,
        tests_passed=sbx.tests_passed,
        tests_total=sbx.tests_total,
        stdout=sbx.stdout,
        stderr=sbx.stderr,
        duration_ms=sbx.duration_ms,
        capability_class=cap_class,
        is_fixture=is_fixture,
        receipt_id=receipt_id,
        metadata_json=meta_json,
        created_at=created_at,
    )


def grade_exam(
    conn: sqlite3.Connection,
    exam_slug: str,
    *,
    subject_id: str,
    submission_dir: Path | str | None = None,
    code_by_lab: dict[str, str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    allow_gpu_contend: bool | None = None,
    inference_router: InferenceRouter | None = None,
    source_receipt_id: str | None = None,
    source_capability_class: str | None = None,
    source_is_fixture: bool | None = None,
    timeout_s: int = DEFAULT_SANDBOX_TIMEOUT_S,
    source_receipt_ids_by_lab: dict[str, str] | None = None,
    expected_model: str | None = None,
    expected_digests_by_lab: dict[str, str] | None = None,
) -> ExamAttempt:
    """Run pre-work retrieval and independently grade an examination against held-out tests.

    With ``provider`` set, each held-out lab is generated by the model and bound to its own
    inference receipt; operator ``submission_dir``/``code_by_lab`` without authorship receipts
    is graded honestly but resolves to ``unverified`` (or ``fixture_driven`` if flagged).
    """
    exam_row = conn.execute(
        """
        SELECT e.id, e.title, e.held_out_lab_ids_json, c.manifest_json
        FROM thoth_examinations e
        JOIN thoth_courses c ON c.id = e.course_id
        WHERE e.slug = ?
        """,
        (exam_slug,),
    ).fetchone()
    if exam_row is None:
        raise ValueError(f"Unknown THOTH examination slug: {exam_slug!r}")

    pre_work_hits = retrieve_pre_work_context(
        conn,
        f"{exam_row['title']} {exam_slug}",
        limit=5,
    )
    pre_work_ids = [str(h["id"]) for h in pre_work_hits]

    resolved_code_by_lab = dict(code_by_lab or {})
    receipt_ids_by_lab: dict[str, str] = dict(source_receipt_ids_by_lab or {})
    if provider is not None and not resolved_code_by_lab and submission_dir is None:
        held_out_ids = json.loads(str(exam_row["held_out_lab_ids_json"] or "[]"))
        if not held_out_ids:
            raise ValueError(f"Examination {exam_slug!r} has no held-out laboratories")
        placeholders = ", ".join("?" for _ in held_out_ids)
        lab_rows = conn.execute(
            f"SELECT id, slug, title, instruction_md, starter_code, test_suite_code, held_out_test_code FROM thoth_laboratories WHERE id IN ({placeholders})",
            tuple(held_out_ids),
        ).fetchall()
        router = inference_router or InferenceRouter(conn, allow_gpu_contend=allow_gpu_contend)
        manifest_json = str(exam_row["manifest_json"] or "")
        for lab in lab_rows:
            lab_slug = str(lab["slug"])
            module_name = infer_lab_module_name(
                lab_slug,
                str(lab["test_suite_code"]),
                str(lab["held_out_test_code"]),
                manifest_json,
            )
            req = InferenceRequest(
                prompt=(
                    f"Implement Python module `{module_name}.py` for exam lab `{lab_slug}`.\n\n"
                    f"Instructions:\n{lab['instruction_md']}\n\n"
                    f"Starter Code:\n{lab['starter_code']}\n\n"
                    "Return ONLY the complete Python module code (no prose)."
                ),
                model=model,
                max_tokens=2048,
                metadata={
                    "exam_slug": exam_slug,
                    "lab_slug": lab_slug,
                    "subject_id": subject_id,
                    "think": False,
                    "fixture_key": lab_slug,
                },
            )
            resp = router.infer(req, provider=provider, with_memory=True)
            resolved_code_by_lab[lab_slug] = extract_python_code(resp.text)
            # Bind each lab's graded code to the receipt that authored it; any fixture-tainted
            # or non-live receipt taints/downgrades the whole attempt in grade_examination.
            receipt_ids_by_lab[lab_slug] = resp.receipt_id
            if resp.is_fixture or resp.capability_class == "fixture_driven":
                source_capability_class = "fixture_driven"
                source_is_fixture = True

    return grade_examination(
        conn,
        exam_slug=exam_slug,
        subject_id=subject_id,
        code_by_lab=resolved_code_by_lab or None,
        submission_dir=submission_dir,
        source_receipt_id=source_receipt_id,
        source_capability_class=source_capability_class,
        source_is_fixture=source_is_fixture,
        pre_work_memory_ids=pre_work_ids,
        timeout_s=timeout_s,
        source_receipt_ids_by_lab=receipt_ids_by_lab or None,
        expected_model=expected_model,
        expected_digests_by_lab=expected_digests_by_lab,
    )


def issue_qualification(
    conn: sqlite3.Connection,
    *,
    subject_id: str,
    skill_slug: str,
    exam_attempt_id: str,
    allow_non_credentialed_fixture: bool = False,
) -> Qualification:
    """Issue a skill Qualification from a passed exam attempt, blocking fixture credentials."""
    skill_row = conn.execute(
        "SELECT id, slug FROM thoth_skills WHERE slug = ?",
        (skill_slug,),
    ).fetchone()
    if skill_row is None:
        raise ValueError(f"Unknown THOTH skill slug: {skill_slug!r}")

    attempt_row = conn.execute(
        "SELECT * FROM thoth_exam_attempts WHERE id = ?",
        (exam_attempt_id,),
    ).fetchone()
    if attempt_row is None:
        raise ValueError(f"Unknown THOTH exam attempt id: {exam_attempt_id!r}")
    if str(attempt_row["subject_id"]) != subject_id:
        raise ValueError(
            f"Exam attempt {exam_attempt_id!r} belongs to subject {attempt_row['subject_id']!r}, not {subject_id!r}"
        )
    if int(attempt_row["passed"]) != 1:
        raise ValueError(f"Cannot issue qualification from failed exam attempt {exam_attempt_id!r}")

    att_is_fixture = bool(int(attempt_row["is_fixture"]))
    att_cap = str(attempt_row["capability_class"])
    eligible, reason = _is_credential_eligible(conn, attempt_row)
    if not eligible:
        if not allow_non_credentialed_fixture:
            raise FixtureCredentialBlockedError(
                f"Blocked verified_credential qualification for subject {subject_id!r}: "
                f"exam attempt {exam_attempt_id!r} failed provenance check ({reason}); "
                f"credentials require attested model-authored work"
            )
        credential_tier = "non_credentialed_fixture"
    else:
        credential_tier = "verified_credential"

    qual_id = f"qual_{uuid.uuid4().hex[:14]}"
    awarded_at = utc_now_iso()
    score = float(attempt_row["score"])
    conn.execute(
        """
        INSERT INTO thoth_qualifications (
            id, subject_id, skill_id, exam_attempt_id, credential_tier,
            capability_class, is_fixture, score, awarded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            qual_id,
            subject_id,
            str(skill_row["id"]),
            exam_attempt_id,
            credential_tier,
            att_cap,
            1 if att_is_fixture else 0,
            score,
            awarded_at,
        ),
    )
    conn.commit()

    return Qualification(
        id=qual_id,
        subject_id=subject_id,
        skill_id=str(skill_row["id"]),
        exam_attempt_id=exam_attempt_id,
        credential_tier=credential_tier,
        capability_class=att_cap,
        is_fixture=att_is_fixture,
        score=score,
        awarded_at=awarded_at,
    )


def issue_course_qualifications(
    conn: sqlite3.Connection,
    *,
    subject_id: str,
    exam_attempt_id: str,
    allow_non_credentialed_fixture: bool = False,
) -> list[Qualification]:
    """Issue qualifications for all skills covered by the course of an exam attempt."""
    attempt_row = conn.execute(
        """
        SELECT a.id, a.subject_id, e.course_id
        FROM thoth_exam_attempts a
        JOIN thoth_examinations e ON e.id = a.exam_id
        WHERE a.id = ?
        """,
        (exam_attempt_id,),
    ).fetchone()
    if attempt_row is None:
        raise ValueError(f"Unknown THOTH exam attempt id: {exam_attempt_id!r}")

    skills = conn.execute(
        """
        SELECT DISTINCT s.slug
        FROM thoth_lessons ls
        JOIN thoth_skills s ON s.id = ls.skill_id
        WHERE ls.course_id = ?
        ORDER BY ls.order_index ASC
        """,
        (str(attempt_row["course_id"]),),
    ).fetchall()
    issued: list[Qualification] = []
    for row in skills:
        issued.append(
            issue_qualification(
                conn,
                subject_id=subject_id,
                skill_slug=str(row["slug"]),
                exam_attempt_id=exam_attempt_id,
                allow_non_credentialed_fixture=allow_non_credentialed_fixture,
            )
        )
    return issued


def award_degree(
    conn: sqlite3.Connection,
    *,
    subject_id: str,
    course_slug: str,
    exam_attempt_id: str | None = None,
    title: str | None = None,
    allow_non_credentialed_fixture: bool = False,
) -> Degree:
    """Award a THOTH Degree only when all course skills are qualified and exam is non-fixture."""
    course_row = conn.execute(
        "SELECT id, slug, title FROM thoth_courses WHERE slug = ?",
        (course_slug,),
    ).fetchone()
    if course_row is None:
        raise ValueError(f"Unknown THOTH course slug: {course_slug!r}")
    course_id = str(course_row["id"])

    if exam_attempt_id is None:
        attempt_row = conn.execute(
            """
            SELECT a.*
            FROM thoth_exam_attempts a
            JOIN thoth_examinations e ON e.id = a.exam_id
            WHERE e.course_id = ?
              AND a.subject_id = ?
              AND a.passed = 1
            ORDER BY (a.capability_class = 'live_inference' AND a.is_fixture = 0) DESC,
                     a.is_fixture ASC, a.score DESC, a.created_at DESC
            LIMIT 1
            """,
            (course_id, subject_id),
        ).fetchone()
        if attempt_row is None:
            raise ValueError(
                f"Subject {subject_id!r} has no passed examination attempt for course {course_slug!r}"
            )
        exam_attempt_id = str(attempt_row["id"])
    else:
        attempt_row = conn.execute(
            """
            SELECT a.*, e.course_id
            FROM thoth_exam_attempts a
            JOIN thoth_examinations e ON e.id = a.exam_id
            WHERE a.id = ?
            """,
            (exam_attempt_id,),
        ).fetchone()
        if attempt_row is None:
            raise ValueError(f"Unknown THOTH exam attempt id: {exam_attempt_id!r}")
        if str(attempt_row["course_id"]) != course_id:
            raise ValueError(
                f"Exam attempt {exam_attempt_id!r} does not belong to course {course_slug!r}"
            )
        if str(attempt_row["subject_id"]) != subject_id:
            raise ValueError(
                f"Exam attempt {exam_attempt_id!r} belongs to {attempt_row['subject_id']!r}, not {subject_id!r}"
            )
        if int(attempt_row["passed"]) != 1:
            raise ValueError(f"Cannot award degree from failed exam attempt {exam_attempt_id!r}")

    att_is_fixture = bool(int(attempt_row["is_fixture"]))
    att_cap = str(attempt_row["capability_class"])
    eligible, reason = _is_credential_eligible(conn, attempt_row)
    if not eligible:
        if not allow_non_credentialed_fixture:
            raise FixtureCredentialBlockedError(
                f"Blocked verified_credential degree for subject {subject_id!r}: "
                f"exam attempt {exam_attempt_id!r} failed provenance check ({reason}); "
                f"degrees require attested model-authored work"
            )
        credential_tier = "non_credentialed_fixture"
    else:
        credential_tier = "verified_credential"

    required_skills = conn.execute(
        """
        SELECT DISTINCT s.id, s.slug
        FROM thoth_lessons ls
        JOIN thoth_skills s ON s.id = ls.skill_id
        WHERE ls.course_id = ?
        ORDER BY s.slug ASC
        """,
        (course_id,),
    ).fetchall()
    if not required_skills:
        raise ValueError(f"Course {course_slug!r} defines no required skills for degree award")

    qualification_ids: list[str] = []
    missing_skills: list[str] = []
    for skill in required_skills:
        qrow = conn.execute(
            """
            SELECT id
            FROM thoth_qualifications
            WHERE subject_id = ?
              AND skill_id = ?
              AND credential_tier = ?
            ORDER BY score DESC, awarded_at DESC
            LIMIT 1
            """,
            (subject_id, str(skill["id"]), credential_tier),
        ).fetchone()
        if qrow is None:
            missing_skills.append(str(skill["slug"]))
        else:
            qualification_ids.append(str(qrow["id"]))

    if missing_skills:
        raise ValueError(
            f"Subject {subject_id!r} is missing {credential_tier} qualification(s) for course "
            f"{course_slug!r}: {', '.join(missing_skills)}"
        )

    degree_id = f"deg_{uuid.uuid4().hex[:14]}"
    awarded_at = utc_now_iso()
    degree_title = title or f"{course_row['title']} Competency Credential"
    qual_ids_json = json.dumps(qualification_ids)

    conn.execute(
        """
        INSERT INTO thoth_degrees (
            id, subject_id, course_id, exam_attempt_id, qualification_ids_json,
            title, credential_tier, capability_class, is_fixture, awarded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            degree_id,
            subject_id,
            course_id,
            exam_attempt_id,
            qual_ids_json,
            degree_title,
            credential_tier,
            att_cap,
            1 if att_is_fixture else 0,
            awarded_at,
        ),
    )
    conn.commit()

    return Degree(
        id=degree_id,
        subject_id=subject_id,
        course_id=course_id,
        exam_attempt_id=exam_attempt_id,
        qualification_ids_json=qual_ids_json,
        title=degree_title,
        credential_tier=credential_tier,
        capability_class=att_cap,
        is_fixture=att_is_fixture,
        awarded_at=awarded_at,
    )


def record_professional_experience(
    conn: sqlite3.Connection,
    *,
    subject_id: str,
    project_name: str,
    role_title: str,
    outcome: str,
    artifact_digest: str = "",
    verified_by_eval_id: str | None = None,
) -> ProfessionalExperience:
    """Record applied professional experience in thoth_professional_experience."""
    exp_id = f"exp_{uuid.uuid4().hex[:14]}"
    recorded_at = utc_now_iso()
    conn.execute(
        """
        INSERT INTO thoth_professional_experience (
            id, subject_id, project_name, role_title, outcome,
            artifact_digest, verified_by_eval_id, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            exp_id,
            subject_id,
            project_name,
            role_title,
            outcome,
            artifact_digest,
            verified_by_eval_id,
            recorded_at,
        ),
    )
    conn.commit()
    return ProfessionalExperience(
        id=exp_id,
        subject_id=subject_id,
        project_name=project_name,
        role_title=role_title,
        outcome=outcome,
        artifact_digest=artifact_digest,
        verified_by_eval_id=verified_by_eval_id,
        recorded_at=recorded_at,
    )


def list_credentials(conn: sqlite3.Connection, *, subject_id: str) -> dict[str, Any]:
    """Return all THOTH exam attempts, qualifications, degrees, and professional experience."""
    attempts = [
        dict(r)
        for r in conn.execute(
            """
            SELECT a.id, e.slug AS exam_slug, a.subject_id, a.score, a.passed,
                   a.capability_class, a.is_fixture, a.receipt_id, a.created_at
            FROM thoth_exam_attempts a
            JOIN thoth_examinations e ON e.id = a.exam_id
            WHERE a.subject_id = ?
            ORDER BY a.created_at DESC
            """,
            (subject_id,),
        ).fetchall()
    ]
    qualifications = [
        dict(r)
        for r in conn.execute(
            """
            SELECT q.id, q.subject_id, s.slug AS skill_slug, s.name AS skill_name,
                   q.exam_attempt_id, q.credential_tier, q.capability_class,
                   q.is_fixture, q.score, q.awarded_at
            FROM thoth_qualifications q
            JOIN thoth_skills s ON s.id = q.skill_id
            WHERE q.subject_id = ?
            ORDER BY q.awarded_at DESC
            """,
            (subject_id,),
        ).fetchall()
    ]
    degrees = [
        dict(r)
        for r in conn.execute(
            """
            SELECT d.id, d.subject_id, c.slug AS course_slug, d.exam_attempt_id,
                   d.qualification_ids_json, d.title, d.credential_tier,
                   d.capability_class, d.is_fixture, d.awarded_at
            FROM thoth_degrees d
            JOIN thoth_courses c ON c.id = d.course_id
            WHERE d.subject_id = ?
            ORDER BY d.awarded_at DESC
            """,
            (subject_id,),
        ).fetchall()
    ]
    experiences = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, subject_id, project_name, role_title, outcome,
                   artifact_digest, verified_by_eval_id, recorded_at
            FROM thoth_professional_experience
            WHERE subject_id = ?
            ORDER BY recorded_at DESC
            """,
            (subject_id,),
        ).fetchall()
    ]
    return {
        "subject_id": subject_id,
        "exam_attempts": attempts,
        "qualifications": qualifications,
        "degrees": degrees,
        "professional_experience": experiences,
    }
