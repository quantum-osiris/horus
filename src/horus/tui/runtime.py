# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Authoritative backend controller powering all four HORUS S10-TUI operating modes."""

from __future__ import annotations

import difflib
import json
import math
import os
import platform
import re
import shutil
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.workspace_scan import INCOMPLETE_TREE, ScanError, WorkspaceScan, git_read
from horus.assimilated.vibe_checkpoints import FileStateError, VibeWorkspaceCheckpointer
from horus.assimilated.vibe_compaction import approx_token_count
from horus.config import default_db_path, ensure_horus_home, get_horus_home
from horus.db import connect, init_db, record_verification_receipt, utc_now_iso
from horus.engine.loop import _MUTATING_FILE_TOOLS, _compact_messages, run_loop
from horus.engine.ollama_chat import OllamaChat, OllamaChatError, abort_active_chats
from horus.engine.profiles import PROFILES, get_profile
from horus.engine.session import Session
from horus.engine.structured_tools import recover_incomplete_transactions, register_structured_tools
from horus.engine.tools import ToolError_, Toolbox, command_reads_only
from horus.engines.base import stop_active_engines
from horus.engines.registry import discover_all_engines
from horus.inference import terminal
from horus.inference.base import ProviderUnavailableError
from horus.inference.litert import LiteRTLMProvider
from horus.memory.experience_ledger import retrieve_verified_experience
from horus.missions.authorization import MissionStore
from horus.protocol.assignments import Assignment, RequestConflict, lookup, request_digest, start_request
from horus.protocol.events import AcceptanceState, ProtocolEvent, SessionEventJournal
from horus.protocol.worklock import repo_work_lock
from horus.quality.orchestrator import orchestrate_engineering_task, run_s10_independent_qca
from horus.quality.pqe import compute_workspace_tree_sha256
from horus.quality.procedures import (
    extract_requirement_checklist,
    index_repository,
    not_a_project,
    select_relevant_tests,
)
from horus.quality.test_engineer import register_test_engineering_tools
from horus.quality.verifier import run_deterministic_quality_checks
from horus.repository import TraversalLimits, walk_repository
from horus.resources.discovery import discover_resources
from horus.sandbox_os import SandboxUnavailableError, probe_bwrap_sandbox, run_in_os_sandbox, stop_active_processes
from horus.devlog import is_transcript, review
from horus.security import is_forbidden_secret_name
from horus.thoth.competencies import HORUS_INTERNAL_DESIGNATIONS, inspect_pairing_qualifications
from horus.tui.workspace_context import prompt_block, remember_shell
from horus.tui.console_help import console_answer
from horus.tui.intent import asks_about_tests, console_intent, forbids_changes, is_coding_request, is_planning_request, only_asks
from horus.tui.components.approval import AuthorizationBroker, AuthorizationError, AuthorizationRequest
from horus.tui.input.completion import expand_safe_file_references
from horus.tui.rendering.ansi import sanitize_terminal_output
from horus.tui.state.store import TuiState, reduce_event

PROJECT_REQUIRED = (
    "For project work, attach one with /repo /path/to/project (or start with horus --repo /path/to/project)."
)
# How the next message is treated. "agent" decides from the message itself: a question reads, a change
# request runs the engineering procedure. "chat" and "plan" never change a file. "swarm" is "agent"
# under the team policy.
INTERACTION_MODES = ("chat", "plan", "agent", "swarm")
_PLAN_ONLY = ("\n\nReply with a plan only: numbered steps, the files each step touches, how to check each step, "
              "and what could go wrong. Do not change any file.")

TUI_SESSIONS_SQL = """
CREATE TABLE IF NOT EXISTS tui_engineering_sessions (
    session_id TEXT PRIMARY KEY,
    workspace_path TEXT NOT NULL,
    repo_branch TEXT NOT NULL DEFAULT '',
    baseline_tree_sha256 TEXT NOT NULL,
    latest_tree_sha256 TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    engine_id TEXT NOT NULL,
    policy TEXT NOT NULL DEFAULT 'single',
    mode TEXT NOT NULL,
    journal_path TEXT NOT NULL,
    last_objective TEXT NOT NULL DEFAULT '',
    acceptance_state TEXT NOT NULL DEFAULT 'PROPOSED',
    verification_receipt_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
"""


class WorkspaceFingerprintError(RuntimeError):
    """A workspace fingerprint cannot be completed within its safety bounds."""


def _fast_workspace_fingerprint(repo: Path, *, max_files: int = 20_000) -> str:
    """Bind session continuity to bounded project contents, including already-dirty files."""
    import hashlib

    # A non-project can never provide a valid edit baseline. Avoid a home-directory walk
    # on startup and every time the session row is saved, including shutdown.
    if not_a_project(repo):
        return INCOMPLETE_TREE
    scan = WorkspaceScan(repo)
    h = hashlib.sha256()
    try:
        if (repo / ".git").exists():
            head = git_read(repo, "rev-parse", "HEAD", timeout=3)
            if head.returncode == 0:
                h.update(head.stdout.strip().encode("ascii") + b"\0")
        for count, path in enumerate(scan.files(project=True), 1):
            if count > max_files:
                return INCOMPLETE_TREE
            h.update(os.fsencode(path.relative_to(repo)) + b"\0")
            h.update(hashlib.sha256(scan.read(path)).digest())
    except ScanError:
        return INCOMPLETE_TREE
    return h.hexdigest()


def _detect_git_branch(repo: Path) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--abbrev-ref", "HEAD"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 else "untracked"


def _detect_substrate_label() -> tuple[str, str]:
    is_termux = bool(os.environ.get("TERMUX_VERSION")) or "/com.termux/" in os.environ.get("PREFIX", "")
    arch = platform.machine().lower()
    if is_termux or arch in ("aarch64", "arm64"):
        return ("Node Alpha · Termux ARM64" if is_termux else f"Node Alpha · {arch}"), "node_alpha"
    proc_ver = ""
    if Path("/proc/version").is_file():
        proc_ver = Path("/proc/version").read_text(encoding="utf-8", errors="ignore").lower()
    if "microsoft" in proc_ver or "wsl" in proc_ver:
        return "Node Beta · WSL2", "node_beta"
    return f"Node Beta · Linux {arch}", "node_beta"


def _live_vram_mib(ps_entry: dict[str, Any] | None) -> float | None:
    """Convert one live /api/ps VRAM measurement without inventing missing data."""
    if ps_entry is None or "size_vram" not in ps_entry:
        return None
    value = ps_entry["size_vram"]
    if type(value) is not int or not 0 <= value < 2**64:
        return None
    if value == 0:
        return 0.0
    return round(value / 1048576, 1)


def _verification_evidence(result: dict[str, Any]) -> dict[str, Any]:
    """Report the last attempt's observed checks separately from the worker outcome."""
    attempt = (result.get("worker_history") or [{}])[-1] or {}
    order = (result.get("work_orders") or [{}])[-1] or {}
    evidence = order.get("reproducible_evidence") or {}
    receipt = attempt.get("verification_receipt_id")
    linked = bool(receipt and receipt == evidence.get("receipt_id")
                  and attempt.get("attempt") is not None and attempt["attempt"] == order.get("iteration")
                  and attempt.get("qca_verdict") == order.get("verdict"))
    deterministic = bool(receipt and attempt.get("det_all_passed") is True)
    reviewed = linked and order.get("advisory_model_audit") is True
    count = evidence.get("audited_requirements")
    positive = reviewed and order.get("verdict") == "accepted" and type(count) is int and count > 0
    verdict = "accepted" if positive else "rejected" if linked and order.get("verdict") == "rejected" else "indeterminate"
    outcome = result.get("outcome")
    if outcome == "VERIFIED_SUCCESS" and not (
        result.get("accepted") is True and deterministic and positive and result.get("acceptance_receipt_id")
    ):
        outcome = "INDEPENDENT_VERIFICATION_PENDING" if deterministic and verdict != "rejected" else "VERIFICATION_FAILURE"
    return {
        "qca_verdict": verdict,
        "independent_review_recorded": positive or (reviewed and verdict == "rejected"),
        "audited_requirements": count if positive else None,
        "deterministic_all_passed": deterministic,
        "deterministic_receipt_id": receipt,
        "worker_outcome": result.get("outcome"),
        "outcome": outcome,
    }


def _unified_diff(old: dict[str, str], new: dict[str, str]) -> str:
    """What changed between two readings of the same files."""
    out: list[str] = []
    for rel in sorted({*old, *new}):
        out += difflib.unified_diff(
            old.get(rel, "").splitlines(), new.get(rel, "").splitlines(), f"a/{rel}", f"b/{rel}", lineterm="", n=2)
    return "\n".join(out)


def _progress_detail(kind: str, ev: dict[str, Any]) -> str:
    """One line on what a dispatched engine reported, or "" for events that say nothing to the operator."""
    if kind == "start":
        return f"started on {ev.get('model')}"
    if kind == "state_change":
        return str(ev.get("state") or "").replace("_", " ").lower()
    if kind == "llm_turn":
        return f"model reply for {str(ev.get('stage') or 'round ' + str(ev.get('round') or 1)).replace('_', ' ').lower()}"
    if kind == "static_analysis":
        found = ev.get("diagnostics") or []
        return "static analysis passed" if ev.get("ok") else f"static analysis: {len(found)} finding(s)"
    if kind == "verify_round":
        return "tests passed" if ev.get("pytest_ok") else "tests failed, repairing"
    if kind in ("stdout", "stderr"):
        return str(ev.get("line") or "").strip()
    return ""


class HorusRuntimeController:
    """Shared backend execution, governance, session persistence, and verification controller."""

    def __init__(
        self,
        *,
        repo: str | Path = ".",
        model: str = "qwen25c-7b-16k:latest",
        provider: str = "ollama",
        engine_id: str = "native_horus",
        policy: str = "single",
        explicit_engine: bool = False,
        explicit_policy: bool = False,
        mode: str = "inline",
        db_path: str | Path | None = None,
        session_id: str | None = None,
        resume_last: bool = False,
        host: str | None = None,
        num_ctx: int | None = None,
        temperature: float = 0.1,
        num_predict: int = 2048,
        use_os_sandbox: bool = True,
        client: OllamaChat | None = None,
        chat_fn: Callable[..., dict[str, Any]] | None = None,
        task_timeout_s: int = 180,
    ) -> None:
        ensure_horus_home()
        self.repo = Path(repo).expanduser().resolve()
        self.chat_only = bool(not_a_project(self.repo))
        self.db_target = init_db(db_path or default_db_path())
        self.conn = connect(self.db_target)
        self.conn.executescript(TUI_SESSIONS_SQL)
        columns = {str(row[1]) for row in self.conn.execute("PRAGMA table_info(tui_engineering_sessions)")}
        if "configuration" not in columns:  # older databases gain the column; their rows read as NULL
            self.conn.execute("ALTER TABLE tui_engineering_sessions ADD COLUMN configuration TEXT")
        if "policy" not in columns:
            self.conn.execute("ALTER TABLE tui_engineering_sessions ADD COLUMN policy TEXT NOT NULL DEFAULT 'single'")
        self.conn.commit()

        self.provider = provider
        self.model = model
        self.engine_id = engine_id
        clean_policy = str(policy or "single").strip().lower()
        if clean_policy not in {"single", "heterogeneous", "team"}:
            raise ValueError(f"Unknown policy {policy!r}; expected one of single, heterogeneous, team")
        self.policy = clean_policy
        self._explicit_engine = bool(explicit_engine)
        self._explicit_policy = bool(explicit_policy)
        self.mode = mode
        self.num_ctx = int(num_ctx or 0)  # 0: resolve the measured profile once the session model is known
        self.temperature = float(temperature)
        self.num_predict = int(num_predict)
        self.use_os_sandbox = bool(use_os_sandbox)
        self.host = host
        self.client = client or OllamaChat(base_url=host, timeout_s=120.0, guard_dispatch=True)
        self.chat_fn = chat_fn
        self.route_coding_chat = chat_fn is None  # an injected chat function stands in for the model
        self._task_note = ""
        self._last_shell: dict[str, Any] | None = None  # end of the last `!command`, for the next request
        self.auth_broker = AuthorizationBroker()
        self.checkpointer = VibeWorkspaceCheckpointer(self.repo)
        self._cancel_event = threading.Event()
        self._active_proc_lock = threading.Lock()
        self._active_proc: subprocess.Popen[str] | None = None
        self.route_target = "local"  # "local" | "node_beta_remote"
        self._nodes_cache: tuple[float, dict[str, Any]] | None = None
        self.compact_max_chars = 28000
        self.listener: Callable[[ProtocolEvent], None] | None = None  # a view that shows events as they happen
        self._link: Any = None
        self.task_timeout_s = int(task_timeout_s)
        self._floor_owner = object()
        self._interaction = "chat" if provider == "qal" else "agent"
        self._policy_before_swarm = "single"
        try:
            self._open_session(session_id, resume_last=resume_last)
        except BaseException:
            from horus.configuration.enforcement import set_session_floor

            set_session_floor(None, owner=self._floor_owner)
            self.conn.close()
            raise

    def _open_session(self, session_id: str | None, *, resume_last: bool, switching: bool = False) -> None:
        sess_dir = (get_horus_home() / "tui_sessions").resolve()
        sess_dir.mkdir(parents=True, exist_ok=True)

        resumed_row: sqlite3.Row | None = None
        if session_id:
            resumed_row = self.conn.execute(
                "SELECT * FROM tui_engineering_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
        elif resume_last:
            resumed_row = self.conn.execute(
                "SELECT * FROM tui_engineering_sessions WHERE workspace_path = ? ORDER BY updated_at DESC LIMIT 1",
                (str(self.repo),),
            ).fetchone()

        # Never silently change the destination of a saved session.
        if resumed_row is not None and (resumed_row["provider"] == "qal") != (self.provider == "qal"):
            raise ValueError("Open this session with its original provider.")
        if resumed_row is not None and str(resumed_row["workspace_path"]) != str(self.repo):
            raise ValueError("session belongs to a different workspace")
        # Preflight the exact events we will replay. Recovery may modify the
        # workspace, and a denied switch must leave the current session live.
        recorded = None
        if resumed_row is not None:
            from horus.configuration.session import check_session_mission, read_runtime_identity

            recorded = read_runtime_identity(resumed_row["configuration"])
            check_session_mission(recorded)
            sid = str(resumed_row["session_id"])
            jpath = Path(str(resumed_row["journal_path"]))
        else:
            sid = session_id or f"hsess_{uuid.uuid4().hex[:12]}"
            jpath = sess_dir / f"{sid}.protocol.jsonl"
        journal = SessionEventJournal(jpath, session_id=sid)
        events = journal.load_durable_events()
        if resumed_row is not None:
            last = recorded
            for event in events:
                if event.event_type == "session.configuration":
                    if event.payload.get("started_with") != recorded:
                        raise ValueError("Stored session configuration disagrees with its journal. Restore the backup.")
                    last = event.payload.get("resumed_with") or recorded or last
            check_session_mission(last)
        if switching:
            self._sync_session_row()
            self.journal.emit("session.closed", producer="horus.runtime", execution_node=self.node_id)

        substrate_label, self.node_id = _detect_substrate_label()
        recovery_incomplete = False
        with repo_work_lock(self.repo) as free:
            if free and not self.chat_only:  # never restore transactions from a non-project
                try:
                    recover_incomplete_transactions(self.repo)
                except ScanError:
                    recovery_incomplete = True
                except OSError:
                    pass
        branch = _detect_git_branch(self.repo)
        cur_tree_sha = INCOMPLETE_TREE if recovery_incomplete else _fast_workspace_fingerprint(self.repo)

        if resumed_row is not None:
            self.model = str(resumed_row["model"] or self.model)
            if not self._explicit_engine:
                self.engine_id = str(resumed_row["engine_id"] or self.engine_id)
            if not self._explicit_policy and "policy" in resumed_row.keys() and resumed_row["policy"]:
                self.policy = str(resumed_row["policy"])
            self.provider = str(resumed_row["provider"] or self.provider)
            recorded_sha = str(resumed_row["latest_tree_sha256"] or resumed_row["baseline_tree_sha256"] or "")
        else:
            recorded_sha = cur_tree_sha

        if not self.num_ctx:
            self.num_ctx = int((get_profile(self.model).get("context") or {}).get("num_ctx") or 16384)
        self.state = TuiState(
            session_id=sid,
            mode=self.mode,
            repo_path=str(self.repo),
            repo_branch=branch,
            baseline_tree_sha256=recorded_sha,
            substrate=substrate_label,
            provider=self.provider,
            model=self.model,
            engine_id=self.engine_id,
            policy=self.policy,
            num_ctx=self.num_ctx,
        )
        self.journal = journal
        for old_ev in events:
            reduce_event(self.state, old_ev)
        self.journal.subscribe(self._on_event)

        identity, recorded_identity, config_notice = self._session_configuration(
            recorded, resuming=resumed_row is not None,
        )

        self.loop_session = Session(sess_dir / f"{sid}.engine.jsonl", task="tui-session", model=self.model)
        self.toolbox = Toolbox(
            self.repo,
            protect_tests=True,
            allow_new_tests=True,
            use_os_sandbox=self.use_os_sandbox,
        )
        register_structured_tools(self.toolbox)
        register_test_engineering_tools(self.toolbox)

        if resumed_row is not None:
            self.journal.emit(
                "session.resumed",
                producer="horus.runtime",
                payload={
                    "repo_path": str(self.repo),
                    "repo_branch": branch,
                    "baseline_tree_sha256": recorded_sha,
                    "model": self.model,
                    "engine_id": self.engine_id,
                    "policy": self.policy,
                    "provider": self.provider,
                    "substrate": substrate_label,
                },
                execution_node=self.node_id,
            )
            self.journal.emit(
                "session.configuration",
                producer="horus.runtime",
                payload={"started_with": recorded_identity, "resumed_with": identity},
                execution_node=self.node_id,
            )
            if config_notice:
                self.journal.emit(
                    "session.configuration_changed",
                    producer="horus.runtime",
                    payload=config_notice,
                    execution_node=self.node_id,
                )
        else:
            now = utc_now_iso()
            self.conn.execute(
                """
                INSERT OR REPLACE INTO tui_engineering_sessions (
                    session_id, workspace_path, repo_branch, baseline_tree_sha256,
                    latest_tree_sha256, provider, model, engine_id, policy, mode, journal_path,
                    last_objective, acceptance_state, verification_receipt_id,
                    created_at, updated_at, configuration
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', 'PROPOSED', NULL, ?, ?, ?)
                """,
                (
                    sid,
                    str(self.repo),
                    branch,
                    cur_tree_sha,
                    cur_tree_sha,
                    self.provider,
                    self.model,
                    self.engine_id,
                    self.policy,
                    self.mode,
                    str(jpath),
                    now,
                    now,
                    json.dumps(identity, sort_keys=True),
                ),
            )
            self.conn.commit()
            self.journal.emit(
                "session.configuration",
                producer="horus.runtime",
                payload={"started_with": identity},
                execution_node=self.node_id,
            )
            self.journal.emit(
                "session.started",
                producer="horus.runtime",
                payload={
                    "repo_path": str(self.repo),
                    "repo_branch": branch,
                    "baseline_tree_sha256": cur_tree_sha,
                    "model": self.model,
                    "engine_id": self.engine_id,
                    "policy": self.policy,
                    "provider": self.provider,
                    "substrate": substrate_label,
                },
                execution_node=self.node_id,
            )

        if cur_tree_sha == INCOMPLETE_TREE or (recorded_sha and recorded_sha != cur_tree_sha):
            self.journal.emit(
                "session.reconcile_required",
                producer="horus.runtime",
                payload={"expected_sha": recorded_sha, "observed_sha": cur_tree_sha},
                execution_node=self.node_id,
            )

    def _asked_before(self, text: str) -> bool:
        """Whether the operator already asked this, in other spacing or case, earlier in the session."""

        def key(t: str) -> str:
            return " ".join(re.findall(r"[a-z0-9_./-]+", t.lower()))

        wanted = key(text)
        return bool(wanted) and any(
            key(str(item.get("text") or "")) == wanted for item in self.state.scrollback if item.get("role") == "operator"
        )

    def _request_original(self, origin: str) -> Any:
        from horus.quality.originals import load_request_original

        sid = self.state.session_id
        return load_request_original(
            origin, session_id=sid, legacy_workspace=self.repo if lookup(self.conn, sid, origin) is None else None
        )

    def _report_resumed_effects(self, origin: str, request_id: str) -> tuple[str, Any]:
        """Say what changed since the interrupted request `origin` first started, from the files.

        Shown to the operator (a `request.effects` event) and returned as a note for the model, with
        the original files (None when HORUS has no record of them).
        """
        original = self._request_original(origin)
        changes: list[dict[str, str]] = []
        if original is None:
            message = ("This continues an interrupted request, but HORUS has no record of the files when it first "
                       "started (an older HORUS, or more than 14 days ago), so it cannot tell what changed since.")
            note = ("This continues a request that stopped before it finished. HORUS cannot tell what the interrupted "
                    "attempt already changed. Read the files involved before changing them, do not redo work that is "
                    "already there, and do not undo changes you did not make.")
        else:
            for rel in original.changed_since(self.repo):
                if Path(rel).name.startswith(".horus_"):
                    continue
                path = self.repo / rel
                now = path.read_bytes() if path.is_file() and not path.is_symlink() else None
                try:
                    before: bytes | None = original[rel]
                except KeyError:
                    before = None
                if before != now:
                    changes.append({"path": rel, "change": "created" if before is None
                                    else "deleted" if now is None else "changed"})
            listed = ", ".join(f"{c['path']} ({c['change']})" for c in changes[:20])
            if len(changes) > 20:
                listed += f", and {len(changes) - 20} more"
            if changes:
                message = (f"This continues an interrupted request. Since it first started: {listed}. "
                           "Some of this may be your own edits.")
                note = (f"This continues a request that stopped before it finished. Since it first started, these "
                        f"files changed: {listed}. Some of that is probably its own earlier work and some may be the "
                        "operator's edits. Read those files first, do not redo what is already done, and do not undo "
                        "changes you did not make. Then finish what remains.")
            else:
                message = "This continues an interrupted request; no file has changed since it first started."
                note = ("This continues a request that stopped before it finished; no file has changed since it "
                        "first started, so start from the beginning.")
        self.journal.emit(
            "request.effects",
            producer="horus.runtime",
            correlation_id=request_id,
            payload={"resumes": origin, "known": original is not None, "changes": changes, "message": message},
            execution_node=self.node_id,
        )
        return note, original

    def _session_configuration(
        self, recorded: dict[str, Any] | None, *, resuming: bool
    ) -> tuple[dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
        """Record what this session runs under, and keep the restrictions it started with (HORUS-CFG-006).

        A resumed session never runs under looser restrictions than it started with: the recorded
        ones stay in force alongside the current ones until a new session starts, and the change
        is reported. Returns (identity now, identity recorded at the start, notice or None).
        """
        from horus.configuration.enforcement import (
            current_restrictions, expansions, restrictions_from_snapshot, set_session_floor, snapshot_digest,
        )
        from horus.configuration.session import identity_differences, runtime_identity
        from horus.configuration.settings import load_settings

        settings = load_settings(self.repo)
        self.auto_compact_threshold = settings.get("models.auto_compact_threshold") or None
        self.context_limit = settings.get("models.context_tokens") or None
        current = current_restrictions(settings)
        identity = runtime_identity(
            settings=settings, restrictions=current, model=self.model, provider=self.provider,
            host=None if self.provider == "qal" else self.host or getattr(self.client, "base_url", None),
            context_tokens=self.num_ctx,
            temperature=self.temperature, max_output_tokens=self.num_predict,
            mission_id=(os.environ.get("HORUS_MISSION_ID") or "").strip() or None,
        )
        if not resuming:
            set_session_floor(current, owner=self._floor_owner)
            return identity, identity, None
        recorded_restr = (recorded or {}).get("restrictions") or {}
        recorded_tools = recorded_restr.get("tools") if isinstance(recorded_restr, dict) else None
        floor = None
        if isinstance(recorded_tools, dict):
            floor = restrictions_from_snapshot(
                recorded_tools,
                f"this session's start ({recorded_restr.get('profile')}, {(recorded or {}).get('recorded_at')})",
            )
        set_session_floor(floor, owner=self._floor_owner)
        if recorded is None:
            return identity, None, {
                "message": "This session was recorded before HORUS kept each session's configuration; "
                           "it runs under the current settings.",
                "widened": [], "differences": [], "kept_earlier_restrictions": False,
            }
        # The floor comes from the start; the notice compares with the last run, so a change is said once,
        # not again on every later request (the service runs each request as a resume).
        last = self.state.last_configuration if isinstance(self.state.last_configuration, dict) else recorded
        last_restr = last.get("restrictions") or {}
        last_tools = last_restr.get("tools") if isinstance(last_restr, dict) else None
        last_tools = last_tools if isinstance(last_tools, dict) else None
        last_usable = not isinstance(last_restr, dict) or last_restr.get("usable", True) is not False
        start_tools = recorded_tools if isinstance(recorded_tools, dict) else None
        widened = [] if current.error else expansions(start_tools, current.snapshot)
        restrictions_changed = (snapshot_digest(last_tools) != snapshot_digest(current.snapshot)
                                or last_usable == bool(current.error))
        back_to_start = not current.error and snapshot_digest(start_tools) == snapshot_digest(current.snapshot)
        report_restrictions = restrictions_changed and not back_to_start  # a rollback needs no notice
        differences = identity_differences(last, identity)
        if not (differences or report_restrictions):
            return identity, recorded, None
        parts = []
        if report_restrictions and current.error:
            parts.append("The restrictions profile cannot be used now: run horus config validate for details.")
        elif report_restrictions and widened:
            parts.append("Your restrictions allow more than when this session started (" + "; ".join(widened)
                         + "). This session keeps the restrictions it started with; start a new session "
                         "to work under the current ones.")
        elif report_restrictions:
            parts.append("Your restrictions changed since this session last ran; "
                         + ("it keeps both the old and the new ones." if floor is not None else "they apply now."))
        if differences:
            parts.append("Settings changed since this session last ran: " + "; ".join(differences) + ".")
        message = " ".join(parts)
        return identity, recorded, {
            "message": message, "widened": widened, "differences": differences,
            "kept_earlier_restrictions": floor is not None,
        }

    def _on_event(self, ev: ProtocolEvent) -> None:
        reduce_event(self.state, ev)
        if self.listener is not None:
            self.listener(ev)

    def start_link(self) -> str:
        """Serve paired phones from this console. Returns a note when something else already does."""
        from horus.link import LinkServer

        if self._link is None:
            try:
                self._link = LinkServer([self.repo], db_path=self.db_target).start()
            except OSError:
                return "Another HORUS is already serving the phone link; it will accept this code."
        return ""

    def stop_link(self) -> None:
        link, self._link = self._link, None
        if link is not None:
            link.stop()

    def switch_session(self, session_id: str) -> None:
        """Leave this session as it is and continue another one of the same repository."""
        details, tab = self.state.details_expanded, self.state.active_tab
        self._open_session(session_id, resume_last=False, switching=True)
        self.num_ctx = int((get_profile(self.model).get("context") or {}).get("num_ctx") or self.num_ctx)
        self.state.num_ctx = self.num_ctx
        self.state.details_expanded, self.state.active_tab = details, tab

    def new_session(self) -> str:
        """Leave this session in `/sessions` and start an empty one in the same place."""
        details, tab = self.state.details_expanded, self.state.active_tab
        self._task_note, self._last_shell = "", None
        self._open_session(None, resume_last=False, switching=True)
        self.state.details_expanded, self.state.active_tab = details, tab
        return self.state.session_id

    def attach_repo(self, path: str | Path) -> dict[str, Any]:
        """Leave the current session and start one in another folder, without leaving the console.

        Approvals and checkpoints belong to the folder they were made in: pending approvals are
        denied and the checkpoint list starts empty. A folder that cannot be opened changes nothing.
        """
        target = Path(path).expanduser()
        if not target.is_absolute():
            target = self.repo / target
        target = target.resolve()
        if not target.is_dir():
            return {"ok": False, "code": "INVALID_ARGS", "message": f"Not a folder: {target}"}
        if target == self.repo:
            return {"ok": True, "repo": str(target), "chat_only": self.chat_only, "switched": False}
        self._sync_session_row()
        kept = {name: getattr(self, name) for name in (
            "repo", "chat_only", "checkpointer", "state", "journal", "loop_session", "toolbox",
            "node_id", "model", "engine_id", "policy", "provider",
        )}
        linked = self._link is not None
        self.repo = target
        self.chat_only = bool(not_a_project(target))
        self.checkpointer = VibeWorkspaceCheckpointer(target)
        try:
            self._open_session(None, resume_last=False)
        except Exception as exc:  # noqa: BLE001 - whatever stopped it, the operator keeps the session they had
            for name, value in kept.items():
                setattr(self, name, value)
            return {"ok": False, "code": "UNAVAILABLE", "message": f"Could not open {target}: {exc}"}
        for req in self.auth_broker.pending_requests():
            self.auth_broker.decide(req.authorization_id, decision="deny", actor_source="operator_command")
        kept["journal"].emit("session.closed", producer="horus.runtime", execution_node=self.node_id)
        self._task_note, self._last_shell, self._nodes_cache = "", None, None
        self.state.details_expanded = kept["state"].details_expanded
        self.state.active_tab = kept["state"].active_tab
        if linked:  # paired phones follow the console to the new folder
            self.stop_link()
            self.start_link()
        return {"ok": True, "repo": str(target), "chat_only": self.chat_only, "switched": True}

    @property
    def interaction(self) -> str:
        """The mode the next message is sent in (see `INTERACTION_MODES`)."""
        if self.chat_only:
            return "chat"
        if self._interaction == "agent" and self.policy == "team":
            return "swarm"
        return self._interaction

    def set_interaction(self, mode: str) -> dict[str, Any]:
        """Choose how the next messages are treated. "swarm" switches the policy to `team` and
        leaving it restores the policy that was there before."""
        clean = str(mode or "").strip().lower()
        if clean not in INTERACTION_MODES:
            return {"ok": False, "code": "INVALID_ARGS",
                    "message": f"Unknown mode {mode!r}. Valid values: {', '.join(INTERACTION_MODES)}."}
        if self.provider == "qal" and clean != "chat":
            return {"ok": False, "code": "UNAVAILABLE", "message": terminal.NOTICE}
        if self.chat_only and clean != "chat":
            return {"ok": False, "code": "PROJECT_REQUIRED", "message": PROJECT_REQUIRED}
        if clean == "swarm" and self.policy != "team":
            self._policy_before_swarm = self.policy
            self.switch_policy("team")
        elif clean != "swarm" and self.policy == "team":
            self.switch_policy(self._policy_before_swarm)
        self._interaction = "agent" if clean == "swarm" else clean
        return {"ok": True, "mode": self.interaction, "policy": self.policy}

    def prompt_history(self) -> list[str]:
        """What the operator sent earlier in this session, oldest first."""
        return [str(i["text"]) for i in self.state.scrollback if i.get("role") == "operator"]

    # -- paste -> proposal workflow -------------------------------------------------------------
    @property
    def proposals(self) -> Any:
        wf = getattr(self, "_proposals", None)
        if wf is None:
            from horus.proposals.planner import PLANNER_NUM_CTX_CAP
            from horus.proposals.workflow import ProposalWorkflow

            def _chat(messages: list[dict[str, Any]], out_tokens: int, num_ctx: int = PLANNER_NUM_CTX_CAP) -> str:
                eff_ctx = max(2048, min(int(self.num_ctx), int(num_ctx), PLANNER_NUM_CTX_CAP))
                resp = self.client.chat(self.model, messages, temperature=0.1, num_ctx=eff_ctx,
                                        num_predict=int(out_tokens))
                return str(resp.get("content") or "")

            ws = "" if self.chat_only else str(self.repo)
            wf = ProposalWorkflow(_chat, model=self.model, num_ctx=min(self.num_ctx, PLANNER_NUM_CTX_CAP), workspace=ws,
                                  chunk_chars_cap=int(os.environ.get("HORUS_PROPOSAL_CHUNK_CHARS", "9000") or 9000))
            self._proposals = wf
        from horus.proposals.planner import PLANNER_NUM_CTX_CAP
        wf.model, wf.num_ctx = self.model, min(self.num_ctx, PLANNER_NUM_CTX_CAP)  # follow /model switches
        return wf

    def proposal_route(self, text: str, pasted: tuple[str, ...], provenance: str) -> str:
        """'create', 'revise' or '' (ordinary conversation)."""
        if self.provider == "qal" or console_intent(text):
            return ""
        from horus.proposals.intake import split_submission, wants_proposal

        typed, pasted_text, _prov = split_submission(text, pasted)
        if pasted_text:
            want = wants_proposal(typed, pasted_text)
            return "create" if want == "yes" else ""
        if provenance == "typed" and wants_proposal(text, "") == "yes" and len(text) > 400:
            return "create"
        if provenance == "typed" and self.proposals.is_revision_turn(text):
            return "revise"
        return ""

    def run_proposal(self, route: str, text: str, pasted: tuple[str, ...],
                     on_progress: Callable[[str], None] | None = None) -> dict[str, Any]:
        from horus.proposals.intake import split_submission

        wf = self.proposals
        typed, pasted_text, prov = split_submission(text, pasted)
        if route == "revise":
            res = wf.revise(text, on_progress=on_progress)
        else:
            res = wf.create(typed, pasted_text or text, prov, on_progress=on_progress)
        if res.get("ok"):
            p = res["proposal"]
            self.journal.emit("proposal.revision", producer="horus.proposals",
                              payload={"id": p["id"], "revision": p["revision"], "digest": p["digest"],
                                       "status": p["status"], "model": self.model})
        return res

    def present_proposal(self, p: dict[str, Any]) -> bool:
        """Arm Approve-once for exactly this rendered revision."""
        return self.proposals.gate.present(p) is not None

    def approve_proposal_gesture(self, gesture: str) -> dict[str, Any]:
        res = self.proposals.gate.approve(gesture=gesture)
        self.journal.emit("proposal.approval", producer="horus.proposals",
                          payload={"ok": bool(res.get("ok")), "reason": res.get("reason", ""),
                                   "executed": res.get("executed", 0)})
        return res

    def context_tokens(self) -> int:
        """Estimated size of the conversation that the next message sends along."""
        msgs = self.loop_session.messages()
        _compact_messages(msgs, max_chars=self.compact_max_chars)
        return sum(approx_token_count(str(m.get("content") or "")) for m in msgs)

    def _sync_session_row(
        self,
        *,
        last_objective: str | None = None,
        receipt_id: str | None = None,
        tree_sha256: str | None = None,
    ) -> None:
        now = utc_now_iso()
        cur_sha = tree_sha256 if tree_sha256 is not None else _fast_workspace_fingerprint(self.repo)
        self.conn.execute(
            """
            UPDATE tui_engineering_sessions
            SET latest_tree_sha256 = ?,
                provider = ?,
                model = ?,
                engine_id = ?,
                policy = ?,
                last_objective = COALESCE(?, last_objective),
                acceptance_state = ?,
                verification_receipt_id = COALESCE(?, verification_receipt_id),
                updated_at = ?
            WHERE session_id = ?
            """,
            (
                cur_sha,
                self.provider,
                self.model,
                self.engine_id,
                self.policy,
                last_objective,
                self.state.acceptance_state.value,
                receipt_id,
                now,
                self.state.session_id,
            ),
        )
        self.conn.commit()

    def close(self) -> None:
        from horus.configuration.enforcement import set_session_floor

        try:
            self.stop_link()
            self._sync_session_row()
            self.journal.emit("session.closed", producer="horus.runtime", execution_node=self.node_id)
        finally:
            set_session_floor(None, owner=self._floor_owner)
            self.conn.close()

    def stop_running_work(self) -> None:
        """End the model call and commands that are running now. Safe to call from any thread, and
        again while the work is still winding down."""
        self._cancel_event.set()
        with self._active_proc_lock:
            proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGTERM)
            except OSError:
                try:
                    proc.terminate()
                except OSError:
                    pass
        abort_active_chats()
        stop_active_processes()
        stop_active_engines()

    def cancel_active(self, request_id: str | None = None) -> float:
        """Signal immediate cancellation and terminate any active subprocess group; returns ack latency ms."""
        t0 = time.monotonic()
        self.stop_running_work()
        self.journal.emit(
            "execution.cancelled",
            producer="horus.runtime",
            correlation_id=request_id or "",
            payload={"reason": "operator_interrupt"},
            execution_node=self.node_id,
        )
        return round((time.monotonic() - t0) * 1000.0, 2)

    def reconcile_workspace_baseline(self) -> str:
        cur_sha = _fast_workspace_fingerprint(self.repo)
        if cur_sha == INCOMPLETE_TREE:
            raise ScanError("cannot reconcile an incomplete workspace scan")
        # Persist the accepted baseline atomically before updating in-memory state so a failed
        # write cannot leave controller state diverging from SQLite.
        now = utc_now_iso()
        with self.conn:
            self.conn.execute(
                """
                UPDATE tui_engineering_sessions
                SET baseline_tree_sha256 = ?,
                    latest_tree_sha256 = ?,
                    provider = ?,
                    model = ?,
                    engine_id = ?,
                    policy = ?,
                    acceptance_state = ?,
                    updated_at = ?
                WHERE session_id = ?
                """,
                (
                    cur_sha,
                    cur_sha,
                    self.provider,
                    self.model,
                    self.engine_id,
                    self.policy,
                    AcceptanceState.PROPOSED.value,
                    now,
                    self.state.session_id,
                ),
            )
        self.state.baseline_tree_sha256 = cur_sha
        self.state.reconcile_required = False
        self.state.scan_incomplete = False
        self.state.acceptance_state = AcceptanceState.PROPOSED
        return cur_sha

    def save_workspace_checkpoint(self, label: str = "") -> tuple[dict[str, Any], str]:
        """Save a workspace checkpoint and reconcile the session baseline atomically."""
        with self.checkpointer.atomic():
            ck = self.checkpointer.save_checkpoint(label)
            sha = self.reconcile_workspace_baseline()
        return ck, sha

    def switch_model(self, model_name: str) -> dict[str, Any]:
        if self.provider == "qal":
            raise ValueError(terminal.NOTICE)
        clean = str(model_name or "").strip()
        if not clean:
            raise ValueError("Model identifier must be non-empty")
        # Never initiate automatic downloads or paid providers
        if clean.startswith(("gpt-", "claude-", "gemini-1", "gemini-2", "o1-", "o3-")):
            raise ValueError(
                f"Refused commercial/remote model {clean!r}: paid API calls and hidden provider substitutions are prohibited"
            )
        self.model = clean
        prof = get_profile(clean)
        self.num_ctx = int((prof.get("context") or {}).get("num_ctx") or self.num_ctx)
        self.state.model = clean
        self.state.num_ctx = self.num_ctx
        self._sync_session_row()
        self.journal.emit(
            "worker.assigned",
            producer="horus.runtime",
            payload={"engine_id": self.engine_id, "model": self.model},
            execution_node=self.node_id,
        )
        return {"model": self.model, "num_ctx": self.num_ctx, "profile": prof}

    def switch_provider(self, provider_name: str) -> dict[str, Any]:
        if self.provider == "qal":
            return {"ok": False, "code": "UNAVAILABLE", "message": terminal.NOTICE}
        clean = str(provider_name or "").strip().lower()
        if clean not in {"ollama", "litert", "auto"}:
            return {
                "ok": False,
                "code": "UNAVAILABLE",
                "message": f"Provider {provider_name!r} is unavailable (HORUS enforces local-first zero-spend inference: ollama, litert).",
            }
        if clean == "litert":
            lt = LiteRTLMProvider().health()
            if not lt.available:
                return {"ok": False, "code": "UNAVAILABLE", "message": f"LiteRT-LM unavailable on this substrate: {lt.reason}"}
        self.provider = clean
        self.state.provider = clean
        self._sync_session_row()
        return {"ok": True, "provider": self.provider}

    def switch_engine(self, engine_name: str) -> dict[str, Any]:
        clean = str(engine_name or "").strip()
        engines = {e["engine_id"]: e for e in discover_all_engines()}
        if clean not in engines:
            return {"ok": False, "code": "UNAVAILABLE", "message": f"Unknown engine {clean!r}. Available IDs: {sorted(engines)}"}
        meta = engines[clean]
        if not meta.get("available"):
            return {
                "ok": False,
                "code": "UNAVAILABLE",
                "message": f"Engine {clean!r} is UNAVAILABLE: {meta.get('unavailable_reason') or meta.get('status')}",
            }
        self.engine_id = clean
        self.state.engine_id = clean
        self._sync_session_row()
        self.journal.emit(
            "worker.assigned",
            producer="horus.runtime",
            payload={"engine_id": self.engine_id, "model": self.model, "policy": self.policy},
            execution_node=self.node_id,
        )
        return {"ok": True, "engine": meta}

    def _effective_dispatch_target(
        self,
        *,
        engine_override: str | None = None,
        policy_override: str | None = None,
    ) -> tuple[str, str]:
        engine = (engine_override or self.engine_id or "native_horus").strip()
        policy = (policy_override or self.policy or "single").strip().lower()
        if policy not in {"single", "heterogeneous", "team"}:
            raise ValueError(f"Unknown execution policy {policy!r}; expected one of single, heterogeneous, team")
        return engine, policy

    def switch_policy(self, policy_name: str) -> dict[str, Any]:
        clean = str(policy_name or "").strip().lower()
        if clean not in {"single", "heterogeneous", "team"}:
            return {
                "ok": False,
                "code": "INVALID_ARGS",
                "message": f"Unknown execution policy {policy_name!r}. Valid values: single, heterogeneous, team.",
            }
        self.policy = clean
        self.state.policy = clean
        self._sync_session_row()
        self.journal.emit(
            "worker.assigned",
            producer="horus.runtime",
            payload={"engine_id": self.engine_id, "model": self.model, "policy": self.policy},
            execution_node=self.node_id,
        )
        return {"ok": True, "policy": self.policy}

    def inspect_models_telemetry(self) -> dict[str, Any]:
        tags_map: dict[str, Any] = {}
        resident: list[dict[str, Any]] | None = None
        reachable = False
        if self.chat_fn is None and self.provider != "qal":
            tags_map, _ = self.client.probe_tags_detailed()
            resident = self.client.probe_ps_live()
            reachable = bool(tags_map) or (self.client.probe_version()[0] is not None)
        res_by_name = {m["name"]: m for m in resident or []}
        entries: list[dict[str, Any]] = []
        names = sorted(tags_map.keys()) if tags_map else [self.model]
        for mname in names:
            tinfo = tags_map.get(mname) or {}
            prof = get_profile(mname)
            meas = prof.get("measured") or {}
            digest = str(tinfo.get("digest") or PROFILES.get(prof.get("profile_key", ""), {}).get("digest") or "")
            ps_entry = res_by_name.get(mname)
            # Only a current byte count can establish live VRAM. Never substitute profile data.
            size = ps_entry.get("size_vram") if ps_entry else None
            vram_mib = round(size / 1048576, 1) if type(size) is int and 0 <= size < 2**64 else None
            qual = inspect_pairing_qualifications(
                self.conn,
                engine_id=self.engine_id,
                model=mname,
                current_model_digest=digest[:12] if digest else None,
            )
            qual_count = sum(1 for v in qual["competencies"].values() if v["status"] == "QUALIFIED")
            entries.append(
                {
                    "name": mname,
                    "active": mname == self.model,
                    "provider": self.provider,
                    "digest": digest[:12] if digest else "unprobed",
                    "num_ctx": (prof.get("context") or {}).get("num_ctx", 16384),
                    "context_used_tokens": (self.state.prompt_tokens_used + self.state.completion_tokens_used) if mname == self.model else 0,
                    "gen_tok_s": meas.get("gen_tok_s"),
                    "resident": ps_entry is not None,
                    "residency_known": resident is not None or not reachable,
                    "vram_mib": _live_vram_mib(ps_entry),
                    "native_tools": bool(prof.get("native_tool_call_ok", False)),
                    "thoth_qualified_competencies": f"{qual_count}/10",
                    "limitations": meas.get("note") or ("Environment OOM >9.4GiB VRAM" if str(meas.get("status", "")).startswith("ENVIRONMENT_FAILURE") else "Operational"),
                }
            )
        return {"ollama_reachable": reachable, "models": entries}

    def execute_governed_shell(
        self,
        command: str,
        *,
        authorization_id: str | None = None,
    ) -> dict[str, Any]:
        """Run `!command` under HORUS shell policy + `AuthorizationBroker` + `bwrap` sandbox."""
        clean_cmd = str(command or "").strip()
        if not clean_cmd:
            return {"ok": False, "output": "Empty shell command."}

        read_only = command_reads_only(clean_cmd)  # a string: the policy itself takes tokens
        target_res = (str(self.repo),)
        if not read_only:
            if authorization_id:
                self.auth_broker.revalidate_and_consume(
                    authorization_id,
                    requested_action=f"!{clean_cmd}",
                    target_resources=target_res,
                    execution_node=self.node_id,
                    authorization_scope="shell_exec",
                )
            elif not self.auth_broker.has_active_scoped_grant(
                scope="shell_exec",
                execution_node=self.node_id,
                target_prefix=str(self.repo),
            ):
                req = self.auth_broker.request_authorization(
                    requested_action=f"!{clean_cmd}",
                    originating_worker="operator_shell",
                    target_resources=target_res,
                    execution_node=self.node_id,
                    authorization_scope="shell_exec",
                    expected_side_effects="Mutating shell command inside workspace",
                    risk_classification="HIGH" if any(k in clean_cmd for k in ("rm ", "git ", "mv ", "chmod ")) else "MEDIUM",
                )
                self.journal.emit(
                    "auth.requested",
                    producer="horus.governance",
                    authorization_id=req.authorization_id,
                    payload=req.to_dict(),
                    execution_node=self.node_id,
                )
                return {
                    "ok": False,
                    "requires_authorization": True,
                    "authorization_request": req,
                    "output": f"Authorization required ({req.authorization_id}) before executing `!{clean_cmd}`.",
                }

        call_id = f"sh_{uuid.uuid4().hex[:10]}"
        self.journal.emit(
            "tool.executing",
            producer="horus.shell",
            authorization_id=authorization_id or "",
            payload={
                "call_id": call_id,
                "tool_name": "governed_shell",
                "target": clean_cmd[:64],
                "command": clean_cmd,
                "target_resources": list(target_res),
                "authorization_id": authorization_id or "",
                "authorization_state": "READ_ONLY_POLICY" if read_only else "AUTHORIZED",
            },
            execution_node=self.node_id,
        )
        t0 = time.monotonic()
        if self.toolbox.governed:
            # Approval of !command never substitutes for the profile and mission checks.
            try:
                rc, out = self.toolbox.run_command_result(clean_cmd)
                err = ""
            except (ToolError_, SandboxUnavailableError) as exc:
                rc, out, err = 1, "", str(exc)
        elif self.use_os_sandbox:
            try:
                rc, out, err, _meta = run_in_os_sandbox(
                    clean_cmd, self.repo, shell=True, timeout_s=30, require_os_sandbox=True
                )
            except SandboxUnavailableError as exc:
                rc, out, err = 1, "", str(exc)
        else:
            proc = subprocess.Popen(
                clean_cmd,
                cwd=str(self.repo),
                shell=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                errors="replace",
                start_new_session=True,
            )
            with self._active_proc_lock:
                self._active_proc = proc
            try:
                out, err = proc.communicate(timeout=30)
                rc = proc.returncode
            finally:
                with self._active_proc_lock:
                    self._active_proc = None
        dur_ms = int((time.monotonic() - t0) * 1000)
        combined = sanitize_terminal_output((out or "") + ("\n" + err if err else ""), allow_sgr=False, redact=True).strip()
        # Keep the workspace preview bounded while showing the final test summary or error.
        preview = combined
        if len(preview) > 4000:
            preview = combined[:960] + "\n[... middle of output omitted ...]\n" + combined[-3000:]
        self.journal.emit(
            "tool.completed",
            producer="horus.shell",
            authorization_id=authorization_id or "",
            payload={
                "call_id": call_id,
                "tool_name": "governed_shell",
                "target": clean_cmd[:64],
                "command": clean_cmd,
                "target_resources": list(target_res),
                "authorization_id": authorization_id or "",
                "ok": rc == 0,
                "exit_code": rc,
                "duration_ms": dur_ms,
                "summary": f"rc={rc} ({len(combined.splitlines())} lines)",
                "output": preview,
            },
            execution_node=self.node_id,
        )
        remember_shell(self, clean_cmd, rc, combined)
        return {"ok": rc == 0, "returncode": rc, "duration_ms": dur_ms, "output": combined}

    def _submitted(self, text: str, kind: str, request_id: str | None, **extra: Any) -> None:
        self.journal.emit(
            "message.submitted",
            producer="horus.runtime",
            correlation_id=request_id or "",
            payload={"text": sanitize_terminal_output(text, allow_sgr=False, redact=True), "kind": kind, **extra},
            execution_node=self.node_id,
        )

    def _claim(
        self, text: str, kind: str, request_id: str, resumes: str | None, accept_current_files: bool,
        tests: Sequence[str] = (),
    ) -> Assignment | dict[str, Any]:
        if self.chat_only and (kind != "chat" or resumes or accept_current_files):
            return {"ok": False, "accepted": False, "code": "PROJECT_REQUIRED",
                    "outcome": "PROJECT_REQUIRED", "error": PROJECT_REQUIRED}
        try:
            binding, duplicate = start_request(
                self.conn, sid=self.state.session_id, rid=request_id,
                digest=request_digest(text, kind, tests, resumes or "", accept_current_files),
                resumes=resumes or "", accept_current_files=accept_current_files, env=os.environ,
            )
        except RequestConflict as exc:
            return {"ok": False, "accepted": False, "code": "REQUEST_CONFLICT",
                    "outcome": "REQUEST_CONFLICT", "error": str(exc)}
        if duplicate:
            return {"ok": False, "accepted": False, "code": "DUPLICATE", "outcome": "DUPLICATE",
                    "error": "Request already received. Check the session journal for its result.",
                    "duplicate": True, **binding.public()}
        if accept_current_files and self.state.reconcile_required:
            self.reconcile_workspace_baseline()
        return binding

    def _record_route(self, binding: Assignment, engine: str, policy: str) -> None:
        qual = inspect_pairing_qualifications(self.conn, engine_id=engine, model=self.model)
        binding.route(self.conn, {
            "engine_id": engine, "model": self.model, "policy": policy,
            "competencies": {key: val["status"] for key, val in qual["competencies"].items()},
        })

    def _dispatch_assignment(self, binding: Assignment, *, engine: str, policy: str, **work: Any) -> dict[str, Any]:
        """Bind S10 work to the durable session assignment. Never synthesize an S11 grant."""
        self._record_route(binding, engine, policy)
        store = MissionStore(binding.mission_db) if binding.mission_db else None
        try:
            return orchestrate_engineering_task(
                task_id=binding.assignment_id, session_assignment=binding,
                mission_id=binding.mission_id if store is not None else None, mission_store=store,
                workspace=self.repo, preferred_engine=engine, preferred_model=self.model, policy=policy,
                use_os_sandbox=self.use_os_sandbox, conn=self.conn, **work,
            )
        finally:
            if store is not None:
                store.close()

    def _completed(self, request_id: str, kind: str, res: dict[str, Any], binding: Assignment) -> None:
        """Mark the end of a request in the journal, so a restarted service can tell finished work
        from work whose process died (which it reports as interrupted and lets the operator resume).

        Uses the existing `task.updated` event (no task_id, so task lists ignore it) so that older
        HORUS builds can still read journals written by this one.
        """
        ok = res.get("outcome") == "VERIFIED_SUCCESS" if kind == "task" else bool(res.get("ok"))
        outcome = str(res.get("outcome") or res.get("code") or ("OK" if ok else "ERROR"))
        res.update(binding.public())
        self.journal.emit(
            "task.updated",
            producer="horus.runtime",
            correlation_id=request_id,
            payload={"request_id": request_id, "kind": kind, "status": "done" if ok else "failed",
                     "ok": ok, "outcome": outcome, **binding.public()},
            execution_node=self.node_id,
        )
        binding.finish(self.conn, outcome)

    def _busy(self, request_id: str | None) -> dict[str, Any]:
        msg = "Another HORUS job is working in this repository. Wait for it or cancel it."
        self.journal.emit(
            "error.structured",
            producer="horus.runtime",
            correlation_id=request_id or "",
            payload={"code": "WORKSPACE_BUSY", "message": msg},
            execution_node=self.node_id,
        )
        return {"ok": False, "accepted": False, "code": "WORKSPACE_BUSY", "outcome": "WORKSPACE_BUSY", "error": msg}

    def interrupted(self, request_id: str | None = None) -> None:
        """Record that the operator stopped the work, and take the files as they are as the new baseline."""
        self.cancel_active(request_id)
        self._sync_session_row()

    def run_conversational_objective(
        self,
        raw_objective: str,
        *,
        on_delta: Callable[[str], None] | None = None,
        request_id: str | None = None,
        resumes: str | None = None,
        accept_current_files: bool = False,
        explicit_assist: bool = False,
    ) -> dict[str, Any]:
        """Run one chat request. `resumes` names the interrupted request this one continues: HORUS
        compares the files with how they were when that request first started and says what changed."""
        from horus.quality.originals import discard_request_original

        request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
        with repo_work_lock(self.repo) as free:
            if not free:
                return self._busy(request_id)
            binding = self._claim(raw_objective, "chat", request_id, resumes, accept_current_files)
            if isinstance(binding, dict):
                return binding
            # Keep request de-duplication, the mission binding and the completion
            # event, but don't create a checkpoint, inspect files or spend context.
            intent = "" if resumes or explicit_assist else console_intent(raw_objective)
            if is_transcript(raw_objective):
                res = self._console_reply("devlog", raw_objective, request_id, binding)
            elif intent:
                res = self._console_reply(intent, raw_objective, request_id, binding)
            else:
                res = self._run_conversational_objective(
                    raw_objective, on_delta=on_delta, request_id=request_id, resumes=resumes, binding=binding
                )
            self._completed(request_id, "chat", res, binding)
            if res.get("ok"):
                discard_request_original(resumes or request_id, request_id, session_id=self.state.session_id)
            return res

    def _console_reply(self, intent: str, prompt: str, request_id: str, binding: Assignment) -> dict[str, Any]:
        binding.route(self.conn, {"engine_id": "horus.console", "model": None, "policy": "read_only", "competencies": {}})
        # Don't persist pasted paths, session IDs or other terminal metadata.
        label = {"startup": "[HORUS startup screen]", "devlog": "[saved conversation]"}.get(intent, prompt)
        self._submitted(label, "chat", request_id, **binding.public())
        answer = review(prompt) if intent == "devlog" else console_answer(intent, self)
        self.journal.emit(
            "stream.completed", producer="horus.runtime", correlation_id=request_id,
            payload={"content": answer, "provider": "builtin", "untrusted_proposal": True,
                     "edits_applied": 0, "attached_files": [], "blocked_references": []},
            execution_node=self.node_id,
        )
        return {"ok": True, "read_only": True, "content": answer, "attached_files": [], "blocked_references": [],
                "stats": {"edits_applied": 0}, "acceptance_state": self.state.acceptance_state.value}

    def _terminal_chat(self, prompt: str, binding: Assignment, request_id: str | None) -> dict[str, Any]:
        # A single reviewed message, outside the tool loop. Do not expand references,
        # append repository facts/history or interpret an answer as an engine action.
        self._cancel_event.clear()
        self._record_route(binding, self.engine_id, "read_only")
        clean = sanitize_terminal_output(prompt, tab_width=0)
        self._submitted(clean, "chat", request_id, **binding.public())
        try:
            if clean != prompt:
                raise ProviderUnavailableError("Remove secrets and control characters before sending.")
            answer = sanitize_terminal_output(terminal.ask(prompt, self._cancel_event)).strip()
            if not answer or self._cancel_event.is_set():
                raise ProviderUnavailableError("No OSIRIS response received.")
        except (ProviderUnavailableError, KeyboardInterrupt) as exc:
            stopped = isinstance(exc, KeyboardInterrupt) or self._cancel_event.is_set()
            code = "CANCELLED" if stopped else "UNAVAILABLE"
            error = "Stopped." if stopped else sanitize_terminal_output(str(exc))
            self.journal.emit("error.structured", producer="horus.inference", correlation_id=request_id or "",
                              payload={"code": code, "message": error}, execution_node=self.node_id)
            return {"ok": False, "code": code, "error": error}
        text = f"[ASSERTED] {answer}"
        self.journal.emit("stream.completed", producer="horus.inference", correlation_id=request_id or "",
                          payload={"content": text, "untrusted_proposal": True, "edits_applied": 0,
                                   "attached_files": [], "provider": self.provider, "model": self.model},
                          execution_node=self.node_id)
        self._sync_session_row(last_objective=clean)
        return {"ok": True, "read_only": True, "content": text, "attached_files": [],
                "acceptance_state": self.state.acceptance_state.value}

    def _run_conversational_objective(
        self,
        raw_objective: str,
        *,
        on_delta: Callable[[str], None] | None,
        request_id: str | None,
        binding: Assignment,
        resumes: str | None = None,
    ) -> dict[str, Any]:
        """Execute conversational / tool-assisted engineering objective with checkpoints & untrusted-completion separation."""
        if self.provider == "qal":
            return self._terminal_chat(raw_objective, binding, request_id)
        drafts_text = bool(re.match(r"(?i)^\s*(?:please\s+)?(?:give me|draft|write|generate|make)\s+"
                                    r"(?:(?:the|an?|exact|one|single|claude|code|codex)\s+)*prompt\b", raw_objective))
        read_only_request = (
            raw_objective.lstrip().startswith("?")
            or forbids_changes(raw_objective)
            or only_asks(raw_objective)
            or self._interaction in ("chat", "plan")  # the operator chose a mode that never edits
            # Drafting a prompt is a request for text, even if the prompt describes changes.
            or drafts_text
            or bool(re.match(r"(?i)^\s*(?:please\s+)?(?:give me|draft|write|generate)\s+"
                             r"(?:(?:the|an?|exact|one|single|claude|code|codex)\s+)*prompt\b",
                             raw_objective))
            or is_planning_request(raw_objective)
        )
        broad_workspace = self.chat_only
        if broad_workspace and not read_only_request:
            if is_coding_request(raw_objective):
                return {"ok": False, "code": "PROJECT_REQUIRED", "error": PROJECT_REQUIRED}
            # Ordinary conversation at home is text only. No tool access, even for
            # ambiguous input. Keep the incomplete baseline and every project gate.
            read_only_request = True
        asked_before = read_only_request and self._asked_before(raw_objective)  # before it is recorded
        # A question changes nothing, so it need not wait for `/checkpoint`: it reads the files as they
        # are now. Anything that may write still waits, because the change may be the operator's own edit.
        if self.state.reconcile_required and not read_only_request:
            if self.state.scan_incomplete:
                msg = (
                    "Blocked: workspace scan incomplete (file or byte limit exceeded). "
                    "Move oversized files to ~/_osiris_attic/, run `/checkpoint`, or prefix read-only queries with `?`."
                )
            else:
                msg = "Blocked: repository state changed outside session. Run `/checkpoint` to accept the files as they are before source mutations."
            self.journal.emit("error.structured", producer="horus.runtime", payload={"code": "RECONCILE_REQUIRED", "message": msg})
            return {"ok": False, "error": msg}

        self._cancel_event.clear()
        self._submitted(raw_objective, "chat", request_id, **binding.public(), **({"resumes": resumes} if resumes else {}))
        # Record the objective NOW so an interrupted or crashed run can be resumed with `/resume`.
        self._sync_session_row(last_objective=raw_objective)
        # A request that may change files keeps how the repository looked when it first started, so a
        # resume can say what the interrupted attempt already did (the worker's checkpoints die with it).
        resume_note, original = "", None
        if resumes and not read_only_request and not broad_workspace:
            resume_note, original = self._report_resumed_effects(resumes, request_id or "")
        elif not read_only_request and not broad_workspace and request_id:
            from horus.quality.originals import record_request_original

            try:
                record_request_original(self.repo, request_id, session_id=self.state.session_id)
            except (OSError, ValueError, subprocess.SubprocessError):
                pass  # a resume then says it cannot tell what changed
        if not read_only_request and not broad_workspace:
            try:
                ck = self.checkpointer.save_checkpoint(f"pre-objective-{self.checkpointer.count + 1}")
            except (FileStateError, ScanError, OSError) as exc:
                msg = (
                    f"Blocked: workspace checkpoint failed ({exc}). Move oversized archives to ~/_osiris_attic/ "
                    "or prefix read-only queries with `?`."
                )
                self.journal.emit(
                    "error.structured",
                    producer="horus.runtime",
                    correlation_id=request_id or "",
                    payload={"code": "CHECKPOINT_FAILED", "message": msg},
                    execution_node=self.node_id,
                )
                return {"ok": False, "code": "CHECKPOINT_FAILED", "error": msg}
            self.journal.emit(
                "checkpoint.created",
                producer="horus.checkpoints",
                payload={"count": self.checkpointer.count, "tracked_files": ck["tracked_files"]},
                execution_node=self.node_id,
            )

        if broad_workspace:
            expanded_obj, attached, blocked = raw_objective, [], []
        else:
            expanded_obj, attached, blocked = expand_safe_file_references(raw_objective, self.repo)
        if raw_objective.lstrip().startswith("?"):
            expanded_obj = expanded_obj.lstrip().removeprefix("?").lstrip()
        corr_id = f"turn_{uuid.uuid4().hex[:10]}"

        def _handle_token(tok: str) -> None:
            if self._cancel_event.is_set():
                return
            clean_tok = sanitize_terminal_output(tok, allow_sgr=False, redact=True)
            self.journal.emit(
                "stream.delta",
                producer="horus.inference",
                correlation_id=corr_id,
                durable=False,
                payload={"delta": clean_tok},
                execution_node=self.node_id,
            )
            if on_delta is not None:
                on_delta(clean_tok)

        # "Do not change any files", or only a question ("why did this build fail?"): the request runs
        # with every file-changing tool refused. The operator asks for the change in the next request.
        read_only = read_only_request
        on_loop_event = self._loop_events(corr_id, read_only=read_only)
        if resume_note:
            expanded_obj = f"{resume_note}\n\n{expanded_obj}"
        # The procedure repairs code its tests describe. With no tests it stops before it asks the model
        # anything, so a new or untested project gets the tool loop, which can create, run and fix files.
        # An explicit mission always takes the procedure, because that is where its grant is checked.
        if (not read_only and self.route_coding_chat and self.provider == "ollama"
                and is_coding_request(raw_objective)
                and ((os.environ.get("HORUS_MISSION_ID") or "").strip() or select_relevant_tests(self.repo))):
            return self._run_chat_task(raw_objective, expanded_obj, corr_id, on_loop_event, attached, blocked,
                                       original_files=original, binding=binding)
        if self._interaction == "plan" and not broad_workspace:
            expanded_obj += _PLAN_ONLY
        if self._task_note:  # what the procedure did, so a follow-up question has the facts
            expanded_obj = f"{self._task_note}\n\n{expanded_obj}"
            self._task_note = ""
        if not broad_workspace and re.fullmatch(
            r"(?i)(?:develop|gain|get|build)\s+(?:a\s+)?deep understanding[.!]?", expanded_obj.strip()
        ):
            expanded_obj += (
                "\nInspect this workspace now. Report its purpose, entry points, data flow and tests. "
                "Cite actual files for each finding. If it is empty or lacks evidence, say exactly what is missing."
            )
        facts = "" if broad_workspace else prompt_block(self)
        if facts:
            expanded_obj = f"{facts}\n\n{expanded_obj}"
        if self.state.reconcile_required and not broad_workspace:  # only a read-only request gets here
            expanded_obj = ("Files in this repository changed since this session last saw them. Read them again; "
                            "do not rely on earlier messages for their contents.\n\n" + expanded_obj)

        exp_hits = [] if broad_workspace else retrieve_verified_experience(self.conn, raw_objective, limit=3)
        mem_ctx = "\n".join(
            f"- {h.get('title') or h.get('task_class')}: {h.get('content') or h.get('repair_strategy')}"
            for h in exp_hits
        )

        # A question asked again is answered on a fresh context, as in a new session; only the question
        # and its new answer join the session's history. Seen live: with its earlier wrong reply in the
        # history, a local model repeated it 4 times out of 4, even after reading the right file.
        fresh = None
        if asked_before:
            fresh = Session(self.loop_session.path.with_name(f"{self.loop_session.path.stem}.reask-{uuid.uuid4().hex[:8]}.jsonl"),
                            task="question asked again", model=self.model)
        self._record_route(binding, self.engine_id, "read_only" if read_only else "conversation")
        try:
            msgs, stats = run_loop(
                repo=self.repo,
                objective=expanded_obj,
                model=self.model,
                client=self.client,
                session=fresh or self.loop_session,
                max_turns=14,
                num_ctx=self.num_ctx,
                temperature=self.temperature,
                num_predict=self.num_predict,
                memory_context=mem_ctx,
                think=False,
                protect_tests=True,
                allow_new_tests=True,
                use_os_sandbox=self.use_os_sandbox,
                append_user_turn=True,
                compact_max_chars=self.compact_max_chars,
                max_context_length=min(self.num_ctx, self.context_limit) if self.context_limit else None,
                auto_compact_threshold=self.auto_compact_threshold,
                chat_fn=self.chat_fn,
                on_token=_handle_token if on_delta is not None else None,
                on_event=on_loop_event,
                read_only=read_only,
                text_only=drafts_text,
                question_runs_tests=not read_only or asks_about_tests(raw_objective),
                cancel_event=self._cancel_event,
            )
            if self._cancel_event.is_set():  # stopped from another thread: the same ending as Ctrl+C
                raise KeyboardInterrupt
            if stats.llm_errors >= 3:  # the loop gave up on the model
                failures = [e for e in stats.errors if e.startswith("llm_error: ")]
                raise OllamaChatError(failures[-1].removeprefix("llm_error: "))
        except KeyboardInterrupt:  # stopped by the operator: no temporary context left behind
            if fresh is not None:
                fresh.path.unlink(missing_ok=True)
            raise
        except OllamaChatError as exc:
            if fresh is not None:
                fresh.path.unlink(missing_ok=True)
            err_s = sanitize_terminal_output(str(exc))
            if "Ollama HTTP 404 on /api/chat" in err_s:
                err_s += (f" Selected model: {sanitize_terminal_output(self.model)}. "
                          "Use /model to list installed tags, then /model <tag>. "
                          "If the tag exists, check the configured Ollama host.")
            self.journal.emit(
                "error.structured",
                producer="horus.inference",
                correlation_id=corr_id,
                payload={"code": "UNAVAILABLE", "message": err_s},
                execution_node=self.node_id,
            )
            return {"ok": False, "code": "UNAVAILABLE", "error": err_s}

        if msgs and msgs[-1].get("role") == "assistant":
            answer = str(msgs[-1].get("content") or "")
        else:  # the last message is a tool result or an instruction, not something the model said
            answer = f"[Stopped without a final answer: {stats.failure_class or 'turn limit reached'}]"
        final_txt = sanitize_terminal_output(answer, allow_sgr=False, redact=True)
        if stats.failure_class == "context_exhausted":
            if fresh is not None:
                fresh.path.unlink(missing_ok=True)
            why = ("The context window filled before a final answer. Check /context, then use /compact "
                   "or ask about one file at a time.")
            if stats.edits_applied:
                why += f" Review {stats.edits_applied} edit(s) with /diff before retrying."
            self.journal.emit("error.structured", producer="horus.inference", correlation_id=corr_id,
                              payload={"code": "NO_ANSWER", "message": why})
            return {"ok": False, "code": "NO_ANSWER", "error": why, "content": "", "stats": stats.__dict__}
        if read_only and (not msgs or msgs[-1].get("role") != "assistant" or msgs[-1].get("tool_calls")
                          or not final_txt.strip() or stats.failure_class == "no_answer"):
            if fresh is not None:
                fresh.path.unlink(missing_ok=True)
            why = "Stopped without a final answer. The model returned no usable response. Try a specific file or /model."
            self.journal.emit("error.structured", producer="horus.inference", correlation_id=corr_id,
                              payload={"code": "NO_ANSWER", "message": why})
            return {"ok": False, "code": "NO_ANSWER", "error": why, "content": "", "stats": stats.__dict__}
        if fresh is not None:  # the fresh run's question and answer, so a follow-up question has them
            self.loop_session.event("user_message", content=expanded_obj)
            self.loop_session.event("llm_turn", content=answer, tool_calls=[])
            fresh.path.unlink(missing_ok=True)
        # Note: stream.completed marks acceptance_state = PROPOSED (never VERIFIED_SUCCESS!)
        self.journal.emit(
            "stream.completed",
            producer="horus.inference",
            correlation_id=corr_id,
            payload={
                "content": final_txt,
                "prompt_tokens": stats.prompt_tokens,
                "completion_tokens": stats.completion_tokens,
                "edits_applied": stats.edits_applied,
                "attached_files": attached,
                "blocked_references": blocked,
                "untrusted_proposal": True,
            },
            execution_node=self.node_id,
        )
        self._sync_session_row(last_objective=raw_objective)
        if not (msgs and msgs[-1].get("role") == "assistant"):
            # No answer is not a finished request: record it as failed, and still say what changed.
            why = f"stopped without a final answer ({stats.failure_class or 'turn limit reached'})"
            if stats.edits_applied:
                why += f"; {stats.edits_applied} edit(s) applied: `/diff` shows them, `/undo` takes them back"
            return {"ok": False, "code": "NO_ANSWER", "error": why, "content": "", "stats": stats.__dict__}
        return {
            "ok": True,
            "content": final_txt,
            "read_only": read_only,
            "stats": stats.__dict__,
            "acceptance_state": self.state.acceptance_state.value,
            "attached_files": attached,
            "blocked_references": blocked,
        }

    def _loop_events(self, corr_id: str, *, read_only: bool = False) -> Callable[[dict[str, Any]], None]:
        """A handler that turns what an engine reports while it works into protocol events."""
        before: dict[str, dict[str, str]] = {}  # call -> the files it is about to change

        def clean(text: Any, limit: int = 4000) -> str:
            return sanitize_terminal_output(str(text or "")[:limit], allow_sgr=False, redact=True)

        def ref(ev: dict[str, Any]) -> dict[str, Any]:
            name = str(ev.get("name") or "tool")
            return {"call_id": f"{corr_id}_{ev.get('turn')}_{ev.get('call_id') or name}", "tool_name": name,
                    "target": clean(ev.get("target")) or self.repo.name}

        def emit(event_type: str, producer: str, payload: dict[str, Any], *, durable: bool | None = None) -> None:
            self.journal.emit(event_type, producer=producer, correlation_id=corr_id, durable=durable,
                              payload=payload, execution_node=self.node_id)

        def handle(ev: dict[str, Any]) -> None:
            kind = str(ev.get("event") or "")
            if kind == "reasoning":
                if not self._cancel_event.is_set():
                    emit("reasoning.delta", "horus.inference", {"delta": clean(ev.get("text"))})
            elif kind == "tool_start":
                if ev.get("name") in _MUTATING_FILE_TOOLS:
                    before[str(ev.get("call_id"))] = self._read_targets(str(ev.get("target") or ""))
                emit("tool.executing", "horus.engine",
                     {**ref(ev), "authorization_state": "READ_ONLY_POLICY" if read_only else "AUTHORIZED"})
            elif kind == "tool_result":
                exit_code = ev.get("exit_code")
                cmd_failed = exit_code is not None and int(exit_code) != 0
                old = before.pop(str(ev.get("call_id")), None)
                diff = _unified_diff(old, self._read_targets(str(ev.get("target") or ""))) if old is not None else ""
                emit("tool.completed", "horus.engine", {
                    **ref(ev),
                    "ok": bool(ev.get("ok")) and not cmd_failed,
                    "denied": bool(ev.get("denied", False)),
                    "exit_code": exit_code,
                    "duration_ms": int(float(ev.get("duration_s", 0.0)) * 1000),
                    "summary": str(ev.get("summary") or "")[:180],
                    "output": clean(ev.get("output") or ev.get("summary")),
                    **({"diff": clean(diff, 8000)} if diff else {}),
                })
            elif kind == "llm_turn" and ev.get("latency_ms") is not None:
                tokens, ns = ev.get("completion_tokens"), ev.get("eval_duration_ns")
                emit("telemetry.snapshot", "horus.inference", {
                    "latency_ms": int(ev["latency_ms"]),
                    "prompt_tokens": ev.get("prompt_tokens"),
                    "completion_tokens": tokens,
                    # Ollama's own count and time. Without them the speed is unknown, not zero.
                    "gen_tok_s": round(int(tokens) * 1e9 / int(ns), 1) if tokens and ns else None,
                })
            else:
                detail = _progress_detail(kind, ev)
                if detail:
                    emit("worker.progress", "horus.engine",
                         {"engine_id": str(ev.get("engine_id") or self.engine_id), "detail": clean(detail, 200)})

        return handle

    def _work_events(self, on_loop_event: Callable[[dict[str, Any]], None], task_id: str) -> Callable[[Any], None]:
        """The same for dispatched work: team events pass through, an engine's events are translated."""

        def handle(ev: Any) -> None:
            if isinstance(ev, dict) and str(ev.get("event_type") or "").startswith("team."):
                self.journal.emit(
                    ev["event_type"],
                    producer=str(ev.get("producer") or "horus.team"),
                    task_id=task_id,
                    payload=dict(ev.get("payload") or {}),
                    execution_node=self.node_id,
                )
            elif hasattr(ev, "payload"):
                on_loop_event({"event": ev.event_type, "engine_id": ev.engine_id, **ev.payload})
            elif isinstance(ev, dict):
                on_loop_event(ev)

        return handle

    def _read_targets(self, target: str) -> dict[str, str]:
        """Text of the files an edit names, as they are now. Leaves out what a diff must not show."""
        found: dict[str, str] = {}
        for rel in target.split(", ")[:8]:
            path = (self.repo / rel).resolve()
            if not rel or is_forbidden_secret_name(rel) or not path.is_relative_to(self.repo):
                continue
            try:
                found[rel] = path.read_text(encoding="utf-8") if path.stat().st_size <= 512_000 else ""
            except FileNotFoundError:
                found[rel] = ""
            except (OSError, UnicodeDecodeError):
                continue
        return found

    def _run_chat_task(
        self,
        raw_objective: str,
        objective: str,
        corr_id: str,
        on_loop_event: Callable[[dict[str, Any]], None],
        attached: list[str],
        blocked: list[str],
        *,
        binding: Assignment,
        original_files: Any = None,
    ) -> dict[str, Any]:
        """A chat message that asks for a change: routed through the active engine and policy.
        A resumed one is judged against the files as they were when it first started (`original_files`)."""
        eff_engine, eff_policy = self._effective_dispatch_target()
        res = self._dispatch_assignment(
            binding,
            original_files=original_files,
            objective=objective,
            engine=eff_engine,
            policy=eff_policy,
            timeout_s=self.task_timeout_s,
            cancel_event=self._cancel_event,
            on_event=self._work_events(on_loop_event, binding.assignment_id),
        )
        outcome = str(res.get("outcome") or "")
        changed = [str(p) for p in res.get("changed_files") or []]
        if self._cancel_event.is_set():
            head = "Stopped."
        elif outcome == "VERIFIED_SUCCESS":
            head = "Done and verified."
        elif outcome == "INDEPENDENT_VERIFICATION_PENDING":
            head = "Done. It passed HORUS's own checks; no independent test has confirmed it."
        else:
            head = f"Not finished ({outcome or 'no result'}). Check the changes before keeping them."
        files = f"Changed: {', '.join(changed)}." if changed else "No files changed."
        content = sanitize_terminal_output(f"{head} {files}", allow_sgr=False, redact=True)
        self._task_note = f"(Earlier task: {raw_objective[:300]!r}. Result: {content})"
        self.journal.emit(
            "stream.completed",
            producer="horus.inference",
            correlation_id=corr_id,
            payload={"content": content, "edits_applied": len(changed), "attached_files": attached,
                     "blocked_references": blocked, "outcome": outcome, "untrusted_proposal": True},
            execution_node=self.node_id,
        )
        self._sync_session_row(last_objective=raw_objective)
        delivered = outcome in {"VERIFIED_SUCCESS", "INDEPENDENT_VERIFICATION_PENDING"} and not self._cancel_event.is_set()
        return {
            "ok": delivered,
            **({} if delivered else {"error": content, "code": outcome or "DISPATCH_FAILED"}),
            "content": content,
            "stats": {"edits_applied": len(changed)},
            "outcome": outcome,
            "acceptance_state": self.state.acceptance_state.value,
            "attached_files": attached,
            "blocked_references": blocked,
        }

    def dispatch_procedure_work(
        self,
        objective: str,
        *,
        acceptance_tests: Sequence[str] = (),
        request_id: str | None = None,
        resumes: str | None = None,
        accept_current_files: bool = False,
        engine: str | None = None,
        policy: str | None = None,
    ) -> dict[str, Any]:
        """Run an engineering task. `resumes` names the interrupted request this one continues:
        its recorded original files, not today's partly changed ones, are what the result is judged against."""
        from horus.quality.originals import discard_request_original, record_request_original

        request_id = request_id or f"req_{uuid.uuid4().hex[:12]}"
        if is_transcript(objective or ""):
            return {"ok": False, "accepted": False, "code": "READ_ONLY_OBJECTIVE",
                    "outcome": "READ_ONLY_OBJECTIVE", "error": "Saved conversation is read-only evidence."}
        if str(objective or "").lstrip().startswith("?"):
            return {
                "ok": False,
                "accepted": False,
                "code": "READ_ONLY_OBJECTIVE",
                "outcome": "READ_ONLY_OBJECTIVE",
                "error": "Leading `?` designates a read-only inspection query; omit `--procedure` so no source mutations can run.",
            }
        with repo_work_lock(self.repo) as free:
            if not free:
                return self._busy(request_id)
            binding = self._claim(objective, "task", request_id, resumes, accept_current_files, acceptance_tests)
            if isinstance(binding, dict):
                return binding
            if self.state.reconcile_required:
                msg = (
                    "Workspace scan incomplete (scan limits exceeded). Resolve oversized files or run `/checkpoint` before procedure work."
                    if self.state.scan_incomplete
                    else "Repository changed outside this session. Run `/checkpoint` before procedure work."
                )
                self.journal.emit("error.structured", producer="horus.runtime", correlation_id=request_id,
                                  payload={"code": "RECONCILE_REQUIRED", "message": msg})
                refusal = {"ok": False, "accepted": False, "code": "RECONCILE_REQUIRED",
                           "outcome": "RECONCILE_REQUIRED", "error": msg}
                self._completed(request_id, "task", refusal, binding)
                return refusal
            extra: dict[str, Any] = {"acceptance_tests": [str(t) for t in acceptance_tests]} if acceptance_tests else {}
            if resumes:
                extra["resumes"] = resumes
            origin = resumes or request_id
            if not resumes:
                try:
                    record_request_original(self.repo, origin, session_id=self.state.session_id)
                except (OSError, ValueError, subprocess.SubprocessError):
                    pass  # judged against the files at the start of this run instead
            # A resumed request without a record (started by an older HORUS) falls back the same way.
            original = self._request_original(origin)
            self._submitted(objective, "task", request_id, **binding.public(), **extra)
            self._sync_session_row(last_objective=objective)
            resumes_aid: str | None = None
            if resumes:
                prior = lookup(self.conn, self.state.session_id, resumes)
                if prior is not None:
                    resumes_aid = str(prior["assignment_id"])
            res = self._dispatch_procedure_work(
                objective, binding=binding, acceptance_tests=acceptance_tests, original_files=original,
                engine=engine, policy=policy, resumes_task_id=resumes_aid,
            )
            self._completed(request_id, "task", res, binding)
            if res.get("outcome") == "VERIFIED_SUCCESS":
                discard_request_original(origin, request_id, session_id=self.state.session_id)
            return res

    def _dispatch_procedure_work(
        self,
        objective: str,
        *,
        binding: Assignment,
        acceptance_tests: Sequence[str],
        original_files: Any = None,
        engine: str | None = None,
        policy: str | None = None,
        resumes_task_id: str | None = None,
    ) -> dict[str, Any]:
        """Dispatch an autonomous S10 procedure-governed engineering task via EQD + PQE + Independent QCA."""
        self._cancel_event.clear()  # a stop belongs to the work it stopped
        tid = binding.assignment_id
        eff_engine, eff_policy = self._effective_dispatch_target(engine_override=engine, policy_override=policy)
        self.journal.emit(
            "task.updated",
            producer="horus.eqd",
            task_id=tid,
            payload={"task_id": tid, "objective": objective[:140], "status": "EXECUTING", "policy": eff_policy,
                     "engine_id": eff_engine, "model": self.model},
            execution_node=self.node_id,
        )
        self.journal.emit(
            "procedure.transition",
            producer="horus.eqd",
            task_id=tid,
            payload={"from_state": "INTAKE", "to_state": "IMPLEMENTATION"},
            execution_node=self.node_id,
        )
        res = self._dispatch_assignment(
            binding,
            objective=objective,
            engine=eff_engine,
            policy=eff_policy,
            timeout_s=self.task_timeout_s,
            acceptance_tests=acceptance_tests,
            original_files=original_files,
            resumes_task_id=resumes_task_id,
            cancel_event=self._cancel_event,
            on_event=self._work_events(self._loop_events(f"work_{tid}"), tid),
        )
        evidence = _verification_evidence(res)
        rcpt_id = str(res.get("acceptance_receipt_id") or "")
        self.journal.emit(
            "verification.completed",
            producer="horus.qca",
            task_id=tid,
            evidence_id=rcpt_id or None,
            payload={
                **evidence,
                **binding.public(),
                "verification_receipt_id": rcpt_id,
                "verification_note": res.get("verification_note"),
                "work_order": (res.get("work_orders") or [None])[-1],
            },
            execution_node=self.node_id,
        )
        self.journal.emit(
            "task.updated",
            producer="horus.eqd",
            task_id=tid,
            evidence_id=rcpt_id or None,
            payload={
                "task_id": tid,
                "objective": objective[:140],
                "status": res.get("outcome"),
                "procedure_state": res.get("procedure_state"),
                "changed_files": res.get("changed_files", []),
            },
            execution_node=self.node_id,
        )
        self._sync_session_row(last_objective=objective, receipt_id=rcpt_id or None)
        return res

    def run_independent_verify(self) -> dict[str, Any]:
        """Execute Independent QCA + deterministic sandbox verification and record receipt in SQLite."""
        self._cancel_event.clear()
        self.journal.emit(
            "procedure.transition",
            producer="horus.qca",
            payload={"from_state": self.state.procedure_state, "to_state": "INDEPENDENT_VERIFICATION"},
            execution_node=self.node_id,
        )
        det = run_deterministic_quality_checks(
            self.repo,
            task_id=f"verify_{self.state.session_id}",
            use_os_sandbox=self.use_os_sandbox,
        )
        if self._cancel_event.is_set():  # its test run was killed: that is no verdict on the repository
            raise KeyboardInterrupt
        rcpt_obj = det.get("receipt_obj")
        rcpt_id = str((det.get("receipt") or {}).get("receipt_id") or "")
        if rcpt_obj is not None:
            try:
                record_verification_receipt(self.conn, rcpt_obj)
            except sqlite3.IntegrityError:
                pass
        qca_ok, wo, _ = run_s10_independent_qca(
            self.repo,
            objective="Verify repository integrity, syntax, secrets, and pytest suite",
            requirements=extract_requirement_checklist("- Pass all AST, secret, and pytest checks"),
            deterministic_report=det,
            changed_files=det.get("changed_files") or (),
            model=None,
        )
        self.journal.emit(
            "verification.completed",
            producer="horus.qca",
            evidence_id=rcpt_id or None,
            payload={
                "qca_verdict": wo.verdict,
                "deterministic_all_passed": bool(det.get("all_passed") and qca_ok),
                "verification_receipt_id": rcpt_id,
                # The repository's own tests passing is a check, not proof that a task was solved.
                "outcome": "INTERNAL_CHECKS_PASSED" if det.get("all_passed") and qca_ok else "VERIFICATION_FAILURE",
                "work_order": wo.__dict__,
            },
            execution_node=self.node_id,
        )
        self._sync_session_row(receipt_id=rcpt_id or None)
        return {
            "accepted": bool(qca_ok and det.get("all_passed")),
            "verdict": wo.verdict,
            "receipt_id": rcpt_id,
            "outcome_class": (det.get("receipt") or {}).get("outcome_class"),
            "passed_tests": (det.get("receipt") or {}).get("passed_tests"),
            "collected_tests": (det.get("receipt") or {}).get("collected_tests"),
            "sandbox_mode": det.get("sandbox_mode"),
            "work_order": wo.__dict__,
        }

    def workforce_snapshot(self, *, include_nodes: bool = False) -> dict[str, Any]:
        engines = discover_all_engines()
        qual = inspect_pairing_qualifications(self.conn, engine_id=self.engine_id, model=self.model)
        return {
            "services": [
                {"id": "HORUS-EQD", "name": "Engineering Quality Dispatcher", "state": "READY", "role": "Orchestration & worker selection"},
                {"id": "HORUS-PQE", "name": "Production Quality Engineering Agent", "state": self.state.procedure_state if self.state.procedure_state != "IDLE" else "READY", "designation": "H-PQE"},
                {"id": "HORUS-QCA", "name": "Independent Quality Control Agent", "state": "VERIFYING" if self.state.acceptance_state == AcceptanceState.VERIFYING else "READY", "designation": "H-IQA"},
                {"id": "THOTH", "name": "THOTH Qualification Service", "state": "READY", "designations_defined": list(HORUS_INTERNAL_DESIGNATIONS.keys())},
                {"id": "HORUS-MEM", "name": "Persistent Engineering Experience", "state": "READY", "partitions": ["diagnostic_fixture", "professional_experience", "sealed_evaluation"]},
            ],
            "active_pairing": {"engine_id": self.engine_id, "model": self.model, "qualifications": qual},
            "engines": engines,
            "nodes": self.nodes_snapshot() if include_nodes else {},
            "tasks": list(self.state.tasks),
            "work_orders": list(self.state.work_orders),
        }

    def nodes_snapshot(self, *, refresh: bool = False) -> dict[str, Any]:
        now = time.monotonic()
        if not refresh and self._nodes_cache is not None and (now - self._nodes_cache[0]) < 30.0:
            out_cached = dict(self._nodes_cache[1])
            out_cached["route_target"] = self.route_target
            return out_cached
        res = discover_resources(refresh=False, cache_ttl_s=120, workspace_root=self.repo)
        adb_bin = shutil.which("adb")
        alpha_connected = False
        if self.node_id == "node_alpha":
            alpha_connected = True
        elif adb_bin:
            p = subprocess.run([adb_bin, "devices"], capture_output=True, text=True, timeout=3, check=False)
            lines = [ln for ln in (p.stdout or "").splitlines()[1:] if "\tdevice" in ln]
            alpha_connected = len(lines) > 0
        snap = {
            "active_node": self.node_id,
            "route_target": self.route_target,
            "node_beta": {
                "role": "Workstation full console, GPU inference, upstream engines, verification",
                "reachable": self.node_id == "node_beta",
                "hardware": res.get("hardware") if self.node_id == "node_beta" else {},
                "os_sandbox": probe_bwrap_sandbox(),
            },
            "node_alpha": {
                "role": "ARM64 Android/Termux compact console, NEXUS IME, local/LiteRT & remote dispatch",
                "connected": alpha_connected,
                "nexus_ime_compatible": True,
                "status": "CONNECTED" if alpha_connected else "DISCONNECTED (offline-ready)",
            },
        }
        self._nodes_cache = (now, snap)
        return dict(snap)
