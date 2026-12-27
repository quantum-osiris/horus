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
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus import __version__
from horus.agile import build_board
from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.config import get_horus_home
from horus.db import record_verification_receipt, sha256_text, utc_now_iso
from horus.engine.tools import ToolError_, Toolbox
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider, normalize_model_name, resolve_model_tag
from horus.inference.router import InferenceRouter
from horus.projects.service import enqueue_operator_task, register_project
from horus.protocol.events import SessionEventJournal
from horus.quality.service import bind_task_requirements, get_task_requirements, seed_eqd_roles_and_qualifications
from horus.quality.verifier import run_deterministic_quality_checks
from horus.research import commands as research_commands
from horus.research import experiments as research_experiments
from horus.research.toolchain import discover as discover_dnalang
from horus.research.toolchain import run_dnalang
from horus.sandbox_os import probe_bwrap_sandbox
from horus.security import SafePathGuard, is_forbidden_secret_name, normalize_rel_posix
from horus.sessions import MAX_MESSAGE_CHARS, last_request
from horus.task_fence import atomic
from horus.thoth.catalog import seed_python_foundations
from horus.workforce.service import recruit_agent

_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "__pycache__",
    ".pytest_cache", ".horus", "node_modules", ".next", "build", ".gradle",
})
_SAFE_CIRCUIT_SLUG = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}$")
_MODEL_TAG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,71}$")
_HEAVY_MODEL_TOKENS = ("70b", "34b", "32b", "27b", "22b", "14b")
_PREFERRED_FAST_ORDER = (
    "qwen25c-7b-16k:latest",
    "qwen2.5-coder:7b",
    "agy-qwen2.5-coder-7b:16k",
    "agy-qwen25c-7b-16k:16k",
    "gemma3:4b",
    "agy-gemma3-4b:16k",
    "llama3.2:3b",
    "agy-llama3.2-3b:32k",
    "qwen3:8b",
    "mistral:7b",
    "agy-mistral-7b:16k",
    "nemotron-mini:4b",
    "gemma3:1b",
)


def is_plausible_model_tag(name: str | None) -> bool:
    clean = (name or "").strip()
    return bool(clean and _MODEL_TAG_RE.match(clean))


def is_heavy_vram_model(name: str) -> bool:
    low = (name or "").lower()
    return any(tok in low for tok in _HEAVY_MODEL_TOKENS)


def rank_models_for_workstation(installed: Sequence[str], resident: Sequence[str] = ()) -> list[str]:
    """Order installed Ollama chat models so resident & 12GB-VRAM-friendly models come first."""
    res_set = set(resident or ())
    chat_models = [m for m in installed if m and "embed" not in m.lower()]
    if not chat_models:
        return list(installed)
    pref_rank = {name: idx for idx, name in enumerate(_PREFERRED_FAST_ORDER)}

    def _sort_key(m: str) -> tuple[int, int, int, str]:
        heavy = 1 if is_heavy_vram_model(m) else 0
        is_res = 0 if (m in res_set and not heavy) else 1
        return (heavy, is_res, pref_rank.get(m, 999), m.lower())

    return sorted(dict.fromkeys(chat_models), key=_sort_key)


def sanitize_and_resolve_model(
    requested: str | None,
    installed: Sequence[str],
    resident: Sequence[str] = (),
    *,
    exclude: str | None = None,
) -> tuple[str | None, bool]:
    """Validate a client-supplied model name against installed tags, healing poisoned/stale values."""
    ranked = rank_models_for_workstation(installed, resident)
    raw = (requested or "").strip()
    if not raw:
        chosen = next((m for m in ranked if m != exclude), ranked[0] if ranked else None)
        return chosen, False
    if not is_plausible_model_tag(raw):
        chosen = next((m for m in ranked if m != exclude), ranked[0] if ranked else None)
        return chosen, True
    if not ranked:
        return raw, False
    tags_map = {m: {} for m in installed}
    resolved = resolve_model_tag(raw, tags_map)
    if resolved in tags_map:
        return resolved, False
    chosen = next((m for m in ranked if m != exclude), ranked[0])
    return chosen, True


def refuse_gpu_contention(
    resident: Sequence[str], wanted: Sequence[str | None], allow_gpu_contend: bool | None = None,
) -> None:
    """Refuse to load a model beside one that something else is using, unless the operator allowed it.

    A model that is already loaded may be used again: that is what the chat client does too. ``None``
    means the operator gave no answer here, so ``HORUS_ALLOW_GPU_CONTEND`` decides.
    """
    if allow_gpu_contend is None:
        allow_gpu_contend = os.environ.get("HORUS_ALLOW_GPU_CONTEND", "").strip() == "1"
    own = {normalize_model_name(name) for name in wanted if name}
    others = [name for name in resident if normalize_model_name(name) not in own]
    if others and not allow_gpu_contend:
        raise ProviderUnavailableError(
            f"Single-slot GPU contention guard: {others} loaded in /api/ps; pass --allow-gpu-contend or "
            "HORUS_ALLOW_GPU_CONTEND=1 to override"
        )


def clean_model_reply(raw: str) -> str:
    cleaned = strip_all_reasoning_blocks(raw or "", preserve_code_spans=True).strip()
    return cleaned if cleaned else (raw or "").strip()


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


def _agile_label(value: str) -> str:
    """Keep project-provided display text free of credentials and private paths."""
    from horus.tui.rendering.ansi import sanitize_terminal_output

    text = sanitize_terminal_output(value)
    if (
        re.search(r"(?:^|\.\.|[^\w.-])[/\\]|[/\\]\.\.(?:[/\\]|$)", text)
        or re.search(r"(?i)\bbearer\s+|(?:token|secret|password|api[_-]?key)\s*[:=]", text)
        or any(is_forbidden_secret_name(part.strip("'\"(),")) for part in re.split(r"[\s/\\]+", text))
    ):
        return "[redacted]"
    return text


def _inspect_agile(repos: Sequence[Path], conn: sqlite3.Connection | None = None) -> dict[str, Any]:
    """Project only validated planning summaries, never code or task payloads from a served repo."""
    for repo in repos:
        try:
            if not (repo / "AGILE").is_dir():
                continue
            board = build_board(repo, db=conn)
        except (OSError, ValueError, sqlite3.Error, TypeError, AttributeError, LookupError, RecursionError):
            # Old or malformed evidence rows must never populate the ready queue.
            continue
        stories = []
        focus = None
        for row in board["stories"]:
            # IDs, slugs, priorities, dependency lists and signals are constrained by the planner.
            story = {k: row[k] for k in ("id", "sprint", "priority", "repo", "depends", "signal", "missing")}
            story["title"] = _agile_label(row["title"])
            stories.append(story)
            if row["id"] == board["focus"]:
                focus = {**story, "outcome": _agile_label(row["outcome"])}
        return {
            "available": True,
            "repo": _agile_label(repo.name),
            "authority": board["authority"],
            "evidence_source": board["source"],
            "observed_busy": board["observed_busy"],
            "observed_count": board["observed_count"],
            "unknown_count": board["unknown_count"],
            "total_stories": board["total_count"],
            "done_count": board["done_count"],
            "sprints": [
                {"sprint": s["sprint"], "name": _agile_label(s["name"]),
                 "story_count": s["story_count"], "done_count": s["done_count"]}
                for s in board["sprints"]
            ],
            "focus": focus,
            "stories": stories,
        }
    return {
        "available": False, "authority": "NONE", "evidence_source": "unavailable",
        "observed_busy": False, "observed_count": 0, "unknown_count": 0,
        "total_stories": 0, "done_count": 0,
        "sprints": [], "focus": None, "stories": [],
    }


def _agile_backlog(agile: dict[str, Any]) -> dict[str, Any]:
    stories = agile["stories"]
    focus = agile["focus"]
    busy = agile["observed_busy"] or any(s["signal"] in ("RECONCILE", "RESUME") for s in stories)

    def items(signal: str) -> list[dict[str, Any]]:
        return [
            {"id": s["id"], "title": s["title"], "priority": s["priority"],
             "files": [s["repo"]], "signal": signal}
            for s in stories
            if s["signal"] == signal and (signal != "PROPOSE" or not s["missing"])
        ][:10]

    return {
        "source": "AGILE/Backlog/roadmap.json",
        "available": agile["available"],
        "authority": agile["authority"],
        "evidence_source": agile["evidence_source"],
        "observed_busy": agile["observed_busy"],
        "observed_count": agile["observed_count"],
        "unknown_count": agile["unknown_count"],
        "focus": {"id": focus["id"], "signal": focus["signal"]} if focus else None,
        "done_count": agile["done_count"],
        "total_count": agile["total_stories"],
        "ready_stories": [] if busy else items("PROPOSE"),
        "review_stories": items("REVIEW"),
        "inspect_stories": items("INSPECT"),
    }


def _agile_terminal_output(agile: dict[str, Any], command: str) -> str:
    if not agile["available"]:
        return "BLOCKED — Missing or invalid roadmap or DNA policy."
    if command == "agile check":
        return (
            f"PASS {agile['total_stories']} cards, {len(agile['sprints'])} sprints, "
            "acyclic dependencies and pinned DNA policy. Product checks NOT_RUN."
        )
    lines = ["Roadmap only. No execution authority. Inspect live assignments before starting work."]
    focus = agile["focus"]
    if focus:
        lines.append(f"{focus['signal']} {focus['id']} {focus['title']}")
    for s in agile["stories"]:
        needs = " needs " + ", ".join(s["missing"]) if s["missing"] else ""
        lines.append(f"{s['id']} {s['signal']}{needs}")
    return "\n".join(lines)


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


def _extract_latest_session_output(journal_path: str | None) -> tuple[str, dict[str, Any] | None]:
    if not journal_path:
        return "", None
    jpath = Path(journal_path)
    if not jpath.is_file():
        return "", None
    try:
        events = SessionEventJournal(jpath).load_durable_events()
    except OSError:
        return "", None
    last_req = last_request(events)
    latest_text = ""
    for ev in reversed(events):
        p = ev.payload or {}
        if ev.event_type == "stream.completed":
            cand = clean_model_reply(str(p.get("content") or ""))
            if cand:
                latest_text = cand[:600]
                break
        elif ev.event_type == "verification.completed":
            cand = f"{p.get('qca_verdict', '')}: {p.get('verification_note', '')}".strip(": ")
            if cand:
                latest_text = cand[:600]
                break
        elif ev.event_type == "error.structured":
            cand = str(p.get("message") or "").strip()
            if cand:
                latest_text = cand[:600]
                break
    return latest_text, last_req


def list_missions(
    conn: sqlite3.Connection,
    *,
    repos: Sequence[Path] = (),
    session_service: Any = None,
    include_archived: bool = False,
) -> list[dict[str, Any]]:
    allowed = {str(r.resolve()) for r in repos} if repos else None
    running_session_ids: set[str] = set()
    if session_service is not None:
        try:
            for s in (session_service.list_sessions().get("sessions") or []):
                if s.get("running"):
                    running_session_ids.add(str(s.get("session_id") or ""))
        except Exception:
            pass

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
    reconciled_updates: list[tuple[str, str, str]] = []
    for r in rows:
        repo_path = str(r["project_repo_path"])
        if allowed is not None and repo_path not in allowed:
            continue
        raw_status = str(r["status"])
        if raw_status == "cancelled" and not include_archived:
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
        latest_output = ""
        last_req_info = None
        if session_id:
            srow = conn.execute(
                "SELECT acceptance_state, verification_receipt_id, journal_path, updated_at FROM tui_engineering_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if srow is not None:
                session_state = dict(srow)
                latest_output, last_req_info = _extract_latest_session_output(session_state.get("journal_path"))

        effective_status = raw_status
        display_status = raw_status.upper()
        is_actively_running = bool(session_id and session_id in running_session_ids)
        acc = str((session_state or {}).get("acceptance_state") or "").upper()
        is_verified = acc == "VERIFIED_SUCCESS" or (review_row and str(review_row["verdict"]).lower() == "accepted")
        if raw_status == "running" and session_id and not is_actively_running:
            lstate = str((last_req_info or {}).get("state") or "")
            lout = str((last_req_info or {}).get("outcome") or "").upper()
            if is_verified or lout == "VERIFIED_SUCCESS":
                effective_status = "completed"
                display_status = "VERIFIED"
            elif lstate == "interrupted" or acc == "INTERRUPTED":
                effective_status = "paused"
                display_status = "INTERRUPTED"
            elif lstate in ("failed", "cancelled") or acc in ("FAILED", "BLOCKED") or latest_output.startswith("[Stopped without a final answer"):
                effective_status = "failed"
                display_status = "FAILED"
            elif lstate in ("finished", "finished_unrecorded") or (latest_output and acc in ("PROPOSED", "COMPLETED", "IDLE")):
                effective_status = "completed"
                display_status = "COMPLETED"
            if effective_status != raw_status and session_service is not None:
                reconciled_updates.append((effective_status, utc_now_iso(), task_id))
        elif effective_status == "completed" and is_verified:
            display_status = "VERIFIED"
        elif effective_status == "paused" and acc == "INTERRUPTED":
            display_status = "INTERRUPTED"

        clean_title = str(r["title"])
        if clean_title.startswith("[Stopped without a final answer"):
            clean_title = f"Unfinished turn ({task_id[-6:]})"

        missions.append({
            "mission_id": task_id,
            "task_id": task_id,
            "project_id": str(r["project_id"]),
            "project_slug": str(r["project_slug"]),
            "repo_path": repo_path,
            "title": clean_title,
            "objective": str(r["objective"]),
            "status": effective_status,
            "display_status": display_status,
            "actively_running": is_actively_running,
            "latest_output": latest_output,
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
    if reconciled_updates:
        conn.executemany(
            "UPDATE scheduled_tasks SET status = ?, updated_at = ? WHERE task_id = ?",
            reconciled_updates,
        )
        conn.commit()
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
    execute_now = body.get("execute_now", False)
    if not isinstance(execute_now, bool):
        raise ValueError("execute_now must be a boolean")

    def items(field: str, limit: int) -> list[Any]:
        value = body.get(field, [])
        if not isinstance(value, list) or len(value) > limit:
            raise ValueError(f"{field} must be an array of at most {limit} items")
        return value

    def text(value: Any, field: str) -> str:
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing or invalid {field}")
        return value.strip()

    constraints = [text(c, "constraint") for c in items("constraints", 20)]
    write_targets = [normalize_rel_posix(text(t, "write target")) for t in items("write_targets", 30)]
    if "acceptance_criteria" in body and "requirements" in body:
        raise ValueError("Provide one acceptance set")
    raw_reqs = items("acceptance_criteria" if "acceptance_criteria" in body else "requirements", 15)
    reqs_to_bind: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_reqs, 1):
        rule = item if isinstance(item, dict) else {"behavior": item}
        key = text(rule.get("id", rule.get("req_key", f"R{idx}")), "requirement ID")
        if "req_key" in rule and text(rule["req_key"], "requirement key") != key:
            raise ValueError("Conflicting requirement IDs")
        reqs_to_bind.append({"id": key, "behavior": text(rule.get("behavior"), "requirement"),
                             "mandatory": rule.get("mandatory", True)})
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
        if target_repo is None:
            raise ValueError("Requested repository is not available for this mission")
    if target_repo is None and repos:
        target_repo = repos[0]
    if target_repo is None:
        raise ValueError("No authorized HORUS repository is configured on this server")

    guard = SafePathGuard(target_repo)
    for path in write_targets:
        if (not path or not path.isprintable() or path.startswith("/") or ":" in path
                or ".." in path.split("/") or not guard.is_safe(path)):
            raise ValueError("Unsafe mission write target")
    if origin_session_id:
        origin = session_service.get_session(origin_session_id)
        workspace = origin.get("workspace_path")
        if not workspace or Path(workspace).resolve() != target_repo.resolve():
            raise ValueError("Origin session belongs to a different repository")

    # One decision, one task, one frozen requirement set. Reserve the writer
    # before looking up the project. Never register over its existing budget.
    dedup_key = str(body.get("dedup_key") or "").strip() or None
    decision = {"kind": kind, "constraints": constraints, "execute_now": execute_now,
                "origin_session_id": origin_session_id}
    with atomic(conn) as tx:
        project = tx.execute(
            "SELECT project_id, repo_path, status FROM managed_projects WHERE slug = ?", (target_repo.name,)
        ).fetchone()
        if project is None:
            project = register_project(tx, target_repo.name, target_repo)
        elif Path(project["repo_path"]).resolve() != target_repo.resolve():
            raise ValueError("Conflicting project checkout for this mission")
        if project["status"] != "active":
            raise ValueError("Mission requires an active project")
        queued = enqueue_operator_task(
            tx, project["project_id"], title=title, objective=objective, write_targets=write_targets,
            priority=int(body.get("priority", 10)), dedup_key=dedup_key,
        )
        task_id = queued["task_id"]
        if queued["deduplicated"]:
            stored = tx.execute("SELECT result_json FROM scheduled_tasks WHERE task_id=?", (task_id,)).fetchone()
            meta = json.loads(stored[0] or "{}")
            if (not isinstance(meta, dict) or not meta.get("intent_id")
                    or any(meta.get(k) != v for k, v in decision.items())
                    or not get_task_requirements(tx, task_id)):
                raise ValueError("Conflicting or incomplete mission decision. Reconcile the original task.")
        else:
            intent_id = f"intent_{uuid.uuid4().hex[:14]}"
            now = utc_now_iso()
            tx.execute(
                """
                INSERT INTO operator_intents (
                    intent_id, project_id, intent_type, authorization_level,
                    summary, uncertainty_notes, source_ref, status, created_at, updated_at
                ) VALUES (?, ?, 'explicit_requirement', 'authorized_reversible', ?, ?, ?, 'active', ?, ?)
                """,
                (intent_id, project["project_id"], title, "; ".join(constraints)[:500],
                 f"{source_surface}:{origin_session_id or 'direct'}", now, now),
            )
            meta = dict(decision, intent_id=intent_id, session_id=None, source_surface=source_surface)
            # Immediate dispatch cannot also be claimed by the scheduler. An
            # interruption before acknowledgement leaves it paused for review.
            tx.execute("UPDATE scheduled_tasks SET result_json=?, status=? WHERE task_id=?",
                       (json.dumps(meta, sort_keys=True), "paused" if execute_now else "queued", task_id))
        bound_reqs = bind_task_requirements(tx, task_id, reqs_to_bind)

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
        message = "\n\n".join(spec_lines)
        if execute_now and len(message) > MAX_MESSAGE_CHARS:
            raise ValueError("Rendered mission exceeds the session message limit")

    # Session creation and dispatch are separate effects. A retry observes
    # the original decision even if its acknowledgement was interrupted.
    exec_session_id = meta.get("session_id")
    if not queued["deduplicated"] and session_service is not None:
        exec_session_id = origin_session_id
        if not exec_session_id:
            exec_session_id = session_service.create_session({"repo": str(target_repo)})["session_id"]
        conn.execute(
            "UPDATE scheduled_tasks SET result_json = json_set(result_json, '$.session_id', ?), "
            "updated_at = ? WHERE task_id = ?",
            (exec_session_id, utc_now_iso(), task_id),
        )
        conn.commit()

    dispatch_result: dict[str, Any] | None = None
    if not queued["deduplicated"] and execute_now and session_service is not None and exec_session_id:
        active = conn.execute(
            "SELECT 1 FROM scheduled_tasks t JOIN managed_projects p ON t.project_id=p.project_id "
            "WHERE t.task_id=? AND p.status='active' AND t.status='paused' "
            "AND t.authorization_state='standing_authorized'", (task_id,),
        ).fetchone()
        if not active:
            raise ValueError("Immediate mission needs reconciliation")
        dispatch_result = session_service.submit(
            str(exec_session_id),
            {
                "text": message,
                "kind": "task" if kind == "engineering" else "chat",
                "request_id": f"mission_{task_id}",
            },
        )
        conn.execute(
            "UPDATE scheduled_tasks SET status = 'running', updated_at = ? WHERE task_id = ? AND status = 'paused'",
            (utc_now_iso(), task_id),
        )
        conn.commit()

    missions = [m for m in list_missions(conn, repos=repos, session_service=session_service) if m["task_id"] == task_id]
    mission_obj = missions[0] if missions else {"mission_id": task_id, "task_id": task_id, "title": title, "session_id": exec_session_id}
    return {
        "mission_id": task_id,
        "task_id": task_id,
        "mission": mission_obj,
        "deduplicated": queued["deduplicated"],
        "dispatched": dispatch_result,
    }


def mission_action(
    conn: sqlite3.Connection,
    *,
    repos: Sequence[Path],
    session_service: Any,
    body: dict[str, Any],
) -> dict[str, Any]:
    """Execute, re-run, complete, or archive an existing persistent HORUS mission."""
    task_id = str(body.get("mission_id") or body.get("task_id") or "").strip()
    action = str(body.get("action") or "").strip().lower()
    if not task_id:
        raise ValueError("'mission_id' is required")
    if action not in ("execute", "rerun", "complete", "archive", "reopen"):
        raise ValueError("Unsupported mission action; expected execute, rerun, complete, archive, or reopen")

    row = conn.execute(
        """
        SELECT t.*, p.repo_path AS project_repo_path
        FROM scheduled_tasks t
        JOIN managed_projects p ON p.project_id = t.project_id
        WHERE t.task_id = ?
        """,
        (task_id,),
    ).fetchone()
    if row is None:
        raise FileNotFoundError(f"Unknown mission: {task_id}")
    repo_path = str(row["project_repo_path"])
    allowed = {str(r.resolve()) for r in repos} if repos else None
    if allowed is not None and repo_path not in allowed:
        raise PermissionError("Mission repository is outside allowed server scope")

    now = utc_now_iso()
    if action == "archive":
        conn.execute("UPDATE scheduled_tasks SET status = 'cancelled', updated_at = ? WHERE task_id = ?", (now, task_id))
        conn.commit()
        return {"ok": True, "mission_id": task_id, "status": "cancelled"}
    if action == "complete":
        conn.execute("UPDATE scheduled_tasks SET status = 'completed', updated_at = ? WHERE task_id = ?", (now, task_id))
        conn.commit()
        return {"ok": True, "mission_id": task_id, "status": "completed"}
    if action == "reopen":
        conn.execute("UPDATE scheduled_tasks SET status = 'queued', updated_at = ? WHERE task_id = ?", (now, task_id))
        conn.commit()
        return {"ok": True, "mission_id": task_id, "status": "queued"}

    if session_service is None:
        raise ValueError("SessionService is not active on this server")
    try:
        meta = json.loads(str(row["result_json"] or "{}"))
        if not isinstance(meta, dict):
            meta = {}
    except ValueError:
        meta = {}
    kind = str(meta.get("kind") or "engineering").lower()
    constraints = meta.get("constraints") if isinstance(meta.get("constraints"), list) else []
    reqs = get_task_requirements(conn, task_id)
    sid = str(meta.get("session_id") or "").strip()
    if not sid:
        created = session_service.create_session({"repo": repo_path})
        sid = str(created["session_id"])
        meta["session_id"] = sid
        conn.execute("UPDATE scheduled_tasks SET result_json = ? WHERE task_id = ?", (json.dumps(meta, sort_keys=True), task_id))
    else:
        try:
            session_service.get_session(sid)
        except Exception:
            created = session_service.create_session({"repo": repo_path})
            sid = str(created["session_id"])
            meta["session_id"] = sid
            conn.execute("UPDATE scheduled_tasks SET result_json = ? WHERE task_id = ?", (json.dumps(meta, sort_keys=True), task_id))

    spec_lines = [
        f"Mission {task_id}: {row['title']}",
        f"Objective: {row['objective']}",
    ]
    if constraints:
        spec_lines.append("Constraints:\n" + "\n".join(f"- {c}" for c in constraints))
    if kind == "research":
        spec_lines.append("Read-only research inquiry: do NOT modify or create source files.")
    if reqs:
        spec_lines.append("Acceptance Criteria:\n" + "\n".join(f"- [{r['id']}] {r['behavior']}" for r in reqs))

    dispatched = session_service.submit(
        sid,
        {
            "text": "\n\n".join(spec_lines),
            "kind": "task" if kind == "engineering" else "chat",
            "request_id": f"mission_{task_id}_{uuid.uuid4().hex[:6]}",
        },
    )
    conn.execute("UPDATE scheduled_tasks SET status = 'running', updated_at = ? WHERE task_id = ?", (now, task_id))
    conn.commit()
    return {"ok": True, "mission_id": task_id, "session_id": sid, "status": "running", "dispatched": dispatched}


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
    raw_models = list(oh.get("models") or [])
    resident = list(oh.get("resident_models") or [])
    models = rank_models_for_workstation(raw_models, resident)
    fast_models = [m for m in models if not is_heavy_vram_model(m)]
    pool = fast_models if fast_models else models
    def _family(tag: str) -> str:
        stripped = re.sub(r"^agy-", "", tag.lower())
        m_alpha = re.match(r"^[a-z]+", stripped)
        return m_alpha.group(0) if m_alpha else stripped[:4]

    primary = pool[0] if pool else ""
    primary_family = _family(primary) if primary else ""
    secondary = next(
        (m for m in pool if m != primary and _family(m) != primary_family),
        next((m for m in pool if m != primary), primary),
    )
    model_catalog = [
        {
            "name": m,
            "resident": m in resident,
            "vram_tier": "heavy_swap" if is_heavy_vram_model(m) else "fast_12gb",
        }
        for m in models
    ]
    return {
        "ollama": oh,
        "litert_lm": lh,
        "models": models,
        "model_catalog": model_catalog,
        "resident_models": resident,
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
    agile = _inspect_agile(repos, conn)
    tasks_ledger = _inspect_tasks_md(repos)
    missions = list_missions(conn, repos=repos, session_service=session_service)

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
            "title": f"[{f['signal']} · {f['id']} · {f['priority']}] {f['title']} ({f['repo']})",
            "signal": f["signal"],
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
            "agile_backlog": _agile_backlog(agile),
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
    allow_gpu_contend: bool | None = None,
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
    oh = ollama.health()
    resolved_model, healed = sanitize_and_resolve_model(model, oh.models or [], oh.resident_models or [])
    refuse_gpu_contention(oh.resident_models or [], [resolved_model], allow_gpu_contend)
    router = InferenceRouter(conn, ollama_provider=ollama, litert_provider=litert, allow_gpu_contend=True)
    req = InferenceRequest(
        prompt="Summarize this deterministic HORUS engineering state in 4 concise operational bullets:\n" + json.dumps(facts, indent=2),
        model=resolved_model,
        system_prompt=(
            "You are HORUS Daily Brief. Report only the exact numbers and facts supplied in JSON. "
            "Never invent tasks, metrics, or cloud state. Output 4 short bullet lines."
        ),
        temperature=0.1,
        max_tokens=320,
    )
    resp = router.infer(req, provider="auto", with_memory=False)
    return {
        "summary": clean_model_reply(resp.text),
        "model": resp.model,
        "requested_model_healed": healed,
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
    allow_gpu_contend: bool | None = None,
) -> dict[str, Any]:
    """Run two local models sequentially, preserving disagreements rather than forcing fake consensus."""
    clean_prompt = (prompt or "").strip()
    if not clean_prompt:
        raise ValueError("'prompt' must be non-empty")

    ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=True)
    litert = litert_provider or LiteRTLMProvider()
    health = ollama.health()
    installed = list(health.models or [])
    resident = list(health.resident_models or [])

    chosen_a, healed_a = sanitize_and_resolve_model(model_a, installed, resident)
    chosen_b, healed_b = sanitize_and_resolve_model(model_b, installed, resident, exclude=chosen_a)
    # The two models were asked for together; a third one in use is not theirs to push out.
    refuse_gpu_contention(resident, [chosen_a, chosen_b], allow_gpu_contend)

    router = InferenceRouter(conn, ollama_provider=ollama, litert_provider=litert, allow_gpu_contend=True)
    base_sys = system_prompt or (
        "Analyze the engineering objective carefully. State concise bullet points covering: "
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

    text_a = clean_model_reply(resp_a.text)
    text_b = clean_model_reply(resp_b.text)
    bullets_a = _extract_bullets(text_a)
    bullets_b = _extract_bullets(text_b)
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
        "requested_models_healed": bool(healed_a or healed_b),
        "elapsed_ms": elapsed_ms,
        "analyst_a": {
            "model": resp_a.model,
            "provider": resp_a.provider,
            "capability_class": resp_a.capability_class,
            "is_fixture": resp_a.is_fixture,
            "receipt_id": resp_a.receipt_id,
            "latency_ms": resp_a.latency_ms,
            "text": text_a,
            "response": text_a,
        },
        "analyst_b": {
            "model": resp_b.model,
            "provider": resp_b.provider,
            "capability_class": resp_b.capability_class,
            "is_fixture": resp_b.is_fixture,
            "receipt_id": resp_b.receipt_id,
            "latency_ms": resp_b.latency_ms,
            "text": text_b,
            "response": text_b,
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
    qubit_total = sum(int(n) for n in re.findall(r"\bqubit\[(\d+)\]", out)) or len(re.findall(r"\bqubit\s+[A-Za-z_]", out))
    return {
        "ok": True,
        "path": str(path),
        "name": path.stem,
        "circuit_name": path.name,
        "openqasm3": out,
        "qasm3": out,
        "qubits": qubit_total,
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
    assigned_task_ids = {str(a.get("task_id") or "") for a in assignments if a.get("task_id")}
    scheduled_assigned = conn.execute(
        """
        SELECT t.task_id, t.assigned_agent_id AS agent_id, t.title AS task_description,
               t.status, t.updated_at AS assigned_at, p.slug AS project_slug
        FROM scheduled_tasks t
        JOIN managed_projects p ON p.project_id = t.project_id
        WHERE t.assigned_agent_id IS NOT NULL AND t.status != 'cancelled'
        ORDER BY t.updated_at DESC LIMIT 50
        """
    ).fetchall()
    for sr in scheduled_assigned:
        stid = str(sr["task_id"])
        if stid not in assigned_task_ids:
            assignments.append({
                "assignment_id": f"task_claim_{stid[-8:]}",
                "hire_id": None,
                "agent_id": str(sr["agent_id"]),
                "project_slug": str(sr["project_slug"]),
                "task_description": str(sr["task_description"]),
                "task_id": stid,
                "status": str(sr["status"]),
                "assigned_at": str(sr["assigned_at"]),
                "completed_at": None,
            })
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


def workforce_action(
    conn: sqlite3.Connection,
    *,
    repos: Sequence[Path],
    body: dict[str, Any],
    ollama_provider: OllamaInferenceProvider | None = None,
) -> dict[str, Any]:
    """Initialize local HORUS workforce & THOTH catalog, assign missions, or run an EQD check."""
    action = str(body.get("action") or "").strip().lower()
    if action == "bootstrap":
        seed_python_foundations(conn)
        seed_eqd_roles_and_qualifications(conn)
        ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=True, timeout_s=2.0)
        oh = ollama.health()
        ranked = rank_models_for_workstation(oh.models or [], oh.resident_models or [])
        fast = [m for m in ranked if not is_heavy_vram_model(m)] or ranked
        primary = fast[0] if fast else "qwen2.5-coder:7b"
        secondary = next((m for m in fast if m != primary), primary)

        existing_names = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM workforce_agents").fetchall()
        }
        roster_specs = [
            ("HORUS-Architect", "Systems Architecture & Specification Lead", primary),
            ("HORUS-Implementer", "Kotlin / Python / TypeScript Software Engineer", primary),
            ("HORUS-QCA-Verifier", "Independent EQD Quality Control & Verification Analyst", secondary),
            ("HORUS-Quantum-Analyst", "DNA-Lang & Classical Simulation Research Specialist", secondary),
        ]
        created: list[str] = []
        for name, role, base_model in roster_specs:
            if name not in existing_names:
                ag = recruit_agent(conn, name=name, role_specialization=role, base_model=base_model, provider_hint="ollama")
                created.append(ag.agent_id)
        conn.commit()
        return {"ok": True, "action": "bootstrap", "created_agents": created, "overview": workforce_overview(conn)}

    if action == "assign_mission":
        agent_id = str(body.get("agent_id") or "").strip()
        task_id = str(body.get("task_id") or body.get("mission_id") or "").strip()
        if not agent_id or not task_id:
            raise ValueError("'agent_id' and 'task_id' are required")
        ag_row = conn.execute("SELECT * FROM workforce_agents WHERE agent_id = ?", (agent_id,)).fetchone()
        if ag_row is None:
            raise FileNotFoundError(f"Unknown workforce agent: {agent_id}")
        t_row = conn.execute(
            "SELECT t.*, p.slug AS project_slug FROM scheduled_tasks t JOIN managed_projects p ON p.project_id = t.project_id WHERE t.task_id = ?",
            (task_id,),
        ).fetchone()
        if t_row is None:
            raise FileNotFoundError(f"Unknown mission: {task_id}")
        now = utc_now_iso()
        hire_row = conn.execute("SELECT hire_id FROM workforce_hires WHERE agent_id = ? AND status = 'active' LIMIT 1", (agent_id,)).fetchone()
        assignment_id: str | None = None
        if hire_row is not None:
            assignment_id = f"asgn_{uuid.uuid4().hex[:12]}"
            conn.execute(
                """
                INSERT INTO workforce_assignments (
                    assignment_id, hire_id, agent_id, project_slug, task_description,
                    task_id, pre_work_memory_ids_json, status, assigned_at
                ) VALUES (?, ?, ?, ?, ?, ?, '[]', 'assigned', ?)
                """,
                (assignment_id, str(hire_row["hire_id"]), agent_id, str(t_row["project_slug"]), str(t_row["title"]), task_id, now),
            )
        conn.execute(
            """
            UPDATE scheduled_tasks
            SET assigned_agent_id = ?,
                assignment_id = COALESCE(?, assignment_id),
                status = CASE WHEN status = 'queued' THEN 'claimed' ELSE status END,
                updated_at = ?
            WHERE task_id = ?
            """,
            (agent_id, assignment_id, now, task_id),
        )
        conn.commit()
        return {"ok": True, "action": "assign_mission", "assignment_id": assignment_id or f"task_claim_{task_id[-8:]}", "overview": workforce_overview(conn)}

    if action == "eqd_check":
        repo = _resolve_allowed_repo(repos, str(body.get("repo") or "") or None)
        project = register_project(conn, repo.name, repo)
        targets: list[str] | None = None
        if (repo / "tests/test_p0_planning_approval_memory_regressions.py").is_file():
            targets = ["tests/test_p0_planning_approval_memory_regressions.py"]
        elif (repo / "tests").is_dir():
            targets = ["tests"]

        req_task_id = str(body.get("task_id") or body.get("mission_id") or "").strip()
        if req_task_id:
            t_exists = conn.execute("SELECT task_id FROM scheduled_tasks WHERE task_id = ?", (req_task_id,)).fetchone()
            if t_exists is None:
                req_task_id = ""
        if not req_task_id:
            latest_t = conn.execute(
                "SELECT task_id FROM scheduled_tasks WHERE project_id = ? ORDER BY updated_at DESC LIMIT 1",
                (project["project_id"],),
            ).fetchone()
            if latest_t is not None:
                req_task_id = str(latest_t["task_id"])
            else:
                queued_audit = enqueue_operator_task(
                    conn,
                    project["project_id"],
                    title=f"EQD Independent Quality Check ({repo.name})",
                    objective=f"Run deterministic AST, secret, and regression verification for {repo.name}.",
                    priority=20,
                )
                req_task_id = str(queued_audit["task_id"])

        checks = run_deterministic_quality_checks(
            repo,
            task_id=req_task_id,
            run_optional_linters=False,
            verification_targets=targets,
        )
        receipt_obj = checks.pop("receipt_obj")
        receipt_id = record_verification_receipt(conn, receipt_obj)

        def _is_untracked_gitignored(rel_path: str) -> bool:
            ig = subprocess.run(["git", "-C", str(repo), "check-ignore", "-q", "--", rel_path], capture_output=True, check=False)
            if ig.returncode != 0:
                return False
            tr = subprocess.run(["git", "-C", str(repo), "ls-files", "--error-unmatch", "--", rel_path], capture_output=True, check=False)
            return tr.returncode != 0

        raw_secrets = list(checks.get("secret_hits") or [])
        effective_secrets = [
            hit for hit in raw_secrets
            if not (hit.get("reason") == "forbidden_secret_filename" and _is_untracked_gitignored(str(hit.get("path") or "")))
        ]
        checks["secret_hits"] = effective_secrets
        tests_ok = checks["receipt"]["outcome_class"] == "passed" and int(checks["receipt"]["passed_tests"] or 0) > 0
        static_clean = not checks.get("ast_errors") and not effective_secrets
        if static_clean and (checks.get("all_passed") or tests_ok):
            verdict = "accepted"
        elif static_clean and checks["receipt"]["outcome_class"] == "zero_tests_collected":
            verdict = "needs_evidence"
        else:
            verdict = "rejected"

        now = utc_now_iso()
        head_proc = subprocess.run(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False)
        rev = head_proc.stdout.strip() or "working-tree"
        reviewer_row = conn.execute("SELECT agent_id FROM workforce_agents ORDER BY created_at ASC LIMIT 1").fetchone()
        if reviewer_row is None:
            ag = recruit_agent(conn, name="HORUS-QCA-Verifier", role_specialization="Independent EQD Quality Control & Verification Analyst", base_model="qwen2.5-coder:7b", provider_hint="ollama")
            reviewer_id = ag.agent_id
        else:
            reviewer_id = str(reviewer_row["agent_id"])
        review_id = f"rev_{uuid.uuid4().hex[:12]}"
        findings = [
            *checks.get("ast_errors", []),
            *checks.get("secret_hits", []),
        ]
        summary_checks = {
            "py_file_count": checks.get("py_file_count", 0),
            "ast_errors_count": len(checks.get("ast_errors") or []),
            "secret_hits_count": len(checks.get("secret_hits") or []),
            "outcome_class": checks["receipt"]["outcome_class"],
            "passed_tests": checks["receipt"]["passed_tests"],
            "failed_tests": checks["receipt"]["failed_tests"],
        }
        conn.execute(
            """
            INSERT INTO eqd_reviews (
                review_id, task_id, project_id, reviewer_agent_id, source_revision,
                diff_sha256, verdict, findings_json, deterministic_checks_json, verifier_receipt_id, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                review_id,
                req_task_id,
                project["project_id"],
                reviewer_id,
                rev,
                str(checks["receipt"]["source_diff_sha256"]),
                verdict,
                json.dumps(findings),
                json.dumps(summary_checks),
                receipt_id,
                now,
            ),
        )
        conn.commit()
        return {
            "ok": True,
            "action": "eqd_check",
            "review_id": review_id,
            "verdict": verdict,
            "repo": repo.name,
            "checks": summary_checks,
            "receipt_id": receipt_id,
            "overview": workforce_overview(conn),
        }

    raise ValueError(f"Unsupported workforce action: {action!r}")


_SAFE_TERMINAL_PRESETS: dict[str, list[str]] = {
    "horus status": ["git", "status", "-sb"],
    "git status": ["git", "status", "-sb"],
    "git status -sb": ["git", "status", "-sb"],
    "git log": ["git", "log", "-n", "10", "--oneline"],
    "git log -n 8 --oneline": ["git", "log", "-n", "8", "--oneline"],
    "git diff --stat": ["git", "diff", "--stat"],
    "git branch -a": ["git", "branch", "-a"],
}


def execute_workbench_terminal(
    repos: Sequence[Path],
    *,
    session_service: Any = None,
    body: dict[str, Any],
) -> dict[str, Any]:
    """Execute read-only diagnostic commands or session slash commands with inline stdout/stderr."""
    raw_cmd = str(body.get("command") or "").strip()
    if not raw_cmd or len(raw_cmd) > 500:
        raise ValueError("'command' must be 1 to 500 characters")
    repo = _resolve_allowed_repo(repos, str(body.get("repo") or "") or None)
    session_id = str(body.get("session_id") or "").strip()

    t0 = time.monotonic()
    if raw_cmd in ("/checkpoint", "/resume") and session_service is not None and session_id:
        if raw_cmd == "/checkpoint":
            res = session_service.checkpoint(session_id, {"label": "terminal_mobile"})
            out_txt = f"Checkpoint recorded on session {session_id}: {json.dumps(res)}"
        else:
            res = session_service.resume(session_id, {"request_id": f"term_{uuid.uuid4().hex[:8]}", "accept_current_files": True})
            out_txt = f"Resumed session {session_id}: {json.dumps(res)}"
        return {
            "ok": True,
            "command": raw_cmd,
            "repo": repo.name,
            "exit_code": 0,
            "output": out_txt,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    if raw_cmd == "horus status":
        lines = [
            f"HORUS v{__version__} • Workspace: {repo}",
            f"Sandbox bwrap: {'READY' if probe_bwrap_sandbox().get('available') else 'degraded'}",
        ]
        for r in repos:
            info = _inspect_git_repo(r)
            lines.append(f"  {info['name']}: {info['branch']} @ {info['head_short']} (modified={info['dirty_count']})")
        return {
            "ok": True,
            "command": raw_cmd,
            "repo": repo.name,
            "exit_code": 0,
            "output": "\n".join(lines),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    if raw_cmd.lower() in ("agile check", "agile next"):
        # Roadmap-only terminal presets run the installed planner in process.
        agile = _inspect_agile([repo])
        return {
            "ok": agile["available"],
            "command": raw_cmd,
            "repo": _agile_label(repo.name),
            "exit_code": 0 if agile["available"] else 2,
            "output": _agile_terminal_output(agile, raw_cmd.lower())[:8000],
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    preset_argv = _SAFE_TERMINAL_PRESETS.get(raw_cmd.lower())
    if preset_argv is not None:
        proc = subprocess.run(preset_argv, cwd=str(repo), capture_output=True, text=True, timeout=15, check=False)
        combined = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
        return {
            "ok": proc.returncode == 0,
            "command": raw_cmd,
            "repo": repo.name,
            "exit_code": proc.returncode,
            "output": combined[:8000] or "(no output)",
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    # Sandboxed read-only Toolbox command execution (rejects any write/mutation/secret access fail-closed!)
    box = Toolbox(repo, use_os_sandbox=True, read_only=True, question_runs_tests=False, cmd_timeout_s=15)
    try:
        raw_out = box.run_command(raw_cmd)
    except ToolError_ as exc:
        return {
            "ok": False,
            "command": raw_cmd,
            "repo": repo.name,
            "exit_code": 126,
            "output": str(exc),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
    m_rc = re.match(r"^exit=(-?\d+)\n?(.*)", raw_out, re.DOTALL)
    rc = int(m_rc.group(1)) if m_rc else 0
    body_out = (m_rc.group(2) if m_rc else raw_out).strip()
    return {
        "ok": rc == 0,
        "command": raw_cmd,
        "repo": repo.name,
        "exit_code": rc,
        "output": body_out[:8000] or "(exit 0, no output)",
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


# ---------------------------------------------------------------------------
# System-Wide HORUS Capture Broker & Natural-Language -> dna::}{::lang Compiler
# ---------------------------------------------------------------------------

_NUMBER_WORDS: dict[str, int] = {
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
}


def _extract_organism_block(raw: str) -> str | None:
    """Extract a balanced `organism Name { ... }` block from raw text or fenced Markdown."""
    text = (raw or "").strip()
    if not text:
        return None
    fenced = re.findall(r"```(?:dna|dnalang|[a-zA-Z0-9_-]*)?\s*\n([\s\S]*?)```", text)
    candidates = [*fenced, text]
    for cand in candidates:
        m = re.search(r"(?:lang\s+dna\s+0\.5\s*;\s*)?organism\s+[A-Za-z_][A-Za-z0-9_]*\s*\{", cand)
        if not m:
            continue
        start = m.start()
        brace_open = cand.find("{", m.end() - 1)
        depth = 0
        for idx in range(brace_open, len(cand)):
            ch = cand[idx]
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return cand[start : idx + 1].strip()
    return None


def _infer_requested_qubits(text: str, default: int = 2) -> int:
    low = (text or "").lower()
    m_num = re.search(r"\b(\d{1,2})\s*(?:-|\s)?(?:qubit|qubits|wire|wires|q)\b", low)
    if m_num:
        return max(2, min(12, int(m_num.group(1))))
    for word, val in _NUMBER_WORDS.items():
        if re.search(rf"\b{word}\s*(?:-|\s)?(?:qubit|qubits|wire|wires)\b", low):
            return val
    if "ghz4" in low:
        return 4
    if "ghz" in low and default < 3:
        return 4
    return default


def _synthesize_verified_dna_from_intent(text: str) -> tuple[str, str]:
    """Deterministically synthesize a valid `dna::}{::lang` circuit organism from natural language."""
    low = (text or "").lower()
    summary_comment = re.sub(r"\s+", " ", (text or "").strip())[:88].replace("*/", "")

    # 1. Repetition syndrome QEC (d=3 or d=5)
    if any(k in low for k in ("syndrome", "repetition", "bit-flip", "bit flip", "qec", "ancilla")):
        d = 5 if ("d=5" in low or "distance 5" in low or "5-qubit" in low) else 3
        total = 2 * d - 1
        d_params = ", ".join(f"d{i}" for i in range(d))
        a_params = ", ".join(f"a{i}" for i in range(d - 1))
        bonds_prep = "\n    ".join(f"bond d0, d{i};" for i in range(1, d))
        checks = "\n    ".join(
            f"bond d{i}, a{i};\n    bond d{i+1}, a{i};" for i in range(d - 1)
        )
        cleaves = "\n    ".join(
            [*(f"cleave a{i} -> sa{i};" for i in range(d - 1)), *(f"cleave d{i} -> cd{i};" for i in range(d))]
        )
        indices = ", ".join(str(i) for i in range(total))
        src = (
            f"// Captured intent: {summary_comment}\n"
            f"// Language: dna::}}{{::lang repetition syndrome circuit (d={d})\n"
            f"organism RepSyndromeD{d} {{\n"
            f"  gene syndrome_cycle() on {d_params}, {a_params} {{\n"
            f"    helix d0;\n"
            f"    {bonds_prep}\n"
            f"    echo(X) d1;\n"
            f"    {checks}\n"
            f"    {cleaves}\n"
            f"  }}\n"
            f"  genome {{\n"
            f"    syndrome_cycle() @ [{indices}];\n"
            f"  }}\n"
            f"}}\n"
        )
        return f"capture_rep_d{d}", src

    # 2. Staggered XY4 Dynamical Decoupling
    if any(k in low for k in ("xy4", "xy8", "dynamical decoupling", "staggered dd", "decoupling")):
        src = (
            f"// Captured intent: {summary_comment}\n"
            "// Language: dna::}{::lang staggered XY4 dynamical decoupling\n"
            "organism CaptureStaggeredXY4 {\n"
            "  gene xy4_even(T: duration) on q {\n"
            "    helix q;\n"
            "    wait(T/8) q; echo(X) q;\n"
            "    wait(T/4) q; echo(Y) q;\n"
            "    wait(T/4) q; echo(X) q;\n"
            "    wait(T/4) q; echo(Y) q;\n"
            "    wait(T/8) q;\n"
            "    helix q;\n"
            "    cleave q -> c;\n"
            "  }\n"
            "  gene xy4_odd(T: duration) on q {\n"
            "    helix q;\n"
            "    wait(T/4) q; echo(X) q;\n"
            "    wait(T/4) q; echo(Y) q;\n"
            "    wait(T/4) q; echo(X) q;\n"
            "    wait(T/4) q; echo(Y) q;\n"
            "    helix q;\n"
            "    cleave q -> c;\n"
            "  }\n"
            "  genome {\n"
            "    xy4_even(16us) @ [0];\n"
            "    xy4_odd(16us) @ [1];\n"
            "  }\n"
            "}\n"
        )
        return "capture_staggered_xy4", src

    # 3. Phase Interferometry / GHZ Phase & Uncompute / Ramsey
    if any(k in low for k in ("phase", "uncompute", "ramsey", "interferom")):
        n = _infer_requested_qubits(text, default=4)
        wires = ", ".join(f"q{i}" for i in range(n))
        fwd = "\n    ".join(f"bond q{i}, q{i+1};" for i in range(n - 1))
        twists = "\n    ".join(f"twist(pi()/4) q{i};" for i in range(n))
        rev = "\n    ".join(f"bond q{i-1}, q{i};" for i in range(n - 1, 0, -1))
        cleaves = "\n    ".join(f"cleave q{i} -> c{i};" for i in range(n))
        indices = ", ".join(str(i) for i in range(n))
        src = (
            f"// Captured intent: {summary_comment}\n"
            f"// Language: dna::}}{{::lang {n}-wire phase & uncompute\n"
            f"organism CapturePhase{n}Q {{\n"
            f"  gene phase_uncompute() on {wires} {{\n"
            f"    helix q0;\n"
            f"    {fwd}\n"
            f"    {twists}\n"
            f"    {rev}\n"
            f"    helix q0;\n"
            f"    {cleaves}\n"
            f"  }}\n"
            f"  genome {{\n"
            f"    phase_uncompute() @ [{indices}];\n"
            f"  }}\n"
            f"}}\n"
        )
        return f"capture_phase_{n}q", src

    # 4. N-qubit GHZ state (or N >= 3 entangled state)
    n = _infer_requested_qubits(text, default=4 if "ghz" in low else 2)
    if "ghz" in low or n >= 3:
        n = max(3, n)
        wires = ", ".join(f"q{i}" for i in range(n))
        bonds = "\n    ".join(f"bond q{i}, q{i+1};" for i in range(n - 1))
        cleaves = "\n    ".join(f"cleave q{i} -> c{i};" for i in range(n))
        indices = ", ".join(str(i) for i in range(n))
        src = (
            f"// Captured intent: {summary_comment}\n"
            f"// Language: dna::}}{{::lang {n}-qubit GHZ entanglement chain\n"
            f"organism CaptureGHZ{n} {{\n"
            f"  gene ghz_chain() on {wires} {{\n"
            f"    helix q0;\n"
            f"    {bonds}\n"
            f"    {cleaves}\n"
            f"  }}\n"
            f"  genome {{\n"
            f"    ghz_chain() @ [{indices}];\n"
            f"  }}\n"
            f"}}\n"
        )
        return f"capture_ghz_{n}q", src

    # 5. Default 2-qubit Bell pair
    src = (
        f"// Captured intent: {summary_comment}\n"
        "// Language: dna::}{::lang 2-qubit Bell pair\n"
        "organism CaptureBell {\n"
        "  gene bell_pair() on a, b {\n"
        "    helix a;\n"
        "    bond a, b;\n"
        "    cleave a -> ca;\n"
        "    cleave b -> cb;\n"
        "  }\n"
        "  genome {\n"
        "    bell_pair() @ [0, 1];\n"
        "  }\n"
        "}\n"
    )
    return "capture_bell_2q", src


def _deduce_capture_mode(text: str, requested_mode: str) -> str:
    mode = (requested_mode or "auto").strip().lower()
    if mode in ("dna_circuit", "dna", "circuit"):
        return "dna_circuit"
    if mode in ("research", "experiment"):
        return "research"
    if mode in ("mission", "task", "code", "engineering"):
        return "mission"
    low = (text or "").lower()
    if _extract_organism_block(text) or any(
        k in low
        for k in (
            "dna::}{::lang",
            "qubit",
            "bell",
            "ghz",
            "circuit",
            "qasm",
            "syndrome",
            "qec",
            "ramsey",
            "xy4",
            "hadamard",
            "entangl",
        )
    ):
        return "dna_circuit"
    if any(k in low for k in ("hypothesis", "paper", "arxiv", "zenodo", "experiment", "simulate")):
        return "research"
    return "mission"


def _captures_dir() -> Path:
    folder = get_horus_home() / "captures"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def list_captures(limit: int = 30) -> dict[str, Any]:
    folder = _captures_dir()
    files = sorted(folder.glob("cap_*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    items: list[dict[str, Any]] = []
    for p in files[: max(1, min(limit, 100))]:
        try:
            doc = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                items.append(doc)
        except (OSError, json.JSONDecodeError):
            continue
    return {"schema": "horus.capture-list.v1", "captures": items, "count": len(items)}


def resolve_capture(
    conn: sqlite3.Connection,
    *,
    repos: Sequence[Path],
    session_service: Any = None,
    body: dict[str, Any],
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
    allow_gpu_contend: bool | None = None,
) -> dict[str, Any]:
    """Capture text from NEXUS keyboard, Android Share/Selection, or Web IDE and compile/promote it."""
    raw_text = str(body.get("text") or "").strip()
    if not raw_text:
        raise ValueError("'text' must be non-empty")
    if len(raw_text) > 32_000:
        raw_text = raw_text[:32_000]

    requested_mode = str(body.get("target_mode") or "auto").strip().lower()
    deduced_mode = _deduce_capture_mode(raw_text, requested_mode)
    source_surface = str(body.get("source_surface") or "horus_android").strip() or "horus_android"
    run_sim = bool(body.get("simulate", False))
    create_mission = bool(body.get("create_mission", deduced_mode == "mission"))
    use_llm = bool(body.get("use_llm", True))
    shots = max(16, min(10_000, int(body.get("shots") or 512)))
    raw_seed = body.get("seed", 7)
    seed = int(raw_seed) if raw_seed is not None and str(raw_seed).strip() != "" else 7

    capture_id = f"cap_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
    source_sha256 = sha256_text(raw_text)
    now = utc_now_iso()

    source_dna = ""
    circuit_slug = ""
    synthesis_source = "none"
    compile_res: dict[str, Any] = {}
    sim_res: dict[str, Any] = {}
    mission_res: dict[str, Any] = {}

    if deduced_mode in ("dna_circuit", "research"):
        # 1. Direct user-supplied organism block
        existing_org = _extract_organism_block(raw_text)
        if existing_org:
            cand_slug = f"capture_{source_sha256[:8]}"
            chk = compile_dna_circuit(repos, {"circuit": cand_slug, "source_dna": existing_org})
            if chk.get("ok"):
                source_dna = existing_org
                circuit_slug = cand_slug
                compile_res = chk
                synthesis_source = "user_dna"

        # 2. Local Ollama synthesis guided by exact dnalang-core grammar, validated by compiler
        if not source_dna and use_llm:
            ollama = ollama_provider or OllamaInferenceProvider(allow_gpu_contend=True, timeout_s=25.0)
            litert = litert_provider or LiteRTLMProvider()
            oh = ollama.health()
            if oh.available and oh.models:
                chosen_model, _ = sanitize_and_resolve_model(
                    str(body.get("model") or "") or None,
                    list(oh.models),
                    list(oh.resident_models or ()),
                )
                grammar_prompt = (
                    "Convert the user's request into a single valid dna::}{::lang circuit organism.\n"
                    "STRICT GRAMMAR RULES (output ONLY the organism code, no explanation):\n"
                    "- Allowed statements inside `gene name() on q0, q1 { ... }`: "
                    "`helix q0;` (Hadamard), `bond q0, q1;` (CNOT), `twist(pi()/4) q0;` (RZ), "
                    "`echo(X) q0;` or `echo(Y) q0;`, `wait(16us) q0;`, and `cleave q0 -> c0;` (measure).\n"
                    "- Must end with `genome { name() @ [0, 1]; }` matching the exact wire count.\n"
                    "Example:\n"
                    "organism Bell {\n"
                    "  gene pair() on a, b {\n"
                    "    helix a;\n"
                    "    bond a, b;\n"
                    "    cleave a -> ca;\n"
                    "    cleave b -> cb;\n"
                    "  }\n"
                    "  genome { pair() @ [0, 1]; }\n"
                    "}"
                )
                try:
                    refuse_gpu_contention(oh.resident_models or [], [chosen_model], allow_gpu_contend)
                    router = InferenceRouter(conn, ollama_provider=ollama, litert_provider=litert, allow_gpu_contend=True)
                    resp = router.infer(
                        InferenceRequest(
                            prompt=raw_text[:2000],
                            model=chosen_model,
                            system_prompt=grammar_prompt,
                            temperature=0.1,
                            max_tokens=420,
                        ),
                        provider="auto",
                        with_memory=False,
                    )
                    if not resp.is_fixture:
                        cand_org = _extract_organism_block(clean_model_reply(resp.text))
                        if cand_org:
                            cand_slug = f"capture_llm_{source_sha256[:8]}"
                            chk = compile_dna_circuit(repos, {"circuit": cand_slug, "source_dna": cand_org})
                            if chk.get("ok"):
                                source_dna = cand_org
                                circuit_slug = cand_slug
                                compile_res = chk
                                synthesis_source = f"ollama_verified:{resp.model}"
                except Exception:
                    pass

        # 3. Deterministic grammar-guaranteed fallback verified through dnalang-core
        if not source_dna:
            circuit_slug, fallback_dna = _synthesize_verified_dna_from_intent(raw_text)
            chk = compile_dna_circuit(repos, {"circuit": circuit_slug, "source_dna": fallback_dna})
            source_dna = fallback_dna
            compile_res = chk
            synthesis_source = "grammar_template"

        if run_sim and compile_res.get("ok"):
            sim_res = simulate_dna_circuit(
                repos,
                {
                    "circuit": circuit_slug,
                    "source_dna": source_dna,
                    "shots": shots,
                    "seed": seed,
                    "question": raw_text[:240],
                    "hypothesis": f"Captured from {source_surface} ({capture_id})",
                },
            )

    if create_mission:
        title_line = raw_text.splitlines()[0].strip()[:72] or f"HORUS Capture ({deduced_mode})"
        mission_res = promote_to_mission(
            conn,
            session_service=session_service,
            body={
                "title": title_line,
                "objective": raw_text,
                "kind": "research" if deduced_mode in ("dna_circuit", "research") else "engineering",
                "source_surface": source_surface,
                "execute_now": bool(body.get("execute_now", False)),
            },
        )

    record = {
        "schema": "horus.capture.v1",
        "ok": bool(compile_res.get("ok", True)) if deduced_mode in ("dna_circuit", "research") else True,
        "capture_id": capture_id,
        "created_at": now,
        "source_surface": source_surface,
        "source_sha256": source_sha256,
        "source_text": raw_text,
        "requested_mode": requested_mode,
        "deduced_mode": deduced_mode,
        "synthesis_source": synthesis_source,
        "circuit_name": circuit_slug,
        "source_dna": source_dna,
        "compile": compile_res,
        "simulation": sim_res if sim_res else None,
        "experiment_id": sim_res.get("experiment_id") if sim_res else None,
        "mission": mission_res if mission_res else None,
        "mission_id": (mission_res.get("mission_id") or mission_res.get("task_id")) if mission_res else None,
    }
    (_captures_dir() / f"{capture_id}.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record
