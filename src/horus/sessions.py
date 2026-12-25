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
from contextlib import closing
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.db import connect, resolve_db_path
from horus.protocol import assignments
from horus.protocol.events import ProtocolEvent, SessionEventJournal
from horus.protocol.worklock import repo_work_held, repo_work_lock
from horus.workspace_scan import INCOMPLETE_TREE

TOKEN_FILE = "serve.token"
MAX_MESSAGE_CHARS = 20_000
MAX_WAIT_S = 25.0
MAX_EVENTS = 500
MAX_DIFF_CHARS = 200_000
CANCEL_GRACE_S = 5.0


# A request ends with `task.updated` carrying its request_id and a status (done, failed,
# interrupted), or with `execution.cancelled`. `session.closed` is written by every normal exit,
# also by HORUS versions older than request endings, so a request followed by none of these had
# its process killed: it is reported as interrupted when the service starts.
REQUEST_END_STATUSES = frozenset({"done", "failed", "interrupted"})


def _request_end(ev: ProtocolEvent, rid: str) -> bool:
    p = ev.payload or {}
    return ev.event_type == "task.updated" and bool(rid) and p.get("request_id") == rid and p.get("status") in REQUEST_END_STATUSES


def last_request(events: Sequence[ProtocolEvent]) -> dict[str, Any] | None:
    """The newest request in a session journal and how it ended: finished, failed, cancelled,
    interrupted or open (no ending recorded yet: running, or its process died)."""
    start: ProtocolEvent | None = None
    start_index = -1
    for index, ev in enumerate(events):
        if ev.event_type == "message.submitted":
            start, start_index = ev, index
    if start is None:
        return None
    rid = start.correlation_id or ""
    state, outcome = "open", ""
    for ev in events[start_index + 1 :]:
        same = bool(rid) and ev.correlation_id == rid
        if _request_end(ev, rid):
            status = str(ev.payload.get("status"))
            outcome = str(ev.payload.get("outcome") or "")
            state = {"done": "finished", "failed": "failed", "interrupted": "interrupted"}[status]
            break
        if ev.event_type == "execution.cancelled":
            state = "cancelled"
            break
        if ev.event_type == "error.structured" and same:
            outcome = str(ev.payload.get("code") or "")
            state = "interrupted" if outcome == "INTERRUPTED" else "failed"
            break
        if ev.event_type == "session.closed":
            state = "finished_unrecorded"  # a normal exit, from a HORUS without request endings
            break
    payload = start.payload or {}
    return {
        "request_id": rid,
        "kind": str(payload.get("kind") or "chat"),
        "text": str(payload.get("text") or ""),
        "acceptance_tests": [str(t) for t in payload.get("acceptance_tests") or []],
        "state": state,
        "outcome": outcome,
        "submitted_seq": start.seq,
        # The request this one resumed, if any; resuming again keeps that first request as the origin.
        "resumes": str(payload.get("resumes") or ""),
        **{key: payload[key] for key in ("mission_id", "assignment_id", "request_sha256") if key in payload},
    }


class SessionError(Exception):
    """A refused request: HTTP status, stable code, message for the operator."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _tree_fingerprint(row: dict[str, Any]) -> str:
    from horus.tui.runtime import _fast_workspace_fingerprint

    return _fast_workspace_fingerprint(Path(row["workspace_path"]))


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
        self.db_path = resolve_db_path(db_path)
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
        return {**{k: row[k] for k in keep}, "policy": row.get("policy") or "single", "running": job.request_id if job else None}

    def list_sessions(self) -> dict[str, Any]:
        return {"repos": [str(r) for r in self.repos], "sessions": [self._public(r) for r in self._rows()]}

    def get_session(self, session_id: str) -> dict[str, Any]:
        row = self._row(session_id)
        out = self._public(row)
        last = last_request(SessionEventJournal(row["journal_path"]).load_durable_events())
        if last is not None:
            if out["running"] == last["request_id"] and last["state"] == "open":
                last["state"] = "running"  # the journal shows no ending yet and its worker is alive
            elif last["state"] == "open" and repo_work_held(row["workspace_path"]):
                last["state"] = "running_elsewhere"  # a terminal session is still working on it
            last["text"] = last["text"][:400]
            last["resumable"] = last["state"] in ("interrupted", "cancelled", "failed", "open") and not out["running"]
        out["last_request"] = last
        return out

    def recover_interrupted(self) -> list[dict[str, Any]]:
        """Run once when the service starts: requests whose process died with the previous service
        are marked INTERRUPTED in their journals, so every client shows the truth and offers Resume.

        A repository whose work lock is held (a console or worker is still on it) is left alone.
        """
        recovered: list[dict[str, Any]] = []
        for row in self._rows():
            journal = SessionEventJournal(row["journal_path"], session_id=row["session_id"])
            last = last_request(journal.load_durable_events())
            if last is None or last["state"] != "open":
                continue
            with repo_work_lock(Path(row["workspace_path"])) as free:
                if not free:
                    continue
                rid = last["request_id"]
                journal.emit(
                    "error.structured", producer="horus.sessions", correlation_id=rid,
                    payload={
                        "code": "INTERRUPTED",
                        "message": "This work stopped when HORUS restarted. Resume continues it from the files as they are.",
                        "recoverable": True,
                    },
                )
                journal.emit(
                    "task.updated", producer="horus.sessions", correlation_id=rid,
                    payload={"request_id": rid, "kind": last["kind"], "status": "interrupted", "ok": False,
                             "outcome": "INTERRUPTED"},
                )
            recovered.append({"session_id": row["session_id"], "request_id": rid, "text": last["text"][:120]})
        return recovered

    def create_session(self, body: dict[str, Any]) -> dict[str, Any]:
        from horus.tui.runtime import HorusRuntimeController

        repo = Path(str(body.get("repo") or "")).expanduser().resolve() if body.get("repo") else None
        if repo is None and len(self.repos) == 1:
            repo = self.repos[0]
        if repo not in self.repos:
            raise SessionError(403, "REPO_NOT_ALLOWED", "Name one of the repositories this server was started with.")
        options: dict[str, Any] = {
            key: str(body[name]) for name, key in (("model", "model"), ("engine", "engine_id"), ("policy", "policy")) if body.get(name)
        }
        # A session started here gets the same worker, model and policy as one started in the console.
        from horus.cli import _console_policy, _console_worker, _generation_settings
        from horus.configuration.settings import load_settings

        settings = load_settings(repo, environ=self.worker_env)
        options.update(_generation_settings(settings))
        options.pop("tool_details")
        options["host"] = settings.get("models.ollama_url")
        options["engine_id"], options["model"] = _console_worker(
            options.get("engine_id"), options.get("model"), settings
        )
        try:
            options["policy"] = _console_policy(options.get("policy"), team=bool(body.get("team", False)), settings=settings)
        except ValueError as exc:
            raise SessionError(400, "INVALID_POLICY", str(exc)) from exc
        controller = HorusRuntimeController(
            repo=repo,
            db_path=self.db_path,
            mode="service",
            explicit_engine=bool(body.get("engine")),
            explicit_policy=bool(body.get("policy") or body.get("team")),
            **options,
        )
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
        stripped = text.strip() if isinstance(text, str) else ""
        if stripped == "/checkpoint" or stripped.startswith("/checkpoint "):
            label = stripped[len("/checkpoint") :].strip()
            return {"request_id": request_id, "duplicate": False, **self.checkpoint(session_id, {"label": label})}
        if stripped == "/resume":
            return self.resume(session_id, {"request_id": request_id, "accept_current_files": True})
        if text.lstrip().startswith(("/", "!")):
            raise SessionError(400, "COMMAND_REFUSED", "Console commands are not accepted here; send plain text (or use /checkpoint and /resume).")
        if kind not in ("chat", "task"):
            raise SessionError(400, "INVALID_KIND", "'kind' must be 'chat' or 'task'.")
        tests = body.get("acceptance_tests", [])
        if not isinstance(tests, list) or not all(isinstance(t, str) and t.startswith("/") for t in tests):
            raise SessionError(400, "INVALID_TESTS", "'acceptance_tests' must be a list of absolute paths.")
        if tests and kind != "task":
            raise SessionError(400, "INVALID_TESTS", "Acceptance tests need kind 'task'.")
        extra_args: list[str] = []
        if body.get("policy") or body.get("team"):
            from horus.cli import _console_policy

            try:
                pol = _console_policy(
                    str(body["policy"]) if body.get("policy") else None,
                    team=bool(body.get("team", False)),
                )
            except ValueError as exc:
                raise SessionError(400, "INVALID_POLICY", str(exc)) from exc
            extra_args.extend(["--policy", pol])
        if body.get("engine"):
            extra_args.extend(["--engine", str(body["engine"]).strip()])

        return self._spawn(session_id, row, text, kind=kind, request_id=request_id, tests=tests, extra_args=extra_args)

    def checkpoint(self, session_id: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Accept outside working-tree edits as the new baseline for this session (`/checkpoint`)."""
        row = self._row(session_id)
        if self._running(session_id):
            raise SessionError(409, "BUSY", "This session is still working. Cancel it or wait before checkpointing.")
        raw_label = str((body or {}).get("label") or "").strip()
        safe_label = "".join(c for c in raw_label if c.isalnum() or c in ("-", "_", " "))[:48].strip()
        cmd_text = f"/checkpoint {safe_label}".strip()
        argv = [
            sys.executable, "-m", "horus", "run", "--json",
            "--repo", row["workspace_path"], "--session", session_id,
        ]
        if self.db_path is not None:
            argv += ["--db", str(self.db_path)]
        argv.append(cmd_text)
        proc = subprocess.run(
            argv,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            env=self.worker_env,
            cwd=row["workspace_path"],
            timeout=25,
            check=False,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[-400:] or f"exit {proc.returncode}"
            raise SessionError(409, "CHECKPOINT_FAILED", f"Could not checkpoint session: {detail}")
        return {"ok": True, "checkpointed": True, "session_id": session_id, "label": safe_label}

    def _spawn(
        self,
        session_id: str,
        row: dict[str, Any],
        text: str,
        *,
        kind: str,
        request_id: str,
        tests: Sequence[str] = (),
        extra_args: Sequence[str] = (),
    ) -> dict[str, Any]:
        argv = [
            sys.executable, "-m", "horus", "run", "--json", "--task", "-", "--request-id", request_id,
            "--repo", row["workspace_path"], "--session", session_id, *extra_args,
        ]
        if self.db_path is not None:
            argv += ["--db", str(self.db_path)]
        if kind == "task":
            argv.append("--procedure")
        for path in tests:
            argv += ["--accept-with", path]

        def launch() -> int:
            if self._closed:
                raise SessionError(503, "STOPPING", "The server is stopping.")
            if self._running(session_id):
                raise SessionError(409, "BUSY", "This session is still working. Cancel it or wait.")
            job.proc = subprocess.Popen(
                argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                env=env, cwd=row["workspace_path"], start_new_session=True,
            )
            return int(job.proc.pid)

        env = dict(self.worker_env if self.worker_env is not None else os.environ)
        if db := env.get("HORUS_MISSION_DB", "").strip():
            env["HORUS_MISSION_DB"] = str(Path(db).resolve())
        resumes = extra_args[extra_args.index("--resumes") + 1] if "--resumes" in extra_args else ""
        accept = "--accept-current-files" in extra_args
        digest = assignments.request_digest(text, kind, tests, resumes, accept)
        job = _Job(request_id, kind)
        with self._changed, closing(connect(self.db_path)) as conn:
            if assignments.lookup(conn, session_id, request_id) is None:
                # Older journals lack a receipt. Compare every available field before deduplicating.
                for event in SessionEventJournal(row["journal_path"]).load_durable_events():
                    if event.event_type != "message.submitted" or event.correlation_id != request_id:
                        continue
                    payload = event.payload
                    recorded = payload.get("request_sha256") or assignments.request_digest(
                        str(payload.get("text", "")), str(payload.get("kind", "chat")),
                        payload.get("acceptance_tests") or [], str(payload.get("resumes") or ""),
                    )
                    if recorded != digest:
                        raise SessionError(409, "REQUEST_CONFLICT", "Request ID already used with another payload.")
                    return {"request_id": request_id, "duplicate": True}
            try:
                bound, duplicate = assignments.start_request(
                    conn, sid=session_id, rid=request_id, digest=digest, resumes=resumes,
                    accept_current_files=accept, env=env, launch=launch,
                )
            except assignments.RequestConflict as exc:
                raise SessionError(409, "REQUEST_CONFLICT", str(exc)) from exc
            result = {"request_id": request_id, "duplicate": duplicate, **bound.public()}
            if duplicate:
                return result
            self._jobs[session_id] = job
        threading.Thread(target=self._follow, args=(session_id, job, text), daemon=True).start()
        return result

    def resume(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        """Run the session's last unfinished request again, as it was asked (same kind, same tests).

        Effects that already happened are not repeated blindly: the engine re-reads the files and the
        mission ledger skips identical writes. If the files changed since the session last saw them,
        the operator must say to continue from them (`accept_current_files`), because the change may
        be their own edit.
        """
        row = self._row(session_id)
        request_id = str(body.get("request_id") or uuid.uuid4().hex)
        accept = body.get("accept_current_files", False)
        if not isinstance(accept, bool):
            raise SessionError(400, "INVALID_REQUEST", "'accept_current_files' must be true or false.")
        with closing(connect(self.db_path)) as conn:
            prior = assignments.lookup(conn, session_id, request_id)
            if prior:
                try:
                    assignments.check_mission(prior, self.worker_env if self.worker_env is not None else os.environ)
                except assignments.RequestConflict as exc:
                    raise SessionError(409, "REQUEST_CONFLICT", str(exc)) from exc
                if not prior["resumes"] or bool(prior["accept_current_files"]) != accept:
                    raise SessionError(409, "REQUEST_CONFLICT", "This ID belongs to a different request.")
                if assignments.completed_or_live(prior):
                    return {"request_id": request_id, "duplicate": True, "resumed": False,
                            **assignments.assignment(prior).public()}
        last = last_request(SessionEventJournal(row["journal_path"]).load_durable_events())
        if last is None or not last["text"].strip():
            raise SessionError(409, "NOTHING_TO_RESUME", "This session has no earlier request to resume.")
        if last["state"] in ("finished", "finished_unrecorded"):
            return {"resumed": False, "reason": "The last request already finished.", "last_request": last}
        if self._running(session_id):
            raise SessionError(409, "BUSY", "This session is still working. Cancel it or wait.")
        tests = [t for t in last["acceptance_tests"] if t.startswith("/")]
        if last["kind"] == "task" and tests and not all(Path(t).is_file() for t in tests):
            raise SessionError(409, "TESTS_MISSING", "The acceptance tests of the last request are no longer there.")
        current_tree = _tree_fingerprint(row)
        if current_tree == INCOMPLETE_TREE:
            raise SessionError(409, "RECONCILE_REQUIRED", "Workspace scan incomplete. Resolve scan limits before resuming.")
        if not accept and row["latest_tree_sha256"] and row["latest_tree_sha256"] != current_tree:
            raise SessionError(
                409, "RECONCILE_REQUIRED",
                "Files changed since this session last saw them (maybe your own edits). "
                "Resume again with accept_current_files to continue from the files as they are.",
            )
        origin = last["resumes"] or last["request_id"]  # a resumed resume still has the first request's original
        extra = ["--resumes", origin, *(["--accept-current-files"] if accept else [])]
        started = self._spawn(
            session_id, row, last["text"], kind=last["kind"], request_id=request_id, tests=tests, extra_args=extra
        )
        return {**started, "resumed": not started["duplicate"], "resumes": last["request_id"], "kind": last["kind"]}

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
