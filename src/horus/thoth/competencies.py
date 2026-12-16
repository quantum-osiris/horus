# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 THOTH Model-Engine Competency Qualification & Internal Designations.

Qualifies each `(model, model_digest, engine_id)` pairing for the 10 individual
engineering competencies and manages HORUS internal professional designations
(`H-CAPM`, `H-CASE`, `H-CAE`, `H-CBA`, `H-ARS`, `H-PQE`, `H-IQA`).

Hard Invariants:
- Qualifications bind strictly to `(model, model_digest, engine_id)`; switching models
  or digests invalidates automatic transfer (`REQUALIFICATION_REQUIRED`).
- Fixture runs, unit tests of qualification infrastructure, course completion alone,
  or model self-assessments CANNOT award `QUALIFIED` status.
- Designations are internal HORUS competency designations, never human accredited
  PMP, CSEP, PE, MBA, or PhD degrees/licenses.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any, Sequence

from horus.db import utc_now_iso

ENGINEERING_COMPETENCIES: tuple[str, ...] = (
    "repository_comprehension",
    "fault_localization",
    "source_editing",
    "multi_file_implementation",
    "regression_testing",
    "security_engineering",
    "refactoring",
    "tool_invocation",
    "independent_verification",
    "correct_no_change_decisions",
)

TASK_CLASS_TO_COMPETENCIES: dict[str, tuple[str, ...]] = {
    "no_change_audit": ("repository_comprehension", "correct_no_change_decisions", "independent_verification"),
    "security_hardening": ("security_engineering", "source_editing", "regression_testing"),
    "scientific_computation": ("source_editing", "multi_file_implementation", "regression_testing"),
    "multi_file_refactor": ("multi_file_implementation", "refactoring", "regression_testing"),
    "test_authoring": ("regression_testing", "fault_localization"),
    "defect_repair": ("fault_localization", "source_editing", "regression_testing"),
}


@dataclass(frozen=True)
class InternalDesignationSpec:
    designation: str
    title: str
    agent_classification: str
    aligned_framework_note: str
    required_competencies: tuple[str, ...]
    min_score: float = 0.80
    is_human_license_or_degree: bool = False
    disclaimer: str = (
        "Internal HORUS computational competency designation only; not a recognized human "
        "PMP, CSEP, PE, MBA, or PhD credential or professional license."
    )


HORUS_INTERNAL_DESIGNATIONS: dict[str, InternalDesignationSpec] = {
    "H-CAPM": InternalDesignationSpec(
        designation="H-CAPM",
        title="HORUS Certified Agentic Project Manager",
        agent_classification="HORUS-PM",
        aligned_framework_note="Project management, scheduling, resource allocation, risk governance",
        required_competencies=("repository_comprehension", "correct_no_change_decisions"),
    ),
    "H-CASE": InternalDesignationSpec(
        designation="H-CASE",
        title="HORUS Certified Agentic Systems Engineer",
        agent_classification="HORUS-SE",
        aligned_framework_note="Systems engineering, requirements, architecture, integration, verification",
        required_competencies=(
            "repository_comprehension",
            "multi_file_implementation",
            "independent_verification",
        ),
    ),
    "H-CAE": InternalDesignationSpec(
        designation="H-CAE",
        title="HORUS Certified Agentic Engineer",
        agent_classification="HORUS-ENG",
        aligned_framework_note="Engineering analysis, design, simulation, technical validation",
        required_competencies=("fault_localization", "source_editing", "regression_testing"),
    ),
    "H-CBA": InternalDesignationSpec(
        designation="H-CBA",
        title="HORUS Certified Business Administrator",
        agent_classification="HORUS-EXEC",
        aligned_framework_note="Resource budgeting, cost/token governance, operational tradeoff analysis",
        required_competencies=("repository_comprehension", "correct_no_change_decisions"),
    ),
    "H-ARS": InternalDesignationSpec(
        designation="H-ARS",
        title="HORUS Advanced Research Specialist",
        agent_classification="HORUS-RES",
        aligned_framework_note="Scientific computation, experimental design, mathematical modeling, reproducibility",
        required_competencies=("fault_localization", "source_editing", "independent_verification"),
    ),
    "H-PQE": InternalDesignationSpec(
        designation="H-PQE",
        title="HORUS Production Quality Engineer",
        agent_classification="HORUS-PQE",
        aligned_framework_note="Production implementation, multi-file editing, refactoring, regression testing",
        required_competencies=(
            "fault_localization",
            "source_editing",
            "multi_file_implementation",
            "regression_testing",
            "security_engineering",
            "correct_no_change_decisions",
        ),
    ),
    "H-IQA": InternalDesignationSpec(
        designation="H-IQA",
        title="HORUS Independent Quality Auditor",
        agent_classification="HORUS-QCA",
        aligned_framework_note="Independent auditing, defect detection, containment, acceptance verification",
        required_competencies=(
            "repository_comprehension",
            "security_engineering",
            "independent_verification",
            "correct_no_change_decisions",
        ),
    ),
}

COMPETENCY_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS thoth_engine_competencies (
    record_id TEXT PRIMARY KEY,
    engine_id TEXT NOT NULL,
    model TEXT NOT NULL,
    model_digest TEXT NOT NULL,
    competency TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('QUALIFIED','LIMITED','UNQUALIFIED','REQUALIFICATION_REQUIRED')),
    score REAL NOT NULL CHECK (score >= 0.0 AND score <= 1.0),
    trials_passed INTEGER NOT NULL CHECK (trials_passed >= 0),
    trials_total INTEGER NOT NULL CHECK (trials_total >= 1),
    capability_class TEXT NOT NULL CHECK (capability_class IN ('live_inference','deterministic_verification','fixture_driven','unverified')),
    is_fixture INTEGER NOT NULL CHECK (is_fixture IN (0,1)),
    evidence_source TEXT NOT NULL,
    verification_receipt_id TEXT,
    inference_receipt_id TEXT,
    limitations_json TEXT NOT NULL DEFAULT '[]',
    recorded_at TEXT NOT NULL,
    UNIQUE(engine_id, model, model_digest, competency)
);
"""

_DISALLOWED_EVIDENCE_SOURCES: frozenset[str] = frozenset(
    {
        "course_completion_only",
        "model_self_assessment",
        "infra_unit_test",
        "fixture_mock",
        "unverified_claim",
    }
)


class CompetencyQualificationError(ValueError):
    """Raised when unverified, fixture, or self-assessed evidence attempts professional qualification."""


def ensure_competency_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(COMPETENCY_SCHEMA_SQL)
    conn.commit()


def record_model_engine_competency(
    conn: sqlite3.Connection,
    *,
    engine_id: str,
    model: str,
    model_digest: str,
    competency: str,
    trials_passed: int,
    trials_total: int,
    capability_class: str,
    is_fixture: bool = False,
    evidence_source: str = "sealed_examination_and_independent_verifier",
    verification_receipt_id: str | None = None,
    inference_receipt_id: str | None = None,
    limitations: Sequence[str] = (),
    pass_threshold: float = 0.80,
) -> dict[str, Any]:
    """Record measured `(engine_id, model, model_digest, competency)` qualification evidence."""
    ensure_competency_tables(conn)
    comp = str(competency).strip()
    if comp not in ENGINEERING_COMPETENCIES:
        raise ValueError(f"Unknown THOTH competency {comp!r}; expected one of {ENGINEERING_COMPETENCIES}")
    if int(trials_total) < 1 or int(trials_passed) < 0 or int(trials_passed) > int(trials_total):
        raise ValueError(f"Invalid trials count: {trials_passed}/{trials_total}")
    clean_digest = str(model_digest or "").strip()
    if not clean_digest:
        raise CompetencyQualificationError("model_digest is mandatory for THOTH competency binding")

    src_norm = str(evidence_source or "").strip().lower()
    if src_norm in _DISALLOWED_EVIDENCE_SOURCES:
        raise CompetencyQualificationError(
            f"Rejected competency qualification from disallowed source {evidence_source!r}: "
            "THOTH requires independently verified execution evidence"
        )
    if is_fixture or capability_class in {"fixture_driven", "unverified"}:
        raise CompetencyQualificationError(
            f"Rejected competency qualification with capability_class={capability_class!r}, is_fixture={is_fixture}: "
            "live_inference + independent verification required"
        )
    if capability_class != "live_inference":
        raise CompetencyQualificationError(
            f"Model-engine competency qualification requires live_inference authorship, got {capability_class!r}"
        )
    if not str(verification_receipt_id or "").strip():
        raise CompetencyQualificationError("verification_receipt_id is required to award or record live qualification")

    score = round(float(trials_passed) / float(trials_total), 4)
    if score >= pass_threshold:
        status = "QUALIFIED"
    elif score > 0.0:
        status = "LIMITED"
    else:
        status = "UNQUALIFIED"

    rid = f"tcomp_{uuid.uuid4().hex[:14]}"
    now = utc_now_iso()
    lim_list = [str(x) for x in limitations if str(x).strip()]

    conn.execute(
        """
        INSERT INTO thoth_engine_competencies (
            record_id, engine_id, model, model_digest, competency, status,
            score, trials_passed, trials_total, capability_class, is_fixture,
            evidence_source, verification_receipt_id, inference_receipt_id,
            limitations_json, recorded_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)
        ON CONFLICT(engine_id, model, model_digest, competency) DO UPDATE SET
            status = excluded.status,
            score = excluded.score,
            trials_passed = excluded.trials_passed,
            trials_total = excluded.trials_total,
            evidence_source = excluded.evidence_source,
            verification_receipt_id = excluded.verification_receipt_id,
            inference_receipt_id = excluded.inference_receipt_id,
            limitations_json = excluded.limitations_json,
            recorded_at = excluded.recorded_at
        """,
        (
            rid,
            str(engine_id),
            str(model),
            clean_digest,
            comp,
            status,
            score,
            int(trials_passed),
            int(trials_total),
            capability_class,
            str(evidence_source),
            str(verification_receipt_id),
            str(inference_receipt_id) if inference_receipt_id else None,
            json.dumps(lim_list, sort_keys=True),
            now,
        ),
    )
    conn.commit()
    return {
        "record_id": rid,
        "engine_id": str(engine_id),
        "model": str(model),
        "model_digest": clean_digest,
        "competency": comp,
        "status": status,
        "score": score,
        "trials_passed": int(trials_passed),
        "trials_total": int(trials_total),
        "verification_receipt_id": str(verification_receipt_id),
        "limitations": lim_list,
        "recorded_at": now,
    }


def inspect_pairing_qualifications(
    conn: sqlite3.Connection,
    *,
    engine_id: str,
    model: str,
    current_model_digest: str | None = None,
) -> dict[str, Any]:
    """Inspect competency matrix and earned internal HORUS designations for `(engine_id, model)`."""
    ensure_competency_tables(conn)
    rows = conn.execute(
        """
        SELECT * FROM thoth_engine_competencies
        WHERE engine_id = ? AND model = ?
        ORDER BY recorded_at DESC
        """,
        (str(engine_id), str(model)),
    ).fetchall()

    by_comp: dict[str, dict[str, Any]] = {}
    digest_mismatch = False
    for r in rows:
        comp = str(r["competency"])
        if comp in by_comp:
            continue
        rec_digest = str(r["model_digest"])
        status = str(r["status"])
        if current_model_digest and rec_digest != current_model_digest:
            status = "REQUALIFICATION_REQUIRED"
            digest_mismatch = True
        by_comp[comp] = {
            "competency": comp,
            "status": status,
            "score": float(r["score"]),
            "trials": f"{r['trials_passed']}/{r['trials_total']}",
            "model_digest": rec_digest,
            "verification_receipt_id": r["verification_receipt_id"],
            "limitations": json.loads(str(r["limitations_json"] or "[]")),
            "recorded_at": str(r["recorded_at"]),
        }

    for comp in ENGINEERING_COMPETENCIES:
        if comp not in by_comp:
            by_comp[comp] = {
                "competency": comp,
                "status": "UNQUALIFIED",
                "score": 0.0,
                "trials": "0/0",
                "model_digest": current_model_digest or "",
                "verification_receipt_id": None,
                "limitations": ["No live independent THOTH qualification recorded yet"],
                "recorded_at": "",
            }

    designations: dict[str, dict[str, Any]] = {}
    for code, spec in HORUS_INTERNAL_DESIGNATIONS.items():
        req_statuses = [by_comp[c] for c in spec.required_competencies]
        all_qual = all(
            item["status"] == "QUALIFIED" and float(item["score"]) >= spec.min_score
            for item in req_statuses
        )
        req_re = any(item["status"] == "REQUALIFICATION_REQUIRED" for item in req_statuses)
        designations[code] = {
            "designation": code,
            "title": spec.title,
            "agent_classification": spec.agent_classification,
            "status": "REQUALIFICATION_REQUIRED" if req_re else ("QUALIFIED" if all_qual else "UNQUALIFIED"),
            "required_competencies": list(spec.required_competencies),
            "is_human_license_or_degree": False,
            "disclaimer": spec.disclaimer,
        }

    return {
        "engine_id": str(engine_id),
        "model": str(model),
        "current_model_digest": current_model_digest,
        "digest_changed_requalification_required": digest_mismatch,
        "competencies": by_comp,
        "internal_designations": designations,
    }


def score_pairing_for_task_class(
    conn: sqlite3.Connection | None,
    *,
    engine_id: str,
    model: str,
    task_class: str,
    current_model_digest: str | None = None,
) -> tuple[float, int]:
    """Return `(mean_competency_score, qualified_required_count)` for evidence-based EQD worker routing."""
    if conn is None:
        return (0.0, 0)
    try:
        rep = inspect_pairing_qualifications(
            conn,
            engine_id=engine_id,
            model=model,
            current_model_digest=current_model_digest,
        )
    except sqlite3.Error:
        return (0.0, 0)
    req_comps = TASK_CLASS_TO_COMPETENCIES.get(task_class, ("fault_localization", "source_editing"))
    comps = rep["competencies"]
    scores: list[float] = []
    qual_n = 0
    for c in req_comps:
        entry = comps.get(c) or {}
        if entry.get("status") == "REQUALIFICATION_REQUIRED":
            scores.append(0.0)
        elif entry.get("status") in {"QUALIFIED", "LIMITED"}:
            scores.append(float(entry.get("score") or 0.0))
            if entry.get("status") == "QUALIFIED":
                qual_n += 1
    if not scores:
        return (0.0, 0)
    return (round(sum(scores) / len(scores), 4), qual_n)
