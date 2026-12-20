# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Persistent project lifecycle, event detection, bounded scheduler, and forward engineering (S4)."""

from __future__ import annotations

import ast
import hashlib
import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from horus.db import record_verification_receipt, sha256_text, utc_now_iso
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.memory.service import retrieve_memories
from horus.security import is_forbidden_secret_name
from horus.thoth.audit import validate_exam_attempt_provenance
from horus.verifier import run_independent_verification
from horus.workforce.service import assign_agent, bind_assignment_execution, evaluate_assignment

_SKIP_TREE_DIRS = frozenset({".git", ".hg", ".svn", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules"})


def _parse_iso(raw: str | None) -> datetime | None:
    if not raw:
        return None
    norm = raw.strip()
    if norm.endswith("Z"):
        norm = norm[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(norm)
    except ValueError:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def _compute_repo_state(repo_path: Path) -> tuple[str, str]:
    """Return deterministic (head_sha, tree_hash) across tracked and untracked non-secret files."""
    repo = repo_path.resolve()
    rc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
        check=False,
    )
    head_sha = (rc.stdout or "").strip() if rc.returncode == 0 else "non-git"

    h = hashlib.sha256()
    for cur_root, dirs, files in os.walk(repo, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_TREE_DIRS and not (Path(cur_root) / d).is_symlink())
        for fname in sorted(files):
            fpath = Path(cur_root) / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(repo).as_posix()
            if is_forbidden_secret_name(fname) or is_forbidden_secret_name(rel):
                continue
            fh = hashlib.sha256()
            try:
                fh.update(fpath.read_bytes())
            except OSError:
                continue
            h.update(f"{rel}:{fh.hexdigest()}\n".encode("utf-8"))
    return head_sha, h.hexdigest()


def _detect_changed_paths(repo_path: Path, prev_head: str, cur_head: str) -> list[str]:
    """Identify changed relative paths from git commit delta and/or working-tree status."""
    repo = repo_path.resolve()
    changed: set[str] = set()
    if prev_head and cur_head and prev_head != "non-git" and cur_head != "non-git" and prev_head != cur_head:
        diff = subprocess.run(
            ["git", "-C", str(repo), "diff", "--name-only", f"{prev_head}..{cur_head}"],
            capture_output=True,
            text=True,
            check=False,
        )
        if diff.returncode == 0:
            for line in diff.stdout.splitlines():
                if line.strip():
                    changed.add(line.strip())
    stat = subprocess.run(
        ["git", "-C", str(repo), "status", "--porcelain", "--untracked-files=all"],
        capture_output=True,
        text=True,
        check=False,
    )
    if stat.returncode == 0:
        for line in stat.stdout.splitlines():
            item = line[3:].strip()
            if " -> " in item:
                item = item.split(" -> ", 1)[1].strip()
            if item:
                changed.add(item)
    return sorted(changed)


def _impacted_tests_ast(repo_path: Path, changed_paths: list[str]) -> list[str]:
    """Use AST import inspection to locate test files depending on changed Python modules."""
    repo = repo_path.resolve()
    changed_stems = {Path(p).stem for p in changed_paths if p.endswith(".py")}
    if not changed_stems:
        return []
    impacted: set[str] = set()
    for p in sorted(repo.rglob("test_*.py")):
        rel = p.relative_to(repo).as_posix()
        if any(part in _SKIP_TREE_DIRS for part in p.parts):
            continue
        if rel in changed_paths:
            impacted.add(rel)
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8", errors="ignore"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    parts = set(alias.name.split("."))
                    if parts & changed_stems:
                        impacted.add(rel)
            elif isinstance(node, ast.ImportFrom):
                mod_parts = set((node.module or "").split("."))
                names = {a.name for a in node.names}
                if (mod_parts | names) & changed_stems:
                    impacted.add(rel)
    return sorted(impacted)


def _resolve_project(conn: sqlite3.Connection, project_ref: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM managed_projects WHERE project_id = ? OR slug = ?",
        (project_ref, project_ref),
    ).fetchone()
    if row is None:
        raise ValueError(f"Unknown managed project: {project_ref!r}")
    return row


def register_project(
    conn: sqlite3.Connection,
    slug: str,
    repo_path: str | Path,
    *,
    standing_actions: list[str] | None = None,
    required_competencies: list[str] | None = None,
    max_turns_budget: int = 15,
    max_concurrent_tasks: int = 1,
) -> dict[str, Any]:
    """Register a persistent managed project with baseline revision, permissions, and budget."""
    clean_slug = (slug or "").strip()
    if not clean_slug:
        raise ValueError("Project slug must be non-empty")
    repo = Path(repo_path).expanduser().resolve()
    if not repo.is_dir():
        raise ValueError(f"Project repo_path is not a directory: {repo}")

    head_sha, tree_hash = _compute_repo_state(repo)
    existing = conn.execute("SELECT * FROM managed_projects WHERE slug = ?", (clean_slug,)).fetchone()
    ts = utc_now_iso()
    standing = list(standing_actions or ["read_workspace", "run_tests", "candidate_edit", "gap_scan"])
    req_comp = list(required_competencies or [])
    if existing is not None:
        conn.execute(
            """
            UPDATE managed_projects
            SET repo_path = ?, standing_actions_json = ?, required_competencies_json = ?,
                max_turns_budget = ?, max_concurrent_tasks = ?, updated_at = ?
            WHERE project_id = ?
            """,
            (
                str(repo),
                json.dumps(standing),
                json.dumps(req_comp),
                max(1, int(max_turns_budget)),
                max(1, int(max_concurrent_tasks)),
                ts,
                str(existing["project_id"]),
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM managed_projects WHERE project_id = ?", (str(existing["project_id"]),)).fetchone()
    else:
        pid = f"proj_{uuid.uuid4().hex[:14]}"
        conn.execute(
            """
            INSERT INTO managed_projects (
                project_id, slug, repo_path, standing_actions_json, required_competencies_json,
                max_turns_budget, max_concurrent_tasks,
                baseline_head_sha, baseline_tree_hash, last_observed_head_sha, last_observed_tree_hash,
                status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                pid,
                clean_slug,
                str(repo),
                json.dumps(standing),
                json.dumps(req_comp),
                max(1, int(max_turns_budget)),
                max(1, int(max_concurrent_tasks)),
                head_sha,
                tree_hash,
                head_sha,
                tree_hash,
                ts,
                ts,
            ),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM managed_projects WHERE project_id = ?", (pid,)).fetchone()
    assert row is not None
    return _project_dict(row)


def _project_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "project_id": str(row["project_id"]),
        "slug": str(row["slug"]),
        "repo_path": str(row["repo_path"]),
        "standing_actions": json.loads(str(row["standing_actions_json"])),
        "required_competencies": json.loads(str(row["required_competencies_json"])),
        "max_turns_budget": int(row["max_turns_budget"]),
        "max_concurrent_tasks": int(row["max_concurrent_tasks"]),
        "baseline_head_sha": str(row["baseline_head_sha"]),
        "baseline_tree_hash": str(row["baseline_tree_hash"]),
        "last_observed_head_sha": str(row["last_observed_head_sha"]),
        "last_observed_tree_hash": str(row["last_observed_tree_hash"]),
        "status": str(row["status"]),
        "created_at": str(row["created_at"]),
        "updated_at": str(row["updated_at"]),
    }


def list_projects(conn: sqlite3.Connection, *, status: str = "all") -> list[dict[str, Any]]:
    sql = "SELECT * FROM managed_projects"
    params: list[Any] = []
    if status != "all":
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY created_at ASC"
    return [_project_dict(r) for r in conn.execute(sql, params).fetchall()]


def pause_project(conn: sqlite3.Connection, project_ref: str) -> dict[str, Any]:
    row = _resolve_project(conn, project_ref)
    ts = utc_now_iso()
    conn.execute(
        "UPDATE managed_projects SET status = 'paused', updated_at = ? WHERE project_id = ?",
        (ts, str(row["project_id"])),
    )
    conn.commit()
    return _project_dict(_resolve_project(conn, str(row["project_id"])))


def resume_project(conn: sqlite3.Connection, project_ref: str) -> dict[str, Any]:
    row = _resolve_project(conn, project_ref)
    ts = utc_now_iso()
    conn.execute(
        "UPDATE managed_projects SET status = 'active', updated_at = ? WHERE project_id = ?",
        (ts, str(row["project_id"])),
    )
    conn.commit()
    return _project_dict(_resolve_project(conn, str(row["project_id"])))


def record_operator_intent(
    conn: sqlite3.Connection,
    *,
    summary: str,
    intent_type: str = "explicit_requirement",
    authorization_level: str = "authorized_reversible",
    project_ref: str | None = None,
    uncertainty_notes: str = "",
    source_ref: str = "",
    requires_protected_or_destructive: bool = False,
) -> dict[str, Any]:
    """Record operator intent while preventing inferred intent from granting privileged authority."""
    project_id = str(_resolve_project(conn, project_ref)["project_id"]) if project_ref else None
    effective_auth = authorization_level
    if intent_type == "inferred_intent" and requires_protected_or_destructive:
        effective_auth = "operator_approval_required"
    if requires_protected_or_destructive and authorization_level == "authorized_reversible":
        effective_auth = "operator_approval_required"

    iid = f"intent_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO operator_intents (
            intent_id, project_id, intent_type, authorization_level, summary,
            uncertainty_notes, source_ref, status, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
        """,
        (iid, project_id, intent_type, effective_auth, summary.strip(), uncertainty_notes.strip(), source_ref.strip(), ts, ts),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM operator_intents WHERE intent_id = ?", (iid,)).fetchone()
    assert row is not None
    return {
        "intent_id": str(row["intent_id"]),
        "project_id": row["project_id"],
        "intent_type": str(row["intent_type"]),
        "authorization_level": str(row["authorization_level"]),
        "summary": str(row["summary"]),
        "uncertainty_notes": str(row["uncertainty_notes"]),
        "source_ref": str(row["source_ref"]),
        "status": str(row["status"]),
        "created_at": str(row["created_at"]),
    }


def list_operator_intents(
    conn: sqlite3.Connection,
    *,
    project_ref: str | None = None,
    status: str = "active",
) -> list[dict[str, Any]]:
    sql = "SELECT * FROM operator_intents WHERE 1=1"
    params: list[Any] = []
    if project_ref:
        pid = str(_resolve_project(conn, project_ref)["project_id"])
        sql += " AND project_id = ?"
        params.append(pid)
    if status != "all":
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY created_at ASC"
    return [
        {
            "intent_id": str(r["intent_id"]),
            "project_id": r["project_id"],
            "intent_type": str(r["intent_type"]),
            "authorization_level": str(r["authorization_level"]),
            "summary": str(r["summary"]),
            "uncertainty_notes": str(r["uncertainty_notes"]),
            "source_ref": str(r["source_ref"]),
            "status": str(r["status"]),
            "created_at": str(r["created_at"]),
        }
        for r in conn.execute(sql, params).fetchall()
    ]


def poll_project_events(conn: sqlite3.Connection, project_ref: str) -> dict[str, Any]:
    """Detect repo/git changes vs last_observed state, analyze AST impact, and enqueue 1 deduplicated task."""
    proj = _resolve_project(conn, project_ref)
    pid = str(proj["project_id"])
    if str(proj["status"]) != "active":
        return {"project_id": pid, "dormant": True, "reason": f"project_{proj['status']}", "events_created": 0, "tasks_queued": 0}

    repo = Path(str(proj["repo_path"])).resolve()
    cur_head, cur_tree = _compute_repo_state(repo)
    prev_head = str(proj["last_observed_head_sha"])
    prev_tree = str(proj["last_observed_tree_hash"])

    if cur_head == prev_head and cur_tree == prev_tree:
        return {"project_id": pid, "dormant": True, "reason": "unchanged", "events_created": 0, "tasks_queued": 0}

    dedup_key = f"{pid}:change:{cur_head}:{cur_tree}"
    existing_evt = conn.execute("SELECT event_id FROM project_events WHERE dedup_key = ?", (dedup_key,)).fetchone()
    if existing_evt is not None:
        conn.execute(
            "UPDATE managed_projects SET last_observed_head_sha = ?, last_observed_tree_hash = ?, updated_at = ? WHERE project_id = ?",
            (cur_head, cur_tree, utc_now_iso(), pid),
        )
        conn.commit()
        return {"project_id": pid, "dormant": True, "reason": "deduplicated_event", "events_created": 0, "tasks_queued": 0}

    changed_paths = _detect_changed_paths(repo, prev_head, cur_head)
    impacted_tests = _impacted_tests_ast(repo, changed_paths)
    write_targets = sorted(set(changed_paths + impacted_tests))
    event_type = "git_head_changed" if cur_head != prev_head else "worktree_changed"
    evt_id = f"pevt_{uuid.uuid4().hex[:14]}"
    task_id = f"task_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()

    conn.execute(
        """
        INSERT INTO project_events (
            event_id, project_id, event_type, dedup_key, revision_sha,
            changed_paths_json, payload_json, status, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'queued', ?)
        """,
        (
            evt_id,
            pid,
            event_type,
            dedup_key,
            cur_head,
            json.dumps(changed_paths),
            json.dumps({"impacted_tests": impacted_tests, "tree_hash": cur_tree}),
            ts,
        ),
    )

    objective = (
        f"Inspect recent change ({event_type}: {', '.join(changed_paths) or cur_tree[:12]}), "
        f"verify impacted tests ({', '.join(impacted_tests) or 'all tests'}), "
        "fix any broken contract without modifying existing test files, or verify no-change cleanly."
    )
    conn.execute(
        """
        INSERT INTO scheduled_tasks (
            task_id, project_id, event_id, gap_id, dedup_key, priority, intent_class,
            authorization_state, title, objective, write_targets_json,
            required_competencies_json, status, created_at, updated_at
        ) VALUES (?, ?, ?, NULL, ?, 20, 'change_impact', 'standing_authorized', ?, ?, ?, ?, 'queued', ?, ?)
        """,
        (
            task_id,
            pid,
            evt_id,
            dedup_key,
            f"Verify/remediate change on {proj['slug']} ({cur_head[:8]})",
            objective,
            json.dumps(write_targets),
            str(proj["required_competencies_json"]),
            ts,
            ts,
        ),
    )
    conn.execute(
        """
        UPDATE managed_projects
        SET last_observed_head_sha = ?, last_observed_tree_hash = ?, updated_at = ?
        WHERE project_id = ?
        """,
        (cur_head, cur_tree, ts, pid),
    )
    conn.commit()
    return {
        "project_id": pid,
        "dormant": False,
        "event_id": evt_id,
        "task_id": task_id,
        "event_type": event_type,
        "changed_paths": changed_paths,
        "impacted_tests": impacted_tests,
        "events_created": 1,
        "tasks_queued": 1,
    }


def enqueue_operator_task(
    conn: sqlite3.Connection,
    project_ref: str,
    *,
    title: str,
    objective: str,
    write_targets: list[str] | None = None,
    required_competencies: list[str] | None = None,
    priority: int = 10,
    dedup_key: str | None = None,
    intent_class: str = "explicit_requirement",
    authorization_state: str = "standing_authorized",
) -> dict[str, Any]:
    """Queue an explicit operator task with deduplication support."""
    proj = _resolve_project(conn, project_ref)
    pid = str(proj["project_id"])
    clean_title = title.strip()
    clean_obj = objective.strip()
    if not clean_title or not clean_obj:
        raise ValueError("Task title and objective must be non-empty")
    norm_targets = sorted(set(write_targets or []))
    req_comp = list(required_competencies if required_competencies is not None else json.loads(str(proj["required_competencies_json"])))
    payload_fp = sha256_text(json.dumps({
        "project_id": pid,
        "title": clean_title,
        "objective": clean_obj,
        "write_targets": norm_targets,
        "required_competencies": sorted(req_comp),
        "intent_class": intent_class,
        "authorization_state": authorization_state,
    }, sort_keys=True))
    dkey = dedup_key.strip() if isinstance(dedup_key, str) and dedup_key.strip() else f"{pid}:op:{payload_fp[:24]}"
    existing = conn.execute("SELECT * FROM scheduled_tasks WHERE dedup_key = ?", (dkey,)).fetchone()
    if existing is not None:
        same_payload = (
            str(existing["project_id"]) == pid
            and str(existing["title"]) == clean_title
            and str(existing["objective"]) == clean_obj
            and json.loads(str(existing["write_targets_json"])) == norm_targets
        )
        if not same_payload:
            raise ValueError(f"Conflicting task payload for existing dedup_key {dkey!r}")
        return {"task_id": str(existing["task_id"]), "deduplicated": True, "status": str(existing["status"])}
    tid = f"task_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO scheduled_tasks (
            task_id, project_id, event_id, gap_id, dedup_key, priority, intent_class,
            authorization_state, title, objective, write_targets_json,
            required_competencies_json, status, created_at, updated_at
        ) VALUES (?, ?, NULL, NULL, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?, ?)
        """,
        (
            tid,
            pid,
            dkey,
            int(priority),
            intent_class,
            authorization_state,
            title.strip(),
            objective.strip(),
            json.dumps(sorted(set(write_targets or []))),
            json.dumps(req_comp),
            ts,
            ts,
        ),
    )
    conn.commit()
    return {"task_id": tid, "deduplicated": False, "status": "queued", "priority": int(priority)}


def enqueue_gap_proposal(
    conn: sqlite3.Connection,
    project_ref: str,
    gap_id: str,
    *,
    objective_override: str | None = None,
    priority: int = 70,
    required_competencies: list[str] | None = None,
) -> dict[str, Any]:
    """Promote an open gap proposal into a lower-priority scheduled task cleanly."""
    proj = _resolve_project(conn, project_ref)
    pid = str(proj["project_id"])
    gap = conn.execute("SELECT * FROM gap_proposals WHERE gap_id = ?", (gap_id,)).fetchone()
    if gap is None:
        raise ValueError(f"Unknown gap_id: {gap_id!r}")

    dkey = f"{pid}:gap:{gap_id}"
    existing = conn.execute("SELECT * FROM scheduled_tasks WHERE dedup_key = ?", (dkey,)).fetchone()
    if existing is not None:
        return {"task_id": str(existing["task_id"]), "deduplicated": True, "status": str(existing["status"])}

    affected = json.loads(str(gap["affected_paths_json"] or "[]"))
    gap_comp = json.loads(str(gap["required_competencies_json"] or "[]"))
    proj_comp = json.loads(str(proj["required_competencies_json"] or "[]"))
    req_comp = list(required_competencies if required_competencies is not None else (proj_comp or gap_comp))
    criteria = json.loads(str(gap["acceptance_criteria_json"] or "[]"))
    objective = objective_override or (
        f"Address HORUS gap {gap_id} ({gap['title']}): affected paths={affected}. "
        f"Acceptance criteria: {criteria}."
    )
    tid = f"task_{uuid.uuid4().hex[:14]}"
    ts = utc_now_iso()
    conn.execute(
        """
        INSERT INTO scheduled_tasks (
            task_id, project_id, event_id, gap_id, dedup_key, priority, intent_class,
            authorization_state, title, objective, write_targets_json,
            required_competencies_json, status, created_at, updated_at
        ) VALUES (?, ?, NULL, ?, ?, ?, 'gap_remediation', 'standing_authorized', ?, ?, ?, ?, 'queued', ?, ?)
        """,
        (
            tid,
            pid,
            gap_id,
            dkey,
            int(priority),
            f"Remediate gap: {gap['title']}",
            objective,
            json.dumps(sorted(set(str(p) for p in affected))),
            json.dumps(req_comp),
            ts,
            ts,
        ),
    )
    conn.commit()
    return {"task_id": tid, "deduplicated": False, "status": "queued", "gap_id": gap_id}


def select_qualified_employee(
    conn: sqlite3.Connection,
    required_competencies: list[str],
    *,
    allow_fixture_sandbox: bool = False,
    preferred_agent_id: str | None = None,
) -> dict[str, Any]:
    """Select an active, hired, permitted employee holding all required verified competencies."""
    req = [str(s).strip() for s in required_competencies if str(s).strip()]
    hires = conn.execute(
        """
        SELECT h.hire_id, h.agent_id, h.hire_tier, h.status AS hire_status,
               ag.name, ag.base_model, ag.provider_hint
        FROM workforce_hires h
        JOIN workforce_agents ag ON ag.agent_id = h.agent_id
        WHERE h.status = 'active'
        ORDER BY h.hired_at ASC
        """
    ).fetchall()
    if preferred_agent_id:
        hires = [h for h in hires if str(h["agent_id"]) == preferred_agent_id]

    needed_perm = "run_lab_sandbox" if allow_fixture_sandbox else "execute_assignment"
    blocked_reasons: list[dict[str, Any]] = []
    for h in hires:
        aid = str(h["agent_id"])
        tier = str(h["hire_tier"])
        if not allow_fixture_sandbox and tier != "production_qualified":
            blocked_reasons.append({"agent_id": aid, "reason": f"hire_tier={tier}"})
            continue
        perm = conn.execute(
            """
            SELECT permission_id FROM workforce_execution_permissions
            WHERE agent_id = ? AND hire_id = ? AND scope = ? AND is_active = 1
            """,
            (aid, str(h["hire_id"]), needed_perm),
        ).fetchone()
        if perm is None:
            blocked_reasons.append({"agent_id": aid, "reason": f"missing_permission:{needed_perm}"})
            continue

        missing_skills: list[str] = []
        for skill in req:
            comp_rows = conn.execute(
                """
                SELECT c.credential_tier, c.is_fixture, c.proficiency, q.exam_attempt_id
                FROM workforce_competencies c
                JOIN thoth_qualifications q ON q.id = c.qualification_id
                WHERE c.agent_id = ? AND c.skill_slug = ?
                ORDER BY c.proficiency DESC
                """,
                (aid, skill),
            ).fetchall()
            ok = False
            for cr in comp_rows:
                if allow_fixture_sandbox:
                    ok = True
                    break
                if str(cr["credential_tier"]) == "verified_credential" and int(cr["is_fixture"]) == 0:
                    if not validate_exam_attempt_provenance(conn, str(cr["exam_attempt_id"]), expected_subject_id=aid):
                        ok = True
                        break
            if not ok:
                missing_skills.append(skill)
        if missing_skills:
            blocked_reasons.append({"agent_id": aid, "reason": "missing_verified_competencies", "skills": missing_skills})
            continue

        return {
            "qualified": True,
            "agent_id": aid,
            "hire_id": str(h["hire_id"]),
            "hire_tier": tier,
            "base_model": str(h["base_model"]),
            "provider_hint": str(h["provider_hint"]),
            "name": str(h["name"]),
        }

    return {
        "qualified": False,
        "missing_competencies": req,
        "blocked_candidates": blocked_reasons,
    }


def _recover_expired_leases(conn: sqlite3.Connection, now_utc: datetime) -> list[str]:
    rows = conn.execute(
        "SELECT task_id, claim_lease_expires_at FROM scheduled_tasks WHERE status IN ('claimed','running')"
    ).fetchall()
    recovered: list[str] = []
    now_iso = now_utc.isoformat()
    for r in rows:
        exp = _parse_iso(r["claim_lease_expires_at"])
        if exp is not None and exp <= now_utc:
            tid = str(r["task_id"])
            conn.execute(
                """
                UPDATE scheduled_tasks
                SET status = 'queued', claim_owner = NULL, claim_lease_expires_at = NULL, updated_at = ?
                WHERE task_id = ? AND status IN ('claimed','running')
                """,
                (now_iso, tid),
            )
            recovered.append(tid)
    if recovered:
        conn.commit()
    return recovered


def _clone_candidate_workspace(source_repo: Path, candidate_dir: Path) -> Path:
    if candidate_dir.exists():
        shutil.rmtree(candidate_dir, ignore_errors=True)
    shutil.copytree(
        source_repo,
        candidate_dir,
        symlinks=False,
        ignore=shutil.ignore_patterns(".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "build", "*.egg-info"),
    )
    dot_git = candidate_dir / ".git"
    if dot_git.is_file():
        dot_git.unlink()
        subprocess.run(["git", "-C", str(candidate_dir), "init"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(candidate_dir), "config", "user.email", "horus@local"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(candidate_dir), "config", "user.name", "HORUS"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(candidate_dir), "add", "-A"], check=True, capture_output=True)
        subprocess.run(["git", "-C", str(candidate_dir), "commit", "-m", "worktree baseline"], check=True, capture_output=True)
    return candidate_dir


def tick_scheduler(
    conn: sqlite3.Connection,
    *,
    project_ref: str | None = None,
    client: Any = None,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    model: str | None = None,
    allow_fixture_sandbox: bool = False,
    max_tasks: int = 1,
    owner: str = "horus-scheduler",
    lease_seconds: int = 300,
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    candidate_base_dir: str | Path | None = None,
    auto_retry_once: bool = False,
    enable_qc_review: bool = True,
    qca_chat_fn: Callable[..., dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run one bounded scheduler cycle: recover expired leases, check qualifications, execute eligible tasks."""
    now_utc = datetime.now(timezone.utc)
    recovered = _recover_expired_leases(conn, now_utc)

    sql = """
        SELECT t.*, p.slug AS project_slug, p.repo_path, p.max_turns_budget, p.max_concurrent_tasks
        FROM scheduled_tasks t
        JOIN managed_projects p ON p.project_id = t.project_id
        WHERE p.status = 'active'
          AND t.status = 'queued'
          AND t.authorization_state = 'standing_authorized'
    """
    params: list[Any] = []
    if project_ref is not None:
        proj = _resolve_project(conn, project_ref)
        sql += " AND p.project_id = ?"
        params.append(str(proj["project_id"]))
    sql += " ORDER BY t.priority ASC, t.created_at ASC, t.task_id ASC"
    queued = conn.execute(sql, params).fetchall()

    if not queued:
        return {"dormant": True, "recovered_leases": recovered, "executed": 0, "tasks": []}

    active_rows = conn.execute(
        "SELECT project_id, write_targets_json FROM scheduled_tasks WHERE status IN ('claimed','running')"
    ).fetchall()
    busy_targets_by_project: dict[str, set[str]] = {}
    active_count_by_project: dict[str, int] = {}
    for ar in active_rows:
        apid = str(ar["project_id"])
        active_count_by_project[apid] = active_count_by_project.get(apid, 0) + 1
        busy_targets_by_project.setdefault(apid, set()).update(json.loads(str(ar["write_targets_json"] or "[]")))

    results: list[dict[str, Any]] = []
    for task in queued:
        if len(results) >= max(1, int(max_tasks)):
            break
        tid = str(task["task_id"])
        pid = str(task["project_id"])
        targets = set(json.loads(str(task["write_targets_json"] or "[]")))
        busy_targets = busy_targets_by_project.get(pid, set())

        if active_count_by_project.get(pid, 0) >= int(task["max_concurrent_tasks"]):
            continue
        if targets and (targets & busy_targets):
            continue

        req_comp = json.loads(str(task["required_competencies_json"] or "[]"))
        cand = select_qualified_employee(
            conn,
            req_comp,
            allow_fixture_sandbox=allow_fixture_sandbox,
            preferred_agent_id=str(task["assigned_agent_id"]) if task["assigned_agent_id"] else None,
        )
        if not cand["qualified"]:
            ts = utc_now_iso()
            esc_res = {
                "escalated_to_thoth": True,
                "missing_competencies": cand["missing_competencies"],
                "blocked_candidates": cand["blocked_candidates"],
            }
            conn.execute(
                """
                UPDATE scheduled_tasks
                SET status = 'escalated_to_thoth', result_json = ?, updated_at = ?
                WHERE task_id = ?
                """,
                (json.dumps(esc_res, sort_keys=True), ts, tid),
            )
            conn.commit()
            results.append({"task_id": tid, "status": "escalated_to_thoth", **esc_res})
            continue

        lease_exp = (datetime.now(timezone.utc) + timedelta(seconds=max(10, int(lease_seconds)))).isoformat()
        claim_ts = utc_now_iso()
        cur = conn.execute(
            """
            UPDATE scheduled_tasks
            SET status = 'claimed', assigned_agent_id = ?, claim_owner = ?,
                claim_lease_expires_at = ?, updated_at = ?
            WHERE task_id = ? AND status = 'queued'
            """,
            (cand["agent_id"], owner, lease_exp, claim_ts, tid),
        )
        conn.commit()
        if cur.rowcount != 1:
            continue

        busy_targets_by_project.setdefault(pid, set()).update(targets)
        active_count_by_project[pid] = active_count_by_project.get(pid, 0) + 1

        assign_obj = assign_agent(
            conn,
            cand["hire_id"],
            str(task["project_slug"]),
            str(task["objective"]),
            sandbox_only=allow_fixture_sandbox,
        )
        source_repo = Path(str(task["repo_path"])).resolve()
        cand_root = (
            Path(candidate_base_dir).expanduser().resolve() / f"{tid}_{uuid.uuid4().hex[:6]}"
            if candidate_base_dir
            else Path(tempfile.mkdtemp(prefix=f"horus_cand_{tid}_"))
        )
        _clone_candidate_workspace(source_repo, cand_root)

        conn.execute(
            """
            UPDATE scheduled_tasks
            SET status = 'running', assignment_id = ?, candidate_worktree = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (assign_obj.assignment_id, str(cand_root), utc_now_iso(), tid),
        )
        conn.commit()

        from horus.quality.context import build_project_context, format_prompt_context
        from horus.quality.service import bind_task_requirements, get_task_requirements, run_independent_qc_review
        from horus.quality.verifier import run_deterministic_quality_checks

        existing_reqs = get_task_requirements(conn, tid)
        if not existing_reqs:
            existing_reqs = bind_task_requirements(
                conn,
                tid,
                [{"id": "R1", "behavior": str(task["objective"]), "mandatory": True}],
            )
        ctx = build_project_context(cand_root, str(task["objective"]), conn, project_ref=pid, requirements=existing_reqs)
        mem_ids = [str(m["id"]) for m in ctx.get("memories", [])]
        mem_ctx = format_prompt_context(ctx)
        use_model = model or cand["base_model"] or "fixture"
        eff_client = client
        if eff_client is None and chat_fn is None:
            from horus.engine.ollama_chat import OllamaChat

            eff_client = OllamaChat(timeout_s=180.0)
        sess_path = cand_root / ".horus_session.jsonl"
        targets_list = sorted(targets) if targets else None
        bind_assignment_execution(
            conn,
            assign_obj.assignment_id,
            task_id=tid,
            candidate_workspace=cand_root,
            permitted_files=targets_list,
        )
        _, stats = run_loop(
            repo=cand_root,
            objective=str(task["objective"]),
            model=use_model,
            client=eff_client,
            session=Session(sess_path, task=tid, model=use_model),
            max_turns=int(task["max_turns_budget"]),
            protect_tests=True,
            allow_new_tests=False,
            memory_context=mem_ctx,
            chat_fn=chat_fn,
            use_os_sandbox=use_os_sandbox,
            require_os_sandbox=require_os_sandbox,
            permitted_files=targets_list,
        )
        if sess_path.exists():
            sess_path.unlink()

        det_report = run_deterministic_quality_checks(
            cand_root,
            task_id=tid,
            use_os_sandbox=use_os_sandbox,
            require_os_sandbox=require_os_sandbox,
            permitted_files=targets_list,
        )
        receipt = det_report.pop("receipt_obj")
        record_verification_receipt(conn, receipt)

        qc_review_id: str | None = None
        qc_verdict = "accepted" if det_report["all_passed"] else "rejected"
        if enable_qc_review:
            qc_res = run_independent_qc_review(
                conn,
                workspace=cand_root,
                task_id=tid,
                project_id=pid,
                objective=str(task["objective"]),
                requirements=get_task_requirements(conn, tid),
                deterministic_report=det_report,
                diff_sha256=receipt.source_diff_sha256,
                model=use_model if (qca_chat_fn is not None or client is not None) else None,
                client=client if qca_chat_fn is None and client is not None else None,
                chat_fn=qca_chat_fn,
            )
            qc_review_id = qc_res["review_id"]
            qc_verdict = qc_res["verdict"]

        passed = bool(det_report["all_passed"] and qc_verdict == "accepted" and not receipt.protected_test_tampered)
        no_change_verified = bool(passed and stats.edits_applied == 0)
        cap_class = "fixture_driven" if allow_fixture_sandbox else "deterministic_verification"
        score = 1.0 if passed else 0.0
        evaluate_assignment(
            conn,
            assign_obj.assignment_id,
            passed=passed,
            score=score,
            capability_class=cap_class,
            feedback=f"outcome={receipt.outcome_class} qc={qc_verdict} collected={receipt.collected_tests} passed={receipt.passed_tests}",
            artifact_digest=receipt.source_diff_sha256,
            verification_receipt_id=receipt.receipt_id,
            require_verifier_receipt=True,
            require_os_sandbox=require_os_sandbox,
            expected_task_id=tid,
            expected_workspace=cand_root,
        )

        prev_attempts = int(task["attempt_count"])
        new_attempts = prev_attempts + 1
        prev_sig = str(task["failure_signature"] or "")
        sig = f"{stats.failure_class}:{receipt.outcome_class}"

        repeated_stopped = False
        remediation_hint = ""
        if passed:
            final_status = "completed"
        else:
            if prev_attempts >= 1 and prev_sig == sig:
                final_status = "failed"
                repeated_stopped = True
                remediation_hint = f"Repeated identical failure ({sig}); escalate to THOTH remediation or propose alternative."
            elif auto_retry_once and prev_attempts == 0:
                final_status = "queued"
            else:
                final_status = "failed"

        if passed and task["gap_id"]:
            conn.execute(
                "UPDATE gap_proposals SET status = 'resolved', updated_at = ? WHERE gap_id = ?",
                (utc_now_iso(), str(task["gap_id"])),
            )

        out_payload = {
            "passed": passed,
            "no_change_verified": no_change_verified,
            "edits_applied": stats.edits_applied,
            "turns": stats.turns,
            "verifier_receipt_id": receipt.receipt_id,
            "verifier_outcome_class": receipt.outcome_class,
            "sandbox_mode": receipt.sandbox_mode,
            "review_id": qc_review_id,
            "qc_verdict": qc_verdict,
            "source_diff_sha256": receipt.source_diff_sha256,
            "candidate_worktree": str(cand_root),
            "repeated_failure_stopped": repeated_stopped,
            "remediation_hint": remediation_hint,
            "memory_ids": mem_ids,
        }
        conn.execute(
            """
            UPDATE scheduled_tasks
            SET status = ?, claim_owner = NULL, claim_lease_expires_at = NULL,
                attempt_count = ?, failure_signature = ?, verification_receipt_id = ?,
                result_json = ?, updated_at = ?
            WHERE task_id = ?
            """,
            (
                final_status,
                new_attempts,
                sig if not passed else "",
                receipt.receipt_id,
                json.dumps(out_payload, sort_keys=True),
                utc_now_iso(),
                tid,
            ),
        )
        conn.commit()
        results.append({"task_id": tid, "status": final_status, "attempt_count": new_attempts, **out_payload})

    return {
        "dormant": len(results) == 0,
        "recovered_leases": recovered,
        "executed": len(results),
        "tasks": results,
    }


def inspect_queue(conn: sqlite3.Connection, *, project_ref: str | None = None, status: str = "all") -> list[dict[str, Any]]:
    sql = "SELECT * FROM scheduled_tasks WHERE 1=1"
    params: list[Any] = []
    if project_ref:
        pid = str(_resolve_project(conn, project_ref)["project_id"])
        sql += " AND project_id = ?"
        params.append(pid)
    if status != "all":
        sql += " AND status = ?"
        params.append(status)
    sql += " ORDER BY priority ASC, created_at ASC"
    out: list[dict[str, Any]] = []
    for r in conn.execute(sql, params).fetchall():
        out.append(
            {
                "task_id": str(r["task_id"]),
                "project_id": str(r["project_id"]),
                "gap_id": r["gap_id"],
                "priority": int(r["priority"]),
                "intent_class": str(r["intent_class"]),
                "authorization_state": str(r["authorization_state"]),
                "title": str(r["title"]),
                "status": str(r["status"]),
                "assigned_agent_id": r["assigned_agent_id"],
                "attempt_count": int(r["attempt_count"]),
                "verification_receipt_id": r["verification_receipt_id"],
                "result": json.loads(str(r["result_json"] or "{}")),
                "created_at": str(r["created_at"]),
            }
        )
    return out


def pause_task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown task_id: {task_id!r}")
    conn.execute("UPDATE scheduled_tasks SET status = 'paused', updated_at = ? WHERE task_id = ?", (utc_now_iso(), task_id))
    conn.commit()
    return {"task_id": task_id, "status": "paused"}


def cancel_task(conn: sqlite3.Connection, task_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown task_id: {task_id!r}")
    conn.execute(
        "UPDATE scheduled_tasks SET status = 'cancelled', claim_owner = NULL, claim_lease_expires_at = NULL, updated_at = ? WHERE task_id = ?",
        (utc_now_iso(), task_id),
    )
    conn.commit()
    return {"task_id": task_id, "status": "cancelled"}


def manual_assign_task(conn: sqlite3.Connection, task_id: str, agent_id: str) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is None:
        raise ValueError(f"Unknown task_id: {task_id!r}")
    ag = conn.execute("SELECT agent_id FROM workforce_agents WHERE agent_id = ?", (agent_id,)).fetchone()
    if ag is None:
        raise ValueError(f"Unknown agent_id: {agent_id!r}")
    conn.execute(
        "UPDATE scheduled_tasks SET assigned_agent_id = ?, status = 'queued', updated_at = ? WHERE task_id = ?",
        (agent_id, utc_now_iso(), task_id),
    )
    conn.commit()
    return {"task_id": task_id, "assigned_agent_id": agent_id, "status": "queued"}
