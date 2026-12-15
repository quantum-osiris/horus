# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Credential provenance auditing and historical invalid-credential remediation."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from horus.inference.ollama import normalize_model_name
from horus.thoth.grader import AUTHORSHIP_PROVIDERS, verify_receipt_attestation


def validate_exam_attempt_provenance(
    conn: sqlite3.Connection,
    attempt_id: str,
    *,
    expected_subject_id: str | None = None,
) -> list[str]:
    """Return a list of provenance violation reasons for a purported live exam attempt."""
    reasons: list[str] = []
    att = conn.execute(
        "SELECT * FROM thoth_exam_attempts WHERE id = ?",
        (attempt_id,),
    ).fetchone()
    if att is None:
        return [f"missing_exam_attempt:{attempt_id}"]

    if expected_subject_id is not None and str(att["subject_id"]) != expected_subject_id:
        reasons.append(f"subject_mismatch:{att['subject_id']}!={expected_subject_id}")
    if int(att["passed"]) != 1:
        reasons.append("exam_attempt_not_passed")
    if str(att["capability_class"]) != "live_inference" or int(att["is_fixture"]) != 0:
        reasons.append(
            f"non_live_exam_attempt:capability_class={att['capability_class']},is_fixture={att['is_fixture']}"
        )

    rrow = conn.execute(
        """
        SELECT receipt_id, provider, model, capability_class, is_fixture,
               response_text, response_sha256, metadata_json
        FROM inference_receipts
        WHERE receipt_id = ?
        """,
        (str(att["receipt_id"]),),
    ).fetchone()
    if rrow is None:
        reasons.append(f"missing_receipt:{att['receipt_id']}")
        return reasons

    if (
        str(rrow["provider"]) not in AUTHORSHIP_PROVIDERS
        or str(rrow["capability_class"]) != "live_inference"
        or int(rrow["is_fixture"]) != 0
    ):
        reasons.append(
            f"non_live_receipt:provider={rrow['provider']},cap={rrow['capability_class']},is_fixture={rrow['is_fixture']}"
        )
    att_ok, att_reasons, meta = verify_receipt_attestation(rrow)
    if not att_ok:
        reasons.extend(att_reasons)

    subj = expected_subject_id or str(att["subject_id"])
    ag_row = conn.execute(
        "SELECT base_model FROM workforce_agents WHERE agent_id = ?",
        (subj,),
    ).fetchone()
    if ag_row is not None:
        base_model = str(ag_row["base_model"])
        if normalize_model_name(str(rrow["model"])) != normalize_model_name(base_model):
            reasons.append(f"agent_model_mismatch:{rrow['model']}!={base_model}")

    meta_subj = str(meta.get("subject_id") or meta.get("agent_id") or "").strip()
    if meta_subj and meta_subj != subj:
        reasons.append(f"receipt_subject_mismatch:{meta_subj}!={subj}")

    bindings = conn.execute(
        "SELECT * FROM thoth_exam_receipt_bindings WHERE exam_attempt_id = ?",
        (attempt_id,),
    ).fetchall()
    for b in bindings:
        if str(b["subject_id"]) != subj:
            reasons.append(f"binding_subject_mismatch:{b['lab_slug']}")
        brow = conn.execute(
            """
            SELECT receipt_id, provider, model, capability_class, is_fixture,
                   response_text, response_sha256, metadata_json
            FROM inference_receipts
            WHERE receipt_id = ?
            """,
            (str(b["receipt_id"]),),
        ).fetchone()
        if brow is None:
            reasons.append(f"missing_bound_receipt:{b['receipt_id']}")
            continue
        bok, breasons, _ = verify_receipt_attestation(brow)
        if not bok:
            reasons.extend(f"bound:{b['lab_slug']}:{r}" for r in breasons)

    return reasons


def audit_and_remediate_credentials(
    conn: sqlite3.Connection,
    *,
    apply: bool = False,
) -> dict[str, Any]:
    """Inspect all verified_credential / production_qualified rows and optionally remediate invalid ones."""
    invalid_qualifications: list[dict[str, Any]] = []
    invalid_degrees: list[dict[str, Any]] = []
    invalid_competencies: list[dict[str, Any]] = []
    invalid_hires: list[dict[str, Any]] = []

    qual_rows = conn.execute(
        "SELECT * FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
    ).fetchall()
    invalid_qual_ids: set[str] = set()
    for q in qual_rows:
        reasons = validate_exam_attempt_provenance(
            conn, str(q["exam_attempt_id"]), expected_subject_id=str(q["subject_id"])
        )
        if str(q["capability_class"]) != "live_inference" or int(q["is_fixture"]) != 0:
            reasons.append(f"qualification_non_live:{q['capability_class']}")
        if reasons:
            invalid_qual_ids.add(str(q["id"]))
            invalid_qualifications.append(
                {
                    "id": str(q["id"]),
                    "subject_id": str(q["subject_id"]),
                    "exam_attempt_id": str(q["exam_attempt_id"]),
                    "reasons": sorted(set(reasons)),
                }
            )

    deg_rows = conn.execute(
        "SELECT * FROM thoth_degrees WHERE credential_tier = 'verified_credential'"
    ).fetchall()
    for d in deg_rows:
        reasons = validate_exam_attempt_provenance(
            conn, str(d["exam_attempt_id"]), expected_subject_id=str(d["subject_id"])
        )
        if str(d["capability_class"]) != "live_inference" or int(d["is_fixture"]) != 0:
            reasons.append(f"degree_non_live:{d['capability_class']}")
        try:
            qids = json.loads(str(d["qualification_ids_json"] or "[]"))
        except json.JSONDecodeError:
            qids = []
        if any(str(qid) in invalid_qual_ids for qid in qids):
            reasons.append("references_invalid_qualification")
        if reasons:
            invalid_degrees.append(
                {
                    "id": str(d["id"]),
                    "subject_id": str(d["subject_id"]),
                    "exam_attempt_id": str(d["exam_attempt_id"]),
                    "reasons": sorted(set(reasons)),
                }
            )

    comp_rows = conn.execute(
        "SELECT * FROM workforce_competencies WHERE credential_tier = 'verified_credential'"
    ).fetchall()
    invalid_comp_ids: set[str] = set()
    for c in comp_rows:
        reasons: list[str] = []
        if str(c["capability_class"]) != "live_inference" or int(c["is_fixture"]) != 0:
            reasons.append(f"competency_non_live:{c['capability_class']}")
        if str(c["qualification_id"]) in invalid_qual_ids:
            reasons.append("references_invalid_qualification")
        else:
            qrow = conn.execute(
                "SELECT * FROM thoth_qualifications WHERE id = ?",
                (str(c["qualification_id"]),),
            ).fetchone()
            if qrow is None:
                reasons.append("missing_qualification")
            else:
                reasons.extend(
                    validate_exam_attempt_provenance(
                        conn,
                        str(qrow["exam_attempt_id"]),
                        expected_subject_id=str(c["agent_id"]),
                    )
                )
        if reasons:
            invalid_comp_ids.add(str(c["id"]))
            invalid_competencies.append(
                {
                    "id": str(c["id"]),
                    "agent_id": str(c["agent_id"]),
                    "skill_slug": str(c["skill_slug"]),
                    "qualification_id": str(c["qualification_id"]),
                    "reasons": sorted(set(reasons)),
                }
            )

    hire_rows = conn.execute(
        "SELECT * FROM workforce_hires WHERE hire_tier = 'production_qualified' AND status = 'active'"
    ).fetchall()
    for h in hire_rows:
        reasons = []
        try:
            comp_ids = json.loads(str(h["matched_competencies_json"] or "[]"))
        except json.JSONDecodeError:
            comp_ids = []
        if not comp_ids:
            reasons.append("empty_matched_competencies")
        for cid in comp_ids:
            if str(cid) in invalid_comp_ids:
                reasons.append(f"invalid_competency:{cid}")
            else:
                crow = conn.execute(
                    "SELECT id FROM workforce_competencies WHERE id = ? AND credential_tier = 'verified_credential'",
                    (str(cid),),
                ).fetchone()
                if crow is None:
                    reasons.append(f"missing_verified_competency:{cid}")
        if reasons:
            invalid_hires.append(
                {
                    "hire_id": str(h["hire_id"]),
                    "agent_id": str(h["agent_id"]),
                    "position_id": str(h["position_id"]),
                    "reasons": sorted(set(reasons)),
                }
            )

    remediated = {"hires_revoked": 0, "competencies_downgraded": 0, "degrees_downgraded": 0, "qualifications_downgraded": 0}
    if apply:
        # Order matters for triggers: revoke hires first, then downgrade competencies, degrees, qualifications.
        for item in invalid_hires:
            conn.execute(
                "UPDATE workforce_hires SET status = 'revoked' WHERE hire_id = ?",
                (item["hire_id"],),
            )
            remediated["hires_revoked"] += 1

        for item in invalid_competencies:
            existing_noncred = conn.execute(
                """
                SELECT id FROM workforce_competencies
                WHERE agent_id = ? AND skill_slug = ? AND credential_tier = 'non_credentialed_fixture'
                """,
                (item["agent_id"], item["skill_slug"]),
            ).fetchone()
            if existing_noncred is not None:
                conn.execute(
                    "DELETE FROM workforce_competencies WHERE id = ?",
                    (item["id"],),
                )
            else:
                conn.execute(
                    """
                    UPDATE workforce_competencies
                    SET credential_tier = 'non_credentialed_fixture',
                        capability_class = 'unverified',
                        is_fixture = 0
                    WHERE id = ?
                    """,
                    (item["id"],),
                )
            remediated["competencies_downgraded"] += 1

        for item in invalid_degrees:
            conn.execute(
                """
                UPDATE thoth_degrees
                SET credential_tier = 'non_credentialed_fixture',
                    capability_class = 'unverified',
                    is_fixture = 0
                WHERE id = ?
                """,
                (item["id"],),
            )
            remediated["degrees_downgraded"] += 1

        for item in invalid_qualifications:
            conn.execute(
                """
                UPDATE thoth_qualifications
                SET credential_tier = 'non_credentialed_fixture',
                    capability_class = 'unverified',
                    is_fixture = 0
                WHERE id = ?
                """,
                (item["id"],),
            )
            remediated["qualifications_downgraded"] += 1

        conn.commit()

    invalid_total = (
        len(invalid_qualifications)
        + len(invalid_degrees)
        + len(invalid_competencies)
        + len(invalid_hires)
    )

    quarantined_evaluations: list[dict[str, Any]] = []
    unverified_passed_evaluations: list[dict[str, Any]] = []
    try:
        q_rows = conn.execute(
            """
            SELECT q.target_id AS eval_id, q.reason, q.quarantined_by, q.created_at,
                   e.agent_id, e.score, e.passed, e.verification_receipt_id
            FROM provenance_quarantine q
            LEFT JOIN workforce_evaluations e ON e.eval_id = q.target_id
            WHERE q.target_table = 'workforce_evaluations'
            ORDER BY q.created_at ASC, q.target_id ASC
            """
        ).fetchall()
        quarantined_evaluations = [dict(r) for r in q_rows]
    except sqlite3.OperationalError:
        pass

    quarantined_eval_ids = {str(r["eval_id"]) for r in quarantined_evaluations}
    try:
        passed_eval_rows = conn.execute(
            """
            SELECT eval_id, assignment_id, agent_id, score, capability_class,
                   artifact_digest, verification_receipt_id, evaluated_at
            FROM workforce_evaluations
            WHERE passed = 1
            ORDER BY evaluated_at ASC, eval_id ASC
            """
        ).fetchall()
        for erow in passed_eval_rows:
            eid = str(erow["eval_id"])
            if eid in quarantined_eval_ids:
                continue
            vrid = (
                str(erow["verification_receipt_id"])
                if erow["verification_receipt_id"] is not None
                else None
            )
            reason: str | None = None
            if not vrid:
                reason = "missing_verification_receipt_id"
            elif not vrid.startswith("vrcpt_"):
                reason = f"non_verifier_receipt:{vrid}"
            else:
                try:
                    vrow = conn.execute(
                        """
                        SELECT outcome_class, returncode, collected_tests, protected_test_tampered
                        FROM verification_receipts
                        WHERE receipt_id = ?
                        """,
                        (vrid,),
                    ).fetchone()
                except sqlite3.OperationalError:
                    vrow = None
                if vrow is None:
                    reason = f"missing_verification_receipt_row:{vrid}"
                elif (
                    str(vrow["outcome_class"]) != "passed"
                    or int(vrow["returncode"]) != 0
                    or int(vrow["collected_tests"]) < 1
                    or int(vrow["protected_test_tampered"]) != 0
                ):
                    reason = f"non_passing_verification_receipt:{vrow['outcome_class']}"
            if reason is not None:
                entry = dict(erow)
                entry["reason"] = reason
                unverified_passed_evaluations.append(entry)
    except sqlite3.OperationalError:
        pass

    return {
        "applied": apply,
        "invalid_count": invalid_total,
        "invalid_qualifications": invalid_qualifications,
        "invalid_degrees": invalid_degrees,
        "invalid_competencies": invalid_competencies,
        "invalid_hires": invalid_hires,
        "quarantined_evaluations": quarantined_evaluations,
        "unverified_passed_evaluations": unverified_passed_evaluations,
        "remediated": remediated,
    }
