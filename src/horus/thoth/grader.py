# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Independent held-out functional examination grader with strict provenance tainting."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from pathlib import Path
from typing import Any

from horus.assimilated.inspect_scorer import functional_unittest_scorer
from horus.db import record_inference_receipt, sha256_text, utc_now_iso
from horus.security import SafePathGuard
from horus.thoth.compiler import infer_lab_module_name
from horus.thoth.models import ExamAttempt
from horus.thoth.sandbox import DEFAULT_SANDBOX_TIMEOUT_S, run_in_sandbox

_DEF_TEST_RE = re.compile(r"^\s*def\s+test_[A-Za-z0-9_]+\s*\(", re.MULTILINE)


def _count_test_methods(test_code: str) -> int:
    return max(1, len(_DEF_TEST_RE.findall(test_code or "")))


def load_submission_dir(
    submission_dir: Path | str,
    labs: list[sqlite3.Row],
    manifest_json: str = "",
) -> dict[str, str]:
    """Safely load candidate Python files from a submission directory keyed by lab_slug."""
    root = Path(submission_dir).expanduser().resolve()
    if not root.is_dir():
        raise FileNotFoundError(f"Submission directory not found: {root}")
    guard = SafePathGuard(root)
    code_by_lab: dict[str, str] = {}

    for lab in labs:
        lab_slug = str(lab["slug"])
        module_name = infer_lab_module_name(
            lab_slug,
            str(lab["test_suite_code"]),
            str(lab["held_out_test_code"]),
            manifest_json,
        )
        candidates = (f"{module_name}.py", f"{lab_slug}.py")
        for rel in candidates:
            candidate_path = guard.resolve_safe(rel, allow_nonexistent=True)
            if candidate_path.is_file():
                code_by_lab[lab_slug] = candidate_path.read_text(encoding="utf-8")
                break
    return code_by_lab


def resolve_authoritative_provenance(
    conn: sqlite3.Connection,
    *,
    receipt_id: str | None = None,
    claimed_capability_class: str | None = None,
    claimed_is_fixture: bool | None = None,
) -> tuple[str, bool, str | None]:
    """Resolve non-launderable provenance from inference_receipts and caller taint flags."""
    if receipt_id is None:
        if claimed_is_fixture or claimed_capability_class == "fixture_driven":
            return "fixture_driven", True, None
        if claimed_capability_class in ("unverified", "live_inference"):
            # live_inference without an inference receipt fails closed to unverified.
            return "unverified", False, None
        if claimed_capability_class in (None, "deterministic_verification"):
            return "deterministic_verification", False, None
        raise ValueError(f"Unsupported capability_class: {claimed_capability_class!r}")

    row = conn.execute(
        "SELECT receipt_id, provider, capability_class, is_fixture FROM inference_receipts WHERE receipt_id = ?",
        (receipt_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown inference receipt_id: {receipt_id!r}")

    db_cap = str(row["capability_class"])
    db_is_fix = bool(int(row["is_fixture"]))
    db_provider = str(row["provider"])

    # Provenance tainting: fixture or unverified provenance NEVER upgrades to deterministic_verification.
    if (
        db_is_fix
        or db_provider == "fixture"
        or db_cap == "fixture_driven"
        or claimed_is_fixture
        or claimed_capability_class == "fixture_driven"
    ):
        return "fixture_driven", True, str(row["receipt_id"])
    if db_cap == "unverified" or claimed_capability_class == "unverified":
        return "unverified", False, str(row["receipt_id"])
    return db_cap, False, str(row["receipt_id"])


def grade_examination(
    conn: sqlite3.Connection,
    *,
    exam_slug: str,
    subject_id: str,
    code_by_lab: dict[str, str] | None = None,
    submission_dir: Path | str | None = None,
    source_receipt_id: str | None = None,
    source_capability_class: str | None = None,
    source_is_fixture: bool | None = None,
    pre_work_memory_ids: list[str] | None = None,
    timeout_s: int = DEFAULT_SANDBOX_TIMEOUT_S,
) -> ExamAttempt:
    """Independently grade candidate submissions against held-out functional test suites."""
    exam_row = conn.execute(
        """
        SELECT e.id, e.course_id, e.slug, e.title, e.pass_threshold, e.held_out_lab_ids_json,
               c.manifest_json
        FROM thoth_examinations e
        JOIN thoth_courses c ON c.id = e.course_id
        WHERE e.slug = ?
        """,
        (exam_slug,),
    ).fetchone()
    if exam_row is None:
        raise ValueError(f"Unknown THOTH examination slug: {exam_slug!r}")

    held_out_ids = json.loads(str(exam_row["held_out_lab_ids_json"] or "[]"))
    if not held_out_ids:
        raise ValueError(f"Examination {exam_slug!r} has no held-out laboratories configured")

    placeholders = ", ".join("?" for _ in held_out_ids)
    lab_rows = conn.execute(
        f"""
        SELECT id, slug, title, test_suite_code, held_out_test_code, starter_code
        FROM thoth_laboratories
        WHERE id IN ({placeholders})
        """,
        tuple(held_out_ids),
    ).fetchall()
    labs_by_id = {str(r["id"]): r for r in lab_rows}
    ordered_labs = [labs_by_id[lid] for lid in held_out_ids if lid in labs_by_id]
    if not ordered_labs:
        raise ValueError(f"No matching laboratories found for examination {exam_slug!r}")

    manifest_json = str(exam_row["manifest_json"] or "")
    submissions: dict[str, str] = {}
    if submission_dir is not None:
        submissions.update(load_submission_dir(submission_dir, ordered_labs, manifest_json))
    if code_by_lab:
        submissions.update(code_by_lab)

    cap_class, is_fixture, verified_receipt_id = resolve_authoritative_provenance(
        conn,
        receipt_id=source_receipt_id,
        claimed_capability_class=source_capability_class,
        claimed_is_fixture=source_is_fixture,
    )

    lab_reports: list[dict[str, Any]] = []
    total_passed = 0
    total_tests = 0
    total_duration_ms = 0

    for lab in ordered_labs:
        lab_slug = str(lab["slug"])
        module_name = infer_lab_module_name(
            lab_slug,
            str(lab["test_suite_code"]),
            str(lab["held_out_test_code"]),
            manifest_json,
        )
        candidate_code = submissions.get(lab_slug) or submissions.get(module_name)
        if candidate_code is None:
            expected_tests = _count_test_methods(str(lab["held_out_test_code"]))
            total_tests += expected_tests
            lab_reports.append(
                {
                    "lab_id": str(lab["id"]),
                    "lab_slug": lab_slug,
                    "module_name": module_name,
                    "submitted": False,
                    "passed": False,
                    "tests_passed": 0,
                    "tests_total": expected_tests,
                    "score": 0.0,
                    "stderr": "No submission provided for laboratory",
                    "ast_violations": [],
                    "timed_out": False,
                }
            )
            continue

        sbx = run_in_sandbox(
            candidate_code,
            str(lab["held_out_test_code"]),
            module_name=module_name,
            timeout_s=timeout_s,
        )
        # If ASTFirewall or timeout blocked execution before unittest counted tests,
        # keep the held-out test count in the denominator so exam score reflects failure.
        lab_total = sbx.tests_total if sbx.tests_total > 0 else _count_test_methods(str(lab["held_out_test_code"]))
        total_passed += sbx.tests_passed
        total_tests += lab_total
        total_duration_ms += sbx.duration_ms
        lab_reports.append(
            {
                "lab_id": str(lab["id"]),
                "lab_slug": lab_slug,
                "module_name": module_name,
                "submitted": True,
                "submission_sha256": sha256_text(candidate_code),
                "passed": sbx.passed,
                "tests_passed": sbx.tests_passed,
                "tests_total": lab_total,
                "score": round(sbx.tests_passed / lab_total, 6) if lab_total > 0 else 0.0,
                "reward": sbx.reward,
                "reward_source": sbx.reward_source,
                "duration_ms": sbx.duration_ms,
                "timed_out": sbx.timed_out,
                "ast_violations": sbx.ast_violations,
                "stderr": sbx.stderr,
            }
        )

    inspect_score = functional_unittest_scorer(
        total_passed,
        total_tests,
        answer=f"{total_passed}/{total_tests}",
        metadata={"exam_slug": exam_slug, "subject_id": subject_id},
    )
    pass_threshold = float(exam_row["pass_threshold"])
    passed = total_tests > 0 and inspect_score.value >= pass_threshold

    if verified_receipt_id is None:
        if is_fixture or cap_class == "fixture_driven":
            cap_class = "fixture_driven"
            is_fixture = True
            receipt_provider = "fixture"
            receipt_model = "fixture-tainted-submission"
        elif cap_class == "unverified":
            is_fixture = False
            receipt_provider = "deterministic"
            receipt_model = "unverified-submission"
        else:
            cap_class = "deterministic_verification"
            is_fixture = False
            receipt_provider = "deterministic"
            receipt_model = "deterministic-verifier"

        verified_receipt_id = record_inference_receipt(
            conn,
            provider=receipt_provider,
            model=receipt_model,
            capability_class=cap_class,
            is_fixture=is_fixture,
            request_payload={
                "kind": "thoth_exam_grading",
                "exam_slug": exam_slug,
                "subject_id": subject_id,
                "lab_slugs": [r["lab_slug"] for r in lab_reports],
            },
            response_text=json.dumps(
                {
                    "score": inspect_score.value,
                    "passed": passed,
                    "tests_passed": total_passed,
                    "tests_total": total_tests,
                },
                sort_keys=True,
            ),
            latency_ms=total_duration_ms,
            metadata={"exam_id": str(exam_row["id"]), "pass_threshold": pass_threshold},
        )

    attempt_id = f"attempt_{uuid.uuid4().hex[:14]}"
    created_at = utc_now_iso()
    report_payload = {
        "exam_slug": exam_slug,
        "pass_threshold": pass_threshold,
        "tests_passed": total_passed,
        "tests_total": total_tests,
        "inspect_score": {
            "value": inspect_score.value,
            "answer": inspect_score.answer,
            "explanation": inspect_score.explanation,
            "reason": inspect_score.reason,
        },
        "capability_class": cap_class,
        "is_fixture": is_fixture,
        "pre_work_memory_ids": list(pre_work_memory_ids or []),
        "labs": lab_reports,
    }
    report_json = json.dumps(report_payload, sort_keys=True)

    conn.execute(
        """
        INSERT INTO thoth_exam_attempts (
            id, exam_id, subject_id, score, passed, capability_class,
            is_fixture, receipt_id, grading_report_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            attempt_id,
            str(exam_row["id"]),
            subject_id,
            float(inspect_score.value),
            1 if passed else 0,
            cap_class,
            1 if is_fixture else 0,
            verified_receipt_id,
            report_json,
            created_at,
        ),
    )
    conn.commit()

    return ExamAttempt(
        id=attempt_id,
        exam_id=str(exam_row["id"]),
        subject_id=subject_id,
        score=float(inspect_score.value),
        passed=passed,
        capability_class=cap_class,
        is_fixture=is_fixture,
        receipt_id=verified_receipt_id,
        grading_report_json=report_json,
        created_at=created_at,
    )
