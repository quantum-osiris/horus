# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Failure-trajectory diagnosis and THOTH SE remediation program (S5)."""

from __future__ import annotations

import json
import sqlite3
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.db import record_verification_receipt, utc_now_iso
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.thoth.catalog_data.se_remediation import (
    POSTTEST_TASKS,
    PRETEST_TASKS,
    ROLE_COMPETENCY_SKILLS,
    SE_REMEDIATION_EXERCISES,
    SEUnseenTask,
)
from horus.verifier import run_independent_verification

SE_REMEDIATION_COURSE_SLUG = "se-test-and-edit-remediation"
SE_REMEDIATION_EXAM_SLUG = "professional-se-qualification"

_PROCEDURAL_GUIDANCE: dict[str, str] = {
    "test_authoring_omission": (
        "When an objective requests a new `tests/test_*_regression.py` file, create it early with "
        "`write_file` and verify collected count > 0 via `python3 -m pytest -q`."
    ),
    "json_escaping_malformed_tool_call": (
        "Keep JSON tool arguments valid RFC 8259 JSON: escape newlines as `\\n` and inner double quotes as `\\\"`."
    ),
    "edit_context_mismatch": (
        "Always call `read_file` on the target region immediately before `apply_edit` and copy exact indentation and lines into SEARCH."
    ),
    "ast_syntax_regression": (
        "Verify Python indentation and block structure before emitting edits; re-read if `apply_edit` reports SyntaxError/IndentationError."
    ),
    "exception_contract_omission": (
        "Check every boundary constraint in the specification (empty strings, negative counts, division by zero) and raise explicit ValueError."
    ),
}


def extract_remediation_signals(session_paths: Sequence[str | Path]) -> dict[str, Any]:
    """Diagnose structured engineering failure categories from real JSONL trajectories without answer leakage."""
    counts: dict[str, int] = {k: 0 for k in _PROCEDURAL_GUIDANCE}
    analyzed_files = 0
    for raw_path in session_paths:
        p = Path(raw_path).expanduser().resolve()
        if not p.is_file():
            continue
        analyzed_files += 1
        for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line.strip():
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            etype = str(ev.get("event") or "")
            content = str(ev.get("content") or "")
            if etype == "tool_result" and not ev.get("ok"):
                if "INVALID_JSON" in content or "malformed" in content.lower():
                    counts["json_escaping_malformed_tool_call"] += 1
                if "edit failed" in content.lower() or "search" in content.lower():
                    counts["edit_context_mismatch"] += 1
                if "syntaxerror" in content.lower() or "indentationerror" in content.lower():
                    counts["ast_syntax_regression"] += 1
            elif etype == "session_end":
                stats = ev.get("stats") or {}
                if int(stats.get("test_runs") or 0) == 0 or str(stats.get("verifier_outcome_class") or "") == "zero_tests_collected":
                    counts["test_authoring_omission"] += 1
                if int(stats.get("invalid_tool_calls") or 0) > 0:
                    counts["json_escaping_malformed_tool_call"] += int(stats.get("invalid_tool_calls") or 0)
                if int(stats.get("edits_failed") or 0) > 0:
                    counts["edit_context_mismatch"] += int(stats.get("edits_failed") or 0)
                if str(stats.get("verifier_outcome_class") or "") == "test_failed":
                    counts["exception_contract_omission"] += 1

    active_deficiencies = [k for k, v in counts.items() if v > 0]
    guidance = [_PROCEDURAL_GUIDANCE[k] for k in active_deficiencies] or list(_PROCEDURAL_GUIDANCE.values())
    return {
        "analyzed_files": analyzed_files,
        "failure_counts": counts,
        "active_deficiencies": active_deficiencies,
        "procedural_guidance": guidance,
    }


def seed_se_remediation_program(conn: sqlite3.Connection) -> dict[str, Any]:
    """Seed role-specific SE competencies, remediation course, practice labs, and distinct SE exam."""
    ts = utc_now_iso()
    for role_skill in ROLE_COMPETENCY_SKILLS:
        kid = f"k_{role_skill['slug']}"
        sid = f"sk_{role_skill['slug']}"
        conn.execute(
            "INSERT OR IGNORE INTO thoth_knowledge (id, slug, title, domain, content, created_at) VALUES (?, ?, ?, 'software-engineering', ?, ?)",
            (kid, role_skill["slug"], role_skill["name"], role_skill["knowledge"], ts),
        )
        conn.execute(
            "INSERT OR IGNORE INTO thoth_skills (id, slug, name, knowledge_id, level, description) VALUES (?, ?, ?, ?, 'professional-se', ?)",
            (sid, role_skill["slug"], role_skill["name"], kid, role_skill["knowledge"]),
        )

    crs_id = "crs_se_remediation"
    conn.execute(
        "INSERT OR IGNORE INTO thoth_courses (id, slug, title, description, created_at) VALUES (?, ?, ?, ?, ?)",
        (
            crs_id,
            SE_REMEDIATION_COURSE_SLUG,
            "HORUS Professional SE Remediation & Regression Course",
            "Role-specific remediation for JSON tool-call escaping, regression test authoring, and boundary contracts.",
            ts,
        ),
    )

    lab_ids: list[str] = []
    for idx, ex in enumerate(SE_REMEDIATION_EXERCISES, start=1):
        lid = f"lab_{ex['slug']}"
        lsn_id = lid.replace("lab_", "lsn_")
        lab_ids.append(lid)
        conn.execute(
            "INSERT OR IGNORE INTO thoth_lessons (id, course_id, slug, title, skill_id, order_index, content) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (lsn_id, crs_id, f"lesson-{ex['slug']}", ex["title"], f"sk_{ex['skill_slug']}", idx, ex["instruction_md"]),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO thoth_laboratories (
                id, course_id, lesson_id, slug, title, instruction_md,
                starter_code, test_suite_code, held_out_test_code, reference_solution
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                lid,
                crs_id,
                lsn_id,
                ex["slug"],
                ex["title"],
                ex["instruction_md"],
                ex["starter_code"],
                ex["public_test_code"],
                ex["held_out_test_code"],
                ex["reference_solution"],
            ),
        )

    exam_id = "exam_prof_se_qual"
    conn.execute(
        """
        INSERT OR IGNORE INTO thoth_examinations (
            id, course_id, slug, title, pass_threshold, held_out_lab_ids_json
        ) VALUES (?, ?, ?, ?, 0.85, ?)
        """,
        (
            exam_id,
            crs_id,
            SE_REMEDIATION_EXAM_SLUG,
            "HORUS Professional SE Repository Qualification",
            json.dumps([t.slug for t in POSTTEST_TASKS]),
        ),
    )
    conn.commit()
    return {
        "course_slug": SE_REMEDIATION_COURSE_SLUG,
        "exam_slug": SE_REMEDIATION_EXAM_SLUG,
        "role_skills_seeded": [s["slug"] for s in ROLE_COMPETENCY_SKILLS],
        "practice_labs": [e["slug"] for e in SE_REMEDIATION_EXERCISES],
        "pretest_tasks": [t.slug for t in PRETEST_TASKS],
        "posttest_tasks": [t.slug for t in POSTTEST_TASKS],
    }


def _run_unseen_task_suite(
    conn: sqlite3.Connection,
    tasks: Sequence[SEUnseenTask],
    *,
    label: str,
    model: str,
    client: Any = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    instruction_context: str = "",
    max_turns: int = 8,
    use_os_sandbox: bool = False,
) -> dict[str, Any]:
    """Execute an unseen task sequence cleanly in isolated temp dirs and return exact pass/receipt metrics."""
    outcomes: list[dict[str, Any]] = []
    passed_count = 0
    for task in tasks:
        with tempfile.TemporaryDirectory(prefix=f"horus_s5_{label}_{task.slug}_") as tmp_dir:
            ws = Path(tmp_dir)
            (ws / "tests").mkdir(parents=True, exist_ok=True)
            (ws / task.module_rel).write_text(task.starter_code, encoding="utf-8")
            (ws / task.visible_test_rel).write_text(task.visible_test_code, encoding="utf-8")

            sess_path = ws / ".horus_s5_session.jsonl"
            _, stats = run_loop(
                repo=ws,
                objective=task.objective,
                model=model,
                client=client,
                session=Session(sess_path, task=f"{label}:{task.slug}", model=model),
                max_turns=max_turns,
                protect_tests=True,
                allow_new_tests=True,
                memory_context=instruction_context,
                chat_fn=chat_fn,
            )
            if sess_path.exists():
                sess_path.unlink()

            # Materialize sealed hidden tests strictly AFTER agent execution finishes.
            (ws / task.hidden_test_rel).write_text(task.hidden_test_code, encoding="utf-8")
            receipt = run_independent_verification(
                ws,
                task_id=f"{label}:{task.slug}",
                protected_tests=[task.visible_test_rel],
                required_new_tests=[task.required_new_test_rel],
                use_os_sandbox=use_os_sandbox,
            )
            record_verification_receipt(conn, receipt)
            ok = receipt.outcome_class == "passed" and not receipt.protected_test_tampered
            if ok:
                passed_count += 1
            outcomes.append(
                {
                    "task_slug": task.slug,
                    "passed": ok,
                    "outcome_class": receipt.outcome_class,
                    "verifier_receipt_id": receipt.receipt_id,
                    "collected_tests": receipt.collected_tests,
                    "passed_tests": receipt.passed_tests,
                    "failed_tests": receipt.failed_tests,
                    "turns": stats.turns,
                    "edits_applied": stats.edits_applied,
                    "prompt_tokens": stats.prompt_tokens,
                    "completion_tokens": stats.completion_tokens,
                    "wall_s": stats.wall_s,
                    "required_new_tests": receipt.required_new_tests,
                }
            )
    total = len(tasks)
    return {
        "phase": label,
        "total": total,
        "passed": passed_count,
        "pass_rate": round(passed_count / max(1, total), 4),
        "tasks": outcomes,
    }


def run_remediation_pilot(
    conn: sqlite3.Connection,
    *,
    model: str = "qwen3-8b-16k:latest",
    client: Any = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    trajectory_paths: Sequence[str | Path] = (),
    include_control: bool = True,
    max_turns: int = 8,
    use_os_sandbox: bool = False,
) -> dict[str, Any]:
    """Execute S5 narrow remediation pilot: pre-test -> targeted instruction -> unseen post-test vs control."""
    seed_info = seed_se_remediation_program(conn)
    diagnosis = extract_remediation_signals(trajectory_paths)
    guidance_text = "\n".join(f"- {g}" for g in diagnosis["procedural_guidance"])

    pretest = _run_unseen_task_suite(
        conn,
        PRETEST_TASKS,
        label="pretest",
        model=model,
        client=client,
        chat_fn=chat_fn,
        instruction_context="",
        max_turns=max_turns,
        use_os_sandbox=use_os_sandbox,
    )
    posttest_remediated = _run_unseen_task_suite(
        conn,
        POSTTEST_TASKS,
        label="posttest_remediated",
        model=model,
        client=client,
        chat_fn=chat_fn,
        instruction_context=guidance_text,
        max_turns=max_turns,
        use_os_sandbox=use_os_sandbox,
    )
    control_posttest = (
        _run_unseen_task_suite(
            conn,
            POSTTEST_TASKS,
            label="posttest_no_instruction_control",
            model=model,
            client=client,
            chat_fn=chat_fn,
            instruction_context="",
            max_turns=max_turns,
            use_os_sandbox=use_os_sandbox,
        )
        if include_control
        else None
    )

    remediated_delta_vs_pre = round(posttest_remediated["pass_rate"] - pretest["pass_rate"], 4)
    remediated_delta_vs_control = (
        round(posttest_remediated["pass_rate"] - control_posttest["pass_rate"], 4)
        if control_posttest is not None
        else None
    )
    return {
        "pilot_id": f"s5pilot_{uuid.uuid4().hex[:12]}",
        "model": model,
        "course_slug": seed_info["course_slug"],
        "exam_slug": seed_info["exam_slug"],
        "trajectory_diagnosis": diagnosis,
        "pretest": pretest,
        "posttest_remediated": posttest_remediated,
        "posttest_no_instruction_control": control_posttest,
        "delta_vs_pretest": remediated_delta_vs_pre,
        "delta_vs_control": remediated_delta_vs_control,
        "is_fixture": chat_fn is not None,
        "credentials_awarded": False,
    }
