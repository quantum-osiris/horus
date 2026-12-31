# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Computational Workforce 10-stage lifecycle service."""

from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Sequence

from horus.config import retrieve_pre_work_context
from horus.db import get_quarantined_ids, record_inference_receipt, sha256_text, utc_now_iso
from horus.inference.base import VALID_CAPABILITY_CLASSES, InferenceRequest
from horus.inference.router import InferenceRouter
from horus.security import SafePathGuard
from horus.task_fence import require_workforce_fence
from horus.thoth.audit import validate_exam_attempt_provenance
from horus.thoth.catalog import PYTHON_FOUNDATIONS_COURSE_SLUG, seed_python_foundations
from horus.thoth.compiler import infer_lab_module_name
from horus.thoth.grader import resolve_authoritative_provenance
from horus.thoth.models import ExamAttempt, Qualification
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    compile_course,
    grade_exam,
    issue_course_qualifications,
    issue_qualification,
    record_professional_experience,
    run_lab,
)
from horus.workforce.models import (
    Agent,
    Assessment,
    Assignment,
    Competency,
    Evaluation,
    Hire,
    Position,
    validate_normalized_score,
)
from horus.workforce.permissions import PermissionDeniedError, require_permission


def _row_to_agent(row: sqlite3.Row) -> Agent:
    return Agent(
        agent_id=str(row["agent_id"]),
        name=str(row["name"]),
        role_specialization=str(row["role_specialization"]),
        base_model=str(row["base_model"]),
        provider_hint=str(row["provider_hint"]),
        synthesis_config_json=str(row["synthesis_config_json"]),
        lifecycle_stage=str(row["lifecycle_stage"]),
        identity_sha256=str(row["identity_sha256"]),
        created_at=str(row["created_at"]),
        updated_at=str(row["updated_at"]),
    )


def _row_to_assessment(row: sqlite3.Row) -> Assessment:
    return Assessment(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        assessment_type=str(row["assessment_type"]),
        score=float(row["score"]),
        passed=bool(int(row["passed"])),
        capability_class=str(row["capability_class"]),
        is_fixture=bool(int(row["is_fixture"])),
        receipt_id=str(row["receipt_id"]),
        details_json=str(row["details_json"]),
        created_at=str(row["created_at"]),
    )


def _row_to_competency(row: sqlite3.Row) -> Competency:
    return Competency(
        id=str(row["id"]),
        agent_id=str(row["agent_id"]),
        skill_slug=str(row["skill_slug"]),
        proficiency=float(row["proficiency"]),
        qualification_id=str(row["qualification_id"]),
        credential_tier=str(row["credential_tier"]),
        capability_class=str(row["capability_class"]),
        is_fixture=bool(int(row["is_fixture"])),
        established_at=str(row["established_at"]),
    )


def _row_to_position(row: sqlite3.Row) -> Position:
    return Position(
        position_id=str(row["position_id"]),
        title=str(row["title"]),
        required_skills_json=str(row["required_skills_json"]),
        min_proficiency=float(row["min_proficiency"]),
        allow_fixture_hire=bool(int(row["allow_fixture_hire"])),
        created_at=str(row["created_at"]),
    )


def _row_to_hire(row: sqlite3.Row) -> Hire:
    return Hire(
        hire_id=str(row["hire_id"]),
        agent_id=str(row["agent_id"]),
        position_id=str(row["position_id"]),
        hire_tier=str(row["hire_tier"]),
        matched_competencies_json=str(row["matched_competencies_json"]),
        hired_at=str(row["hired_at"]),
        status=str(row["status"]),
    )


def _row_to_assignment(row: sqlite3.Row) -> Assignment:
    return Assignment(
        assignment_id=str(row["assignment_id"]),
        hire_id=str(row["hire_id"]),
        agent_id=str(row["agent_id"]),
        project_slug=str(row["project_slug"]),
        task_description=str(row["task_description"]),
        pre_work_memory_ids_json=str(row["pre_work_memory_ids_json"]),
        status=str(row["status"]),
        assigned_at=str(row["assigned_at"]),
        completed_at=str(row["completed_at"]) if row["completed_at"] is not None else None,
    )


def _row_to_evaluation(row: sqlite3.Row) -> Evaluation:
    return Evaluation(
        eval_id=str(row["eval_id"]),
        assignment_id=str(row["assignment_id"]),
        agent_id=str(row["agent_id"]),
        passed=bool(int(row["passed"])),
        score=float(row["score"]),
        capability_class=str(row["capability_class"]),
        feedback=str(row["feedback"]),
        improvement_action=str(row["improvement_action"]),
        evaluated_at=str(row["evaluated_at"]),
    )


def _require_agent(conn: sqlite3.Connection, agent_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM workforce_agents WHERE agent_id = ?",
        (agent_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown workforce agent_id: {agent_id!r}")
    return row


def recruit_agent(
    conn: sqlite3.Connection,
    name: str,
    role_specialization: str,
    base_model: str,
    *,
    provider_hint: str = "auto",
    synthesis_config: dict[str, Any] | None = None,
) -> Agent:
    """Stage 1 (Recruit): Create a persistent agent identity bound to a shared or dedicated base model."""
    clean_name = (name or "").strip()
    clean_role = (role_specialization or "").strip()
    clean_model = (base_model or "").strip()
    if not clean_name:
        raise ValueError("Agent 'name' must be non-empty")
    if not clean_role:
        raise ValueError("Agent 'role_specialization' must be non-empty")
    if not clean_model:
        raise ValueError("Agent 'base_model' must be non-empty")

    agent_id = f"agent_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    identity_payload = json.dumps(
        {
            "agent_id": agent_id,
            "name": clean_name,
            "role_specialization": clean_role,
            "base_model": clean_model,
            "created_at": ts,
        },
        sort_keys=True,
    )
    identity_sha256 = sha256_text(identity_payload)
    cfg = dict(synthesis_config or {})
    cfg.setdefault("harness_agnostic", True)
    cfg_json = json.dumps(cfg, sort_keys=True)
    hint = (provider_hint or "auto").strip() or "auto"

    conn.execute(
        """
        INSERT INTO workforce_agents (
            agent_id, name, role_specialization, base_model, provider_hint,
            synthesis_config_json, lifecycle_stage, identity_sha256,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, 'recruited', ?, ?, ?)
        """,
        (
            agent_id,
            clean_name,
            clean_role,
            clean_model,
            hint,
            cfg_json,
            identity_sha256,
            ts,
            ts,
        ),
    )
    conn.commit()
    return Agent(
        agent_id=agent_id,
        name=clean_name,
        role_specialization=clean_role,
        base_model=clean_model,
        provider_hint=hint,
        synthesis_config_json=cfg_json,
        lifecycle_stage="recruited",
        identity_sha256=identity_sha256,
        created_at=ts,
        updated_at=ts,
    )


def assess_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    assessment_type: str = "baseline",
    score: float | None = None,
    passed: bool | None = None,
    pass_threshold: float = 0.7,
    provider: str | None = None,
    model: str | None = None,
    prompt: str | None = None,
    allow_gpu_contend: bool | None = None,
    inference_router: InferenceRouter | None = None,
    details: dict[str, Any] | None = None,
) -> Assessment:
    """Stage 2 (Assess): Record a baseline capability assessment preserving fixture taint.

    Without ``provider`` the score is operator-asserted and recorded as ``unverified``.
    """
    agent_row = _require_agent(conn, agent_id)
    threshold = validate_normalized_score(pass_threshold, field_name="pass_threshold")
    clean_type = (assessment_type or "baseline").strip() or "baseline"
    ts = utc_now_iso()
    detail_payload = dict(details or {})

    if provider is not None:
        router = inference_router or InferenceRouter(conn, allow_gpu_contend=allow_gpu_contend)
        req_prompt = prompt or (
            f"Conduct baseline {clean_type} assessment for agent {agent_row['name']} "
            f"(role={agent_row['role_specialization']}, base_model={agent_row['base_model']})."
        )
        req = InferenceRequest(
            prompt=req_prompt,
            model=model or str(agent_row["base_model"]),
            metadata={
                "agent_id": agent_id,
                "assessment_type": clean_type,
                "fixture_key": f"assess-{clean_type}",
            },
        )
        resp = router.infer(req, provider=provider, with_memory=True)
        cap_class, is_fixture, verified_rid = resolve_authoritative_provenance(
            conn,
            receipt_id=resp.receipt_id,
            claimed_capability_class=resp.capability_class,
            claimed_is_fixture=resp.is_fixture,
        )
        assert verified_rid is not None
        receipt_id = verified_rid
        resolved_score = (
            validate_normalized_score(score, field_name="score")
            if score is not None
            else (1.0 if resp.text.strip() else 0.0)
        )
        detail_payload.setdefault("response_preview", resp.text[:240])
        detail_payload.setdefault("provider", resp.provider)
        detail_payload.setdefault("model", resp.model)
    else:
        resolved_score = (
            validate_normalized_score(score, field_name="score")
            if score is not None
            else (0.0 if passed is False else 1.0)
        )
        # Operator-asserted score: nothing was computed or model-generated, so the
        # assessment (and its receipt) is unverified, never deterministic_verification.
        cap_class = "unverified"
        is_fixture = False
        receipt_id = record_inference_receipt(
            conn,
            provider="deterministic",
            model="operator-asserted",
            capability_class=cap_class,
            is_fixture=False,
            request_payload={
                "kind": "workforce_assessment",
                "agent_id": agent_id,
                "assessment_type": clean_type,
                "score_source": "operator_asserted",
            },
            response_text=json.dumps({"score": resolved_score, "details": detail_payload}, sort_keys=True),
            latency_ms=0,
            metadata={"agent_id": agent_id, "assessment_type": clean_type},
        )

    resolved_passed = bool(passed) if passed is not None else (resolved_score >= threshold)
    detail_payload.setdefault("pass_threshold", threshold)
    details_json = json.dumps(detail_payload, sort_keys=True)
    assess_id = f"assess_{uuid.uuid4().hex[:14]}"

    conn.execute(
        """
        INSERT INTO workforce_assessments (
            id, agent_id, assessment_type, score, passed, capability_class,
            is_fixture, receipt_id, details_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            assess_id,
            agent_id,
            clean_type,
            resolved_score,
            1 if resolved_passed else 0,
            cap_class,
            1 if is_fixture else 0,
            receipt_id,
            details_json,
            ts,
        ),
    )
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'assessed', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return Assessment(
        id=assess_id,
        agent_id=agent_id,
        assessment_type=clean_type,
        score=resolved_score,
        passed=resolved_passed,
        capability_class=cap_class,
        is_fixture=is_fixture,
        receipt_id=receipt_id,
        details_json=details_json,
        created_at=ts,
    )


def synthesize_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    *,
    config: dict[str, Any] | str | None = None,
    system_instructions: str | None = None,
    harness_profile: str | None = None,
    role_specialization: str | None = None,
) -> Agent:
    """Stage 3 (Synthesize): Specialize synthesis_config_json while keeping shared base_model intact."""
    agent_row = _require_agent(conn, agent_id)
    try:
        current_cfg = json.loads(str(agent_row["synthesis_config_json"] or "{}"))
        if not isinstance(current_cfg, dict):
            current_cfg = {}
    except json.JSONDecodeError:
        current_cfg = {}

    if config is not None:
        parsed_cfg = json.loads(config) if isinstance(config, str) else config
        if not isinstance(parsed_cfg, dict):
            raise ValueError("synthesis config must be a JSON object")
        current_cfg.update(parsed_cfg)

    if system_instructions is not None:
        current_cfg["system_instructions"] = system_instructions
    if harness_profile is not None:
        current_cfg["harness_profile"] = harness_profile
    current_cfg.setdefault("harness_agnostic", True)

    new_role = (
        role_specialization.strip()
        if role_specialization is not None and role_specialization.strip()
        else str(agent_row["role_specialization"])
    )
    ts = utc_now_iso()
    cfg_json = json.dumps(current_cfg, sort_keys=True)

    conn.execute(
        """
        UPDATE workforce_agents
        SET role_specialization = ?,
            synthesis_config_json = ?,
            lifecycle_stage = 'synthesized',
            updated_at = ?
        WHERE agent_id = ?
        """,
        (new_role, cfg_json, ts, agent_id),
    )
    conn.commit()
    updated = _require_agent(conn, agent_id)
    return _row_to_agent(updated)


def educate_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    course_slug: str,
    *,
    code_dir: Path | str | None = None,
    code_by_lab: dict[str, str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    allow_gpu_contend: bool | None = None,
    inference_router: InferenceRouter | None = None,
    bundle_root: Path | str | None = None,
    use_reference_solutions: bool = False,
    code_is_fixture: bool = False,
) -> dict[str, Any]:
    """Stage 4 (Educate): Compile THOTH course bundles and execute course laboratories for agent.

    Reference solutions are always recorded as test fixtures (``fixture_driven``); operator
    ``code_dir``/``code_by_lab`` is ``unverified`` unless ``code_is_fixture`` labels it a fixture.
    """
    agent_row = _require_agent(conn, agent_id)
    clean_slug = (course_slug or "").strip()
    if not clean_slug:
        raise ValueError("course_slug must be non-empty")

    course_row = conn.execute(
        "SELECT id, slug, manifest_json FROM thoth_courses WHERE slug = ?",
        (clean_slug,),
    ).fetchone()
    if course_row is None and clean_slug == PYTHON_FOUNDATIONS_COURSE_SLUG:
        seed_python_foundations(conn, compile_bundles=False)
        course_row = conn.execute(
            "SELECT id, slug, manifest_json FROM thoth_courses WHERE slug = ?",
            (clean_slug,),
        ).fetchone()
    if course_row is None:
        raise ValueError(f"Unknown THOTH course slug: {clean_slug!r}")

    compiled = compile_course(conn, clean_slug, bundle_root=bundle_root)
    lab_rows = conn.execute(
        """
        SELECT l.id, l.slug, l.test_suite_code, l.held_out_test_code, l.reference_solution
        FROM thoth_laboratories l
        JOIN thoth_lessons ls ON ls.id = l.lesson_id
        WHERE l.course_id = ?
        ORDER BY ls.order_index ASC, l.slug ASC
        """,
        (str(course_row["id"]),),
    ).fetchall()
    if not lab_rows:
        raise ValueError(f"Course {clean_slug!r} has no laboratories")

    manifest_json = str(course_row["manifest_json"] or "")
    resolved_codes: dict[str, str] = dict(code_by_lab or {})
    if code_dir is not None:
        root = Path(code_dir).expanduser().resolve()
        if not root.is_dir():
            raise FileNotFoundError(f"Education code directory not found: {root}")
        guard = SafePathGuard(root)
        for lab in lab_rows:
            l_slug = str(lab["slug"])
            mod_name = infer_lab_module_name(
                l_slug,
                str(lab["test_suite_code"]),
                str(lab["held_out_test_code"]),
                manifest_json,
            )
            for rel in (f"{mod_name}.py", f"{l_slug}.py"):
                cand = guard.resolve_safe(rel, allow_nonexistent=True)
                if cand.is_file():
                    resolved_codes[l_slug] = cand.read_text(encoding="utf-8")
                    break

    if not resolved_codes and provider is None and not use_reference_solutions:
        raise ValueError(
            "educate_agent requires one of: code_dir, code_by_lab, provider, or use_reference_solutions=True"
        )

    runs: list[dict[str, Any]] = []
    passed_count = 0
    for lab in lab_rows:
        l_slug = str(lab["slug"])
        mod_name = infer_lab_module_name(
            l_slug,
            str(lab["test_suite_code"]),
            str(lab["held_out_test_code"]),
            manifest_json,
        )
        candidate = resolved_codes.get(l_slug) or resolved_codes.get(mod_name)
        if candidate is not None:
            lab_run = run_lab(
                conn,
                l_slug,
                subject_id=agent_id,
                code=candidate,
                submission_is_fixture=code_is_fixture,
            )
        elif use_reference_solutions:
            # Reference solutions are fixtures and must never be represented as earned work.
            lab_run = run_lab(
                conn,
                l_slug,
                subject_id=agent_id,
                code=str(lab["reference_solution"]),
                submission_is_fixture=True,
            )
        elif provider is not None:
            lab_run = run_lab(
                conn,
                l_slug,
                subject_id=agent_id,
                provider=provider,
                model=model or str(agent_row["base_model"]),
                allow_gpu_contend=allow_gpu_contend,
                inference_router=inference_router,
            )
        else:
            raise ValueError(f"Missing submission for laboratory {l_slug!r} in course {clean_slug!r}")

        if lab_run.passed:
            passed_count += 1
        runs.append(
            {
                "run_id": lab_run.id,
                "lab_slug": l_slug,
                "passed": lab_run.passed,
                "tests_passed": lab_run.tests_passed,
                "tests_total": lab_run.tests_total,
                "capability_class": lab_run.capability_class,
                "is_fixture": lab_run.is_fixture,
            }
        )

    ts = utc_now_iso()
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'educated', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return {
        "agent_id": agent_id,
        "course_slug": clean_slug,
        "compiled_digest": compiled["compiled_digest"],
        "labs_run": runs,
        "passed_count": passed_count,
        "total_count": len(runs),
        "lifecycle_stage": "educated",
    }


def examine_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    exam_slug: str,
    *,
    submission_dir: Path | str | None = None,
    code_by_lab: dict[str, str] | None = None,
    provider: str | None = None,
    model: str | None = None,
    allow_gpu_contend: bool | None = None,
    inference_router: InferenceRouter | None = None,
    submission_is_fixture: bool = False,
    source_receipt_ids_by_lab: dict[str, str] | None = None,
) -> ExamAttempt:
    """Stage 5 (Examine): Independently grade agent against THOTH held-out functional exam.

    Only model-authored submissions (``provider`` or receipts bound per lab) can be
    credential-eligible; operator submissions are ``unverified`` or, if flagged, ``fixture_driven``.
    """
    agent_row = _require_agent(conn, agent_id)
    attempt = grade_exam(
        conn,
        exam_slug,
        subject_id=agent_id,
        submission_dir=submission_dir,
        code_by_lab=code_by_lab,
        provider=provider,
        model=(model or str(agent_row["base_model"])) if provider is not None else None,
        allow_gpu_contend=allow_gpu_contend,
        inference_router=inference_router,
        source_is_fixture=True if submission_is_fixture else None,
        source_receipt_ids_by_lab=source_receipt_ids_by_lab,
    )
    ts = utc_now_iso()
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'examined', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return attempt


def qualify_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    exam_attempt_id: str,
    *,
    skill_slug: str | None = None,
    allow_non_credentialed_fixture: bool = False,
) -> list[Competency]:
    """Stage 6 (Qualify): Issue THOTH qualification(s) and upsert workforce competencies via MAX(proficiency)."""
    _require_agent(conn, agent_id)
    if not allow_non_credentialed_fixture:
        reasons = validate_exam_attempt_provenance(
            conn, exam_attempt_id, expected_subject_id=agent_id
        )
        if reasons:
            raise FixtureCredentialBlockedError(
                f"Blocked verified_credential qualification for agent {agent_id!r}: "
                f"exam attempt {exam_attempt_id!r} failed provenance verification ({', '.join(reasons)})"
            )

    quals: list[Qualification]
    if skill_slug is not None and skill_slug.strip():
        quals = [
            issue_qualification(
                conn,
                subject_id=agent_id,
                skill_slug=skill_slug.strip(),
                exam_attempt_id=exam_attempt_id,
                allow_non_credentialed_fixture=allow_non_credentialed_fixture,
            )
        ]
    else:
        quals = issue_course_qualifications(
            conn,
            subject_id=agent_id,
            exam_attempt_id=exam_attempt_id,
            allow_non_credentialed_fixture=allow_non_credentialed_fixture,
        )

    if not quals:
        raise ValueError(f"No skills found to qualify for exam attempt {exam_attempt_id!r}")

    competencies: list[Competency] = []
    ts = utc_now_iso()
    for qual in quals:
        skill_row = conn.execute(
            "SELECT slug FROM thoth_skills WHERE id = ?",
            (qual.skill_id,),
        ).fetchone()
        if skill_row is None:
            raise ValueError(f"Unknown skill_id {qual.skill_id!r} on qualification {qual.id!r}")
        resolved_skill_slug = str(skill_row["slug"])
        comp_id = f"comp_{uuid.uuid4().hex[:14]}"
        proficiency = validate_normalized_score(qual.score, field_name="proficiency")

        conn.execute(
            """
            INSERT INTO workforce_competencies (
                id, agent_id, skill_slug, proficiency, qualification_id,
                credential_tier, capability_class, is_fixture, established_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id, skill_slug, credential_tier) DO UPDATE SET
                proficiency = MAX(workforce_competencies.proficiency, excluded.proficiency),
                qualification_id = CASE
                    WHEN excluded.proficiency >= workforce_competencies.proficiency
                    THEN excluded.qualification_id
                    ELSE workforce_competencies.qualification_id
                END,
                capability_class = CASE
                    WHEN excluded.proficiency >= workforce_competencies.proficiency
                    THEN excluded.capability_class
                    ELSE workforce_competencies.capability_class
                END,
                established_at = excluded.established_at
            """,
            (
                comp_id,
                agent_id,
                resolved_skill_slug,
                proficiency,
                qual.id,
                qual.credential_tier,
                qual.capability_class,
                1 if qual.is_fixture else 0,
                ts,
            ),
        )
        comp_row = conn.execute(
            """
            SELECT * FROM workforce_competencies
            WHERE agent_id = ? AND skill_slug = ? AND credential_tier = ?
            """,
            (agent_id, resolved_skill_slug, qual.credential_tier),
        ).fetchone()
        assert comp_row is not None
        competencies.append(_row_to_competency(comp_row))

    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'qualified', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return competencies


def create_position(
    conn: sqlite3.Connection,
    title: str,
    required_skills: list[dict[str, Any]] | str,
    *,
    min_proficiency: float = 0.8,
    allow_fixture_hire: bool = False,
) -> Position:
    """Create a workforce position validating the required_skills_json schema."""
    clean_title = (title or "").strip()
    if not clean_title:
        raise ValueError("Position 'title' must be non-empty")
    pos_min = validate_normalized_score(min_proficiency, field_name="min_proficiency")

    parsed = json.loads(required_skills) if isinstance(required_skills, str) else required_skills
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("required_skills must be a non-empty JSON array of skill requirement objects")

    normalized_skills: list[dict[str, Any]] = []
    for idx, item in enumerate(parsed):
        if not isinstance(item, dict):
            raise ValueError(f"required_skills[{idx}] must be an object with 'skill'")
        skill_val = str(item.get("skill", "")).strip()
        if not skill_val:
            raise ValueError(f"required_skills[{idx}]['skill'] must be a non-empty string")
        raw_min = item.get("min_proficiency", pos_min)
        item_min = validate_normalized_score(
            pos_min if raw_min is None else float(raw_min),
            field_name=f"required_skills[{idx}].min_proficiency",
        )
        normalized_skills.append({"skill": skill_val, "min_proficiency": item_min})

    pos_id = f"pos_{uuid.uuid4().hex[:14]}"
    skills_json = json.dumps(normalized_skills, sort_keys=True)
    ts = utc_now_iso()

    conn.execute(
        """
        INSERT INTO workforce_positions (
            position_id, title, required_skills_json, min_proficiency,
            allow_fixture_hire, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (pos_id, clean_title, skills_json, pos_min, 1 if allow_fixture_hire else 0, ts),
    )
    conn.commit()
    return Position(
        position_id=pos_id,
        title=clean_title,
        required_skills_json=skills_json,
        min_proficiency=pos_min,
        allow_fixture_hire=bool(allow_fixture_hire),
        created_at=ts,
    )


def hire_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    position_id: str,
) -> Hire:
    """Stage 7 (Hire): Match agent competencies to position requirements; grants ZERO permissions."""
    _require_agent(conn, agent_id)
    pos_row = conn.execute(
        "SELECT * FROM workforce_positions WHERE position_id = ?",
        (position_id,),
    ).fetchone()
    if pos_row is None:
        raise ValueError(f"Unknown workforce position_id: {position_id!r}")

    allow_fixture_hire = bool(int(pos_row["allow_fixture_hire"]))
    pos_min = float(pos_row["min_proficiency"])
    reqs = json.loads(str(pos_row["required_skills_json"]))

    comp_rows = conn.execute(
        "SELECT * FROM workforce_competencies WHERE agent_id = ?",
        (agent_id,),
    ).fetchall()
    verified_by_skill: dict[str, sqlite3.Row] = {}
    fixture_by_skill: dict[str, sqlite3.Row] = {}
    for row in comp_rows:
        slug = str(row["skill_slug"])
        if str(row["credential_tier"]) == "verified_credential" and int(row["is_fixture"]) == 0:
            verified_by_skill[slug] = row
        else:
            fixture_by_skill[slug] = row

    matched_ids: list[str] = []
    used_fixture = False

    for req in reqs:
        skill_slug = str(req["skill"])
        req_min = float(req.get("min_proficiency", pos_min))

        if not allow_fixture_hire:
            vrow = verified_by_skill.get(skill_slug)
            if vrow is None:
                if skill_slug in fixture_by_skill:
                    raise FixtureCredentialBlockedError(
                        f"Agent {agent_id!r} cannot be hired for production position {position_id!r}: "
                        f"skill {skill_slug!r} only has 'non_credentialed_fixture' competency"
                    )
                raise ValueError(
                    f"Agent {agent_id!r} lacks required 'verified_credential' competency for skill {skill_slug!r}"
                )
            if float(vrow["proficiency"]) < req_min:
                raise ValueError(
                    f"Agent {agent_id!r} proficiency {float(vrow['proficiency']):.3f} for skill {skill_slug!r} "
                    f"is below required minimum {req_min:.3f}"
                )
            qrow = conn.execute(
                "SELECT exam_attempt_id FROM thoth_qualifications WHERE id = ?",
                (str(vrow["qualification_id"]),),
            ).fetchone()
            prov_reasons = (
                ["missing_backing_qualification"]
                if qrow is None
                else validate_exam_attempt_provenance(
                    conn, str(qrow["exam_attempt_id"]), expected_subject_id=agent_id
                )
            )
            if prov_reasons:
                raise FixtureCredentialBlockedError(
                    f"Agent {agent_id!r} competency {vrow['id']!r} failed runtime provenance check: "
                    f"{', '.join(prov_reasons)}"
                )
            matched_ids.append(str(vrow["id"]))
        else:
            vrow = verified_by_skill.get(skill_slug)
            frow = fixture_by_skill.get(skill_slug)
            vrow_valid = False
            if vrow is not None and float(vrow["proficiency"]) >= req_min:
                qrow = conn.execute(
                    "SELECT exam_attempt_id FROM thoth_qualifications WHERE id = ?",
                    (str(vrow["qualification_id"]),),
                ).fetchone()
                if qrow is not None and not validate_exam_attempt_provenance(
                    conn, str(qrow["exam_attempt_id"]), expected_subject_id=agent_id
                ):
                    vrow_valid = True
            if vrow is not None and vrow_valid:
                matched_ids.append(str(vrow["id"]))
            elif frow is not None and float(frow["proficiency"]) >= req_min:
                matched_ids.append(str(frow["id"]))
                used_fixture = True
            elif vrow is not None or frow is not None:
                best = max(
                    float(vrow["proficiency"]) if vrow is not None else 0.0,
                    float(frow["proficiency"]) if frow is not None else 0.0,
                )
                raise ValueError(
                    f"Agent {agent_id!r} proficiency {best:.3f} for skill {skill_slug!r} "
                    f"is below required minimum {req_min:.3f}"
                )
            else:
                raise ValueError(
                    f"Agent {agent_id!r} lacks competency for required skill {skill_slug!r}"
                )

    hire_tier = "fixture_sandbox_only" if used_fixture else "production_qualified"
    hire_id = f"hire_{uuid.uuid4().hex[:14]}"
    matched_json = json.dumps(matched_ids)
    ts = utc_now_iso()

    # Separation invariant: hiring NEVER grants execution permissions.
    conn.execute(
        """
        INSERT INTO workforce_hires (
            hire_id, agent_id, position_id, hire_tier,
            matched_competencies_json, hired_at, status
        ) VALUES (?, ?, ?, ?, ?, ?, 'active')
        """,
        (hire_id, agent_id, position_id, hire_tier, matched_json, ts),
    )
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'hired', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return Hire(
        hire_id=hire_id,
        agent_id=agent_id,
        position_id=position_id,
        hire_tier=hire_tier,
        matched_competencies_json=matched_json,
        hired_at=ts,
        status="active",
    )


def assign_agent(
    conn: sqlite3.Connection,
    hire_id: str,
    project_slug: str,
    task_description: str,
    *,
    sandbox_only: bool = False,
    task_id: str = "",
    candidate_workspace: str | Path | None = None,
    required_new_tests: Sequence[str] | None = None,
    permitted_files: Sequence[str] | None = None,
) -> Assignment:
    """Stage 8 (Assign): Enforce execution permission, retrieve pre-work memory, and assign task.

    Production assignments require a ``production_qualified`` hire holding ``execute_assignment``.
    ``sandbox_only`` assignments (status ``sandbox_assigned``) are isolated sandbox exercises that
    require only ``run_lab_sandbox`` and are the sole assignments a ``fixture_sandbox_only`` hire
    may receive.
    """
    hire_row = conn.execute(
        "SELECT * FROM workforce_hires WHERE hire_id = ?",
        (hire_id,),
    ).fetchone()
    if hire_row is None:
        raise ValueError(f"Unknown workforce hire_id: {hire_id!r}")
    if str(hire_row["status"]) != "active":
        raise PermissionDeniedError(
            f"Cannot assign to non-active hire {hire_id!r} (status={hire_row['status']!r})"
        )

    agent_id = str(hire_row["agent_id"])
    if sandbox_only:
        require_permission(conn, agent_id, "run_lab_sandbox")
        assign_status = "sandbox_assigned"
    else:
        if str(hire_row["hire_tier"]) == "fixture_sandbox_only":
            raise PermissionDeniedError(
                f"Hire {hire_id!r} is 'fixture_sandbox_only' and cannot execute project assignments"
            )
        # Fail-closed runtime provenance verification on every matched production competency.
        try:
            matched_cids = json.loads(str(hire_row["matched_competencies_json"] or "[]"))
        except json.JSONDecodeError:
            matched_cids = []
        if not matched_cids:
            raise FixtureCredentialBlockedError(
                f"Hire {hire_id!r} has no matched production competencies"
            )
        for cid in matched_cids:
            crow = conn.execute(
                """
                SELECT c.credential_tier, c.is_fixture, q.exam_attempt_id
                FROM workforce_competencies c
                JOIN thoth_qualifications q ON q.id = c.qualification_id
                WHERE c.id = ? AND c.agent_id = ?
                """,
                (str(cid), agent_id),
            ).fetchone()
            if crow is None or str(crow["credential_tier"]) != "verified_credential" or int(crow["is_fixture"]) != 0:
                raise FixtureCredentialBlockedError(
                    f"Hire {hire_id!r} matched competency {cid!r} is not a verified_credential"
                )
            prov_reasons = validate_exam_attempt_provenance(
                conn, str(crow["exam_attempt_id"]), expected_subject_id=agent_id
            )
            if prov_reasons:
                raise FixtureCredentialBlockedError(
                    f"Hire {hire_id!r} competency {cid!r} failed runtime provenance check: "
                    f"{', '.join(prov_reasons)}"
                )
        require_permission(conn, agent_id, "execute_assignment")
        assign_status = "assigned"

    clean_project = (project_slug or "").strip()
    clean_task = (task_description or "").strip()
    if not clean_project:
        raise ValueError("project_slug must be non-empty")
    if not clean_task:
        raise ValueError("task_description must be non-empty")

    hits = retrieve_pre_work_context(conn, f"{clean_project} {clean_task}", limit=5)
    memory_ids = [str(h["id"]) for h in hits]
    memory_ids_json = json.dumps(memory_ids)

    clean_task_id = str(task_id or "").strip()
    clean_ws = str(Path(candidate_workspace).expanduser().resolve()) if candidate_workspace else ""
    req_tests_json = json.dumps([str(x).strip() for x in (required_new_tests or ()) if str(x).strip()])
    perm_files_json = json.dumps([str(x).strip() for x in (permitted_files or ()) if str(x).strip()])

    assign_id = f"assign_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO workforce_assignments (
            assignment_id, hire_id, agent_id, project_slug, task_description,
            task_id, candidate_workspace, required_new_tests_json, permitted_files_json,
            pre_work_memory_ids_json, status, assigned_at, completed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)
        """,
        (
            assign_id,
            hire_id,
            agent_id,
            clean_project,
            clean_task,
            clean_task_id,
            clean_ws,
            req_tests_json,
            perm_files_json,
            memory_ids_json,
            assign_status,
            ts,
        ),
    )
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'assigned', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()
    return Assignment(
        assignment_id=assign_id,
        hire_id=hire_id,
        agent_id=agent_id,
        project_slug=clean_project,
        task_description=clean_task,
        pre_work_memory_ids_json=memory_ids_json,
        status=assign_status,
        assigned_at=ts,
        completed_at=None,
    )


def bind_assignment_execution(
    conn: sqlite3.Connection,
    assignment_id: str,
    *,
    task_id: str | None = None,
    candidate_workspace: str | Path | None = None,
    required_new_tests: Sequence[str] | None = None,
    permitted_files: Sequence[str] | None = None,
) -> None:
    """Bind authoritative task_id, candidate_workspace, required tests, and permitted files to an assignment."""
    require_workforce_fence(conn, assignment_id)
    row = conn.execute("SELECT * FROM workforce_assignments WHERE assignment_id = ?", (assignment_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown workforce assignment_id: {assignment_id!r}")
    new_tid = str(task_id).strip() if task_id is not None else str(row["task_id"] or "")
    new_ws = str(Path(candidate_workspace).expanduser().resolve()) if candidate_workspace is not None else str(row["candidate_workspace"] or "")
    new_req = (
        json.dumps([str(x).strip() for x in required_new_tests if str(x).strip()])
        if required_new_tests is not None
        else str(row["required_new_tests_json"] or "[]")
    )
    new_perm = (
        json.dumps([str(x).strip() for x in permitted_files if str(x).strip()])
        if permitted_files is not None
        else str(row["permitted_files_json"] or "[]")
    )
    conn.execute(
        """
        UPDATE workforce_assignments
        SET task_id = ?, candidate_workspace = ?, required_new_tests_json = ?, permitted_files_json = ?
        WHERE assignment_id = ?
        """,
        (new_tid, new_ws, new_req, new_perm, assignment_id),
    )
    conn.commit()


def evaluate_assignment(
    conn: sqlite3.Connection,
    assignment_id: str,
    *,
    passed: bool,
    score: float,
    capability_class: str = "deterministic_verification",
    feedback: str = "",
    improvement_action: str = "",
    artifact_digest: str = "",
    verification_receipt_id: str | None = None,
    require_verifier_receipt: bool = True,
    require_os_sandbox: bool = False,
    expected_task_id: str | None = None,
    expected_workspace: str | Path | None = None,
    expected_required_tests: Sequence[str] | None = None,
) -> Evaluation:
    """Stage 9 (Evaluate): Record evaluation, close assignment, and record verified professional experience."""
    require_workforce_fence(conn, assignment_id)
    clean_cap = (capability_class or "").strip()
    if clean_cap not in VALID_CAPABILITY_CLASSES:
        raise ValueError(
            f"Invalid capability_class {capability_class!r}; must be one of {sorted(VALID_CAPABILITY_CLASSES)}"
        )
    norm_score = validate_normalized_score(score, field_name="score")

    assign_row = conn.execute(
        """
        SELECT a.*, p.title AS position_title, ag.role_specialization, h.hire_tier
        FROM workforce_assignments a
        JOIN workforce_hires h ON h.hire_id = a.hire_id
        JOIN workforce_positions p ON p.position_id = h.position_id
        JOIN workforce_agents ag ON ag.agent_id = a.agent_id
        WHERE a.assignment_id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if assign_row is None:
        raise ValueError(f"Unknown workforce assignment_id: {assignment_id!r}")
    if str(assign_row["hire_tier"]) == "fixture_sandbox_only" and clean_cap not in (
        "fixture_driven",
        "unverified",
    ):
        raise FixtureCredentialBlockedError(
            f"Assignment {assignment_id!r} belongs to a 'fixture_sandbox_only' hire and must be "
            f"evaluated as 'fixture_driven' or 'unverified', not {clean_cap!r}"
        )

    agent_id = str(assign_row["agent_id"])
    vrid = (verification_receipt_id or "").strip() or None
    clean_art = (artifact_digest or "").strip()

    if require_verifier_receipt and passed and clean_cap not in ("fixture_driven", "unverified"):
        if vrid is None or not vrid.startswith("vrcpt_"):
            raise ValueError(
                "require_verifier_receipt=True requires a passing 'vrcpt_*' independent "
                f"verification receipt; got {verification_receipt_id!r}"
            )

    if vrid is not None:
        vrow = conn.execute(
            "SELECT * FROM verification_receipts WHERE receipt_id = ?",
            (vrid,),
        ).fetchone()
        if vrid.startswith("vrcpt_") or vrow is not None:
            if vrow is None:
                raise ValueError(f"Unknown verification_receipt_id: {vrid!r}")
            prior_eval = conn.execute(
                "SELECT eval_id FROM workforce_evaluations WHERE verification_receipt_id = ?",
                (vrid,),
            ).fetchone()
            if prior_eval is not None:
                raise ValueError(
                    f"Verification receipt {vrid!r} already bound to evaluation "
                    f"{prior_eval['eval_id']!r}; replay blocked"
                )
            expected_diff = str(vrow["source_diff_sha256"] or "")
            if clean_art and clean_art != expected_diff:
                if passed:
                    raise ValueError(
                        f"artifact_digest {clean_art!r} mismatches verification receipt "
                        f"source_diff_sha256 {expected_diff!r}"
                    )
            elif not clean_art:
                clean_art = expected_diff
            if passed:
                bound_tid = str(assign_row["task_id"] or "").strip() if "task_id" in assign_row.keys() else ""
                bound_ws = str(assign_row["candidate_workspace"] or "").strip() if "candidate_workspace" in assign_row.keys() else ""
                try:
                    bound_reqs_raw = (
                        json.loads(str(assign_row["required_new_tests_json"] or "[]"))
                        if "required_new_tests_json" in assign_row.keys()
                        else []
                    )
                except (json.JSONDecodeError, TypeError):
                    bound_reqs_raw = []
                bound_reqs = [str(x).strip() for x in bound_reqs_raw if str(x).strip()] if isinstance(bound_reqs_raw, list) else []

                if require_os_sandbox and clean_cap not in ("fixture_driven", "unverified"):
                    if str(vrow["sandbox_mode"]) != "bwrap_isolated":
                        raise ValueError(
                            f"Verification receipt {vrid!r} sandbox_mode {vrow['sandbox_mode']!r} is not "
                            "OS-isolated ('bwrap_isolated' required)"
                        )
                if bound_tid:
                    actual_tid = str(vrow["task_id"])
                    if not (actual_tid == bound_tid or actual_tid.startswith(f"{bound_tid}_it")):
                        raise ValueError(
                            f"Verification receipt {vrid!r} task_id {actual_tid!r} mismatches "
                            f"assignment task_id {bound_tid!r}"
                        )
                if expected_task_id is not None and str(vrow["task_id"]) != str(expected_task_id).strip():
                    raise ValueError(
                        f"Verification receipt {vrid!r} task_id {vrow['task_id']!r} mismatches "
                        f"expected_task_id {expected_task_id!r}"
                    )
                if bound_ws:
                    actual_ws = Path(str(vrow["workspace_path"])).resolve()
                    req_bound_ws = Path(bound_ws).expanduser().resolve()
                    if actual_ws != req_bound_ws:
                        raise ValueError(
                            f"Verification receipt {vrid!r} workspace {str(actual_ws)!r} mismatches "
                            f"assignment candidate_workspace {str(req_bound_ws)!r}"
                        )
                if expected_workspace is not None:
                    actual_ws = Path(str(vrow["workspace_path"])).resolve()
                    req_ws = Path(expected_workspace).expanduser().resolve()
                    if actual_ws != req_ws:
                        raise ValueError(
                            f"Verification receipt {vrid!r} workspace {str(actual_ws)!r} mismatches "
                            f"expected_workspace {str(req_ws)!r}"
                        )
                checks_ok = (
                    str(vrow["outcome_class"]) == "passed"
                    and int(vrow["returncode"]) == 0
                    and int(vrow["collected_tests"]) >= 1
                    and int(vrow["protected_test_tampered"]) == 0
                    and bool(expected_diff.strip())
                )
                req_items_by_path: dict[str, dict[str, Any]] = {}
                if checks_ok:
                    try:
                        req_items = json.loads(str(vrow["required_new_tests_json"] or "[]"))
                    except (json.JSONDecodeError, TypeError):
                        req_items = None
                    if not isinstance(req_items, list):
                        checks_ok = False
                    else:
                        for item in req_items:
                            if not isinstance(item, dict) or not (
                                bool(item.get("exists"))
                                and int(item.get("collected", 0)) >= 1
                                and int(item.get("passed", 0)) >= 1
                                and int(item.get("failed", 0)) == 0
                                and int(item.get("errors", 0)) == 0
                                and int(item.get("returncode", -1)) == 0
                            ):
                                checks_ok = False
                                break
                            req_items_by_path[str(item.get("path") or "").strip()] = item
                effective_req_tests = list(
                    dict.fromkeys(
                        bound_reqs + [str(p).strip() for p in (expected_required_tests or ()) if str(p).strip()]
                    )
                )
                if checks_ok and effective_req_tests:
                    for req_path in effective_req_tests:
                        if req_path not in req_items_by_path:
                            checks_ok = False
                            break
                if not checks_ok:
                    raise ValueError(
                        f"Verification receipt {vrid!r} failed independent checks "
                        f"(outcome_class={vrow['outcome_class']}, returncode={vrow['returncode']}, "
                        f"collected_tests={vrow['collected_tests']}, "
                        f"protected_test_tampered={vrow['protected_test_tampered']}); "
                        f"cannot record passed=True"
                    )
    else:
        checks_ok = False

    verified_by_receipt = bool(
        passed and vrid is not None and vrid.startswith("vrcpt_") and checks_ok
    )

    retrieve_pre_work_context(
        conn,
        f"{assign_row['project_slug']} {assign_row['task_description']} {feedback}",
        limit=5,
    )

    eval_id = f"eval_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO workforce_evaluations (
            eval_id, assignment_id, agent_id, passed, score,
            capability_class, feedback, improvement_action,
            artifact_digest, verification_receipt_id, evaluated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            eval_id,
            assignment_id,
            agent_id,
            1 if passed else 0,
            norm_score,
            clean_cap,
            feedback,
            improvement_action,
            clean_art,
            vrid,
            ts,
        ),
    )
    conn.execute(
        """
        UPDATE workforce_assignments
        SET status = 'completed', completed_at = ?
        WHERE assignment_id = ?
        """,
        (ts, assignment_id),
    )
    conn.execute(
        "UPDATE workforce_agents SET lifecycle_stage = 'evaluated', updated_at = ? WHERE agent_id = ?",
        (ts, agent_id),
    )
    conn.commit()

    if passed and clean_cap not in ("fixture_driven", "unverified") and verified_by_receipt:
        role_title = str(assign_row["position_title"] or assign_row["role_specialization"])
        outcome = feedback.strip() or f"Completed assignment {assignment_id} (score={norm_score:.4f})"
        record_professional_experience(
            conn,
            subject_id=agent_id,
            project_name=str(assign_row["project_slug"]),
            role_title=role_title,
            outcome=outcome,
            artifact_digest=clean_art,
            verified_by_eval_id=eval_id,
        )

    return Evaluation(
        eval_id=eval_id,
        assignment_id=assignment_id,
        agent_id=agent_id,
        passed=bool(passed),
        score=norm_score,
        capability_class=clean_cap,
        feedback=feedback,
        improvement_action=improvement_action,
        evaluated_at=ts,
    )


def improve_agent(
    conn: sqlite3.Connection,
    agent_id: str,
    eval_id: str,
    *,
    lesson_learned: str | None = None,
) -> dict[str, Any]:
    """Stage 10 (Improve): Persist experience & institutional memory and update agent synthesis config."""
    agent_row = _require_agent(conn, agent_id)
    eval_row = conn.execute(
        "SELECT * FROM workforce_evaluations WHERE eval_id = ?",
        (eval_id,),
    ).fetchone()
    if eval_row is None:
        raise ValueError(f"Unknown workforce eval_id: {eval_id!r}")
    if eval_id in get_quarantined_ids(conn, "workforce_evaluations"):
        raise ValueError(f"Evaluation {eval_id!r} is quarantined and cannot be promoted")
    if str(eval_row["agent_id"]) != agent_id:
        raise ValueError(
            f"Evaluation {eval_id!r} belongs to agent {eval_row['agent_id']!r}, not {agent_id!r}"
        )

    assign_row = conn.execute(
        "SELECT * FROM workforce_assignments WHERE assignment_id = ?",
        (str(eval_row["assignment_id"]),),
    ).fetchone()
    if assign_row is None:
        raise ValueError(f"Assignment {eval_row['assignment_id']!r} not found for evaluation {eval_id!r}")

    passed = bool(int(eval_row["passed"]))
    score = float(eval_row["score"])
    cap_class = str(eval_row["capability_class"])
    project_slug = str(assign_row["project_slug"])
    task_desc = str(assign_row["task_description"])
    mem_category = "successful_solutions" if passed else "failed_approaches"

    resolved_lesson = (
        (lesson_learned or "").strip()
        or str(eval_row["improvement_action"]).strip()
        or str(eval_row["feedback"]).strip()
        or f"{'Succeeded' if passed else 'Failed'} on {project_slug}: {task_desc}"
    )

    ts = utc_now_iso()
    mem_id = f"mem_{uuid.uuid4().hex[:14]}"
    mem_title = f"[{project_slug}] {agent_row['name']} ({'solution' if passed else 'failure'} lesson)"
    mem_content = (
        f"Project: {project_slug}\n"
        f"Task: {task_desc}\n"
        f"Score: {score:.4f} (passed={passed}, capability_class={cap_class})\n"
        f"Lesson: {resolved_lesson}"
    )
    tags_json = json.dumps([project_slug, agent_id, mem_category])

    is_fixture_mem = 1 if cap_class == "fixture_driven" else 0
    conn.execute(
        """
        INSERT INTO memory_entries (
            id, category, title, content, source_ref, tags_json,
            confidence, status, stale_after_s, revalidated_at,
            capability_class, is_fixture, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', NULL, ?, ?, ?, ?, ?)
        """,
        (
            mem_id,
            mem_category,
            mem_title,
            mem_content,
            f"workforce_eval:{eval_id}",
            tags_json,
            score,
            ts,
            cap_class,
            is_fixture_mem,
            ts,
            ts,
        ),
    )
    conn.execute(
        """
        INSERT INTO memory_history (
            id, entry_id, old_content, new_content, event,
            actor_id, role, is_deleted, created_at
        ) VALUES (?, ?, NULL, ?, 'ADD', ?, 'workforce_improve', 0, ?)
        """,
        (f"mhist_{uuid.uuid4().hex[:14]}", mem_id, mem_content, agent_id, ts),
    )

    exp_rec_id = f"xrec_{uuid.uuid4().hex[:14]}"
    conn.execute(
        """
        INSERT INTO experience_records (
            id, agent_id, task_type, context_summary, action_summary,
            outcome, score, capability_class, lesson_learned,
            promoted_memory_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            exp_rec_id,
            agent_id,
            project_slug,
            task_desc,
            str(eval_row["feedback"]).strip() or f"Assignment {assign_row['assignment_id']}",
            "passed" if passed else "failed",
            score,
            cap_class,
            resolved_lesson,
            mem_id,
            ts,
        ),
    )

    try:
        cfg = json.loads(str(agent_row["synthesis_config_json"] or "{}"))
        if not isinstance(cfg, dict):
            cfg = {}
    except json.JSONDecodeError:
        cfg = {}

    iteration = int(cfg.get("improvement_iteration", 0)) + 1
    focus_areas = cfg.get("focus_areas", [])
    if not isinstance(focus_areas, list):
        focus_areas = []
    focus_item = str(eval_row["improvement_action"]).strip() or resolved_lesson
    if focus_item and focus_item not in focus_areas:
        focus_areas.append(focus_item)

    cfg["improvement_iteration"] = iteration
    cfg["last_eval_id"] = eval_id
    cfg["focus_areas"] = focus_areas
    cfg_json = json.dumps(cfg, sort_keys=True)

    conn.execute(
        """
        UPDATE workforce_agents
        SET synthesis_config_json = ?,
            lifecycle_stage = 'improved',
            updated_at = ?
        WHERE agent_id = ?
        """,
        (cfg_json, ts, agent_id),
    )
    conn.commit()
    updated_agent = _row_to_agent(_require_agent(conn, agent_id))
    return {
        "agent_id": agent_id,
        "lifecycle_stage": updated_agent.lifecycle_stage,
        "improvement_iteration": iteration,
        "last_eval_id": eval_id,
        "focus_areas": focus_areas,
        "experience_record_id": exp_rec_id,
        "memory_entry_id": mem_id,
        "memory_category": mem_category,
        "synthesis_config_json": updated_agent.synthesis_config_json,
    }


def get_status(conn: sqlite3.Connection, agent_id: str | None = None) -> dict[str, Any]:
    """Return persistent workforce state (agents, assessments, competencies, hires, permissions, assignments, evaluations)."""
    if agent_id is not None:
        _require_agent(conn, agent_id)
        agents = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_agents WHERE agent_id = ?",
                (agent_id,),
            ).fetchall()
        ]
        assessments = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_assessments WHERE agent_id = ? ORDER BY created_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        competencies = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_competencies WHERE agent_id = ? ORDER BY established_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        hires = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_hires WHERE agent_id = ? ORDER BY hired_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        permissions = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_execution_permissions WHERE agent_id = ? ORDER BY granted_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        assignments = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_assignments WHERE agent_id = ? ORDER BY assigned_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        evaluations = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM workforce_evaluations WHERE agent_id = ? ORDER BY evaluated_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        experience_records = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM experience_records WHERE agent_id = ? ORDER BY created_at DESC",
                (agent_id,),
            ).fetchall()
        ]
        return {
            "agent": agents[0],
            "agents": agents,
            "assessments": assessments,
            "competencies": competencies,
            "hires": hires,
            "permissions": permissions,
            "assignments": assignments,
            "evaluations": evaluations,
            "experience_records": experience_records,
        }

    return {
        "agents": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_agents ORDER BY created_at DESC, name ASC").fetchall()
        ],
        "assessments": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_assessments ORDER BY created_at DESC").fetchall()
        ],
        "competencies": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_competencies ORDER BY established_at DESC").fetchall()
        ],
        "positions": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_positions ORDER BY created_at DESC").fetchall()
        ],
        "hires": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_hires ORDER BY hired_at DESC").fetchall()
        ],
        "permissions": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_execution_permissions ORDER BY granted_at DESC").fetchall()
        ],
        "assignments": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_assignments ORDER BY assigned_at DESC").fetchall()
        ],
        "evaluations": [
            dict(r)
            for r in conn.execute("SELECT * FROM workforce_evaluations ORDER BY evaluated_at DESC").fetchall()
        ],
        "experience_records": [
            dict(r)
            for r in conn.execute("SELECT * FROM experience_records ORDER BY created_at DESC").fetchall()
        ],
    }


def _ensure_quarantine_entry(
    conn: sqlite3.Connection,
    *,
    target_table: str,
    target_id: str,
    reason: str,
    quarantined_by: str,
    created_at: str,
) -> bool:
    existing = conn.execute(
        "SELECT id FROM provenance_quarantine WHERE target_table = ? AND target_id = ?",
        (target_table, target_id),
    ).fetchone()
    if existing is not None:
        return False
    conn.execute(
        """
        INSERT INTO provenance_quarantine (
            id, target_table, target_id, reason, quarantined_by, created_at
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            f"pq_{uuid.uuid4().hex[:14]}",
            target_table,
            target_id,
            reason,
            quarantined_by,
            created_at,
        ),
    )
    return True


def quarantine_evaluation(
    conn: sqlite3.Connection,
    eval_id: str,
    reason: str,
    *,
    quarantined_by: str = "auditor",
) -> dict[str, Any]:
    """Quarantine an unverified/suspect evaluation and all descendant experience & memory rows."""
    clean_eval_id = (eval_id or "").strip()
    clean_reason = (reason or "").strip()
    clean_by = (quarantined_by or "").strip() or "auditor"
    if not clean_reason:
        raise ValueError("Quarantine reason must be non-empty")

    eval_row = conn.execute(
        "SELECT eval_id, agent_id FROM workforce_evaluations WHERE eval_id = ?",
        (clean_eval_id,),
    ).fetchone()
    if eval_row is None:
        raise ValueError(f"Unknown workforce eval_id: {eval_id!r}")

    ts = utc_now_iso()
    _ensure_quarantine_entry(
        conn,
        target_table="workforce_evaluations",
        target_id=clean_eval_id,
        reason=clean_reason,
        quarantined_by=clean_by,
        created_at=ts,
    )

    prof_rows = conn.execute(
        "SELECT id FROM thoth_professional_experience WHERE verified_by_eval_id = ?",
        (clean_eval_id,),
    ).fetchall()
    prof_ids = [str(r["id"]) for r in prof_rows]
    for pid in prof_ids:
        _ensure_quarantine_entry(
            conn,
            target_table="thoth_professional_experience",
            target_id=pid,
            reason=f"descendant of quarantined {clean_eval_id}: {clean_reason}",
            quarantined_by=clean_by,
            created_at=ts,
        )

    mem_rows = conn.execute(
        "SELECT id FROM memory_entries WHERE source_ref = ?",
        (f"workforce_eval:{clean_eval_id}",),
    ).fetchall()
    mem_ids = [str(r["id"]) for r in mem_rows]
    for mid in mem_ids:
        _ensure_quarantine_entry(
            conn,
            target_table="memory_entries",
            target_id=mid,
            reason=f"promoted from quarantined {clean_eval_id}: {clean_reason}",
            quarantined_by=clean_by,
            created_at=ts,
        )
        conn.execute(
            """
            UPDATE memory_entries
            SET status = 'superseded', updated_at = ?
            WHERE id = ? AND status IN ('active', 'stale')
            """,
            (ts, mid),
        )

    exp_rec_ids: list[str] = []
    if mem_ids:
        placeholders = ", ".join("?" for _ in mem_ids)
        xrows = conn.execute(
            f"SELECT id FROM experience_records WHERE promoted_memory_id IN ({placeholders})",
            mem_ids,
        ).fetchall()
        exp_rec_ids = [str(r["id"]) for r in xrows]
        for xid in exp_rec_ids:
            _ensure_quarantine_entry(
                conn,
                target_table="experience_records",
                target_id=xid,
                reason=f"promoted memory quarantined for {clean_eval_id}: {clean_reason}",
                quarantined_by=clean_by,
                created_at=ts,
            )

    conn.commit()
    return {
        "eval_id": clean_eval_id,
        "agent_id": str(eval_row["agent_id"]),
        "reason": clean_reason,
        "quarantined_by": clean_by,
        "prof_experience_ids": prof_ids,
        "memory_ids": mem_ids,
        "experience_record_ids": exp_rec_ids,
    }


HOST_OLLAMA_ENVELOPE: dict[str, Any] = {
    "num_parallel": 1,
    "max_loaded_models": 1,
    "kv_cache_type": "q8_0",
    "flash_attention": True,
    "wsl_memory_ceiling_gib": 10,
}

CANONICAL_WORKFORCE_SPEC: tuple[dict[str, Any], ...] = (
    {
        "agent_id": "agent_horus_pi",
        "role_key": "pi",
        "name": "Pi",
        "engine_id": "pi",
        "qualified_role": "planning",
        "role_specialization": "Autonomous Mission Decomposition & DAG Planning Engineer",
        "kind": "engine",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_opencode",
        "role_key": "opencode",
        "name": "OpenCode",
        "engine_id": "opencode",
        "qualified_role": "implementation",
        "role_specialization": "Scoped Polyglot Implementation Engineer",
        "kind": "engine",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_aider",
        "role_key": "aider",
        "name": "Aider",
        "engine_id": "aider",
        "qualified_role": "implementation",
        "role_specialization": "Scoped Repository Diff & Implementation Engineer",
        "kind": "engine",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_vibe",
        "role_key": "vibe",
        "name": "Mistral Vibe",
        "engine_id": "vibe",
        "qualified_role": "read_only_review",
        "role_specialization": "Independent Read-Only Peer Review & Defect Audit Engineer",
        "kind": "engine",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_qca",
        "role_key": "qca",
        "name": "QCA",
        "engine_id": "horus_qca",
        "qualified_role": "deterministic_verification",
        "role_specialization": "Independent Deterministic Quality Control & Verification Authority",
        "kind": "authority",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_thoth",
        "role_key": "thoth",
        "name": "THOTH",
        "engine_id": "thoth",
        "qualified_role": "competency_qualification",
        "role_specialization": "Agentic Competency & Sealed Examination Qualification Service",
        "kind": "authority",
        "optional": False,
    },
    {
        "agent_id": "agent_horus_goose",
        "role_key": "goose",
        "name": "Goose",
        "engine_id": "goose",
        "qualified_role": "implementation",
        "role_specialization": "Optional External Implementation Worker (Unavailable Unless Discovered & Qualified)",
        "kind": "engine",
        "optional": True,
    },
)

WORKFORCE_ROSTER_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS workforce_roster (
    agent_id TEXT PRIMARY KEY,
    role_key TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    engine_id TEXT NOT NULL,
    qualified_role TEXT NOT NULL,
    role_specialization TEXT NOT NULL,
    base_model TEXT NOT NULL,
    identity_sha256 TEXT NOT NULL,
    available INTEGER NOT NULL DEFAULT 0 CHECK (available IN (0,1)),
    availability_status TEXT NOT NULL,
    qualification_status TEXT NOT NULL,
    qualified_competencies INTEGER NOT NULL DEFAULT 0,
    total_competencies INTEGER NOT NULL DEFAULT 0,
    missions_participated INTEGER NOT NULL DEFAULT 0,
    missions_verified INTEGER NOT NULL DEFAULT 0,
    last_task_id TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


def ensure_persistent_workforce_roster(
    conn: sqlite3.Connection,
    *,
    available_engines: Sequence[dict[str, Any]] | None = None,
    installed_tags: dict[str, Any] | None = None,
    default_model: str = "qwen25c-7b-16k:latest",
    sync_workforce_agents: bool = False,
) -> list[dict[str, Any]]:
    """Idempotently persist and reconcile the canonical HORUS engineering workforce roster."""
    from horus.engines.registry import discover_all_engines
    from horus.thoth.competencies import inspect_pairing_qualifications
    from horus.thoth.team_qualification import recommended_model_for_engine

    conn.executescript(WORKFORCE_ROSTER_SCHEMA_SQL)
    engines_list = list(available_engines) if available_engines is not None else discover_all_engines()
    by_engine = {str(e.get("engine_id")): e for e in engines_list}
    now = utc_now_iso()

    existing_rows = {
        str(r["agent_id"]): dict(r)
        for r in conn.execute("SELECT * FROM workforce_roster").fetchall()
    }
    out: list[dict[str, Any]] = []

    for spec in CANONICAL_WORKFORCE_SPEC:
        aid = str(spec["agent_id"])
        eid = str(spec["engine_id"])
        prev = existing_rows.get(aid)
        created_at = str(prev["created_at"]) if prev else now
        identity_payload = json.dumps(
            {
                "agent_id": aid,
                "engine_id": eid,
                "name": spec["name"],
                "qualified_role": spec["qualified_role"],
                "role_key": spec["role_key"],
            },
            sort_keys=True,
        )
        identity_sha = str(prev["identity_sha256"]) if prev else sha256_text(identity_payload)

        if spec["kind"] == "authority":
            base_model = "deterministic"
            is_avail = True
            avail_status = "READY"
            qual_status = "AUTHORITY_ACTIVE"
            qual_n = 0
            total_n = 0
        else:
            meta = by_engine.get(eid) or {}
            raw_avail = bool(meta.get("available"))
            base_model = recommended_model_for_engine(
                eid, installed_tags=installed_tags, default_model=default_model
            )
            digest = str(((installed_tags or {}).get(base_model) or {}).get("digest") or "") or None
            qinfo = inspect_pairing_qualifications(
                conn,
                engine_id=eid,
                model=base_model,
                current_model_digest=digest,
            )
            comps = qinfo.get("competencies") or {}
            qual_n = sum(
                1 for v in comps.values() if isinstance(v, dict) and v.get("status") == "QUALIFIED"
            )
            total_n = len(comps)
            if spec.get("optional") and (not raw_avail or qual_n == 0):
                # Goose remains unavailable unless both discovered AND THOTH-qualified.
                is_avail = False
                avail_status = "UNAVAILABLE"
                qual_status = (
                    "DISCOVERED_UNQUALIFIED"
                    if raw_avail
                    else str(meta.get("unavailable_reason") or "NOT_DISCOVERED")
                )[:120]
            else:
                is_avail = raw_avail
                avail_status = (
                    "READY"
                    if raw_avail
                    else str(meta.get("unavailable_reason") or meta.get("status") or "UNAVAILABLE")[:120]
                )
                qual_status = "QUALIFIED" if qual_n > 0 else ("UNPROBED" if raw_avail else "UNAVAILABLE")

        participated = int(prev["missions_participated"]) if prev else 0
        verified = int(prev["missions_verified"]) if prev else 0
        last_tid = str(prev["last_task_id"]) if prev else ""

        conn.execute(
            """
            INSERT INTO workforce_roster (
                agent_id, role_key, name, engine_id, qualified_role, role_specialization,
                base_model, identity_sha256, available, availability_status,
                qualification_status, qualified_competencies, total_competencies,
                missions_participated, missions_verified, last_task_id, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(agent_id) DO UPDATE SET
                base_model = excluded.base_model,
                available = excluded.available,
                availability_status = excluded.availability_status,
                qualification_status = excluded.qualification_status,
                qualified_competencies = excluded.qualified_competencies,
                total_competencies = excluded.total_competencies,
                updated_at = excluded.updated_at
            """,
            (
                aid,
                spec["role_key"],
                spec["name"],
                eid,
                spec["qualified_role"],
                spec["role_specialization"],
                base_model,
                identity_sha,
                1 if is_avail else 0,
                avail_status,
                qual_status,
                qual_n,
                total_n,
                participated,
                verified,
                last_tid,
                created_at,
                now,
            ),
        )

        if sync_workforce_agents and is_avail:
            existing_ag = conn.execute(
                "SELECT agent_id FROM workforce_agents WHERE agent_id = ? OR name = ?",
                (aid, spec["name"]),
            ).fetchone()
            if existing_ag is None:
                cfg_json = json.dumps(
                    {
                        "engine_id": eid,
                        "qualified_role": spec["qualified_role"],
                        "harness_agnostic": True,
                    },
                    sort_keys=True,
                )
                conn.execute(
                    """
                    INSERT INTO workforce_agents (
                        agent_id, name, role_specialization, base_model, provider_hint,
                        synthesis_config_json, lifecycle_stage, identity_sha256,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, 'recruited', ?, ?, ?)
                    """,
                    (
                        aid,
                        spec["name"],
                        spec["role_specialization"],
                        base_model,
                        "deterministic" if base_model == "deterministic" else "ollama",
                        cfg_json,
                        identity_sha,
                        created_at,
                        now,
                    ),
                )

        out.append(
            {
                "agent_id": aid,
                "role_key": spec["role_key"],
                "name": spec["name"],
                "engine_id": eid,
                "qualified_role": spec["qualified_role"],
                "role_specialization": spec["role_specialization"],
                "base_model": base_model,
                "identity_sha256": identity_sha,
                "available": is_avail,
                "availability_status": avail_status,
                "qualification_status": qual_status,
                "qualified_competencies": qual_n,
                "total_competencies": total_n,
                "missions_participated": participated,
                "missions_verified": verified,
                "last_task_id": last_tid,
                "created_at": created_at,
                "updated_at": now,
            }
        )

    conn.commit()
    return out


def record_workforce_mission_completion(
    conn: sqlite3.Connection | None,
    *,
    task_id: str,
    participants: Sequence[dict[str, Any]],
    accepted: bool,
) -> None:
    """Update persistent workforce roster participation & verified mission counters."""
    if conn is None:
        return
    conn.executescript(WORKFORCE_ROSTER_SCHEMA_SQL)
    now = utc_now_iso()
    seen_engines = {
        str(p.get("engine_id") or "").strip()
        for p in participants
        if isinstance(p, dict) and str(p.get("engine_id") or "").strip()
    }
    # Independent QCA and THOTH roster selection participate in every governed TEAM run.
    seen_engines.update({"horus_qca", "thoth"})
    for eid in seen_engines:
        conn.execute(
            """
            UPDATE workforce_roster
            SET missions_participated = missions_participated + 1,
                missions_verified = missions_verified + ?,
                last_task_id = ?,
                updated_at = ?
            WHERE engine_id = ?
            """,
            (1 if accepted else 0, task_id, now, eid),
        )
    conn.commit()


def list_persistent_team_missions(
    conn: sqlite3.Connection | None,
    *,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Load persisted TEAM mission history across runtime restarts."""
    if conn is None:
        return []
    from horus.quality.team_orchestrator import ensure_team_tables

    ensure_team_tables(conn)
    rows = conn.execute(
        """
        SELECT m.task_id, m.plan_digest, m.objective, m.outcome, m.accepted,
               m.capability_class, m.is_fixture, m.verification_receipt_id,
               m.acceptance_receipt_id, m.participants_json, m.changed_files_json,
               m.summary_text, m.wall_s, m.recorded_at,
               p.planner, p.reviewer
        FROM team_mission_runs m
        LEFT JOIN team_plans p ON p.parent_task_id = m.task_id
        ORDER BY m.recorded_at DESC
        LIMIT ?
        """,
        (max(1, min(int(limit), 100)),),
    ).fetchall()
    missions: list[dict[str, Any]] = []
    for r in rows:
        try:
            participants = json.loads(str(r["participants_json"] or "[]"))
        except json.JSONDecodeError:
            participants = []
        try:
            changed = json.loads(str(r["changed_files_json"] or "[]"))
        except json.JSONDecodeError:
            changed = []
        missions.append(
            {
                "task_id": str(r["task_id"]),
                "plan_digest": str(r["plan_digest"]),
                "objective": str(r["objective"]),
                "outcome": str(r["outcome"]),
                "accepted": bool(int(r["accepted"])),
                "capability_class": str(r["capability_class"]),
                "is_fixture": bool(int(r["is_fixture"])),
                "verification_receipt_id": r["verification_receipt_id"],
                "acceptance_receipt_id": r["acceptance_receipt_id"],
                "planner": r["planner"] or "",
                "reviewer": r["reviewer"] or "",
                "participants": participants if isinstance(participants, list) else [],
                "changed_files": changed if isinstance(changed, list) else [],
                "summary_text": str(r["summary_text"] or ""),
                "wall_s": float(r["wall_s"] or 0.0),
                "recorded_at": str(r["recorded_at"]),
            }
        )
    return missions
