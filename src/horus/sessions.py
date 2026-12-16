# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Engineering sessions over the loopback server, for the Android app, the keyboard and the console.

This module does no engineering. Each message runs `horus run --json` in its own process, so every
frontend gets the same engine and the same acceptance rules, and cancelling stops the work even
when the model hangs. The session journal on disk is the record that clients catch up from.
"""

from __future__ import annotations

import hmac
import json
import os
import secrets
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.db import connect
from horus.protocol.events import SessionEventJournal

TOKEN_FILE = "serve.token"
MAX_MESSAGE_CHARS = 20_000
MAX_WAIT_S = 25.0
MAX_EVENTS = 500
MAX_DIFF_CHARS = 200_000
CANCEL_GRACE_S = 5.0


class SessionError(Exception):
    """A refused request: HTTP status, stable code, message for the operator."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def load_or_create_token(home: Path | None = None) -> str:
    """The secret that clients must send. Readable only by the operator's account."""
    path = (home or get_horus_home()) / TOKEN_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        if path.stat().st_mode & 0o077:
            raise PermissionError(f"{path} is readable by other accounts; run: chmod 600 {path}") from None
        token = path.read_text(encoding="ascii").strip()
        if len(token) < 32:
            raise ValueError(f"{path} does not hold a usable token; delete it to create a new one") from None
        return token
    with os.fdopen(fd, "w", encoding="ascii") as fh:
        token = secrets.token_hex(32)
        fh.write(token + "\n")
    return token


class _Job:
    def __init__(self, request_id: str, kind: str) -> None:
        self.request_id = request_id
        self.kind = kind
        self.proc: subprocess.Popen[str] | None = None
        self.live_text = ""
        self.cancelled = False
        self.summary: dict[str, Any] | None = None


class SessionService:
    """Start, follow and cancel session work in the repositories the operator named."""

    def __init__(
        self,
        repos: Sequence[str | Path],
        *,
        db_path: str | Path | None = None,
        token: str | None = None,
        worker_env: dict[str, str] | None = None,
    ) -> None:
        self.repos = [Path(r).expanduser().resolve() for r in repos]
        for repo in self.repos:
            if not repo.is_dir():
                raise ValueError(f"not a directory: {repo}")
        self.db_path = db_path
        self.token = token or load_or_create_token()
        self.worker_env = worker_env
        self._jobs: dict[str, _Job] = {}
        self._changed = threading.Condition()
        self._closed = False

    def authorized(self, header: str | None) -> bool:
        scheme, _, value = (header or "").partition(" ")
        return scheme.lower() == "bearer" and hmac.compare_digest(value.strip().encode(), self.token.encode())

    # -- sessions

    def _rows(self, where: str = "", args: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
        conn = connect(self.db_path)
        try:
            rows = conn.execute(
                f"SELECT * FROM tui_engineering_sessions {where} ORDER BY updated_at DESC LIMIT 200", args
            ).fetchall()
        except sqlite3.OperationalError:  # no session was ever created in this database
            return []
        finally:
            conn.close()
        allowed = {str(r) for r in self.repos}
        return [dict(r) for r in rows if r["workspace_path"] in allowed]

    def _row(self, session_id: str) -> dict[str, Any]:
        rows = self._rows("WHERE session_id = ?", (session_id,))
        if not rows:
            raise SessionError(404, "UNKNOWN_SESSION", "No such session in the repositories this server may use.")
        return rows[0]

    def _public(self, row: dict[str, Any]) -> dict[str, Any]:
        job = self._running(row["session_id"])
        keep = ("session_id", "workspace_path", "repo_branch", "model", "engine_id", "last_objective",
                "acceptance_state", "verification_receipt_id", "created_at", "updated_at")
        return {**{k: row[k] for k in keep}, "running": job.request_id if job else None}

    def list_sessions(self) -> dict[str, Any]:
        return {"repos": [str(r) for r in self.repos], "sessions": [self._public(r) for r in self._rows()]}

    def get_session(self, session_id: str) -> dict[str, Any]:
        return self._public(self._row(session_id))

    def create_session(self, body: dict[str, Any]) -> dict[str, Any]:
        from horus.tui.runtime import HorusRuntimeController

        repo = Path(str(body.get("repo") or "")).expanduser().resolve() if body.get("repo") else None
        if repo is None and len(self.repos) == 1:
            repo = self.repos[0]
        if repo not in self.repos:
            raise SessionError(403, "REPO_NOT_ALLOWED", "Name one of the repositories this server was started with.")
        options = {
            key: str(body[name]) for name, key in (("model", "model"), ("engine", "engine_id")) if body.get(name)
        }
        # A session started here gets the same worker and model as one started in the console.
        from horus.cli import _console_worker

        options["engine_id"], options["model"] = _console_worker(options.get("engine_id"), options.get("model"))
        controller = HorusRuntimeController(repo=repo, db_path=self.db_path, mode="service", **options)
        session_id = controller.state.session_id
        controller.close()
        return self.get_session(session_id)

    # -- work

    def _running(self, session_id: str) -> _Job | None:
        job = self._jobs.get(session_id)
        return job if job and job.summary is None else None

    def submit(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        row = self._row(session_id)
        text = body.get("text")
        kind = body.get("kind", "chat")
        request_id = str(body.get("request_id") or uuid.uuid4().hex)
        if not isinstance(text, str) or not text.strip() or len(text) > MAX_MESSAGE_CHARS:
            raise SessionError(400, "INVALID_TEXT", f"'text' must be 1 to {MAX_MESSAGE_CHARS} characters.")
        if text.lstrip().startswith(("/", "!")):
            raise SessionError(400, "COMMAND_REFUSED", "Console commands are not accepted here; send plain text.")
        if kind not in ("chat", "task"):
            raise SessionError(400, "INVALID_KIND", "'kind' must be 'chat' or 'task'.")
        tests = body.get("acceptance_tests") or []
        if not isinstance(tests, list) or not all(isinstance(t, str) and t.startswith("/") for t in tests):
            raise SessionError(400, "INVALID_TESTS", "'acceptance_tests' must be a list of absolute paths.")
        if tests and kind != "task":
            raise SessionError(400, "INVALID_TESTS", "Acceptance tests need kind 'task'.")

        argv = [
            sys.executable, "-m", "horus", "run", "--json", "--task", "-", "--request-id", request_id,
            "--repo", row["workspace_path"], "--session", session_id,
        ]
        if self.db_path is not None:
            argv += ["--db", str(self.db_path)]
        if kind == "task":
            argv.append("--procedure")
        for path in tests:
            argv += ["--accept-with", path]

        with self._changed:
            known = self._jobs.get(session_id)
            if (known and known.request_id == request_id) or self._was_submitted(row, request_id):
                return {"request_id": request_id, "duplicate": True}
            if self._closed:
                raise SessionError(503, "STOPPING", "The server is stopping.")
            if self._running(session_id):
                raise SessionError(409, "BUSY", "This session is still working. Cancel it or wait.")
            job = _Job(request_id, kind)
            job.proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=self.worker_env, cwd=row["workspace_path"], start_new_session=True,
            )
            self._jobs[session_id] = job
        threading.Thread(target=self._follow, args=(session_id, job, text), daemon=True).start()
        return {"request_id": request_id, "duplicate": False}

    def _was_submitted(self, row: dict[str, Any], request_id: str) -> bool:
        return any(
            ev.event_type == "message.submitted" and ev.correlation_id == request_id
            for ev in SessionEventJournal(row["journal_path"]).load_durable_events()
        )

    def _follow(self, session_id: str, job: _Job, text: str) -> None:
        proc = job.proc
        assert proc is not None and proc.stdin and proc.stdout and proc.stderr
        errors: list[str] = []
        drain = threading.Thread(target=lambda: errors.extend(proc.stderr or ()), daemon=True)
        drain.start()
        summary: dict[str, Any] | None = None
        try:
            proc.stdin.write(text)
            proc.stdin.close()
        except OSError:
            pass  # the process ended first; its exit is reported below
        for line in proc.stdout:
            try:
                event = json.loads(line)
            except json.JSONDecodeError:
                continue
            with self._changed:
                if event.get("event_type") == "stream.delta":
                    job.live_text += str((event.get("payload") or {}).get("delta") or "")
                elif event.get("event_type") == "stream.completed":
                    job.live_text = ""
                elif event.get("event_type") == "result.summary":
                    summary = event
                self._changed.notify_all()
        code = proc.wait()
        drain.join(timeout=2)
        if summary is None and not job.cancelled:
            # The process died without a result. Say so in the journal, or clients would wait forever.
            row = self._row(session_id)
            SessionEventJournal(row["journal_path"], session_id=session_id).emit(
                "error.structured", producer="horus.sessions", correlation_id=job.request_id,
                payload={"code": "WORKER_FAILED", "message": f"The work stopped unexpectedly (exit {code}).",
                         "detail": "".join(errors)[-600:]},
            )
        with self._changed:
            job.live_text = ""
            job.summary = summary or {"ok": False, "code": "CANCELLED" if job.cancelled else "WORKER_FAILED"}
            self._changed.notify_all()

    def cancel(self, session_id: str) -> dict[str, Any]:
        row = self._row(session_id)
        with self._changed:
            job = self._running(session_id)
            if job is None or job.proc is None:
                return {"cancelled": False}
            job.cancelled = True
        self._stop(job)
        journal = SessionEventJournal(row["journal_path"], session_id=session_id)
        if not any(
            ev.event_type == "execution.cancelled" and ev.correlation_id == job.request_id
            for ev in journal.load_durable_events()
        ):
            journal.emit(
                "execution.cancelled", producer="horus.sessions", correlation_id=job.request_id,
                payload={"reason": "operator_interrupt", "forced": True},
            )
        with self._changed:
            self._changed.notify_all()
        return {"cancelled": True, "request_id": job.request_id}

    @staticmethod
    def _stop(job: _Job) -> None:
        proc = job.proc
        assert proc is not None
        for sig in (signal.SIGINT, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=CANCEL_GRACE_S)
                return
            except subprocess.TimeoutExpired:
                continue

    def close(self) -> None:
        with self._changed:
            self._closed = True
            jobs = [j for j in self._jobs.values() if j.summary is None]
            for job in jobs:
                job.cancelled = True
        for job in jobs:
            self._stop(job)

    # -- following

    def events(self, session_id: str, *, after: int = 0, live: int = 0, wait_s: float = 0.0) -> dict[str, Any]:
        """Journal events after `after`, plus the text being generated now.

        `after` is the last journal sequence number the client has, so it stays valid when either
        side restarts. `live` is the length of generating text the client has already shown.
        """
        row = self._row(session_id)
        deadline = time.monotonic() + min(max(wait_s, 0.0), MAX_WAIT_S)
        path = Path(row["journal_path"])
        while True:
            journal_events = SessionEventJournal(path).load_durable_events(after_seq=after)[:MAX_EVENTS]
            with self._changed:
                job = self._running(session_id)
                text = job.live_text if job else ""
                if journal_events or len(text) != live or time.monotonic() >= deadline or self._closed:
                    return {
                        "events": [ev.to_dict() for ev in journal_events],
                        "after": journal_events[-1].seq if journal_events else after,
                        "live_text": text,
                        "running": job.request_id if job else None,
                    }
                # Work started in the console writes the journal without waking this server, so look again.
                self._changed.wait(timeout=min(0.5, max(0.01, deadline - time.monotonic())))

    def diff(self, session_id: str) -> dict[str, Any]:
        repo = self._row(session_id)["workspace_path"]

        def git(*args: str) -> str:
            return subprocess.run(
                ["git", "-C", repo, "-c", "core.fsmonitor=false", *args],
                capture_output=True, text=True, errors="replace", timeout=20, check=False,
            ).stdout

        text = git("diff", "--no-ext-diff", "--no-textconv", "HEAD")
        return {
            "diff": text[:MAX_DIFF_CHARS],
            "truncated": len(text) > MAX_DIFF_CHARS,
            "untracked": git("ls-files", "--others", "--exclude-standard").splitlines()[:500],
        }
