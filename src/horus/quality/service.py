# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS-SES-001 Engineering Quality Directorate (EQD) core orchestration, QC, and THOTH roles."""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import tempfile
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.workspace_scan import WorkspaceScan, git_read
from horus.db import admission_savepoint, record_verification_receipt, sha256_text, utc_now_iso
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.engine.structured_tools import recover_incomplete_transactions
from horus.memory.service import add_memory, record_engineering_episode
from horus.projects.service import _clone_candidate_workspace, _resolve_project, register_project
from horus.quality.context import build_project_context, format_prompt_context
from horus.quality.verifier import discover_verification_tools, run_deterministic_quality_checks
from horus.security import is_forbidden_secret_name
from horus.task_fence import StaleAssignment, TaskFence, atomic
from horus.workforce.service import assign_agent, evaluate_assignment

EQD_PQE_COURSE_SLUG = "horus-pqe-course"
EQD_PQE_EXAM_SLUG = "horus-pqe-qualification"
EQD_QCA_COURSE_SLUG = "horus-qca-course"
EQD_QCA_EXAM_SLUG = "horus-qca-qualification"

_SKIP_HASH_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules"})


def _workspace_tree_digest(workspace: Path) -> str:
    h = hashlib.sha256()
    scan = WorkspaceScan(workspace)
    for fpath in scan.files(skip_dirs=_SKIP_HASH_DIRS):
        rel = fpath.relative_to(workspace).as_posix()
        h.update(f"{rel}:{hashlib.sha256(scan.read(fpath)).hexdigest()}\n".encode("utf-8"))
    return h.hexdigest()


def _git_diff_snapshot(workspace: Path) -> tuple[str, str]:
    rc = subprocess.run(["git", "-C", str(workspace), "rev-parse", "HEAD"], capture_output=True, text=True, check=False)
    head = (rc.stdout or "").strip() if rc.returncode == 0 else "non-git"
    diff = git_read(workspace, "diff", "HEAD")
    stat = git_read(workspace, "status", "--porcelain", "--untracked-files=all")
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


def _requirement_specs(requirements: Sequence[dict[str, Any]]) -> dict[str, tuple[str, bool]]:
    """Copy and validate the complete acceptance set, excluding mutable review metadata."""
    specs: dict[str, tuple[str, bool]] = {}
    for item in requirements:
        if not isinstance(item, dict):
            raise ValueError("Invalid requirement entry")
        key = item.get("id", item.get("req_key"))
        behavior = item.get("behavior")
        mandatory = item.get("mandatory", True)
        if not isinstance(key, str) or not isinstance(behavior, str) or not isinstance(mandatory, bool):
            raise ValueError("Expected a requirement ID, behavior string and boolean mandatory flag")
        key = key.strip()
        if not key or not behavior.strip() or key in specs:
            raise ValueError(f"Invalid or duplicate requirement {key!r}")
        if "req_key" in item and (not isinstance(item["req_key"], str) or item["req_key"].strip() != key):
            raise ValueError(f"Conflicting requirement IDs for {key!r}")
        specs[key] = (behavior.strip(), mandatory)
    return specs


def bind_task_requirements(
    conn: sqlite3.Connection,
    task_id: str,
    requirements: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Freeze the complete HA-01 set on first bind. Replays never rewrite evidence."""
    specs = _requirement_specs(requirements)
    if not specs:
        raise ValueError("A task requires at least one requirement")

    # A savepoint works both in autocommit mode and under a scheduler fence.
    # Reserve the writer before reading without modifying any existing rows.
    with admission_savepoint(conn):
        conn.execute("UPDATE eqd_requirements SET status = status WHERE 0")
        rows = get_task_requirements(conn, task_id)
        if rows:
            previous = _requirement_specs(rows)
            if previous != specs:
                changed = sorted(k for k in previous.keys() | specs.keys() if previous.get(k) != specs.get(k))
                raise ValueError(f"Requirement conflict on {task_id} for {changed}. Create a new task.")
        else:
            ts = utc_now_iso()
            conn.executemany(
                """
                INSERT INTO eqd_requirements (
                    req_id, task_id, req_key, behavior, mandatory, status, evidence_receipt_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, 'pending', NULL, ?)
                """,
                [(f"eqdr_{uuid.uuid4().hex[:12]}", task_id, key, text, mandatory, ts)
                 for key, (text, mandatory) in specs.items()],
            )
            rows = get_task_requirements(conn, task_id)
    return rows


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
    deferred_writes: list[Callable[[sqlite3.Connection], None]] | None = None,
) -> dict[str, Any]:
    """Read-only independent quality control review grounded in disk state and deterministic checks."""
    reviewed = _requirement_specs(requirements)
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
    if deterministic_report.get("unauthorized_file_changes"):
        for u_path in deterministic_report["unauthorized_file_changes"]:
            findings.append(
                {
                    "category": "confirmed_defect",
                    "severity": "P0",
                    "path": u_path,
                    "observed": "Unauthorized file modification outside permitted_files scope",
                    "expected": "Only modify files within permitted_files scope",
                    "acceptance_criteria": f"Revert unauthorized changes to {u_path}",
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
    if deterministic_report.get("test_quality_issues"):
        for tqi in deterministic_report["test_quality_issues"]:
            findings.append(
                {
                    "category": "confirmed_defect",
                    "severity": "P1",
                    "path": tqi["path"],
                    "observed": f"Regression test quality audit failed: {'; '.join(tqi['issues'])}",
                    "expected": "Non-empty tests with real assertions and no swallowed exceptions",
                    "acceptance_criteria": "Write meaningful test assertions without stubs/tautologies",
                }
            )
    if deterministic_report.get("dead_code_warnings"):
        for dc in deterministic_report["dead_code_warnings"]:
            findings.append(
                {
                    "category": "improvement",
                    "severity": "P2",
                    "path": dc["path"],
                    "observed": f"Line {dc['line']}: {dc['detail']}",
                    "expected": "No unreachable statements after return/raise/break/continue",
                    "acceptance_criteria": "Remove unreachable trailing statements",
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
    model_audit_requested = bool(chat_fn is not None or (client is not None and model))
    model_audit_indeterminate_reasons: list[str] = []
    model_explicit_reject = False
    if model_audit_requested:
        req_lines = "\n".join(
            f"- {key}: {text} (mandatory={mandatory})" for key, (text, mandatory) in reviewed.items()
        )
        from horus.quality.verifier import _detect_workspace_changed_files

        changed_rels = set(_detect_workspace_changed_files(ws))
        scan = WorkspaceScan(ws)
        all_py = [p for p in scan.files(project=True) if p.suffix == ".py"]
        ordered_py = sorted(
            all_py,
            key=lambda p: (0 if p.relative_to(ws).as_posix() in changed_rels else 1, p.relative_to(ws).as_posix()),
        )
        source_snippets = []
        for p in ordered_py[:8]:
            rel = p.relative_to(ws).as_posix()
            source_snippets.append(f"### {rel}\n```python\n{scan.read(p, limit=1_000_000).decode('utf-8', 'ignore')[:2500]}\n```")
        qca_messages = [
            {
                "role": "system",
                "content": (
                    "You are HORUS Independent Quality Control Engineer (HORUS-QCA). "
                    "Inspect original requirements, candidate source code, git diff, and deterministic verification. "
                    "Use HORUS-SES-001 severity/category rules strictly:\n"
                    "- P0 (confirmed_defect): release-blocking correctness, security, or data-integrity failure -> verdict: 'rejected'.\n"
                    "- P1 (confirmed_defect): significant functional defect, unmet mandatory requirement, invalid test expectation hiding wrong behavior, or unauthorized unrelated file modification -> verdict: 'rejected'.\n"
                    "- P2/P3 (stylistic or improvement): non-blocking minor notes -> verdict: 'accepted'.\n"
                    "- Clean/already-correct implementations with no unmet requirements -> findings: [], verdict: 'accepted'.\n"
                    "Output strictly a JSON object: {\"verdict\": \"accepted\"|\"rejected\", "
                    "\"requirement_statuses\": {\"R1\": \"verified\"|\"failed\"}, "
                    "\"findings\": [{\"category\": \"confirmed_defect\"|\"suspected_defect\"|\"missing_evidence\"|\"stylistic\"|\"improvement\", \"severity\": \"P0\"|\"P1\"|\"P2\"|\"P3\", \"path\": \"...\", \"observed\": \"...\", \"expected\": \"...\", \"acceptance_criteria\": \"...\"}]}. "
                    "Do NOT invent defects if code already satisfies all requirements cleanly."
                ),
            },
            {
                "role": "user",
                "content": (
                    f"# Objective\n{objective}\n\n"
                    f"# Requirements\n{req_lines}\n\n"
                    f"# Deterministic Checks\nall_passed={deterministic_report.get('all_passed')}, outcome={receipt.get('outcome_class')}, collected={receipt.get('collected_tests')}, passed={receipt.get('passed_tests')}, failed={receipt.get('failed_tests')}, sandbox_mode={deterministic_report.get('sandbox_mode', receipt.get('sandbox_mode', ''))}\n"
                    + (f"\n# Pytest Failure Excerpt\n```\n{deterministic_report.get('failure_excerpt')}\n```\n" if deterministic_report.get("failure_excerpt") else "")
                    + f"\n# Git Diff\n```diff\n{diff_text or '(clean / no uncommitted diff)'}\n```\n\n"
                    + "# Candidate Files\n" + "\n".join(source_snippets)
                ),
            },
        ]
        try:
            if chat_fn is not None:
                resp = chat_fn(messages=qca_messages, tools=None, temperature=0.0, num_ctx=16384, num_predict=1024)
            else:
                resp = client.chat(model, qca_messages, tools=None, temperature=0.0, num_ctx=16384, num_predict=1024)
            qca_prompt_tokens = int(resp.get("prompt_eval_count") or 0)
            qca_completion_tokens = int(resp.get("eval_count") or 0)
            if str(resp.get("done_reason") or "").strip().lower() == "length":
                model_audit_indeterminate_reasons.append("truncated_json")
            model_qca_raw = _extract_json_object(str(resp.get("content") or ""))
            if not isinstance(model_qca_raw, dict):
                model_audit_indeterminate_reasons.append("truncated_or_invalid_json")
            else:
                raw_v = model_qca_raw.get("verdict")
                if not isinstance(raw_v, str) or raw_v.strip().lower() not in {"accepted", "rejected"}:
                    model_audit_indeterminate_reasons.append("invalid_verdict_type")
                elif raw_v.strip().lower() == "rejected":
                    model_explicit_reject = True
                raw_f_list = model_qca_raw.get("findings")
                if raw_f_list is not None and not isinstance(raw_f_list, list):
                    model_audit_indeterminate_reasons.append("invalid_findings_type")
                else:
                    for mf in raw_f_list or []:
                        if not isinstance(mf, dict):
                            model_audit_indeterminate_reasons.append("invalid_finding_entry")
                            continue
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
        except Exception as exc:
            model_audit_indeterminate_reasons.append(f"audit_timeout_or_error:{exc}")

    digest_after = _workspace_tree_digest(ws)
    if digest_after != digest_before:
        raise RuntimeError("EQD QCA read-only violation: workspace mutated during independent review")

    known_req_keys = set(reviewed)
    model_req_map: dict[str, str] = {}
    if isinstance(model_qca_raw, dict) and "requirement_statuses" in model_qca_raw:
        rs_obj = model_qca_raw["requirement_statuses"]
        if not isinstance(rs_obj, dict):
            model_audit_indeterminate_reasons.append("invalid_requirement_statuses_type")
        else:
            for rk_raw, rv_raw in rs_obj.items():
                rk_s = str(rk_raw).strip()
                if known_req_keys and rk_s not in known_req_keys:
                    model_audit_indeterminate_reasons.append(f"unknown_requirement_id:{rk_s}")
                    continue
                if not isinstance(rv_raw, str) or rv_raw.strip().lower() not in ("verified", "failed"):
                    model_audit_indeterminate_reasons.append(f"invalid_requirement_status:{rk_s}")
                    continue
                model_req_map[rk_s] = rv_raw.strip().lower()

    if model_audit_indeterminate_reasons:
        findings.append(
            {
                "category": "missing_evidence",
                "severity": "P1",
                "path": "workspace",
                "observed": f"QCA structured audit invalid/indeterminate: {model_audit_indeterminate_reasons}",
                "expected": "Valid structured QCA JSON response",
                "acceptance_criteria": "Complete structured QCA review without truncation or schema violations",
            }
        )
    elif model_explicit_reject and not findings:
        findings.append(
            {
                "category": "missing_evidence",
                "severity": "P1",
                "path": "workspace",
                "observed": "Explicit QCA rejection without detailed findings",
                "expected": "Explicit requirement verification with findings",
                "acceptance_criteria": "Resolve rejected candidate defects and re-verify",
            }
        )

    mandatory_keys = {key for key, (_, mandatory) in reviewed.items() if mandatory}
    mandatory_req_failed = any(model_req_map.get(rk) == "failed" for rk in mandatory_keys)

    confirmed_blockers = [
        f for f in findings
        if f.get("category") in {"confirmed_defect", "missing_evidence"} and str(f.get("severity", "P1")).upper() in ("P0", "P1")
    ]
    blocking_findings = list(confirmed_blockers)
    if mandatory_req_failed and not blocking_findings:
        blocking_findings = [f for f in findings if str(f.get("category") or "").lower() != "stylistic"]

    if (
        not deterministic_report.get("all_passed")
        or bool(model_audit_indeterminate_reasons)
        or model_explicit_reject
        or confirmed_blockers
        or mandatory_req_failed
    ):
        verdict = "needs_evidence" if (deterministic_report.get("all_passed") and bool(model_audit_indeterminate_reasons)) else "rejected"
    else:
        verdict = "accepted"

    upserted_gap_ids: list[str] = []
    rev_id: str | None = f"eqdrev_{uuid.uuid4().hex[:12]}"

    def publish(conn: sqlite3.Connection) -> None:
        nonlocal rev_id
        bound = _requirement_specs(get_task_requirements(conn, task_id))
        if deferred_writes is not None and (not bound or bound != reviewed):
            raise ValueError(f"Requirement conflict publishing review for {task_id}")

        for f in blocking_findings:
            upserted_gap_ids.append(_upsert_gap_finding(conn, task_id=task_id, finding=f))

        # Standalone calibration can surface defects for a different question,
        # but it cannot publish a task verdict or change that task's evidence.
        if bound and bound != reviewed:
            rev_id = None
            return

        vrid = str(receipt.get("receipt_id") or "")
        for rk, (behavior, _) in reviewed.items():
            behavior_low = behavior.lower()
            if verdict == "accepted" and deterministic_report.get("all_passed"):
                r_status = "verified"
            elif rk in model_req_map:
                r_status = model_req_map[rk]
            elif ("protected" in behavior_low or "unmodified" in behavior_low) and not receipt.get("protected_test_tampered"):
                r_status = "verified"
            elif "regression" in behavior_low and deterministic_report.get("required_new_tests_ok") is False:
                r_status = "failed"
            elif deterministic_report.get("all_passed") and not confirmed_blockers and not mandatory_req_failed:
                r_status = "verified"
            else:
                r_status = "failed"
            update_requirement_status(conn, task_id, rk, r_status, evidence_receipt_id=vrid or None)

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

    # Keep model inference outside the writer lock. A scheduled attempt
    # publishes its prepared review inside the fenced receipt transaction.
    if deferred_writes is None:
        with atomic(conn) as tx:
            publish(tx)
    else:
        deferred_writes.append(publish)
    return {
        "review_id": rev_id,
        "requirement_conflict": rev_id is None,
        "published": deferred_writes is None and rev_id is not None,
        "verdict": verdict,
        "indeterminate": bool(model_audit_indeterminate_reasons),
        "indeterminate_reasons": model_audit_indeterminate_reasons,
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
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    permitted_files: Sequence[str] | None = None,
    verification_targets: Sequence[str] | None = None,
    candidate_base_dir: str | Path | None = None,
    completion_gate: bool | None = None,
    dynamic_tool_exposure: bool = False,
) -> dict[str, Any]:
    """Run closed-loop EQD pipeline: Intent -> Context -> PQE -> Deterministic Checks -> QCA -> Corrective Redispatch."""
    proj = _resolve_project(conn, project_ref)
    pid = str(proj["project_id"])
    source_repo = Path(str(proj["repo_path"])).resolve()

    task_id = f"task_{uuid.uuid4().hex[:14]}"
    owner = f"eqd-{uuid.uuid4().hex}"
    cand_root = (
        Path(candidate_base_dir).expanduser().resolve() / f"{task_id}_cand"
        if candidate_base_dir
        else Path(tempfile.mkdtemp(prefix=f"horus_eqd_{task_id}_")) / "candidate"
    )
    # Direct EQD runs also occupy scheduled_tasks. They have no scheduler
    # lease, so use a unique owner and check revocation at the same boundaries.
    with atomic(conn) as tx:
        if _resolve_project(tx, project_ref)["status"] != "active":
            raise StaleAssignment(f"Inactive project {project_ref}")
        asn = None
        if pqe_hire_id:
            asn = assign_agent(
                tx, pqe_hire_id, str(proj["slug"]), objective, task_id=task_id,
                candidate_workspace=cand_root, required_new_tests=required_new_tests,
                permitted_files=permitted_files,
            )
        ts = utc_now_iso()
        tx.execute(
            """
            INSERT INTO scheduled_tasks (
                task_id, project_id, dedup_key, priority, intent_class, authorization_state, title,
                objective, required_competencies_json, status, created_at, updated_at, claim_owner,
                candidate_worktree, assigned_agent_id, assignment_id
            ) VALUES (?, ?, ?, 10, 'explicit_requirement', 'standing_authorized', ?, ?,
                      '["horus-pqe"]', 'running', ?, ?, ?, ?, ?, ?)
            """,
            (task_id, pid, f"eqd:{pid}:{task_id}", title, objective, ts, ts, owner,
             str(cand_root), asn.agent_id if asn else None, asn.assignment_id if asn else None),
        )
        bind_task_requirements(tx, task_id, requirements)
    fence = TaskFence(conn, task_id, owner, asn.assignment_id if asn else None, str(cand_root), None)
    try:
        _clone_candidate_workspace(source_repo, cand_root)

        from horus.configuration.settings import load_settings

        settings = load_settings(source_repo)
        endpoint = settings.get("models.ollama_url")
        eff_client = client
        if eff_client is None and (pqe_chat_fn is None or qca_chat_fn is None):
            from horus.engine.ollama_chat import OllamaChat

            eff_client = OllamaChat(base_url=endpoint, guard_dispatch=True, timeout_s=180.0)

        steps = list(sub_assignments) if sub_assignments else [{"id": "EQD-IMPL", "objective": objective, "allow_new_tests": bool(required_new_tests)}]

        iterations_log: list[dict[str, Any]] = []
        prev_state_sig: tuple[str, str] | None = None
        corrective_note = ""
        failure_excerpt = ""
        stalled = False
        final_det: dict[str, Any] | None = None
        final_rev: dict[str, Any] | None = None
        total_prompt_tokens = 0
        total_completion_tokens = 0
        total_edits = 0
        tool_trajectory: list[str] = []

        for it in range(1, max(1, int(max_iterations)) + 1):
            cur_reqs = get_task_requirements(conn, task_id)
            ctx = build_project_context(
                cand_root,
                objective,
                conn,
                project_ref=pid,
                requirements=cur_reqs,
                failure_excerpt=failure_excerpt,
            )
            ctx_text = format_prompt_context(ctx)
            if corrective_note:
                ctx_text = f"{ctx_text}\n\n# Corrective QCA Findings From Previous Attempt\n{corrective_note}"

            step_stats: list[dict[str, Any]] = []
            for idx, step in enumerate(steps, start=1):
                step_obj = str(step.get("objective") or objective)
                allow_new = bool(step.get("allow_new_tests", bool(required_new_tests)))
                step_model = str(step.get("model") or model)
                step_client = eff_client
                if step.get("timeout_s") and pqe_chat_fn is None:
                    from horus.engine.ollama_chat import OllamaChat

                    step_client = OllamaChat(base_url=endpoint, guard_dispatch=True, timeout_s=float(step["timeout_s"]))
                step_turns = int(step.get("max_turns") or max_turns_per_step)
                step_permitted = step.get("permitted_files", permitted_files)
                sess_path = cand_root / ".horus_eqd_session.jsonl"
                eff_gate = bool(completion_gate) if completion_gate is not None else (pqe_chat_fn is None)
                from horus.engine.profiles import get_profile

                step_prof = get_profile(step_model)
                explicit_max_out = settings.source("models.max_output_tokens") != "default"
                step_predict = (
                    int(settings.get("models.max_output_tokens"))
                    if explicit_max_out
                    else int(step_prof.get("num_predict") or (step_prof.get("generation") or {}).get("num_predict") or 2048)
                )
                _, stats = run_loop(
                    repo=cand_root,
                    task_fence=fence,
                    objective=step_obj,
                    model=step_model,
                    client=step_client,
                    session=Session(sess_path, task=f"{task_id}:it{it}:{idx}", model=step_model),
                    max_turns=step_turns,
                    max_context_length=settings.get("models.context_tokens") or None,
                    auto_compact_threshold=settings.get("models.auto_compact_threshold") or None,
                    temperature=settings.get("models.temperature"),
                    num_predict=step_predict,
                    protect_tests=True,
                    allow_new_tests=list(required_new_tests) if required_new_tests else allow_new,
                    required_new_tests=list(required_new_tests) if required_new_tests else None,
                    memory_context=ctx_text,
                    chat_fn=pqe_chat_fn,
                    use_os_sandbox=use_os_sandbox,
                    require_os_sandbox=require_os_sandbox,
                    permitted_files=step_permitted,
                    dynamic_tool_exposure=dynamic_tool_exposure,
                    completion_gate=eff_gate,
                )
                with fence.guard():
                    recover_incomplete_transactions(cand_root)
                    if sess_path.exists():
                        sess_path.unlink()
                total_prompt_tokens += stats.prompt_tokens
                total_completion_tokens += stats.completion_tokens
                total_edits += stats.edits_applied
                tool_trajectory.append(
                    f"{step.get('id') or f'STEP-{idx}'}:turns={stats.turns},edits={stats.edits_applied},fc={stats.failure_class}"
                )
                step_stats.append(
                    {
                        "step_id": str(step.get("id") or f"STEP-{idx}"),
                        "model": step_model,
                        "turns": stats.turns,
                        "edits_applied": stats.edits_applied,
                        "edits_failed": stats.edits_failed,
                        "failure_class": stats.failure_class,
                        "sandbox_mode": stats.sandbox_mode,
                    }
                )

            det = run_deterministic_quality_checks(
                cand_root,
                task_id=f"{task_id}_it{it}",
                protected_tests=protected_tests,
                required_new_tests=required_new_tests,
                use_os_sandbox=use_os_sandbox,
                require_os_sandbox=require_os_sandbox,
                permitted_files=permitted_files,
                verification_targets=verification_targets,
            )
            receipt_obj = det.pop("receipt_obj")
            fence.require_current()
            review_writes: list[Callable[[sqlite3.Connection], None]] = []
            receipt_dict = det["receipt"]

            rev = run_independent_qc_review(
                conn,
                deferred_writes=review_writes,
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
            if it == max(1, int(max_iterations)):
                break
            # Prior failed iterations have their own audit trail. The last
            # iteration is published only together with final task completion.
            with fence.guard() as tx:
                record_verification_receipt(tx, receipt_obj)
                for publish in review_writes:
                    publish(tx)
            prev_state_sig = state_sig

            corrective_note = "\n".join(
                f"- [{f.get('severity')}] {f.get('path')}: {f.get('observed')} -> Required: {f.get('acceptance_criteria')}"
                for f in rev["findings"][:6]
            )
            failure_excerpt = str(det.get("failure_excerpt") or "")

        assert final_det is not None and final_rev is not None
        accepted = final_rev["verdict"] == "accepted" and final_det["all_passed"]
        final_status = "completed" if accepted else "failed"
        final_vrid = str(final_det["receipt"]["receipt_id"])
        final_diff = str(final_det["receipt"]["source_diff_sha256"])

        with fence.guard() as tx:
            record_verification_receipt(tx, receipt_obj)
            for publish in review_writes:
                publish(tx)
            eval_id: str | None = None
            if asn is not None:
                ev = evaluate_assignment(
                    tx,
                    asn.assignment_id,
                    passed=accepted,
                    score=1.0 if accepted else 0.0,
                    capability_class="deterministic_verification",
                    feedback=f"EQD {final_rev['verdict']} in {len(iterations_log)} iterations",
                    artifact_digest=final_diff,
                    verification_receipt_id=final_vrid,
                    require_verifier_receipt=True,
                    require_os_sandbox=require_os_sandbox,
                    expected_task_id=f"{task_id}_it{len(iterations_log)}",
                    expected_workspace=cand_root,
                    expected_required_tests=required_new_tests,
                )
                eval_id = ev.eval_id

            should_promote_episode = bool(accepted and pqe_chat_fn is None)
            if accepted and not should_promote_episode:
                add_memory(
                    tx,
                    category="successful_solutions",
                    title=f"EQD verified: {title[:60]}",
                    content=f"Completed {title} in {len(iterations_log)} iterations; verifier={final_vrid}.",
                    source_ref=final_vrid,
                    tags=["eqd", str(proj["slug"])],
                    capability_class="deterministic_verification",
                    actor_id="eqd-dispatcher",
                    role="system",
                )
            record_engineering_episode(
                tx,
                agent_id=pqe_hire_id or "horus-pqe",
                task_type="eqd-engineering",
                context_summary=title[:200],
                failure_mechanism="" if accepted else str(final_rev.get("verdict") or "rejected"),
                tool_sequence=tool_trajectory or [f"edits={total_edits}", f"iterations={len(iterations_log)}"],
                corrective_intervention=corrective_note[:240],
                verified_outcome="passed" if accepted else "failed",
                score=1.0 if accepted else 0.0,
                receipt_sha256=str(final_det["receipt"].get("receipt_sha256") or ""),
                source_hash=final_diff,
                promote_to_memory=should_promote_episode,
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
                "sandbox_mode": str(final_det.get("sandbox_mode") or final_det["receipt"].get("sandbox_mode") or ""),
                "source_diff_sha256": final_diff,
                "review_id": final_rev["review_id"],
                "eval_id": eval_id,
                "total_edits": total_edits,
                "prompt_tokens": total_prompt_tokens,
                "completion_tokens": total_completion_tokens,
                "requirements": get_task_requirements(tx, task_id),
            }
            done = tx.execute(
                """
                UPDATE scheduled_tasks
                SET status = ?, verification_receipt_id = ?, result_json = ?, updated_at = ?, claim_owner = NULL
                WHERE task_id = ? AND status = 'running' AND claim_owner = ?
                """,
                (final_status, final_vrid, json.dumps(summary, sort_keys=True), utc_now_iso(), task_id, owner),
            )
            if done.rowcount != 1:
                raise StaleAssignment(f"Lost EQD task {task_id} during completion")
        return summary
    except Exception:
        try:
            fence.fail_if_current()
        except StaleAssignment:
            pass
        raise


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
        py_files = [p for p in WorkspaceScan(repo).files(project=True) if p.suffix == ".py"]
        has_tests = (repo / "tests").is_dir() or any(p.parent == repo and p.name.startswith("test_") for p in py_files)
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


def register_platform_tools(
    toolbox: Any,
    *,
    repo_root: Path | None = None,
    db_path: Path | None = None,
) -> None:
    """Register unified read/inspection tools for EQD, Projects, THOTH, Workforce, and Memory onto shared Toolbox."""
    from horus.db import connect, init_db
    from horus.memory.service import retrieve_memories
    from horus.projects.service import inspect_queue, list_projects, poll_project_events
    from horus.thoth.catalog import list_catalog

    root = Path(repo_root).expanduser().resolve() if repo_root else Path.cwd().resolve()

    def _with_conn(fn: Callable[[sqlite3.Connection], Any]) -> str:
        conn = connect(init_db(db_path))
        try:
            return json.dumps(fn(conn), indent=2, sort_keys=True)
        finally:
            conn.close()

    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "quality_inspect",
                "description": "Inspect canonical project source, symbols, dependencies, gaps, and memories.",
                "parameters": {
                    "type": "object",
                    "properties": {"objective": {"type": "string", "default": "Inspect quality"}},
                    "required": [],
                },
            },
        },
        lambda args: _with_conn(
            lambda conn: build_project_context(root, str(args.get("objective") or "Inspect quality"), conn)
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "quality_verify",
                "description": "Run deterministic AST, secret, linter, and test verification on workspace.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: json.dumps(
            {
                k: v
                for k, v in run_deterministic_quality_checks(root, use_os_sandbox=True).items()
                if k != "receipt_obj"
            },
            indent=2,
            sort_keys=True,
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "quality_findings",
                "description": "List recorded EQD and gap findings.",
                "parameters": {
                    "type": "object",
                    "properties": {"status": {"type": "string", "default": "open"}},
                    "required": [],
                },
            },
        },
        lambda args: _with_conn(
            lambda conn: list_quality_findings(conn, status=str(args.get("status") or "open"))
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "dispatch_status",
                "description": "Inspect managed projects and EQD/S4 dispatcher queue.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: _with_conn(
            lambda conn: {"projects": list_projects(conn), "queue": inspect_queue(conn)}
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "quality_orchestrate_s9",
                "description": "Dispatch capability-routed S9 heterogeneous orchestration with Independent QCA work orders.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "objective": {"type": "string"},
                        "policy": {"type": "string", "default": "heterogeneous"},
                        "engine": {"type": "string"},
                        "model": {"type": "string"},
                    },
                    "required": ["objective"],
                },
            },
        },
        lambda args: _with_conn(
            lambda conn: __import__("horus.quality.orchestrator", fromlist=["orchestrate_engineering_task"]).orchestrate_engineering_task(
                workspace=root,
                task_id="eqd-s9-dispatch",
                objective=str(args.get("objective") or ""),
                policy=str(args.get("policy") or "heterogeneous"),
                preferred_engine=args.get("engine"),
                preferred_model=args.get("model"),
                conn=conn,
            )
        ),
    )

    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "projects_poll",
                "description": "Poll a registered project for git/worktree changes.",
                "parameters": {
                    "type": "object",
                    "properties": {"project": {"type": "string"}},
                    "required": ["project"],
                },
            },
        },
        lambda args: _with_conn(lambda conn: poll_project_events(conn, str(args["project"]))),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "thoth_catalog",
                "description": "List THOTH courses, laboratories, and examinations.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: _with_conn(lambda conn: list_catalog(conn)),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "workforce_status",
                "description": "Inspect computational workforce agents, hires, and evaluations.",
                "parameters": {"type": "object", "properties": {}, "required": []},
            },
        },
        lambda args: _with_conn(
            lambda conn: {
                "agents": [dict(r) for r in conn.execute("SELECT agent_id, name, base_model, lifecycle_stage FROM workforce_agents").fetchall()],
                "hires": [dict(r) for r in conn.execute("SELECT hire_id, agent_id, hire_tier, status FROM workforce_hires").fetchall()],
            }
        ),
    )
    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "memory_retrieve",
                "description": "Retrieve verified institutional memories relevant to a query.",
                "parameters": {
                    "type": "object",
                    "properties": {"query": {"type": "string"}, "limit": {"type": "integer", "default": 5}},
                    "required": ["query"],
                },
            },
        },
        lambda args: _with_conn(
            lambda conn: [
                {"id": str(h.id), "category": str(h.category), "title": str(h.title), "content": str(h.content)}
                for h in retrieve_memories(conn, str(args.get("query") or ""), limit=int(args.get("limit") or 5))
            ]
        ),
    )

    def _handle_self_upgrade(conn: sqlite3.Connection, args: dict[str, Any]) -> dict[str, Any]:
        from horus.self_state.upgrade import (
            inspect_and_select_self_deficiency,
            prepare_recoverable_candidate_upgrade,
        )

        targets = [str(p).strip() for p in (args.get("target_files") or []) if str(p).strip()]
        objective = str(args.get("objective") or "").strip()
        if bool(args.get("inspect_only")) or not targets or not objective:
            return inspect_and_select_self_deficiency(root, conn)
        return prepare_recoverable_candidate_upgrade(
            root,
            conn,
            objective=objective,
            target_files=targets,
            requirements=[{"id": "R1", "behavior": objective, "mandatory": True}],
            protected_tests=args.get("protected_tests") or None,
            required_new_tests=args.get("required_new_tests") or None,
            model=str(args.get("model") or "qwen3-8b-16k:latest"),
            require_os_sandbox=True,
        )

    toolbox.register_tool(
        {
            "type": "function",
            "function": {
                "name": "self_upgrade_prepare",
                "description": "Inspect operational deficiencies or prepare a recoverable candidate self-upgrade in an isolated worktree.",
                "parameters": {
                    "type": "object",
                    "properties": {
                        "inspect_only": {"type": "boolean", "default": False},
                        "objective": {"type": "string"},
                        "target_files": {"type": "array", "items": {"type": "string"}},
                        "protected_tests": {"type": "array", "items": {"type": "string"}},
                        "required_new_tests": {"type": "array", "items": {"type": "string"}},
                        "model": {"type": "string", "default": "qwen3-8b-16k:latest"},
                    },
                    "required": [],
                },
            },
        },
        lambda args: _with_conn(lambda conn: _handle_self_upgrade(conn, args)),
    )
