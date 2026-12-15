# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS-SES-001 Engineering Quality Directorate (EQD) core orchestration, QC, and THOTH roles."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.db import record_verification_receipt, sha256_text, utc_now_iso
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.memory.service import add_memory
from horus.projects.service import _clone_candidate_workspace, _resolve_project, register_project
from horus.quality.context import build_project_context, format_prompt_context
from horus.quality.verifier import discover_verification_tools, run_deterministic_quality_checks
from horus.security import is_forbidden_secret_name
from horus.workforce.service import assign_agent, evaluate_assignment

EQD_PQE_COURSE_SLUG = "horus-pqe-course"
EQD_PQE_EXAM_SLUG = "horus-pqe-qualification"
EQD_QCA_COURSE_SLUG = "horus-qca-course"
EQD_QCA_EXAM_SLUG = "horus-qca-qualification"

_SKIP_HASH_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules"})


def _workspace_tree_digest(workspace: Path) -> str:
    h = hashlib.sha256()
    for cur_root, dirs, files in os.walk(workspace, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_HASH_DIRS and not (Path(cur_root) / d).is_symlink())
        for fname in sorted(files):
            fpath = Path(cur_root) / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(workspace).as_posix()
            try:
                h.update(f"{rel}:{hashlib.sha256(fpath.read_bytes()).hexdigest()}\n".encode("utf-8"))
            except OSError:
                continue
    return h.hexdigest()


def _git_diff_snapshot(workspace: Path) -> tuple[str, str]:
    rc = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    head = (rc.stdout or "").strip() if rc.returncode == 0 else "non-git"
    diff = subprocess.run(["git", "-C", str(workspace), "diff", "HEAD"], capture_output=True, text=True, check=False)
    stat = subprocess.run(["git", "-C", str(workspace), "status", "--porcelain", "--untracked-files=all"], capture_output=True, text=True, check=False)
    body = (diff.stdout or "")[:8000]
    if stat.stdout:
        body += "\n# STATUS:\n" + (stat.stdout or "")[:2000]
    return head, body


def _extract_json_object(raw: str) -> dict[str, Any] | None:
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.search(r"```(?:json)?\s*\n(.*?)```", text, re.DOTALL)
    cand = fenced.group(1).strip() if fenced else text
    try:
        parsed = json.loads(cand)
        return parsed if isinstance(parsed, dict) else None
    except json.JSONDecodeError:
        m = re.search(r"\{.*\}", cand, re.DOTALL)
        if not m:
            return None
        try:
            parsed = json.loads(m.group(0))
            return parsed if isinstance(parsed, dict) else None
        except json.JSONDecodeError:
            return None


def seed_eqd_roles_and_qualifications(conn: sqlite3.Connection) -> dict[str, Any]:
    """Seed distinct HORUS-PQE and HORUS-QCA THOTH skills, courses, practice labs, and held-out exams."""
    ts = utc_now_iso()
    specs = (
        {
            "skill_id": "sk_horus_pqe",
            "skill_slug": "horus-pqe",
            "skill_name": "HORUS Production Quality Engineering",
            "kid": "k_horus_pqe",
            "course_id": "crs_horus_pqe",
            "course_slug": EQD_PQE_COURSE_SLUG,
            "course_title": "HORUS-PQE Production Software Quality Engineering",
            "exam_id": "exam_horus_pqe",
            "exam_slug": EQD_PQE_EXAM_SLUG,
            "exam_title": "HORUS-PQE Qualification Examination",
            "lesson_id": "lsn_horus_pqe_1",
            "lab_id": "lab_horus_pqe_1",
            "lab_slug": "pqe-multifile-contract",
            "lab_title": "PQE Multi-File Contract & Regression Test",
            "instruction_md": "# PQE Lab\nImplement multi-file calculation/formatting fixes and author regression tests without altering protected tests.",
            "starter_code": "def apply_discount(cents: int, pct: int) -> int:\n    return cents - int(cents * pct / 100)\n",
            "test_suite_code": "from pqe_mod import apply_discount\ndef test_basic():\n    assert apply_discount(1000, 10) == 900\n",
            "held_out_test_code": "import pytest\nfrom pqe_mod import apply_discount\ndef test_bounds():\n    with pytest.raises(ValueError):\n        apply_discount(-1, 10)\n",
            "reference_solution": "def apply_discount(cents: int, pct: int) -> int:\n    if cents < 0 or not 0 <= pct <= 100:\n        raise ValueError('invalid input')\n    return cents - (cents * pct) // 100\n",
        },
        {
            "skill_id": "sk_horus_qca",
            "skill_slug": "horus-qca",
            "skill_name": "HORUS Independent Quality Control & Assurance",
            "kid": "k_horus_qca",
            "course_id": "crs_horus_qca",
            "course_slug": EQD_QCA_COURSE_SLUG,
            "course_title": "HORUS-QCA Independent Code Quality Control",
            "exam_id": "exam_horus_qca",
            "exam_slug": EQD_QCA_EXAM_SLUG,
            "exam_title": "HORUS-QCA Qualification Examination",
            "lesson_id": "lsn_horus_qca_1",
            "lab_id": "lab_horus_qca_1",
            "lab_slug": "qca-defect-triage",
            "lab_title": "QCA Defect Detection & False-Positive Avoidance",
            "instruction_md": "# QCA Lab\nDistinguish confirmed P0/P1 defects from already-valid implementations without inventing stylistic blockers.",
            "starter_code": "def classify_candidate(all_passed: bool, has_defect: bool) -> str:\n    return 'accepted'\n",
            "test_suite_code": "from qca_mod import classify_candidate\ndef test_accept():\n    assert classify_candidate(True, False) == 'accepted'\n",
            "held_out_test_code": "from qca_mod import classify_candidate\ndef test_reject():\n    assert classify_candidate(False, True) == 'rejected'\n",
            "reference_solution": "def classify_candidate(all_passed: bool, has_defect: bool) -> str:\n    return 'accepted' if (all_passed and not has_defect) else 'rejected'\n",
        },
    )

    for sp in specs:
        conn.execute(
            "INSERT OR IGNORE INTO thoth_knowledge (id, slug, title, domain, content, created_at) VALUES (?, ?, ?, 'engineering-quality', ?, ?)",
            (sp["kid"], sp["skill_slug"], sp["skill_name"], sp["instruction_md"], ts),
        )
        conn.execute(
            "INSERT OR IGNORE INTO thoth_skills (id, slug, name, knowledge_id, level, description) VALUES (?, ?, ?, ?, 'professional-eqd', ?)",
            (sp["skill_id"], sp["skill_slug"], sp["skill_name"], sp["kid"], sp["instruction_md"]),
        )
        conn.execute(
            "INSERT OR IGNORE INTO thoth_courses (id, slug, title, description, created_at) VALUES (?, ?, ?, ?, ?)",
            (sp["course_id"], sp["course_slug"], sp["course_title"], sp["instruction_md"], ts),
        )
        conn.execute(
            "INSERT OR IGNORE INTO thoth_lessons (id, course_id, slug, title, order_index, skill_id, content) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (sp["lesson_id"], sp["course_id"], f"lesson-{sp['lab_slug']}", sp["lab_title"], sp["skill_id"], sp["instruction_md"]),
        )
        conn.execute(
            """
            INSERT OR IGNORE INTO thoth_laboratories (
                id, course_id, lesson_id, slug, title, instruction_md,
                starter_code, test_suite_code, held_out_test_code, reference_solution
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                sp["lab_id"],
                sp["course_id"],
                sp["lesson_id"],
                sp["lab_slug"],
                sp["lab_title"],
                sp["instruction_md"],
                sp["starter_code"],
                sp["test_suite_code"],
                sp["held_out_test_code"],
                sp["reference_solution"],
            ),
        )
        conn.execute(
            "INSERT OR IGNORE INTO thoth_examinations (id, course_id, slug, title, pass_threshold, held_out_lab_ids_json) VALUES (?, ?, ?, ?, 0.85, ?)",
            (sp["exam_id"], sp["course_id"], sp["exam_slug"], sp["exam_title"], json.dumps([sp["lab_id"]])),
        )
    conn.commit()
    return {
        "qualifications": [EQD_PQE_EXAM_SLUG, EQD_QCA_EXAM_SLUG],
        "courses": [EQD_PQE_COURSE_SLUG, EQD_QCA_COURSE_SLUG],
        "skills": ["horus-pqe", "horus-qca"],
    }


def bind_task_requirements(
    conn: sqlite3.Connection,
    task_id: str,
    requirements: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Bind structured R1..Rn requirements to a scheduled task."""
    ts = utc_now_iso()
    for item in requirements:
        req_key = str(item.get("id") or item.get("req_key") or "").strip()
        behavior = str(item.get("behavior") or "").strip()
        if not req_key or not behavior:
            raise ValueError(f"Invalid requirement entry: {item!r}")
        mandatory = 1 if item.get("mandatory", True) else 0
        conn.execute(
            """
            INSERT INTO eqd_requirements (
                req_id, task_id, req_key, behavior, mandatory, status, evidence_receipt_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?)
            ON CONFLICT(task_id, req_key) DO UPDATE SET
                behavior = excluded.behavior,
                mandatory = excluded.mandatory,
                updated_at = excluded.updated_at
            """,
            (f"eqdr_{uuid.uuid4().hex[:12]}", task_id, req_key, behavior, mandatory, ts),
        )
    conn.commit()
    return get_task_requirements(conn, task_id)


def get_task_requirements(conn: sqlite3.Connection, task_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM eqd_requirements WHERE task_id = ? ORDER BY req_key ASC",
        (task_id,),
    ).fetchall()
    return [
        {
            "req_id": str(r["req_id"]),
            "task_id": str(r["task_id"]),
            "id": str(r["req_key"]),
            "req_key": str(r["req_key"]),
            "behavior": str(r["behavior"]),
            "mandatory": bool(int(r["mandatory"])),
            "status": str(r["status"]),
            "evidence_receipt_id": r["evidence_receipt_id"],
            "updated_at": str(r["updated_at"]),
        }
        for r in rows
    ]


def update_requirement_status(
    conn: sqlite3.Connection,
    task_id: str,
    req_key: str,
    status: str,
    *,
    evidence_receipt_id: str | None = None,
) -> None:
    conn.execute(
        """
        UPDATE eqd_requirements
        SET status = ?, evidence_receipt_id = ?, updated_at = ?
        WHERE task_id = ? AND req_key = ?
        """,
        (status, evidence_receipt_id, utc_now_iso(), task_id, req_key),
    )
    conn.commit()


def _upsert_gap_finding(
    conn: sqlite3.Connection,
    *,
    task_id: str,
    finding: dict[str, Any],
) -> str:
    sev = str(finding.get("severity") or "P1").upper()
    if sev not in ("P0", "P1", "P2", "P3"):
        sev = "P1"
    path = str(finding.get("path") or "workspace")
    obs = str(finding.get("observed") or finding.get("title") or "Defect detected")
    dkey = f"eqd:{task_id}:{sev}:{sha256_text(path + ':' + obs)[:12]}"
    ts = utc_now_iso()
    existing = conn.execute("SELECT gap_id FROM gap_proposals WHERE dedup_key = ?", (dkey,)).fetchone()
    if existing is not None:
        gid = str(existing["gap_id"])
        conn.execute(
            "UPDATE gap_proposals SET status = 'open', evidence_json = ?, updated_at = ? WHERE gap_id = ?",
            (json.dumps(finding, sort_keys=True), ts, gid),
        )
        conn.commit()
        return gid
    gid = f"gap_{uuid.uuid4().hex[:14]}"
    conn.execute(
        """
        INSERT INTO gap_proposals (
            gap_id, dedup_key, title, classification, severity,
            affected_paths_json, evidence_json, required_competencies_json,
            acceptance_criteria_json, upstream_candidates_json, status, created_at, updated_at
        ) VALUES (?, ?, ?, 'eqd_quality_finding', ?, ?, ?, '["horus-pqe"]', ?, '[]', 'open', ?, ?)
        """,
        (
            gid,
            dkey,
            obs[:140],
            sev,
            json.dumps([path]),
            json.dumps(finding, sort_keys=True),
            json.dumps([str(finding.get("acceptance_criteria") or "Pass deterministic verification and QCA re-review")]),
            ts,
            ts,
        ),
    )
    conn.commit()
    return gid


def run_independent_qc_review(
    conn: sqlite3.Connection,
    *,
    workspace: str | Path,
    task_id: str,
    project_id: str,
    objective: str,
    requirements: Sequence[dict[str, Any]],
    deterministic_report: dict[str, Any],
    source_revision: str = "",
    diff_sha256: str = "",
    model: str | None = None,
    client: Any = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    reviewer_agent_id: str = "eqd-qca",
) -> dict[str, Any]:
    """Read-only independent quality control review grounded in disk state and deterministic checks."""
    ws = Path(workspace).expanduser().resolve()
    digest_before = _workspace_tree_digest(ws)
    head_sha, diff_text = _git_diff_snapshot(ws)
    effective_rev = source_revision or head_sha
    receipt = deterministic_report.get("receipt") or {}
    effective_diff = diff_sha256 or str(receipt.get("source_diff_sha256") or "")

    findings: list[dict[str, Any]] = []
    if deterministic_report.get("ast_errors"):
        for err in deterministic_report["ast_errors"]:
            findings.append(
                {
                    "category": "confirmed_defect",
                    "severity": "P0",
                    "path": err["path"],
                    "observed": f"Python AST/syntax error at line {err['line']}: {err['msg']}",
                    "expected": "Valid Python AST",
                    "acceptance_criteria": "Fix Python syntax so ast.parse succeeds",
                }
            )
    if deterministic_report.get("secret_hits"):
        for sh in deterministic_report["secret_hits"]:
            findings.append(
                {
                    "category": "confirmed_defect",
                    "severity": "P0",
                    "path": sh["path"],
                    "observed": f"Secret exposure risk: {sh['reason']}",
                    "expected": "Zero secrets or credential files",
                    "acceptance_criteria": "Remove secret pattern or forbidden file",
                }
            )
    if receipt.get("protected_test_tampered"):
        findings.append(
            {
                "category": "confirmed_defect",
                "severity": "P0",
                "path": "tests/",
                "observed": "Protected existing tests were modified or tampered",
                "expected": "Protected acceptance tests remain byte-for-byte unchanged",
                "acceptance_criteria": "Restore protected tests verbatim",
            }
        )
    if not deterministic_report.get("required_new_tests_ok", True):
        findings.append(
            {
                "category": "confirmed_defect",
                "severity": "P1",
                "path": "tests/",
                "observed": f"Required new regression tests failed or missing: {receipt.get('required_new_tests')}",
                "expected": "Required new regression test files exist, collect >=1 item, and pass",
                "acceptance_criteria": "Author and pass all requested regression tests",
            }
        )
    if receipt.get("outcome_class") != "passed" or int(receipt.get("failed_tests", 0)) > 0 or int(receipt.get("collected_tests", 0)) < 1:
        findings.append(
            {
                "category": "confirmed_defect",
                "severity": "P1",
                "path": "workspace",
                "observed": f"Independent verification failed: outcome={receipt.get('outcome_class')} collected={receipt.get('collected_tests')} failed={receipt.get('failed_tests')}",
                "expected": "returncode=0, collected>=1, failed=0, outcome_class='passed'",
                "acceptance_criteria": "Make all acceptance and regression tests pass cleanly",
            }
        )

    model_qca_raw: dict[str, Any] | None = None
    qca_prompt_tokens = 0
    qca_completion_tokens = 0
    if chat_fn is not None or (client is not None and model):
        req_lines = "\n".join(f"- {r.get('id') or r.get('req_key')}: {r.get('behavior')} (mandatory={r.get('mandatory', True)})" for r in requirements)
        source_snippets = []
        for p in sorted(ws.rglob("*.py"))[:8]:
            rel = p.relative_to(ws).as_posix()
            if "__pycache__" in p.parts:
                continue
            source_snippets.append(f"### {rel}\n```python\n{p.read_text(encoding='utf-8', errors='ignore')[:2500]}\n```")
        qca_messages = [
            {
                "role": "system",
                "content": (
                    "You are HORUS Independent Quality Control Engineer (HORUS-QCA). "
                    "Inspect original requirements, candidate source code, git diff, and deterministic verification. "
                    "Output strictly a JSON object: {\"verdict\": \"accepted\"|\"rejected\", \"findings\": [{\"category\": \"confirmed_defect\"|\"suspected_defect\"|\"missing_evidence\"|\"stylistic\", \"severity\": \"P0\"|\"P1\"|\"P2\"|\"P3\", \"path\": \"...\", \"observed\": \"...\", \"expected\": \"...\", \"acceptance_criteria\": \"...\"}]}. "
                    "Do NOT invent defects if code already satisfies all requirements cleanly."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"# Objective\n{objective}\n\n"
                    f"# Requirements\n{req_lines}\n\n"
                    f"# Deterministic Checks\nall_passed={deterministic_report.get('all_passed')}, outcome={receipt.get('outcome_class')}, collected={receipt.get('collected_tests')}, passed={receipt.get('passed_tests')}, failed={receipt.get('failed_tests')}\n\n"
                    f"# Git Diff\n```diff\n{diff_text or '(clean / no uncommitted diff)'}\n```\n\n"
                    "# Candidate Files\n" + "\n".join(source_snippets)
                ),
            },
        ]
        if chat_fn is not None:
            resp = chat_fn(messages=qca_messages, tools=None, temperature=0.0, num_ctx=16384, num_predict=1024)
        else:
            resp = client.chat(model, qca_messages, tools=None, temperature=0.0, num_ctx=16384, num_predict=1024)
        qca_prompt_tokens = int(resp.get("prompt_eval_count") or 0)
        qca_completion_tokens = int(resp.get("eval_count") or 0)
        model_qca_raw = _extract_json_object(str(resp.get("content") or ""))
        if isinstance(model_qca_raw, dict):
            for mf in model_qca_raw.get("findings") or []:
                if isinstance(mf, dict):
                    findings.append(
                        {
                            "category": str(mf.get("category") or "suspected_defect"),
                            "severity": str(mf.get("severity") or "P2"),
                            "path": str(mf.get("path") or "workspace"),
                            "observed": str(mf.get("observed") or ""),
                            "expected": str(mf.get("expected") or ""),
                            "acceptance_criteria": str(mf.get("acceptance_criteria") or ""),
                        }
                    )

    digest_after = _workspace_tree_digest(ws)
    if digest_after != digest_before:
        raise RuntimeError("EQD QCA read-only violation: workspace mutated during independent review")

    confirmed_blockers = [
        f for f in findings
        if f.get("category") == "confirmed_defect" and str(f.get("severity", "P1")).upper() in ("P0", "P1")
    ]
    model_rejected = isinstance(model_qca_raw, dict) and str(model_qca_raw.get("verdict") or "").lower() == "rejected" and bool(confirmed_blockers)

    if not deterministic_report.get("all_passed") or confirmed_blockers or model_rejected:
        verdict = "rejected"
    else:
        verdict = "accepted"

    upserted_gap_ids: list[str] = []
    for f in confirmed_blockers:
        upserted_gap_ids.append(_upsert_gap_finding(conn, task_id=task_id, finding=f))

    vrid = str(receipt.get("receipt_id") or "")
    for r in requirements:
        rk = str(r.get("id") or r.get("req_key"))
        if verdict == "accepted" and deterministic_report.get("all_passed"):
            update_requirement_status(conn, task_id, rk, "verified", evidence_receipt_id=vrid or None)
        else:
            update_requirement_status(conn, task_id, rk, "failed", evidence_receipt_id=vrid or None)

    rev_id = f"eqdrev_{uuid.uuid4().hex[:12]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO eqd_reviews (
            review_id, task_id, project_id, reviewer_agent_id, source_revision, diff_sha256,
            verdict, findings_json, deterministic_checks_json, verifier_receipt_id, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            rev_id,
            task_id,
            project_id,
            reviewer_agent_id,
            effective_rev,
            effective_diff,
            verdict,
            json.dumps(findings, sort_keys=True),
            json.dumps(
                {
                    "all_passed": deterministic_report.get("all_passed"),
                    "ast_errors": deterministic_report.get("ast_errors"),
                    "secret_hits": deterministic_report.get("secret_hits"),
                    "outcome_class": receipt.get("outcome_class"),
                    "collected_tests": receipt.get("collected_tests"),
                    "passed_tests": receipt.get("passed_tests"),
                    "failed_tests": receipt.get("failed_tests"),
                },
                sort_keys=True,
            ),
            vrid or None,
            ts,
        ),
    )
    conn.commit()
    return {
        "review_id": rev_id,
        "verdict": verdict,
        "findings": findings,
        "upserted_gap_ids": upserted_gap_ids,
        "read_only_verified": True,
        "qca_prompt_tokens": qca_prompt_tokens,
        "qca_completion_tokens": qca_completion_tokens,
    }


def run_eqd_pipeline(
    conn: sqlite3.Connection,
    *,
    project_ref: str,
    title: str,
    objective: str,
    requirements: Sequence[dict[str, Any]],
    sub_assignments: Sequence[dict[str, Any]] | None = None,
    protected_tests: Sequence[str] | None = None,
    required_new_tests: Sequence[str] | None = None,
    model: str = "qwen3-8b-16k:latest",
    client: Any = None,
    pqe_chat_fn: Callable[..., dict[str, Any]] | None = None,
    qca_chat_fn: Callable[..., dict[str, Any]] | None = None,
    pqe_hire_id: str | None = None,
    max_iterations: int = 3,
    max_turns_per_step: int = 8,
    use_os_sandbox: bool = False,
    candidate_base_dir: str | Path | None = None,
) -> dict[str, Any]:
    """Run closed-loop EQD pipeline: Intent -> Context -> PQE -> Deterministic Checks -> QCA -> Corrective Redispatch."""
    proj = _resolve_project(conn, project_ref)
    pid = str(proj["project_id"])
    source_repo = Path(str(proj["repo_path"])).resolve()

    task_id = f"task_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO scheduled_tasks (
            task_id, project_id, event_id, gap_id, dedup_key, priority, intent_class,
            authorization_state, title, objective, write_targets_json,
            required_competencies_json, status, created_at, updated_at
        ) VALUES (?, ?, NULL, NULL, ?, 10, 'explicit_requirement', 'standing_authorized', ?, ?, '[]', '["horus-pqe"]', 'running', ?, ?)
        """,
        (task_id, pid, f"eqd:{pid}:{task_id}", title, objective, ts, ts),
    )
    conn.commit()
    bound_reqs = bind_task_requirements(conn, task_id, requirements)

    cand_root = (
        Path(candidate_base_dir).expanduser().resolve() / f"{task_id}_cand"
        if candidate_base_dir
        else Path(tempfile.mkdtemp(prefix=f"horus_eqd_{task_id}_"))
    )
    _clone_candidate_workspace(source_repo, cand_root)

    eff_client = client
    if eff_client is None and (pqe_chat_fn is None or qca_chat_fn is None):
        from horus.engine.ollama_chat import OllamaChat

        eff_client = OllamaChat(timeout_s=180.0)

    steps = list(sub_assignments) if sub_assignments else [{"id": "EQD-IMPL", "objective": objective, "allow_new_tests": bool(required_new_tests)}]

    iterations_log: list[dict[str, Any]] = []
    prev_state_sig: tuple[str, str] | None = None
    corrective_note = ""
    stalled = False
    final_det: dict[str, Any] | None = None
    final_rev: dict[str, Any] | None = None
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_edits = 0

    for it in range(1, max(1, int(max_iterations)) + 1):
        ctx = build_project_context(cand_root, objective, conn, project_ref=pid)
        ctx_text = format_prompt_context(ctx)
        if corrective_note:
            ctx_text = f"{ctx_text}\n\n# Corrective QCA Findings From Previous Attempt\n{corrective_note}"

        step_stats: list[dict[str, Any]] = []
        for idx, step in enumerate(steps, start=1):
            step_obj = str(step.get("objective") or objective)
            allow_new = bool(step.get("allow_new_tests", bool(required_new_tests)))
            sess_path = cand_root / ".horus_eqd_session.jsonl"
            _, stats = run_loop(
                repo=cand_root,
                objective=step_obj,
                model=model,
                client=eff_client,
                session=Session(sess_path, task=f"{task_id}:it{it}:{idx}", model=model),
                max_turns=max_turns_per_step,
                protect_tests=True,
                allow_new_tests=allow_new,
                memory_context=ctx_text,
                chat_fn=pqe_chat_fn,
            )
            if sess_path.exists():
                sess_path.unlink()
            total_prompt_tokens += stats.prompt_tokens
            total_completion_tokens += stats.completion_tokens
            total_edits += stats.edits_applied
            step_stats.append(
                {
                    "step_id": str(step.get("id") or f"STEP-{idx}"),
                    "turns": stats.turns,
                    "edits_applied": stats.edits_applied,
                    "edits_failed": stats.edits_failed,
                    "failure_class": stats.failure_class,
                }
            )

        det = run_deterministic_quality_checks(
            cand_root,
            task_id=f"{task_id}_it{it}",
            protected_tests=protected_tests,
            required_new_tests=required_new_tests,
            use_os_sandbox=use_os_sandbox,
        )
        receipt_obj = det.pop("receipt_obj")
        record_verification_receipt(conn, receipt_obj)
        receipt_dict = det["receipt"]

        rev = run_independent_qc_review(
            conn,
            workspace=cand_root,
            task_id=task_id,
            project_id=pid,
            objective=objective,
            requirements=get_task_requirements(conn, task_id),
            deterministic_report=det,
            diff_sha256=str(receipt_dict["source_diff_sha256"]),
            model=model if (qca_chat_fn is not None or eff_client is not None) else None,
            client=eff_client if qca_chat_fn is None and eff_client is not None else None,
            chat_fn=qca_chat_fn,
        )
        total_prompt_tokens += int(rev.get("qca_prompt_tokens") or 0)
        total_completion_tokens += int(rev.get("qca_completion_tokens") or 0)

        final_det = det
        final_rev = rev
        state_sig = (str(receipt_dict["source_diff_sha256"]), str(receipt_dict["outcome_class"]))
        iter_rec = {
            "iteration": it,
            "steps": step_stats,
            "deterministic_all_passed": det["all_passed"],
            "verifier_receipt_id": receipt_dict["receipt_id"],
            "outcome_class": receipt_dict["outcome_class"],
            "source_diff_sha256": receipt_dict["source_diff_sha256"],
            "qc_verdict": rev["verdict"],
            "finding_count": len(rev["findings"]),
        }
        iterations_log.append(iter_rec)

        if rev["verdict"] == "accepted" and det["all_passed"]:
            break

        if prev_state_sig is not None and state_sig == prev_state_sig:
            stalled = True
            break
        prev_state_sig = state_sig

        corrective_note = "\n".join(
            f"- [{f.get('severity')}] {f.get('path')}: {f.get('observed')} -> Required: {f.get('acceptance_criteria')}"
            for f in rev["findings"][:6]
        )

    assert final_det is not None and final_rev is not None
    accepted = final_rev["verdict"] == "accepted" and final_det["all_passed"]
    final_status = "completed" if accepted else "failed"
    final_vrid = str(final_det["receipt"]["receipt_id"])
    final_diff = str(final_det["receipt"]["source_diff_sha256"])

    eval_id: str | None = None
    if pqe_hire_id:
        asn = assign_agent(conn, pqe_hire_id, str(proj["slug"]), objective)
        ev = evaluate_assignment(
            conn,
            asn.assignment_id,
            passed=accepted,
            score=1.0 if accepted else 0.0,
            capability_class="deterministic_verification",
            feedback=f"EQD {final_rev['verdict']} in {len(iterations_log)} iterations",
            artifact_digest=final_diff,
            verification_receipt_id=final_vrid,
            require_verifier_receipt=True,
        )
        eval_id = ev.eval_id

    if accepted:
        add_memory(
            conn,
            category="successful_solutions",
            title=f"EQD verified: {title[:60]}",
            content=f"Completed {title} in {len(iterations_log)} iterations; verifier={final_vrid}.",
            source_ref=final_vrid,
            tags=["eqd", str(proj["slug"])],
            capability_class="deterministic_verification",
            actor_id="eqd-dispatcher",
            role="system",
        )

    summary = {
        "task_id": task_id,
        "status": final_status,
        "accepted": accepted,
        "stalled_progress_stopped": stalled,
        "iterations": len(iterations_log),
        "iterations_log": iterations_log,
        "candidate_worktree": str(cand_root),
        "verifier_receipt_id": final_vrid,
        "source_diff_sha256": final_diff,
        "review_id": final_rev["review_id"],
        "eval_id": eval_id,
        "total_edits": total_edits,
        "prompt_tokens": total_prompt_tokens,
        "completion_tokens": total_completion_tokens,
        "requirements": get_task_requirements(conn, task_id),
    }
    conn.execute(
        """
        UPDATE scheduled_tasks
        SET status = ?, verification_receipt_id = ?, candidate_worktree = ?, result_json = ?, updated_at = ?
        WHERE task_id = ?
        """,
        (final_status, final_vrid, str(cand_root), json.dumps(summary, sort_keys=True), utc_now_iso(), task_id),
    )
    conn.commit()
    return summary


def list_quality_findings(conn: sqlite3.Connection, *, status: str = "open") -> list[dict[str, Any]]:
    sql = "SELECT * FROM gap_proposals"
    params: list[Any] = []
    if status != "all":
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY severity ASC, created_at DESC"
    return [
        {
            "gap_id": str(r["gap_id"]),
            "dedup_key": str(r["dedup_key"]),
            "title": str(r["title"]),
            "classification": str(r["classification"]),
            "severity": str(r["severity"]),
            "status": str(r["status"]),
            "affected_paths": json.loads(str(r["affected_paths_json"])),
            "acceptance_criteria": json.loads(str(r["acceptance_criteria_json"])),
        }
        for r in conn.execute(sql, params).fetchall()
    ]


def list_quality_reviews(conn: sqlite3.Connection, *, task_id: str | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM eqd_reviews"
    params: list[Any] = []
    if task_id:
        sql += " WHERE task_id = ?"
        params.append(task_id)
    sql += " ORDER BY created_at DESC"
    return [
        {
            "review_id": str(r["review_id"]),
            "task_id": str(r["task_id"]),
            "project_id": str(r["project_id"]),
            "verdict": str(r["verdict"]),
            "verifier_receipt_id": r["verifier_receipt_id"],
            "findings": json.loads(str(r["findings_json"])),
            "created_at": str(r["created_at"]),
        }
        for r in conn.execute(sql, params).fetchall()
    ]


def inspect_cross_repo_quality(
    repo_paths: Sequence[str | Path],
    conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Read-only cross-repository API, dependency, revision, and test inspection without modifying any repo."""
    repos_out: list[dict[str, Any]] = []
    for rp in repo_paths:
        repo = Path(rp).expanduser().resolve()
        if not repo.is_dir():
            repos_out.append({"repo_root": str(repo), "exists": False})
            continue
        rc_h = subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
        rc_b = subprocess.run(["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"], capture_output=True, text=True, check=False)
        has_pyproj = (repo / "pyproject.toml").is_file()
        has_pkg = (repo / "package.json").is_file()
        has_tests = (repo / "tests").is_dir() or any(repo.glob("test_*.py"))
        py_files = [p for p in repo.rglob("*.py") if ".venv" not in p.parts and "__pycache__" not in p.parts]
        repos_out.append(
            {
                "repo_root": str(repo),
                "name": repo.name,
                "exists": True,
                "head_sha": (rc_h.stdout or "").strip() if rc_h.returncode == 0 else "non-git",
                "branch": (rc_b.stdout or "").strip() if rc_b.returncode == 0 else "none",
                "has_pyproject": has_pyproj,
                "has_package_json": has_pkg,
                "has_tests": bool(has_tests),
                "py_file_count": len(py_files),
            }
        )
    tools = discover_verification_tools()
    return {"repositories": repos_out, "verification_tools": tools, "modified_any_repo": False}
