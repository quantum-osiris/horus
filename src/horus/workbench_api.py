# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unified HORUS Mobile & Browser Workbench APIs (Daily Brief, Dual Intelligence, Missions, Repo, Research).

All endpoints read real HORUS SQLite state, local repositories, AGILE roadmap locks, and local
Ollama / Qiskit-Aer substrates. Deterministic aggregation always runs first; model summarization
and Dual Intelligence run strictly on local inference with zero cloud fallback.
"""

from __future__ import annotations

import dataclasses
import json
import os
import platform
import re
import socket
import sqlite3
import subprocess
import time
import uuid
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path
from typing import Any

from horus import __version__
from horus.config import get_horus_home
from horus.db import sha256_text, utc_now_iso
from horus.inference.base import InferenceRequest
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider
from horus.inference.router import InferenceRouter
from horus.projects.service import enqueue_operator_task, register_project
from horus.quality.service import bind_task_requirements, get_task_requirements
from horus.research import commands as research_commands
from horus.research import experiments as research_experiments
from horus.research.toolchain import discover as discover_dnalang
from horus.research.toolchain import run_dnalang
from horus.sandbox_os import probe_bwrap_sandbox
from horus.security import is_forbidden_secret_name, normalize_rel_posix

_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".horus", "node_modules", ".next", "build", ".gradle",
})
_SAFE_CIRCUIT_SLUG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")


def _period_for_hour(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "midday"
    if 17 <= hour < 22:
        return "evening"
    return "late_night"


def _host_memory_mb() -> dict[str, int]:
    info: dict[str, int] = {}
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return info
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith(("MemTotal:", "MemAvailable:")):
                parts = line.split()
                if len(parts) >= 2 and parts[1].isdigit():
                    info[parts[0].rstrip(":")] = int(parts[1]) // 1024
    except OSError:
        pass
    return info


def _probe_alpha_usb() -> dict[str, Any]:
    """Non-blocking probe of the running ADB server on 127.0.0.1:5037 (never spawns a new server)."""
    from horus import link
    from horus.link.usb import ADB_SERVER, ready_devices

    paired = link.devices()
    usb_attached = False
    device_count = 0
    try:
        with socket.create_connection(ADB_SERVER, timeout=0.6) as sock:
            sock.sendall(b"000chost:devices")
            if sock.recv(4) == b"OKAY":
                raw_len = sock.recv(4)
                size = int(raw_len.decode("ascii"), 16) if raw_len else 0
                listing = sock.recv(max(0, min(size, 4096))).decode("utf-8", errors="replace")
                serials = ready_devices(listing)
                device_count = len(serials)
                usb_attached = device_count > 0
    except (OSError, ValueError):
        pass
    return {
        "usb_attached": usb_attached,
        "adb_ready_count": device_count,
        "paired_devices_count": len(paired),
        "paired_devices": [
            {"device_id": did, "name": meta.get("name", "phone"), "paired_at": meta.get("paired_at", "")}
            for did, meta in paired.items()
        ],
    }


def _notes_path() -> Path:
    path = get_horus_home() / "brief_notes.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def list_brief_notes() -> list[dict[str, Any]]:
    path = _notes_path()
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        return [item for item in raw if isinstance(item, dict)] if isinstance(raw, list) else []
    except (OSError, ValueError):
        return []


def upsert_brief_note(body: dict[str, Any]) -> dict[str, Any]:
    if str(body.get("action") or "").lower() == "delete":
        return delete_brief_note(str(body.get("id") or ""))
    title = str(body.get("title") or "").strip()
    if not title or len(title) > 400:
        raise ValueError("'title' must be 1 to 400 characters")
    kind = str(body.get("kind") or "priority").strip().lower()
    if kind not in ("priority", "reminder", "calendar", "decision"):
        kind = "priority"
    due = str(body.get("due") or "").strip()[:64]
    done = bool(body.get("done", False))
    note_id = str(body.get("id") or f"note_{uuid.uuid4().hex[:10]}").strip()

    notes = list_brief_notes()
    updated = False
    now = utc_now_iso()
    entry: dict[str, Any] = {
        "id": note_id,
        "title": title,
        "kind": kind,
        "due": due,
        "done": done,
        "updated_at": now,
    }
    for idx, item in enumerate(notes):
        if item.get("id") == note_id:
            entry["created_at"] = item.get("created_at", now)
            notes[idx] = entry
            updated = True
            break
    if not updated:
        entry["created_at"] = now
        notes.insert(0, entry)

    tmp = _notes_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(notes[:200], indent=2), encoding="utf-8")
    os.replace(tmp, _notes_path())
    return {"note": entry, "notes": notes[:50]}


def delete_brief_note(note_id: str) -> dict[str, Any]:
    clean_id = (note_id or "").strip()
    notes = [n for n in list_brief_notes() if n.get("id") != clean_id]
    tmp = _notes_path().with_suffix(".tmp")
    tmp.write_text(json.dumps(notes, indent=2), encoding="utf-8")
    os.replace(tmp, _notes_path())
    return {"deleted": clean_id, "notes": notes[:50]}


def _inspect_git_repo(repo: Path) -> dict[str, Any]:
    def _git(*args: str) -> str:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True, text=True, timeout=4, check=False,
        )
        return proc.stdout.strip() if proc.returncode == 0 else ""

    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "detached"
    head = _git("rev-parse", "--short", "HEAD") or "unknown"
    subject = _git("log", "-1", "--pretty=%s")[:140]
    porcelain = _git("status", "--porcelain")
    dirty_lines = [ln for ln in porcelain.splitlines() if ln.strip()]
    return {
        "name": repo.name,
        "path": str(repo),
        "branch": branch,
        "head_short": head,
        "last_commit_subject": subject,
        "dirty_count": len(dirty_lines),
    }


def _inspect_agile(repos: Sequence[Path]) -> dict[str, Any]:
    for repo in repos:
        roadmap_file = repo / "AGILE/Backlog/roadmap.json"
        if roadmap_file.is_file():
            try:
                data = json.loads(roadmap_file.read_text(encoding="utf-8"))
                stories = data.get("stories") or []
                sprints = data.get("sprints") or []
                by_sprint: dict[int, int] = {}
                for s in stories:
                    sp = int(s.get("sprint", 1))
                    by_sprint[sp] = by_sprint.get(sp, 0) + 1
                next_story = stories[0] if stories else None
                return {
                    "available": True,
                    "repo": repo.name,
                    "total_stories": len(stories),
                    "sprints": [
                        {"sprint": idx + 1, "name": name, "story_count": by_sprint.get(idx + 1, 0)}
                        for idx, name in enumerate(sprints)
                    ],
                    "focus": {
                        "id": next_story["id"],
                        "title": next_story["title"],
                        "priority": next_story["priority"],
                        "repo": next_story["repo"],
                        "outcome": next_story["outcome"],
                    } if next_story else None,
                    "stories": [
                        {
                            "id": s["id"],
                            "sprint": s["sprint"],
                            "priority": s["priority"],
                            "title": s["title"],
                            "repo": s["repo"],
                            "depends": s.get("depends", []),
                        }
                        for s in stories
                    ],
                }
            except (OSError, ValueError, KeyError):
                pass
    return {"available": False, "total_stories": 0, "sprints": [], "focus": None, "stories": []}


def _inspect_tasks_md(repos: Sequence[Path]) -> dict[str, Any]:
    open_items: list[str] = []
    recent_verified: list[str] = []
    counts = {"done": 0, "verified": 0, "open": 0, "other": 0}
    for repo in repos:
        tfile = repo / "TASKS.md"
        if not tfile.is_file():
            continue
        try:
            lines = [ln.strip() for ln in tfile.read_text(encoding="utf-8").splitlines() if ln.strip().startswith("- ")]
        except OSError:
            continue
        for ln in lines:
            body = ln[2:].strip()
            prefix = body.split("·", 1)[0].strip().upper()
            if prefix == "DONE":
                counts["done"] += 1
            elif prefix.startswith("VERIFIED"):
                counts["verified"] += 1
                recent_verified.append(body[:220])
            elif prefix == "OPEN":
                counts["open"] += 1
                open_items.append(body[:220])
            else:
                counts["other"] += 1
    return {
        "counts": counts,
        "open_items": open_items[:12],
        "recent_verified": list(reversed(recent_verified[-8:])),
    }


def list_missions(conn: sqlite3.Connection, *, repos: Sequence[Path] = ()) -> list[dict[str, Any]]:
    allowed = {str(r.resolve()) for r in repos} if repos else None
    rows = conn.execute(
        """
        SELECT t.*, p.slug AS project_slug, p.repo_path AS project_repo_path
        FROM scheduled_tasks t
        JOIN managed_projects p ON p.project_id = t.project_id
        ORDER BY t.updated_at DESC
        LIMIT 100
        """
    ).fetchall()
    missions: list[dict[str, Any]] = []
    for r in rows:
        repo_path = str(r["project_repo_path"])
        if allowed is not None and repo_path not in allowed:
            continue
        task_id = str(r["task_id"])
        reqs = get_task_requirements(conn, task_id)
        try:
            meta = json.loads(str(r["result_json"] or "{}"))
            if not isinstance(meta, dict):
                meta = {}
        except ValueError:
            meta = {}
        review_row = conn.execute(
            "SELECT verdict, reviewer_agent_id, verifier_receipt_id, created_at FROM eqd_reviews WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
            (task_id,),
        ).fetchone()
        session_id = str(meta.get("session_id") or "")
        session_state = None
        if session_id:
            srow = conn.execute(
                "SELECT acceptance_state, verification_receipt_id, updated_at FROM tui_engineering_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if srow is not None:
                session_state = dict(srow)
        missions.append({
            "mission_id": task_id,
            "task_id": task_id,
            "project_id": str(r["project_id"]),
            "project_slug": str(r["project_slug"]),
            "repo_path": repo_path,
            "title": str(r["title"]),
            "objective": str(r["objective"]),
            "status": str(r["status"]),
            "priority": int(r["priority"]),
            "intent_class": str(r["intent_class"]),
            "authorization_state": str(r["authorization_state"]),
            "write_targets": json.loads(str(r["write_targets_json"] or "[]")),
            "assigned_agent_id": r["assigned_agent_id"],
            "assignment_id": r["assignment_id"],
            "verification_receipt_id": r["verification_receipt_id"] or (session_state or {}).get("verification_receipt_id"),
            "session_id": session_id or None,
            "execution_session_id": session_id or "",
            "session_acceptance_state": (session_state or {}).get("acceptance_state"),
            "source_surface": meta.get("source_surface", "horus"),
            "origin_session_id": meta.get("origin_session_id") or "",
            "kind": meta.get("kind", "engineering"),
            "constraints": meta.get("constraints", []),
            "requirements": reqs,
            "acceptance_criteria": [str(req.get("behavior", "")) for req in reqs if req.get("behavior")],
            "latest_review": dict(review_row) if review_row is not None else None,
            "created_at": str(r["created_at"]),
            "updated_at": str(r["updated_at"]),
        })
    return missions


def promote_to_mission(
    conn: sqlite3.Connection,
    *,
    session_service: Any,
    body: dict[str, Any],
) -> dict[str, Any]:
    """Promote a conversation, Dual Intelligence proposal, or NEXUS selection into a persistent HORUS mission."""
    objective = str(body.get("objective") or "").strip()
    if not objective or len(objective) > 16_000:
        raise ValueError("'objective' must be 1 to 16,000 characters")
    raw_title = str(body.get("title") or "").strip()
    title = (raw_title or objective.splitlines()[0].strip())[:140]
    kind = str(body.get("kind") or "engineering").strip().lower()
    if kind not in ("engineering", "research"):
        kind = "engineering"
    source_surface = str(body.get("source_surface") or "android").strip()[:48]
    origin_session_id = str(body.get("origin_session_id") or "").strip() or None
    execute_now = bool(body.get("execute_now", False))

    raw_constraints = body.get("constraints") or []
    constraints = [str(c).strip() for c in raw_constraints if str(c).strip()][:20] if isinstance(raw_constraints, list) else []

    raw_targets = body.get("write_targets") or []
    write_targets: list[str] = []
    if isinstance(raw_targets, list):
        for t in raw_targets[:30]:
            norm = normalize_rel_posix(str(t))
            if norm and not norm.startswith("..") and not is_forbidden_secret_name(norm):
                write_targets.append(norm)

    raw_reqs = body.get("acceptance_criteria") or body.get("requirements") or []
    reqs_to_bind: list[dict[str, Any]] = []
    if isinstance(raw_reqs, list):
        for idx, item in enumerate(raw_reqs[:15], 1):
            if isinstance(item, dict):
                beh = str(item.get("behavior") or "").strip()
                rk = str(item.get("id") or f"R{idx}").strip()
                mand = bool(item.get("mandatory", True))
            else:
                beh = str(item).strip()
                rk = f"R{idx}"
                mand = True
            if beh:
                reqs_to_bind.append({"id": rk, "behavior": beh, "mandatory": mand})
    if not reqs_to_bind:
        reqs_to_bind = [
            {"id": "R1", "behavior": f"Accomplish objective: {title}", "mandatory": True},
            {"id": "R2", "behavior": "Preserve unrelated working-tree edits and pass independent verification", "mandatory": True},
        ]

    repos: list[Path] = list(getattr(session_service, "repos", None) or [])
    requested_repo = str(body.get("repo") or "").strip()
    target_repo: Path | None = None
    if requested_repo:
        cand = Path(requested_repo).expanduser().resolve()
        for r in repos:
            if r == cand or r.name == requested_repo:
                target_repo = r
                break
    if target_repo is None and repos:
        target_repo = repos[0]
    if target_repo is None:
        raise ValueError("No authorized HORUS repository is configured on this server")

    project = register_project(conn, target_repo.name, target_repo)
    intent_id = f"intent_{uuid.uuid4().hex[:14]}"
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO operator_intents (
            intent_id, project_id, intent_type, authorization_level,
            summary, uncertainty_notes, source_ref, status, created_at, updated_at
        ) VALUES (?, ?, 'explicit_requirement', 'authorized_reversible', ?, ?, ?, 'active', ?, ?)
        """,
        (
            intent_id,
            project["project_id"],
            title,
            "; ".join(constraints)[:500],
            f"{source_surface}:{origin_session_id or 'direct'}",
            now,
            now,
        ),
    )
    conn.commit()

    dedup_key = str(body.get("dedup_key") or "").strip() or None
    queued = enqueue_operator_task(
        conn,
        project["project_id"],
        title=title,
        objective=objective,
        write_targets=write_targets,
        priority=int(body.get("priority", 10)),
        dedup_key=dedup_key,
    )
    task_id = queued["task_id"]
    bound_reqs = bind_task_requirements(conn, task_id, reqs_to_bind)

    existing_row = conn.execute("SELECT result_json FROM scheduled_tasks WHERE task_id = ?", (task_id,)).fetchone()
    existing_meta: dict[str, Any] = {}
    if existing_row is not None:
        try:
            parsed = json.loads(str(existing_row["result_json"] or "{}"))
            if isinstance(parsed, dict):
                existing_meta = parsed
        except ValueError:
            pass

    exec_session_id = existing_meta.get("session_id") or origin_session_id
    if session_service is not None:
        if not exec_session_id:
            created_sess = session_service.create_session({"repo": str(target_repo)})
            exec_session_id = created_sess["session_id"]
        else:
            try:
                session_service.get_session(str(exec_session_id))
            except Exception:
                created_sess = session_service.create_session({"repo": str(target_repo)})
                exec_session_id = created_sess["session_id"]

    meta = {
        **existing_meta,
        "intent_id": existing_meta.get("intent_id") or intent_id,
        "session_id": exec_session_id,
        "source_surface": source_surface,
        "origin_session_id": origin_session_id,
        "kind": kind,
        "constraints": constraints,
    }
    conn.execute(
        "UPDATE scheduled_tasks SET result_json = ?, updated_at = ? WHERE task_id = ?",
        (json.dumps(meta, sort_keys=True), utc_now_iso(), task_id),
    )
    conn.commit()

    dispatch_result: dict[str, Any] | None = None
    if execute_now and session_service is not None and exec_session_id:
        spec_lines = [
            f"Mission {task_id}: {title}",
            f"Objective: {objective}",
        ]
        if constraints:
            spec_lines.append("Constraints:\n" + "\n".join(f"- {c}" for c in constraints))
        if write_targets:
            spec_lines.append("Scoped paths: " + ", ".join(write_targets))
        elif kind == "research":
            spec_lines.append("Read-only research inquiry: do NOT modify or create source files.")
        spec_lines.append(
            "Acceptance Criteria:\n" + "\n".join(f"- [{r['id']}] {r['behavior']}" for r in bound_reqs)
        )
        dispatch_result = session_service.submit(
            str(exec_session_id),
            {
                "text": "\n\n".join(spec_lines),
                "kind": "task" if kind == "engineering" else "chat",
                "request_id": f"mission_{task_id}",
            },
        )
        conn.execute(
            "UPDATE scheduled_tasks SET status = 'running', updated_at = ? WHERE task_id = ? AND status = 'queued'",
            (utc_now_iso(), task_id),
        )
        conn.commit()

    missions = [m for m in list_missions(conn, repos=repos) if m["task_id"] == task_id]
    mission_obj = missions[0] if missions else {"mission_id": task_id, "task_id": task_id, "title": title, "session_id": exec_session_id}
    return {
        "mission_id": task_id,
        "task_id": task_id,
        "mission": mission_obj,
        "deduplicated": queued["deduplicated"],
        "dispatched": dispatch_result,
    }


def list_models_overview(
    *,
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
    allow_gpu_contend: bool | None = None,
) -> dict[str, Any]:
    ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=allow_gpu_contend, timeout_s=1.5)
    litert = litert_provider or LiteRTLMProvider()
    oh = dataclasses.asdict(ollama.health())
    lh = dataclasses.asdict(litert.health())
    models = list(oh.get("models") or [])
    primary = models[0] if models else ""
    secondary = next((m for m in models if m != primary), primary)
    return {
        "ollama": oh,
        "litert_lm": lh,
        "models": models,
        "resident_models": oh.get("resident_models") or [],
        "recommended_dual_pair": [primary, secondary] if primary else [],
        "cloud_fallback": False,
    }


def build_daily_brief(
    conn: sqlite3.Connection,
    *,
    repos: Sequence[Path],
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
    allow_gpu_contend: bool | None = None,
    period: str | None = None,
    session_service: Any = None,
) -> dict[str, Any]:
    now_dt = datetime.now().astimezone()
    now_iso = now_dt.isoformat(timespec="seconds")
    resolved_period = period if period in ("morning", "midday", "evening", "late_night") else _period_for_hour(now_dt.hour)

    ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=allow_gpu_contend, timeout_s=1.5)
    litert = litert_provider or LiteRTLMProvider()
    ollama_health = dataclasses.asdict(ollama.health())
    litert_health = dataclasses.asdict(litert.health())
    bwrap = probe_bwrap_sandbox()
    mem_mb = _host_memory_mb()
    try:
        load_avg = [round(x, 2) for x in os.getloadavg()]
    except (AttributeError, OSError):
        load_avg = []

    alpha_state = _probe_alpha_usb()
    git_cards = [_inspect_git_repo(r) for r in repos if r.is_dir()]
    agile = _inspect_agile(repos)
    tasks_ledger = _inspect_tasks_md(repos)
    missions = list_missions(conn, repos=repos)

    sessions_payload = session_service.list_sessions() if session_service is not None else {"repos": [str(r) for r in repos], "sessions": []}
    sessions_list = sessions_payload.get("sessions", [])
    interrupted_sessions = [
        s for s in sessions_list
        if str(s.get("acceptance_state") or "").upper() in ("INTERRUPTED", "CANCELLED", "FAILED")
    ]
    running_sessions = [s for s in sessions_list if s.get("running")]

    pending_auth = conn.execute(
        "SELECT COUNT(*) FROM scheduled_tasks WHERE authorization_state = 'operator_required' AND status IN ('queued','paused')"
    ).fetchone()[0]
    v_receipts_count = conn.execute("SELECT COUNT(*) FROM verification_receipts").fetchone()[0]
    eqd_reviews_count = conn.execute("SELECT COUNT(*) FROM eqd_reviews").fetchone()[0]
    agents_count = conn.execute("SELECT COUNT(*) FROM workforce_agents").fetchone()[0]
    active_assignments = conn.execute(
        "SELECT COUNT(*) FROM workforce_assignments WHERE status IN ('assigned','in_progress','running')"
    ).fetchone()[0]
    qualifications_count = conn.execute(
        "SELECT COUNT(*) FROM thoth_qualifications WHERE is_fixture = 0"
    ).fetchone()[0]
    lessons_count = conn.execute(
        """
        SELECT COUNT(*) FROM memory_entries
        WHERE status = 'active' AND is_fixture = 0
          AND capability_class IN ('deterministic_verification','live_inference')
          AND instr(tags_json, 'engineering-lesson') > 0
        """
    ).fetchone()[0]

    tc = discover_dnalang()
    recent_exps = research_experiments.list_experiments()[:8]

    notes = list_brief_notes()
    priorities: list[dict[str, Any]] = []
    for s in interrupted_sessions[:3]:
        priorities.append({
            "kind": "resume_session",
            "title": f"Resume or inspect session {s['session_id']}: {(s.get('last_objective') or 'Unfinished work')[:90]}",
            "source": "horus.sessions",
            "session_id": s["session_id"],
        })
    if agile.get("focus"):
        f = agile["focus"]
        priorities.append({
            "kind": "agile_focus",
            "title": f"[{f['id']} · {f['priority']}] {f['title']} ({f['repo']})",
            "source": "AGILE/Backlog/roadmap.json",
            "story_id": f["id"],
        })
    for open_item in tasks_ledger["open_items"][:3]:
        priorities.append({
            "kind": "open_task",
            "title": open_item,
            "source": "TASKS.md",
        })
    for n in notes:
        if not n.get("done"):
            priorities.append({
                "kind": n.get("kind", "priority"),
                "title": str(n.get("title", "")),
                "due": n.get("due", ""),
                "note_id": n.get("id"),
                "source": "operator.notes",
            })

    return {
        "schema": "horus.daily-brief.v1",
        "generated_at": now_iso,
        "period": resolved_period,
        "horus_version": __version__,
        "nodes": {
            "source": "horus.substrate",
            "freshness_at": now_iso,
            "beta": {
                "hostname": platform.node(),
                "machine": platform.machine(),
                "platform": platform.platform(),
                "memory_mb": mem_mb,
                "load_avg": load_avg,
                "os_sandbox": bwrap,
                "ollama": {
                    "available": ollama_health.get("available", False),
                    "models_count": len(ollama_health.get("models") or []),
                    "models": (ollama_health.get("models") or [])[:30],
                    "resident_models": ollama_health.get("resident_models") or [],
                    "reason": ollama_health.get("reason", ""),
                },
                "litert_lm": {
                    "available": litert_health.get("available", False),
                    "reason": litert_health.get("reason", ""),
                },
            },
            "alpha": alpha_state,
        },
        "agile": {
            "source": "AGILE/Backlog/roadmap.json",
            "freshness_at": now_iso,
            **agile,
        },
        "tasks_ledger": {
            "source": "TASKS.md",
            "freshness_at": now_iso,
            **tasks_ledger,
        },
        "missions_and_sessions": {
            "source": "horus.db",
            "freshness_at": now_iso,
            "total_sessions": len(sessions_list),
            "running_sessions_count": len(running_sessions),
            "interrupted_sessions_count": len(interrupted_sessions),
            "recent_sessions": sessions_list[:10],
            "missions_count": len(missions),
            "missions": missions[:12],
            "pending_approvals_count": pending_auth,
            "verification_receipts_count": v_receipts_count,
            "eqd_reviews_count": eqd_reviews_count,
        },
        "workforce": {
            "source": "horus.workforce+thoth",
            "freshness_at": now_iso,
            "agents_count": agents_count,
            "active_assignments_count": active_assignments,
            "verified_qualifications_count": qualifications_count,
            "validated_lessons_count": lessons_count,
        },
        "research": {
            "source": "horus.research",
            "freshness_at": now_iso,
            "dnalang_available": tc.available,
            "dnalang_version": tc.dnalang_version,
            "simulator": tc.simulator,
            "execution_class": "CLASSICAL_SIMULATION",
            "hardware_enabled": False,
            "experiments_count": len(recent_exps),
            "recent_experiments": recent_exps,
        },
        "git_repos": {
            "source": "git.local",
            "freshness_at": now_iso,
            "repos": git_cards,
        },
        "priorities": {
            "source": "horus.priorities",
            "freshness_at": now_iso,
            "items": priorities[:15],
            "notes": notes[:30],
        },
        "cards": {
            "node_health": {
                "source": "horus.substrate",
                "status": "online",
                "hostname": platform.node(),
                "arch": platform.machine(),
                "mem_available_mb": mem_mb.get("MemAvailable", 0),
                "mem_total_mb": mem_mb.get("MemTotal", 0),
                "load_avg": ", ".join(str(x) for x in load_avg) if load_avg else "nominal",
                "sandbox": bwrap,
                "alpha_usb_attached": alpha_state.get("usb_attached", False),
            },
            "local_models": {
                "source": "ollama.local",
                "available": ollama_health.get("available", False),
                "count": len(ollama_health.get("models") or []),
                "models": (ollama_health.get("models") or [])[:30],
                "resident_models": ollama_health.get("resident_models") or [],
            },
            "daily_priorities": {
                "source": "operator.notes",
                "items": notes[:30] if notes else [
                    {
                        "id": f"auto_{idx}",
                        "title": p.get("title", ""),
                        "kind": p.get("kind", "priority"),
                        "due": p.get("due", ""),
                        "done": False,
                    }
                    for idx, p in enumerate(priorities[:6])
                ],
            },
            "agile_backlog": {
                "source": "AGILE/Backlog/roadmap.json",
                "done_count": tasks_ledger["counts"]["done"] + tasks_ledger["counts"]["verified"],
                "total_count": max(
                    agile.get("total_stories", 0),
                    tasks_ledger["counts"]["done"] + tasks_ledger["counts"]["verified"] + tasks_ledger["counts"]["open"],
                ),
                "ready_stories": [
                    {
                        "id": s["id"],
                        "title": s["title"],
                        "priority": s["priority"],
                        "files": [s.get("repo", "")],
                    }
                    for s in (agile.get("stories") or [])[:10]
                ],
            },
            "active_projects": {
                "source": "git.local",
                "items": [
                    {
                        "name": g["name"],
                        "path": g["path"],
                        "branch": g["branch"],
                        "head_sha": g["head_short"],
                        "dirty": g["dirty_count"] > 0,
                        "changed_count": g["dirty_count"],
                    }
                    for g in git_cards
                ],
            },
            "missions": {
                "source": "horus.db",
                "items": missions[:20],
            },
            "workforce": {
                "source": "horus.workforce+thoth",
                "agent_count": agents_count,
                "running_count": active_assignments + len(running_sessions),
                "completed_count": sum(1 for m in missions if m.get("status") in ("completed", "verified", "done")),
                "failed_count": sum(1 for m in missions if m.get("status") == "failed"),
            },
            "pending_decisions": {
                "source": "horus.governance",
                "total_pending": pending_auth + len(interrupted_sessions),
            },
            "quantum_research": {
                "source": "horus.experiment.v1",
                "dnalang_available": tc.available,
                "recent_experiments": [
                    {
                        "experiment_id": str(e.get("experiment_id", "")),
                        "circuit": str(e.get("circuit") or e.get("circuit_name") or "circuit"),
                        "shots": int(e.get("shots") or (e.get("parameters") or {}).get("shots") or 0),
                        "ok": e.get("status", "completed") == "completed",
                    }
                    for e in recent_exps
                ],
            },
        },
    }


def summarize_daily_brief(
    conn: sqlite3.Connection,
    brief_payload: dict[str, Any],
    *,
    model: str | None = None,
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
) -> dict[str, Any]:
    """Summarize deterministic Daily Brief facts using local inference only (never fabricates metrics)."""
    facts = {
        "period": brief_payload.get("period"),
        "ollama_models": brief_payload["nodes"]["beta"]["ollama"]["models_count"],
        "alpha_usb_attached": brief_payload["nodes"]["alpha"]["usb_attached"],
        "agile_focus": brief_payload["agile"].get("focus"),
        "tasks_counts": brief_payload["tasks_ledger"]["counts"],
        "missions_count": brief_payload["missions_and_sessions"]["missions_count"],
        "running_sessions": brief_payload["missions_and_sessions"]["running_sessions_count"],
        "interrupted_sessions": brief_payload["missions_and_sessions"]["interrupted_sessions_count"],
        "pending_approvals": brief_payload["missions_and_sessions"]["pending_approvals_count"],
        "recent_experiments": len(brief_payload["research"]["recent_experiments"]),
        "top_priorities": [p.get("title") for p in brief_payload["priorities"]["items"][:5]],
        "repos": brief_payload["git_repos"]["repos"],
    }
    ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=True)
    litert = litert_provider or LiteRTLMProvider()
    router = InferenceRouter(conn, ollama_provider=ollama, litert_provider=litert, allow_gpu_contend=True)
    req = InferenceRequest(
        prompt="Summarize this deterministic HORUS engineering state in 4 concise operational bullets:\n" + json.dumps(facts, indent=2),
        model=model,
        system_prompt=(
            "You are HORUS Daily Brief. Report only the exact numbers and facts supplied in JSON. "
            "Never invent tasks, metrics, or cloud state. Output 4 short bullet lines."
        ),
        temperature=0.1,
        max_tokens=320,
    )
    resp = router.infer(req, provider="auto", with_memory=False)
    return {
        "summary": resp.text.strip(),
        "model": resp.model,
        "provider": resp.provider,
        "capability_class": resp.capability_class,
        "is_fixture": resp.is_fixture,
        "receipt_id": resp.receipt_id,
        "latency_ms": resp.latency_ms,
    }


def _extract_bullets(text: str) -> list[str]:
    lines = []
    for raw in text.splitlines():
        clean = raw.strip().lstrip("-*•0123456789.) ").strip()
        if len(clean) >= 10:
            lines.append(clean)
    return lines[:12]


def dual_intelligence_compare(
    conn: sqlite3.Connection,
    *,
    prompt: str,
    model_a: str | None = None,
    model_b: str | None = None,
    system_prompt: str | None = None,
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
) -> dict[str, Any]:
    """Run two local models sequentially, preserving disagreements rather than forcing fake consensus."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("'prompt' must be non-empty")

    ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=True)
    litert = litert_provider or LiteRTLMProvider()
    health = ollama.health()
    installed = list(health.models or [])

    chosen_a = (model_a or "").strip() or (installed[0] if installed else None)
    chosen_b = (model_b or "").strip() or (
        next((m for m in installed if m != chosen_a), chosen_a) if installed else None
    )

    router = InferenceRouter(conn, ollama_provider=ollama, litert_provider=litert, allow_gpu_contend=True)
    base_sys = system_prompt or (
        "Analyze the engineering objective carefully. State: "
        "(1) Recommended approach, (2) Key risks/constraints, (3) Concrete acceptance checks."
    )

    t0 = time.monotonic()
    resp_a = router.infer(
        InferenceRequest(
            prompt=clean_prompt,
            model=chosen_a,
            system_prompt=base_sys + " Role: Independent Analyst A (Systems & Correctness).",
            temperature=0.2,
            max_tokens=500,
        ),
        provider="auto",
        with_memory=False,
    )
    resp_b = router.infer(
        InferenceRequest(
            prompt=clean_prompt,
            model=chosen_b,
            system_prompt=base_sys + " Role: Independent Analyst B (Adversarial Verification & Edge Cases).",
            temperature=0.3,
            max_tokens=500,
        ),
        provider="auto",
        with_memory=False,
    )
    elapsed_ms = round((time.monotonic() - t0) * 1000.0, 1)

    bullets_a = _extract_bullets(resp_a.text)
    bullets_b = _extract_bullets(resp_b.text)
    tokens_a = [set(re.findall(r"[a-z0-9_]{4,}", b.lower())) for b in bullets_a]
    tokens_b = [set(re.findall(r"[a-z0-9_]{4,}", b.lower())) for b in bullets_b]

    agreements: list[str] = []
    only_a: list[str] = []
    matched_b: set[int] = set()
    for ba, ta in zip(bullets_a, tokens_a):
        best_idx = -1
        best_j = 0.0
        for j, tb in enumerate(tokens_b):
            if not ta or not tb:
                continue
            jacc = len(ta & tb) / len(ta | tb)
            if jacc > best_j:
                best_j, best_idx = jacc, j
        if best_j >= 0.28 and best_idx >= 0:
            agreements.append(ba)
            matched_b.add(best_idx)
        else:
            only_a.append(ba)
    only_b = [bb for j, bb in enumerate(bullets_b) if j not in matched_b]

    disagreements: list[dict[str, str]] = []
    for item in only_a[:4]:
        disagreements.append({"analyst": f"A ({resp_a.model})", "position": item})
    for item in only_b[:4]:
        disagreements.append({"analyst": f"B ({resp_b.model})", "position": item})

    same_model_warning = resp_a.model == resp_b.model
    consolidated = "\n".join([
        f"Objective: {clean_prompt}",
        *(["Shared points:\n" + "\n".join(f"- {a}" for a in agreements[:4])] if agreements else []),
        *(["Unresolved divergences to verify explicitly:\n" + "\n".join(f"- [{d['analyst']}] {d['position']}" for d in disagreements[:6])] if disagreements else []),
    ])

    return {
        "schema": "horus.dual-intelligence.v1",
        "same_model_shared_weights": same_model_warning,
        "elapsed_ms": elapsed_ms,
        "analyst_a": {
            "model": resp_a.model,
            "provider": resp_a.provider,
            "capability_class": resp_a.capability_class,
            "is_fixture": resp_a.is_fixture,
            "receipt_id": resp_a.receipt_id,
            "latency_ms": resp_a.latency_ms,
            "text": resp_a.text.strip(),
            "response": resp_a.text.strip(),
        },
        "analyst_b": {
            "model": resp_b.model,
            "provider": resp_b.provider,
            "capability_class": resp_b.capability_class,
            "is_fixture": resp_b.is_fixture,
            "receipt_id": resp_b.receipt_id,
            "latency_ms": resp_b.latency_ms,
            "text": resp_b.text.strip(),
            "response": resp_b.text.strip(),
        },
        "agreements": agreements[:6],
        "disagreements": disagreements,
        "disagreement_lines": [f"[{d['analyst']}] {d['position']}" for d in disagreements],
        "consolidated_proposal": consolidated,
    }


def _resolve_allowed_repo(repos: Sequence[Path], raw_repo: str | None) -> Path:
    if not repos:
        raise ValueError("No repositories are configured on this HORUS server")
    if not raw_repo:
        return repos[0]
    cand = Path(raw_repo).expanduser().resolve()
    for r in repos:
        if r == cand or r.name == raw_repo:
            return r
    raise PermissionError(f"Repository {raw_repo!r} is not in this server's allowed list")


def inspect_repo_tree(repos: Sequence[Path], *, raw_repo: str | None = None, rel_dir: str = "", limit: int = 250) -> dict[str, Any]:
    repo = _resolve_allowed_repo(repos, raw_repo)
    clean_rel = normalize_rel_posix(rel_dir) if rel_dir.strip() else ""
    if clean_rel.startswith("..") or (clean_rel and is_forbidden_secret_name(clean_rel)):
        raise PermissionError("Refusing secret or out-of-workspace directory")
    target = (repo / clean_rel).resolve()
    if target != repo and repo not in target.parents:
        raise PermissionError("Path escapes repository root")
    if not target.is_dir():
        raise FileNotFoundError(f"Not a directory: {clean_rel or '.'}")

    entries: list[dict[str, Any]] = []
    for child in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if child.is_symlink() or child.name in _SKIP_DIRS or child.name.endswith(":Zone.Identifier"):
            continue
        rel = child.relative_to(repo).as_posix()
        if is_forbidden_secret_name(child.name) or is_forbidden_secret_name(rel):
            continue
        entries.append({
            "name": child.name,
            "path": rel,
            "kind": "dir" if child.is_dir() else "file",
            "size": child.stat().st_size if child.is_file() else 0,
            "size_bytes": child.stat().st_size if child.is_file() else 0,
        })
        if len(entries) >= max(1, min(limit, 500)):
            break
    return {"repo": str(repo), "repo_name": repo.name, "dir": clean_rel, "entries": entries}


def inspect_repo_file(repos: Sequence[Path], *, raw_repo: str | None = None, rel_path: str, max_bytes: int = 120_000) -> dict[str, Any]:
    repo = _resolve_allowed_repo(repos, raw_repo)
    clean_rel = normalize_rel_posix(rel_path)
    if not clean_rel or clean_rel.startswith("..") or is_forbidden_secret_name(clean_rel) or is_forbidden_secret_name(Path(clean_rel).name):
        raise PermissionError(f"Access to {rel_path!r} is forbidden by secret/scope policy")
    target = (repo / clean_rel).resolve()
    if repo not in target.parents or not target.is_file() or target.is_symlink():
        raise FileNotFoundError(f"No readable non-symlink file at {clean_rel!r}")
    raw = target.read_bytes()
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="replace")
    return {
        "repo": str(repo),
        "repo_name": repo.name,
        "path": clean_rel,
        "size": len(raw),
        "total_lines": text.count("\n") + (1 if text else 0),
        "truncated": truncated,
        "sha256": sha256_text(text) if not truncated else None,
        "content": text,
    }


def _materialize_dna_source(name: str, source_dna: str) -> Path:
    slug = (name or "custom_circuit").strip()
    if slug.endswith(".dna"):
        slug = slug[:-4]
    if not _SAFE_CIRCUIT_SLUG.fullmatch(slug):
        slug = "custom_" + sha256_text(source_dna)[:10]
    folder = get_horus_home() / "circuits"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    dest = folder / f"{slug}.dna"
    if len(source_dna.encode("utf-8")) > 64_000:
        raise ValueError("DNA-Lang circuit source exceeds 64 KB limit")
    dest.write_text(source_dna, encoding="utf-8")
    return dest


def compile_dna_circuit(repos: Sequence[Path], body: dict[str, Any]) -> dict[str, Any]:
    tc = discover_dnalang()
    if not tc.available:
        return {"ok": False, "code": "UNAVAILABLE", "error": tc.reason, "toolchain": tc.to_dict()}
    source_dna = body.get("source_dna")
    circuit_name = str(body.get("circuit") or "bell").strip()
    repo = repos[0] if repos else Path.cwd()
    if isinstance(source_dna, str) and source_dna.strip():
        path = _materialize_dna_source(circuit_name, source_dna)
    else:
        path = research_commands.resolve_circuit(circuit_name, repo, tc)
    rc, out, err, sandbox = run_dnalang(tc, "qasm", path)
    if rc != 0:
        return {"ok": False, "code": "COMPILE_ERROR", "error": (err or out).strip()[-1200:], "path": str(path), "sandbox": sandbox}
    return {
        "ok": True,
        "path": str(path),
        "name": path.stem,
        "circuit_name": path.name,
        "openqasm3": out,
        "qasm3": out,
        "qubits": out.count("qubit["),
        "gates": len([ln for ln in out.splitlines() if ln.strip() and not ln.strip().startswith(("OPENQASM", "include", "qubit", "bit", "//"))]),
        "sandbox": sandbox,
        "dnalang_version": tc.dnalang_version,
        "dnalang_revision": tc.dnalang_revision,
    }


def simulate_dna_circuit(repos: Sequence[Path], body: dict[str, Any]) -> dict[str, Any]:
    tc = discover_dnalang()
    if not tc.available:
        return {"ok": False, "code": "UNAVAILABLE", "error": tc.reason, "toolchain": tc.to_dict()}
    source_dna = body.get("source_dna")
    circuit_name = str(body.get("circuit") or "bell").strip()
    shots = int(body.get("shots", 1000))
    raw_seed = body.get("seed")
    seed = int(raw_seed) if raw_seed is not None and str(raw_seed).strip() != "" else None
    repo = repos[0] if repos else Path.cwd()
    if isinstance(source_dna, str) and source_dna.strip():
        path = _materialize_dna_source(circuit_name, source_dna)
    else:
        path = research_commands.resolve_circuit(circuit_name, repo, tc)
    manifest = research_experiments.simulate(
        path,
        shots=shots,
        seed=seed,
        question=str(body.get("question") or "").strip(),
        hypothesis=str(body.get("hypothesis") or "").strip(),
        acceptance_criteria=str(body.get("acceptance_criteria") or "").strip(),
        toolchain=tc,
    )
    return {
        "ok": manifest.get("status") == "completed",
        "experiment_id": manifest.get("experiment_id", ""),
        "experiment": manifest,
        "record": manifest,
        "counts": (manifest.get("results") or manifest.get("result") or {}).get("counts") or manifest.get("counts") or {},
    }


def rerun_dna_experiment(body: dict[str, Any]) -> dict[str, Any]:
    exp_id = str(body.get("experiment_id") or "").strip()
    if not exp_id:
        raise ValueError("'experiment_id' must be non-empty")
    manifest = research_experiments.rerun(exp_id)
    return {
        "ok": manifest.get("status") == "completed",
        "reproduced": manifest.get("reproduced"),
        "experiment_id": manifest.get("experiment_id", ""),
        "experiment": manifest,
        "record": manifest,
        "counts": (manifest.get("results") or manifest.get("result") or {}).get("counts") or manifest.get("counts") or {},
    }


def list_research_experiments(experiment_id: str | None = None) -> dict[str, Any]:
    tc = discover_dnalang()
    examples = sorted(p.stem for p in tc.examples.glob("*.dna")) if tc.examples else []
    if experiment_id:
        manifest = research_experiments.load_experiment(experiment_id)
        return {"toolchain": tc.to_dict(), "examples": examples, "experiment": manifest, "record": manifest}
    rows = research_experiments.list_experiments()[:50]
    return {"toolchain": tc.to_dict(), "examples": examples, "experiments": rows}


def workforce_overview(conn: sqlite3.Connection) -> dict[str, Any]:
    raw_agents = [dict(r) for r in conn.execute(
        """
        SELECT agent_id, name, role_specialization, base_model, provider_hint,
               lifecycle_stage, identity_sha256, created_at, updated_at
        FROM workforce_agents ORDER BY created_at DESC, name ASC LIMIT 100
        """
    ).fetchall()]
    agents = [
        {
            **a,
            "display_name": a.get("name") or a.get("agent_id", ""),
            "role": a.get("role_specialization") or "engineer",
            "status": a.get("lifecycle_stage") or "ready",
        }
        for a in raw_agents
    ]
    assignments = [dict(r) for r in conn.execute(
        """
        SELECT assignment_id, hire_id, agent_id, project_slug, task_description,
               task_id, status, assigned_at, completed_at
        FROM workforce_assignments ORDER BY assigned_at DESC LIMIT 100
        """
    ).fetchall()]
    courses = [dict(r) for r in conn.execute(
        "SELECT id, slug, title, description, compiled_digest, created_at FROM thoth_courses ORDER BY created_at DESC"
    ).fetchall()]
    qualifications = [dict(r) for r in conn.execute(
        """
        SELECT id, subject_id, skill_id, exam_attempt_id, credential_tier,
               capability_class, is_fixture, score, awarded_at
        FROM thoth_qualifications ORDER BY awarded_at DESC LIMIT 100
        """
    ).fetchall()]
    reviews = [dict(r) for r in conn.execute(
        """
        SELECT review_id, task_id, project_id, reviewer_agent_id, source_revision,
               diff_sha256, verdict, verifier_receipt_id, created_at
        FROM eqd_reviews ORDER BY created_at DESC LIMIT 50
        """
    ).fetchall()]
    v_receipts = [dict(r) for r in conn.execute(
        """
        SELECT receipt_id, task_id, workspace_path, returncode, collected_tests,
               passed_tests, failed_tests, sandbox_mode, outcome_class, created_at
        FROM verification_receipts ORDER BY created_at DESC LIMIT 50
        """
    ).fetchall()]
    lessons = [dict(r) for r in conn.execute(
        """
        SELECT id, title, content AS summary, capability_class, created_at
        FROM memory_entries
        WHERE status = 'active' AND is_fixture = 0
          AND instr(tags_json, 'engineering-lesson') > 0
        ORDER BY created_at DESC LIMIT 30
        """
    ).fetchall()]
    return {
        "agents": agents,
        "assignments": assignments,
        "courses": courses,
        "qualifications": qualifications,
        "eqd_reviews": reviews,
        "verification_receipts": v_receipts,
        "validated_lessons": lessons,
        "thoth": {"courses": courses, "qualifications": qualifications},
        "eqd": {"component_reviews": [{**rv, "component_id": rv.get("task_id", "")} for rv in reviews]},
    }
