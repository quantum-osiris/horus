# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Experience extraction & JSONL dataset preparation (contextual vs SFT/RL)."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.nemo_schema import NeMoRolloutRecord, filter_training_rollouts
from horus.db import get_quarantined_ids
from horus.memory.retrieval import is_row_stale, parse_tags_json
from horus.thoth.grader import verify_receipt_attestation

VALID_EXPORT_MODES: tuple[str, ...] = ("contextual", "sft_rl")

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sb_secret_[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def _contains_secret(text: str) -> bool:
    return any(pat.search(text or "") for pat in _SECRET_PATTERNS)


def _assign_split(key: str) -> str:
    bucket = int.from_bytes(hashlib.sha256(key.encode("utf-8")).digest()[:4], "big") % 100
    if bucket < 80:
        return "train"
    if bucket < 90:
        return "validation"
    return "test"


def _apply_hygiene_and_splits(
    items: Sequence[dict[str, Any]],
    *,
    key_fn: Callable[[dict[str, Any]], str],
    holdouts: set[str],
    source_revision: str,
    rights_status: str,
) -> tuple[list[dict[str, Any]], int, int, dict[str, int]]:
    kept: list[dict[str, Any]] = []
    holdout_excluded = 0
    secret_filtered = 0
    splits: Counter[str] = Counter()
    for item in items:
        key = key_fn(item)
        if holdouts and any(h and h in key for h in holdouts):
            holdout_excluded += 1
            continue
        blob = json.dumps(item, sort_keys=True)
        if _contains_secret(blob):
            secret_filtered += 1
            continue
        split = _assign_split(key)
        enriched = dict(item)
        enriched["split"] = split
        enriched["lineage"] = {
            "source_revision": source_revision,
            "rights_status": rights_status,
        }
        kept.append(enriched)
        splits[split] += 1
    return kept, holdout_excluded, secret_filtered, dict(splits)


def _clamp_reward(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def _verified_receipt_passes(conn: sqlite3.Connection, vrid: str | None) -> bool:
    """Return True if vrid is absent/legacy or matches a clean passing verification_receipts row."""
    if not vrid or not str(vrid).startswith("vrcpt_"):
        return True
    try:
        row = conn.execute(
            """
            SELECT outcome_class, returncode, collected_tests, protected_test_tampered
            FROM verification_receipts
            WHERE receipt_id = ?
            """,
            (str(vrid),),
        ).fetchone()
    except sqlite3.OperationalError:
        return False
    if row is None:
        return False
    return (
        str(row["outcome_class"]) == "passed"
        and int(row["returncode"]) == 0
        and int(row["collected_tests"]) >= 1
        and int(row["protected_test_tampered"]) == 0
    )


def _export_contextual(
    conn: sqlite3.Connection,
    out_path: Path,
    *,
    include_fixtures: bool,
    holdout_ids: set[str] | None = None,
    source_revision: str = "unknown",
    rights_status: str = "internal_verified",
) -> dict[str, Any]:
    """Export institutional memory and verified experience records for prompt context injection."""
    now = datetime.now(timezone.utc)
    records: list[dict[str, Any]] = []
    excluded_count = 0
    q_mem = get_quarantined_ids(conn, "memory_entries")
    q_exp = get_quarantined_ids(conn, "experience_records")
    q_prof = get_quarantined_ids(conn, "thoth_professional_experience")
    q_eval = get_quarantined_ids(conn, "workforce_evaluations")

    mem_rows = conn.execute(
        """
        SELECT id, category, title, content, source_ref, tags_json,
               confidence, status, stale_after_s, revalidated_at,
               capability_class, is_fixture, created_at, updated_at
        FROM memory_entries
        WHERE status IN ('active', 'stale')
        ORDER BY category ASC, updated_at DESC, id ASC
        """
    ).fetchall()

    for row in mem_rows:
        if str(row["id"]) in q_mem:
            excluded_count += 1
            continue
        mem_cap = str(row["capability_class"]) if "capability_class" in row.keys() else "unverified"
        mem_fix = (bool(int(row["is_fixture"])) if "is_fixture" in row.keys() else False) or (
            mem_cap == "fixture_driven"
        )
        if not include_fixtures and mem_fix:
            excluded_count += 1
            continue
        stale_flag = is_row_stale(row, now)
        tags = parse_tags_json(row["tags_json"])
        stale_prefix = "[STALE] " if stale_flag else ""
        prompt_context = f"[{row['category']}] {stale_prefix}{row['title']}: {row['content']}"
        records.append(
            {
                "record_type": "contextual_memory",
                "learning_mode": "contextual",
                "id": str(row["id"]),
                "category": str(row["category"]),
                "title": str(row["title"]),
                "content": str(row["content"]),
                "source_ref": str(row["source_ref"] or ""),
                "tags": tags,
                "confidence": float(row["confidence"]),
                "status": "stale" if stale_flag else str(row["status"]),
                "is_stale": stale_flag,
                "capability_class": "fixture_driven" if mem_fix else mem_cap,
                "is_fixture": mem_fix,
                "prompt_context": prompt_context,
                "created_at": str(row["created_at"]),
                "updated_at": str(row["updated_at"]),
            }
        )

    exp_rows = conn.execute(
        """
        SELECT id, agent_id, task_type, context_summary, action_summary,
               outcome, score, capability_class, lesson_learned,
               promoted_memory_id, created_at
        FROM experience_records
        ORDER BY created_at DESC, id ASC
        """
    ).fetchall()

    for row in exp_rows:
        if str(row["id"]) in q_exp or (
            row["promoted_memory_id"] and str(row["promoted_memory_id"]) in q_mem
        ):
            excluded_count += 1
            continue
        cap = str(row["capability_class"])
        is_fix = cap == "fixture_driven"
        if not include_fixtures and cap in ("fixture_driven", "unverified"):
            excluded_count += 1
            continue
        prompt_context = (
            f"[experience:{row['task_type']}] agent={row['agent_id']} "
            f"outcome={row['outcome']} score={float(row['score']):.4f} | "
            f"Lesson: {row['lesson_learned']}"
        )
        records.append(
            {
                "record_type": "contextual_experience",
                "learning_mode": "contextual",
                "id": str(row["id"]),
                "agent_id": str(row["agent_id"]),
                "task_type": str(row["task_type"]),
                "context_summary": str(row["context_summary"]),
                "action_summary": str(row["action_summary"]),
                "outcome": str(row["outcome"]),
                "score": float(row["score"]),
                "capability_class": cap,
                "is_fixture": is_fix,
                "lesson_learned": str(row["lesson_learned"]),
                "promoted_memory_id": row["promoted_memory_id"],
                "prompt_context": prompt_context,
                "created_at": str(row["created_at"]),
            }
        )

    prof_rows = conn.execute(
        """
        SELECT id, subject_id, project_name, role_title, outcome,
               artifact_digest, verified_by_eval_id, recorded_at
        FROM thoth_professional_experience
        ORDER BY recorded_at DESC, id ASC
        """
    ).fetchall()
    for row in prof_rows:
        eval_ref = str(row["verified_by_eval_id"]) if row["verified_by_eval_id"] is not None else None
        if str(row["id"]) in q_prof or (eval_ref and eval_ref in q_eval):
            excluded_count += 1
            continue
        if eval_ref:
            ev_meta = conn.execute(
                "SELECT verification_receipt_id FROM workforce_evaluations WHERE eval_id = ?",
                (eval_ref,),
            ).fetchone()
            if ev_meta is not None and not _verified_receipt_passes(
                conn,
                str(ev_meta["verification_receipt_id"])
                if ev_meta["verification_receipt_id"] is not None
                else None,
            ):
                excluded_count += 1
                continue
        prompt_context = (
            f"[professional_experience:{row['project_name']}] subject={row['subject_id']} "
            f"role={row['role_title']} outcome={row['outcome']}"
        )
        records.append(
            {
                "record_type": "contextual_professional_experience",
                "learning_mode": "contextual",
                "id": str(row["id"]),
                "subject_id": str(row["subject_id"]),
                "project_name": str(row["project_name"]),
                "role_title": str(row["role_title"]),
                "outcome": str(row["outcome"]),
                "artifact_digest": str(row["artifact_digest"] or ""),
                "verified_by_eval_id": row["verified_by_eval_id"],
                "capability_class": "deterministic_verification",
                "is_fixture": False,
                "prompt_context": prompt_context,
                "recorded_at": str(row["recorded_at"]),
            }
        )

    holdouts = {str(h).strip() for h in (holdout_ids or set()) if str(h).strip()}
    kept_records, holdout_excluded, secret_filtered, split_counts = _apply_hygiene_and_splits(
        records,
        key_fn=lambda r: f"{r.get('record_type','')}:{r.get('id','')}:{r.get('prompt_context','')}",
        holdouts=holdouts,
        source_revision=source_revision,
        rights_status=rights_status,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for rec in kept_records:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    cap_counts = dict(Counter(str(r.get("capability_class", "unverified")) for r in kept_records))
    return {
        "mode": "contextual",
        "learning_paradigm": "contextual_learning",
        "out_path": str(out_path),
        "include_fixtures": include_fixtures,
        "total_candidates": len(records) + excluded_count,
        "exported_count": len(kept_records),
        "excluded_count": excluded_count + holdout_excluded + secret_filtered,
        "holdout_excluded_count": holdout_excluded,
        "secret_filtered_count": secret_filtered,
        "split_counts": split_counts,
        "capability_class_counts": cap_counts,
        "weights_downloaded": False,
        "training_executed": False,
    }


def _collect_sft_rl_candidates(conn: sqlite3.Connection) -> list[NeMoRolloutRecord]:
    """Collect NeMoRolloutRecord trajectories across receipts, labs, exams, evals, and experiences."""
    candidates: list[NeMoRolloutRecord] = []
    linked_receipt_ids: set[str] = set()
    q_eval = get_quarantined_ids(conn, "workforce_evaluations")
    q_exp = get_quarantined_ids(conn, "experience_records")
    q_mem = get_quarantined_ids(conn, "memory_entries")

    # 1. THOTH lab runs joined with laboratory prompt and receipt metadata.
    lab_rows = conn.execute(
        """
        SELECT r.id AS run_id, r.lab_id, r.subject_id, r.submission_code,
               r.passed, r.tests_passed, r.tests_total,
               r.capability_class, r.is_fixture, r.receipt_id, r.created_at,
               l.slug AS lab_slug, l.title AS lab_title, l.instruction_md,
               ir.provider AS receipt_provider, ir.model AS receipt_model,
               ir.capability_class AS receipt_cap, ir.is_fixture AS receipt_is_fixture,
               ir.request_json AS receipt_request_json
        FROM thoth_lab_runs r
        JOIN thoth_laboratories l ON l.id = r.lab_id
        JOIN inference_receipts ir ON ir.receipt_id = r.receipt_id
        ORDER BY r.created_at ASC, r.id ASC
        """
    ).fetchall()

    for row in lab_rows:
        linked_receipt_ids.add(str(row["receipt_id"]))
        is_fix = bool(int(row["is_fixture"])) or bool(int(row["receipt_is_fixture"]))
        cap = "fixture_driven" if is_fix else str(row["capability_class"])
        if str(row["receipt_cap"]) == "fixture_driven":
            cap = "fixture_driven"
            is_fix = True
        elif str(row["receipt_cap"]) == "unverified" and cap != "fixture_driven":
            cap = "unverified"
            is_fix = False

        tests_total = int(row["tests_total"])
        tests_passed = int(row["tests_passed"])
        reward = (
            _clamp_reward(tests_passed / tests_total)
            if tests_total > 0
            else (1.0 if int(row["passed"]) == 1 else 0.0)
        )
        user_prompt = (
            f"Implement THOTH laboratory `{row['lab_slug']}` ({row['lab_title']}).\n\n"
            f"{str(row['instruction_md']).strip()}"
        )
        assistant_code = str(row["submission_code"] or "").strip() or "# empty submission"
        candidates.append(
            NeMoRolloutRecord(
                task_id=f"thoth_lab:{row['lab_slug']}:{row['run_id']}",
                messages=[
                    {"role": "user", "content": user_prompt},
                    {"role": "assistant", "content": assistant_code},
                ],
                verifier_reward=reward,
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "thoth_lab_runs",
                    "run_id": str(row["run_id"]),
                    "subject_id": str(row["subject_id"]),
                    "receipt_id": str(row["receipt_id"]),
                    "provider": str(row["receipt_provider"]),
                    "model": str(row["receipt_model"]),
                    "passed": bool(int(row["passed"])),
                    "created_at": str(row["created_at"]),
                },
            )
        )

    # 2. THOTH held-out exam attempts.
    exam_rows = conn.execute(
        """
        SELECT a.id AS attempt_id, a.subject_id, a.score, a.passed,
               a.capability_class, a.is_fixture, a.receipt_id,
               a.grading_report_json, a.created_at,
               e.slug AS exam_slug, e.title AS exam_title,
               ir.provider AS receipt_provider, ir.model AS receipt_model,
               ir.capability_class AS receipt_cap, ir.is_fixture AS receipt_is_fixture,
               ir.response_text AS receipt_response_text
        FROM thoth_exam_attempts a
        JOIN thoth_examinations e ON e.id = a.exam_id
        JOIN inference_receipts ir ON ir.receipt_id = a.receipt_id
        ORDER BY a.created_at ASC, a.id ASC
        """
    ).fetchall()

    for row in exam_rows:
        linked_receipt_ids.add(str(row["receipt_id"]))
        is_fix = bool(int(row["is_fixture"])) or bool(int(row["receipt_is_fixture"]))
        cap = "fixture_driven" if is_fix else str(row["capability_class"])
        if str(row["receipt_cap"]) == "fixture_driven":
            cap = "fixture_driven"
            is_fix = True
        elif str(row["receipt_cap"]) == "unverified" and cap != "fixture_driven":
            cap = "unverified"
            is_fix = False

        assistant_text = str(row["receipt_response_text"] or "").strip() or str(row["grading_report_json"])
        candidates.append(
            NeMoRolloutRecord(
                task_id=f"thoth_exam:{row['exam_slug']}:{row['attempt_id']}",
                messages=[
                    {
                        "role": "user",
                        "content": f"Complete held-out THOTH examination `{row['exam_slug']}` ({row['exam_title']}).",
                    },
                    {"role": "assistant", "content": assistant_text},
                ],
                verifier_reward=_clamp_reward(float(row["score"])),
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "thoth_exam_attempts",
                    "attempt_id": str(row["attempt_id"]),
                    "subject_id": str(row["subject_id"]),
                    "receipt_id": str(row["receipt_id"]),
                    "provider": str(row["receipt_provider"]),
                    "model": str(row["receipt_model"]),
                    "passed": bool(int(row["passed"])),
                    "created_at": str(row["created_at"]),
                },
            )
        )

    # 3. Workforce evaluations joined with assignment context.
    eval_rows = conn.execute(
        """
        SELECT ev.eval_id, ev.assignment_id, ev.agent_id, ev.passed, ev.score,
               ev.capability_class, ev.feedback, ev.improvement_action,
               ev.artifact_digest, ev.verification_receipt_id, ev.evaluated_at,
               asn.project_slug, asn.task_description
        FROM workforce_evaluations ev
        JOIN workforce_assignments asn ON asn.assignment_id = ev.assignment_id
        ORDER BY ev.evaluated_at ASC, ev.eval_id ASC
        """
    ).fetchall()

    for row in eval_rows:
        if str(row["eval_id"]) in q_eval:
            if row["verification_receipt_id"] is not None:
                linked_receipt_ids.add(str(row["verification_receipt_id"]))
            continue
        cap = str(row["capability_class"])
        is_fix = cap == "fixture_driven"
        vrid = str(row["verification_receipt_id"]) if row["verification_receipt_id"] is not None else None
        if cap in ("deterministic_verification", "live_inference"):
            # EQD-D03: production workforce evaluations require a valid passing vrcpt_* receipt for SFT/RL export.
            if not (vrid and vrid.startswith("vrcpt_") and _verified_receipt_passes(conn, vrid)):
                cap = "unverified"
        assistant_msg = (
            str(row["feedback"] or "").strip()
            or str(row["improvement_action"] or "").strip()
            or f"Evaluation passed={bool(int(row['passed']))} score={float(row['score']):.4f}"
        )
        candidates.append(
            NeMoRolloutRecord(
                task_id=f"workforce_eval:{row['project_slug']}:{row['eval_id']}",
                messages=[
                    {
                        "role": "user",
                        "content": f"Project `{row['project_slug']}` task: {row['task_description']}",
                    },
                    {"role": "assistant", "content": assistant_msg},
                ],
                verifier_reward=_clamp_reward(float(row["score"])),
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "workforce_evaluations",
                    "eval_id": str(row["eval_id"]),
                    "assignment_id": str(row["assignment_id"]),
                    "agent_id": str(row["agent_id"]),
                    "passed": bool(int(row["passed"])),
                    "evaluated_at": str(row["evaluated_at"]),
                },
            )
        )

    # 4. Experience records.
    exp_rows = conn.execute(
        """
        SELECT id, agent_id, task_type, context_summary, action_summary,
               outcome, score, capability_class, lesson_learned,
               promoted_memory_id, created_at
        FROM experience_records
        ORDER BY created_at ASC, id ASC
        """
    ).fetchall()

    for row in exp_rows:
        if str(row["id"]) in q_exp or (
            row["promoted_memory_id"] and str(row["promoted_memory_id"]) in q_mem
        ):
            continue
        cap = str(row["capability_class"])
        is_fix = cap == "fixture_driven"
        candidates.append(
            NeMoRolloutRecord(
                task_id=f"experience:{row['task_type']}:{row['id']}",
                messages=[
                    {
                        "role": "user",
                        "content": f"Task `{row['task_type']}`: {row['context_summary']}",
                    },
                    {
                        "role": "assistant",
                        "content": (
                            f"{row['action_summary']}\n"
                            f"Outcome: {row['outcome']}\n"
                            f"Lesson: {row['lesson_learned']}"
                        ),
                    },
                ],
                verifier_reward=_clamp_reward(float(row["score"])),
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "experience_records",
                    "experience_id": str(row["id"]),
                    "agent_id": str(row["agent_id"]),
                    "promoted_memory_id": row["promoted_memory_id"],
                    "created_at": str(row["created_at"]),
                },
            )
        )

    # 5. Standalone inference receipts (not already represented by a lab run or exam attempt).
    receipt_rows = conn.execute(
        """
        SELECT receipt_id, provider, model, capability_class, is_fixture,
               response_sha256, request_json, response_text, latency_ms, metadata_json, created_at
        FROM inference_receipts
        ORDER BY created_at ASC, receipt_id ASC
        """
    ).fetchall()

    for row in receipt_rows:
        rid = str(row["receipt_id"])
        if rid in linked_receipt_ids:
            continue
        response_text = str(row["response_text"] or "").strip()
        if not response_text:
            continue
        try:
            req_data = json.loads(str(row["request_json"] or "{}"))
            if not isinstance(req_data, dict):
                req_data = {}
        except json.JSONDecodeError:
            req_data = {}
        prompt = str(req_data.get("prompt") or req_data.get("kind") or "").strip()
        if not prompt:
            prompt = f"HORUS inference task ({rid})"

        cap = str(row["capability_class"])
        is_fix = bool(int(row["is_fixture"])) or cap == "fixture_driven"
        if is_fix:
            cap = "fixture_driven"
        elif str(row["model"]) == "operator-asserted":
            cap = "unverified"
        elif cap == "live_inference" and str(row["provider"]) in ("ollama", "litert_lm"):
            att_ok, _, _ = verify_receipt_attestation(row)
            if not att_ok:
                cap = "unverified"
        reward = 1.0 if cap in ("live_inference", "deterministic_verification") else 0.0

        messages: list[dict[str, str]] = []
        sys_prompt = req_data.get("system_prompt")
        if isinstance(sys_prompt, str) and sys_prompt.strip():
            messages.append({"role": "system", "content": sys_prompt.strip()})
        messages.append({"role": "user", "content": prompt})
        messages.append({"role": "assistant", "content": response_text})

        candidates.append(
            NeMoRolloutRecord(
                task_id=f"inference:{row['provider']}:{rid}",
                messages=messages,
                verifier_reward=reward,
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "inference_receipts",
                    "receipt_id": rid,
                    "provider": str(row["provider"]),
                    "model": str(row["model"]),
                    "latency_ms": int(row["latency_ms"]),
                    "created_at": str(row["created_at"]),
                },
            )
        )

    # 6. Verified collaborative TEAM runs (withhold failed, fixture, or unverified runs).
    try:
        team_rows = conn.execute(
            """
            SELECT task_id, plan_digest, objective, outcome, accepted, capability_class,
                   is_fixture, verification_receipt_id, acceptance_receipt_id,
                   summary_text, wall_s, recorded_at
            FROM team_mission_runs
            ORDER BY recorded_at ASC, task_id ASC
            """
        ).fetchall()
    except sqlite3.OperationalError:
        team_rows = []

    for row in team_rows:
        vrid = str(row["verification_receipt_id"] or "").strip() or None
        is_fix = bool(int(row["is_fixture"]))
        cap = "fixture_driven" if is_fix else str(row["capability_class"])
        if cap == "live_inference":
            if int(row["accepted"]) != 1 or not (vrid and vrid.startswith("vrcpt_") and _verified_receipt_passes(conn, vrid)):
                cap = "unverified"
        candidates.append(
            NeMoRolloutRecord(
                task_id=f"team_mission:{row['task_id']}",
                messages=[
                    {"role": "user", "content": str(row["objective"] or "").strip()},
                    {"role": "assistant", "content": str(row["summary_text"] or row["outcome"])},
                ],
                verifier_reward=1.0 if int(row["accepted"]) == 1 and cap == "live_inference" else 0.0,
                capability_class=cap,
                is_fixture=is_fix,
                provenance={
                    "learning_mode": "parameter_adaptation",
                    "source_table": "team_mission_runs",
                    "task_id": str(row["task_id"]),
                    "plan_digest": str(row["plan_digest"]),
                    "verification_receipt_id": vrid,
                    "acceptance_receipt_id": row["acceptance_receipt_id"],
                    "accepted": bool(int(row["accepted"])),
                    "recorded_at": str(row["recorded_at"]),
                },
            )
        )

    return candidates


def _export_sft_rl(
    conn: sqlite3.Connection,
    out_path: Path,
    *,
    include_fixtures: bool,
    holdout_ids: set[str] | None = None,
    source_revision: str = "unknown",
    rights_status: str = "internal_verified",
) -> dict[str, Any]:
    """Export NeMo-Gym-aligned rollout JSONL trajectories excluding fixture/unverified by default."""
    candidates = _collect_sft_rl_candidates(conn)
    filtered = filter_training_rollouts(candidates, include_fixtures=include_fixtures)
    pre_excluded = len(candidates) - len(filtered)
    holdouts = {str(h).strip() for h in (holdout_ids or set()) if str(h).strip()}
    raw_dicts = [rec.to_dict() for rec in filtered]
    kept_dicts, holdout_excluded, secret_filtered, split_counts = _apply_hygiene_and_splits(
        raw_dicts,
        key_fn=lambda r: str(r.get("task_id") or ""),
        holdouts=holdouts,
        source_revision=source_revision,
        rights_status=rights_status,
    )

    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as fh:
        for rec in kept_dicts:
            fh.write(json.dumps(rec, sort_keys=True) + "\n")

    cap_counts = dict(Counter(str(rec.get("capability_class", "unverified")) for rec in kept_dicts))
    return {
        "mode": "sft_rl",
        "learning_paradigm": "parameter_adaptation",
        "out_path": str(out_path),
        "include_fixtures": include_fixtures,
        "total_candidates": len(candidates),
        "exported_count": len(kept_dicts),
        "excluded_count": pre_excluded + holdout_excluded + secret_filtered,
        "holdout_excluded_count": holdout_excluded,
        "secret_filtered_count": secret_filtered,
        "split_counts": split_counts,
        "capability_class_counts": cap_counts,
        "weights_downloaded": False,
        "training_executed": False,
    }


def export_dataset(
    conn: sqlite3.Connection,
    out_path: Path | str,
    *,
    mode: str = "contextual",
    include_fixtures: bool = False,
    holdout_ids: set[str] | None = None,
    source_revision: str = "unknown",
    rights_status: str = "internal_verified",
) -> dict[str, Any]:
    """Export HORUS experiences/trajectories as JSONL in `contextual` or `sft_rl` mode."""
    clean_mode = (mode or "").strip().lower()
    if clean_mode not in VALID_EXPORT_MODES:
        raise ValueError(
            f"Unsupported dataset export mode {mode!r}; must be one of {VALID_EXPORT_MODES}"
        )
    resolved_out = Path(out_path).expanduser().resolve()
    if clean_mode == "contextual":
        return _export_contextual(
            conn,
            resolved_out,
            include_fixtures=include_fixtures,
            holdout_ids=holdout_ids,
            source_revision=source_revision,
            rights_status=rights_status,
        )
    return _export_sft_rl(
        conn,
        resolved_out,
        include_fixtures=include_fixtures,
        holdout_ids=holdout_ids,
        source_revision=source_revision,
        rights_status=rights_status,
    )
