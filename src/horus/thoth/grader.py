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
from horus.inference.ollama import normalize_model_name
from horus.security import SafePathGuard
from horus.thoth.compiler import infer_lab_module_name
from horus.thoth.models import ExamAttempt
from horus.thoth.sandbox import DEFAULT_SANDBOX_TIMEOUT_S, run_in_sandbox

_DEF_TEST_RE = re.compile(r"^\s*def\s+test_[A-Za-z0-9_]+\s*\(", re.MULTILINE)
_FENCE_RE = re.compile(r"```(?:python)?\s*\n(.*?)```", re.DOTALL | re.IGNORECASE)
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

# Only receipts from these live local inference providers can attest model authorship.
AUTHORSHIP_PROVIDERS: frozenset[str] = frozenset({"ollama", "litert_lm"})


def extract_python_code(raw_text: str) -> str:
    """Extract Python code from fenced markdown output if present, else return stripped text."""
    text = (raw_text or "").strip()
    match = _FENCE_RE.search(text)
    if match:
        return match.group(1).strip() + "\n"
    return text + ("\n" if text else "")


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


def verify_receipt_attestation(row: sqlite3.Row) -> tuple[bool, list[str], dict[str, Any]]:
    """Verify receipt hash integrity and runtime attestation metadata."""
    reasons: list[str] = []
    if sha256_text(str(row["response_text"])) != str(row["response_sha256"]):
        reasons.append("receipt_response_sha256_mismatch")

    try:
        meta = json.loads(str(row["metadata_json"] or "{}"))
        if not isinstance(meta, dict):
            meta = {}
    except json.JSONDecodeError:
        meta = {}
        reasons.append("receipt_invalid_metadata_json")

    att = meta.get("runtime_attestation")
    if not isinstance(att, dict):
        reasons.append("missing_runtime_attestation")
        return False, reasons, meta

    if att.get("mock_header_detected"):
        reasons.append("mock_server_header_detected")
    if att.get("attested") is not True:
        reasons.append("runtime_attestation_not_attested")

    digest = str(att.get("model_digest") or meta.get("model_digest") or "").strip().lower()
    if not _HEX64_RE.match(digest):
        reasons.append("missing_or_invalid_model_digest")

    return len(reasons) == 0, reasons, meta


def resolve_authoritative_provenance(
    conn: sqlite3.Connection,
    *,
    receipt_id: str | None = None,
    claimed_capability_class: str | None = None,
    claimed_is_fixture: bool | None = None,
) -> tuple[str, bool, str | None]:
    """Resolve non-launderable *authorship* provenance of a submission.

    Only a non-fixture, runtime-attested ``live_inference`` receipt from a live local
    inference provider (``ollama`` / ``litert_lm``) attests that a model authored the work.
    """
    if claimed_capability_class not in (
        None,
        "live_inference",
        "deterministic_verification",
        "fixture_driven",
        "unverified",
    ):
        raise ValueError(f"Unsupported capability_class: {claimed_capability_class!r}")

    if receipt_id is None:
        if claimed_is_fixture or claimed_capability_class == "fixture_driven":
            return "fixture_driven", True, None
        return "unverified", False, None

    row = conn.execute(
        """
        SELECT receipt_id, provider, model, capability_class, is_fixture,
               response_text, response_sha256, metadata_json
        FROM inference_receipts
        WHERE receipt_id = ?
        """,
        (receipt_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown inference receipt_id: {receipt_id!r}")

    db_cap = str(row["capability_class"])
    db_is_fix = bool(int(row["is_fixture"]))
    db_provider = str(row["provider"])

    # Provenance tainting: fixture or unverified provenance NEVER upgrades to a verified class.
    if (
        db_is_fix
        or db_provider == "fixture"
        or db_cap == "fixture_driven"
        or claimed_is_fixture
        or claimed_capability_class == "fixture_driven"
    ):
        return "fixture_driven", True, str(row["receipt_id"])

    if (
        db_provider in AUTHORSHIP_PROVIDERS
        and db_cap == "live_inference"
        and claimed_capability_class != "unverified"
    ):
        att_ok, _, _ = verify_receipt_attestation(row)
        if att_ok:
            return "live_inference", False, str(row["receipt_id"])
    return "unverified", False, str(row["receipt_id"])


def _receipt_authored_code(conn: sqlite3.Connection, receipt_id: str, code: str) -> bool:
    """Return True when the receipt's recorded model output is exactly the submitted code."""
    row = conn.execute(
        "SELECT response_text FROM inference_receipts WHERE receipt_id = ?",
        (receipt_id,),
    ).fetchone()
    if row is None:
        return False
    return extract_python_code(str(row["response_text"])).strip() == (code or "").strip()


def _resolve_exam_authorship_detailed(
    conn: sqlite3.Connection,
    *,
    graded_code_by_lab: dict[str, str],
    receipt_ids_by_lab: dict[str, str],
    claimed_capability_class: str | None = None,
    claimed_is_fixture: bool | None = None,
    subject_id: str | None = None,
    exam_slug: str | None = None,
    expected_model: str | None = None,
    expected_digests_by_lab: dict[str, str] | None = None,
) -> tuple[str, bool, str | None, list[str], dict[str, dict[str, str]]]:
    """Resolve exam-level authorship with anti-replay, identity, digest, and attestation checks."""
    if not receipt_ids_by_lab:
        cap, is_fix, rid = resolve_authoritative_provenance(
            conn,
            receipt_id=None,
            claimed_capability_class=claimed_capability_class,
            claimed_is_fixture=claimed_is_fixture,
        )
        reasons = [] if is_fix else ["missing_authorship_receipt"]
        return cap, is_fix, rid, reasons, {}

    resolved: dict[str, tuple[str, bool, str | None]] = {}
    for lab_key, rid in receipt_ids_by_lab.items():
        resolved[lab_key] = resolve_authoritative_provenance(
            conn,
            receipt_id=rid,
            claimed_capability_class=claimed_capability_class,
            claimed_is_fixture=claimed_is_fixture,
        )
    for cap, is_fix, rid in resolved.values():
        if is_fix or cap == "fixture_driven":
            return "fixture_driven", True, rid, ["fixture_tainted_submission"], {}
    if claimed_is_fixture or claimed_capability_class == "fixture_driven":
        return "fixture_driven", True, None, ["fixture_tainted_submission"], {}

    failures: list[str] = []
    if not graded_code_by_lab:
        return "unverified", False, None, ["no_graded_labs"], {}

    resolved_expected_model = expected_model
    if resolved_expected_model is None and subject_id is not None:
        ag_row = conn.execute(
            "SELECT base_model FROM workforce_agents WHERE agent_id = ?",
            (subject_id,),
        ).fetchone()
        if ag_row is not None and str(ag_row["base_model"]).strip():
            resolved_expected_model = str(ag_row["base_model"]).strip()

    seen_receipts: set[str] = set()
    seen_models: set[str] = set()
    seen_digests: set[str] = set()
    bindings: dict[str, dict[str, str]] = {}

    for lab_key, code in graded_code_by_lab.items():
        if lab_key not in resolved:
            failures.append(f"{lab_key}:missing_receipt_binding")
            continue
        cap, _, rid = resolved[lab_key]
        if rid is None or cap != "live_inference":
            failures.append(f"{lab_key}:receipt_not_attested_live_inference")
            continue
        if rid in seen_receipts:
            failures.append(f"{lab_key}:duplicate_receipt_across_labs:{rid}")
            continue
        seen_receipts.add(rid)

        # Anti-replay: receipt cannot already be bound to any previous exam attempt.
        prior_binding = conn.execute(
            "SELECT exam_attempt_id FROM thoth_exam_receipt_bindings WHERE receipt_id = ?",
            (rid,),
        ).fetchone()
        prior_attempt = conn.execute(
            "SELECT id FROM thoth_exam_attempts WHERE receipt_id = ?",
            (rid,),
        ).fetchone()
        if prior_binding is not None or prior_attempt is not None:
            failures.append(f"{lab_key}:receipt_replay_detected:{rid}")
            continue

        rrow = conn.execute(
            """
            SELECT receipt_id, provider, model, capability_class, is_fixture,
                   response_text, response_sha256, metadata_json
            FROM inference_receipts
            WHERE receipt_id = ?
            """,
            (rid,),
        ).fetchone()
        if rrow is None:
            failures.append(f"{lab_key}:unknown_receipt:{rid}")
            continue

        att_ok, att_reasons, meta = verify_receipt_attestation(rrow)
        if not att_ok:
            failures.append(f"{lab_key}:attestation_failed:{','.join(att_reasons)}")
            continue

        extracted = extract_python_code(str(rrow["response_text"])).strip()
        sub_digest = sha256_text(code.strip())
        if sha256_text(extracted) != sub_digest:
            failures.append(f"{lab_key}:submission_digest_mismatch")
            continue
        if expected_digests_by_lab and lab_key in expected_digests_by_lab:
            if sha256_text(code) != expected_digests_by_lab[lab_key] and sub_digest != expected_digests_by_lab[lab_key]:
                failures.append(f"{lab_key}:expected_submission_digest_mismatch")
                continue

        # Scope match when recorded in receipt metadata.
        meta_exam = str(meta.get("exam_slug") or "").strip()
        if exam_slug and meta_exam and meta_exam != exam_slug:
            failures.append(f"{lab_key}:exam_scope_mismatch:{meta_exam}!={exam_slug}")
            continue
        meta_lab = str(meta.get("lab_slug") or "").strip()
        if meta_lab and meta_lab != lab_key:
            failures.append(f"{lab_key}:lab_scope_mismatch:{meta_lab}!={lab_key}")
            continue

        # Identity match (subject_id/agent_id and base_model).
        meta_subj = str(meta.get("subject_id") or meta.get("agent_id") or "").strip()
        if subject_id and meta_subj and meta_subj != subject_id:
            failures.append(f"{lab_key}:subject_identity_mismatch:{meta_subj}!={subject_id}")
            continue

        norm_r_model = normalize_model_name(str(rrow["model"]))
        if resolved_expected_model and norm_r_model != normalize_model_name(resolved_expected_model):
            failures.append(
                f"{lab_key}:model_identity_mismatch:{rrow['model']}!={resolved_expected_model}"
            )
            continue

        att = meta.get("runtime_attestation") or {}
        model_digest = str(att.get("model_digest") or meta.get("model_digest") or "").strip().lower()
        seen_models.add(norm_r_model)
        if model_digest:
            seen_digests.add(model_digest)

        bindings[lab_key] = {
            "receipt_id": rid,
            "lab_slug": lab_key,
            "model": str(rrow["model"]),
            "model_digest": model_digest,
            "submission_sha256": sub_digest,
        }

    if len(seen_models) > 1:
        failures.append(f"inconsistent_models_across_exam:{sorted(seen_models)}")
    if len(seen_digests) > 1:
        failures.append(f"inconsistent_model_digests_across_exam:{sorted(seen_digests)}")

    if not failures and len(bindings) == len(graded_code_by_lab):
        first_lab = next(iter(graded_code_by_lab))
        return "live_inference", False, bindings[first_lab]["receipt_id"], [], bindings
    return "unverified", False, None, failures, {}


def resolve_exam_authorship(
    conn: sqlite3.Connection,
    *,
    graded_code_by_lab: dict[str, str],
    receipt_ids_by_lab: dict[str, str],
    claimed_capability_class: str | None = None,
    claimed_is_fixture: bool | None = None,
    subject_id: str | None = None,
    exam_slug: str | None = None,
    expected_model: str | None = None,
    expected_digests_by_lab: dict[str, str] | None = None,
) -> tuple[str, bool, str | None]:
    """Resolve exam-level authorship: live_inference only if EVERY graded lab is attested & bound."""
    cap, is_fix, rid, _, _ = _resolve_exam_authorship_detailed(
        conn,
        graded_code_by_lab=graded_code_by_lab,
        receipt_ids_by_lab=receipt_ids_by_lab,
        claimed_capability_class=claimed_capability_class,
        claimed_is_fixture=claimed_is_fixture,
        subject_id=subject_id,
        exam_slug=exam_slug,
        expected_model=expected_model,
        expected_digests_by_lab=expected_digests_by_lab,
    )
    return cap, is_fix, rid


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
    source_receipt_ids_by_lab: dict[str, str] | None = None,
    expected_model: str | None = None,
    expected_digests_by_lab: dict[str, str] | None = None,
) -> ExamAttempt:
    """Independently grade candidate submissions against held-out functional test suites.

    Grading is deterministic; the attempt's capability_class records submission AUTHORSHIP.
    ``source_receipt_ids_by_lab`` maps lab slug (or module name) to the inference receipt that
    authored that lab's code; a single ``source_receipt_id`` applies to every submitted lab.
    """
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

    graded_code_by_lab: dict[str, str] = {}
    receipt_ids_by_lab: dict[str, str] = {}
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

        graded_code_by_lab[lab_slug] = candidate_code
        lab_rid = None
        if source_receipt_ids_by_lab:
            lab_rid = source_receipt_ids_by_lab.get(lab_slug) or source_receipt_ids_by_lab.get(module_name)
        elif source_receipt_id is not None:
            lab_rid = source_receipt_id
        if lab_rid is not None:
            receipt_ids_by_lab[lab_slug] = lab_rid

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

    for lab_key, rid in (source_receipt_ids_by_lab or {}).items():
        # Unbound receipts stay in scope for fixture taint, but never attest graded code.
        if rid not in receipt_ids_by_lab.values():
            receipt_ids_by_lab[f"unbound:{lab_key}"] = rid
    if source_receipt_id is not None and source_receipt_id not in receipt_ids_by_lab.values():
        # Keep an unmatched claimed receipt in scope so its fixture taint (or an unknown id)
        # still applies; it is not bound to any graded lab, so it cannot attest authorship.
        receipt_ids_by_lab[""] = source_receipt_id
    cap_class, is_fixture, verified_receipt_id, authorship_failures, receipt_bindings = (
        _resolve_exam_authorship_detailed(
            conn,
            graded_code_by_lab=graded_code_by_lab,
            receipt_ids_by_lab=receipt_ids_by_lab,
            claimed_capability_class=source_capability_class,
            claimed_is_fixture=source_is_fixture,
            subject_id=subject_id,
            exam_slug=exam_slug,
            expected_model=expected_model,
            expected_digests_by_lab=expected_digests_by_lab,
        )
    )

    if verified_receipt_id is None:
        if is_fixture or cap_class == "fixture_driven":
            cap_class = "fixture_driven"
            is_fixture = True
            receipt_provider = "fixture"
            receipt_model = "fixture-tainted-submission"
            receipt_cap = "fixture_driven"
        else:
            # The GRADING is deterministic; the graded code's authorship is unverified.
            cap_class = "unverified"
            is_fixture = False
            receipt_provider = "deterministic"
            receipt_model = "deterministic-verifier"
            receipt_cap = "deterministic_verification"

        verified_receipt_id = record_inference_receipt(
            conn,
            provider=receipt_provider,
            model=receipt_model,
            capability_class=receipt_cap,
            is_fixture=is_fixture,
            request_payload={
                "kind": "thoth_exam_grading",
                "exam_slug": exam_slug,
                "subject_id": subject_id,
                "lab_slugs": [r["lab_slug"] for r in lab_reports],
                "submission_authorship": cap_class,
                "authorship_failure_reasons": authorship_failures,
                "claimed_source_receipt_ids": sorted(set(receipt_ids_by_lab.values())),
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
        "grading": "deterministic_verification",
        "credential_eligible": cap_class == "live_inference" and not is_fixture,
        "authorship_failure_reasons": authorship_failures,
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
    if cap_class == "live_inference" and not is_fixture and receipt_bindings:
        for b in receipt_bindings.values():
            conn.execute(
                """
                INSERT INTO thoth_exam_receipt_bindings (
                    receipt_id, exam_attempt_id, exam_slug, lab_slug, subject_id,
                    model, model_digest, submission_sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    b["receipt_id"],
                    attempt_id,
                    exam_slug,
                    b["lab_slug"],
                    subject_id,
                    b["model"],
                    b["model_digest"],
                    b["submission_sha256"],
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
