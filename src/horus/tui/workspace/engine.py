# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Runs the runtime controller on one thread of its own, so the screen never waits for it.

The controller owns a SQLite connection, which only the thread that opened it may use. Everything
that touches the controller is therefore a job on this thread. The screen gets back plain values
through `news`, and reaches across threads for one thing only: `stop()`.
"""

from __future__ import annotations

import queue
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from horus.protocol.events import ProtocolEvent
from horus.sandbox_os import probe_bwrap_sandbox
from horus.tui.runtime import HorusRuntimeController

SNAPSHOT_EVERY_S = 0.5
_WORTH_A_SNAPSHOT = frozenset({"tool.completed", "telemetry.snapshot", "stream.completed", "verification.completed",
                               "auth.requested", "auth.decided", "procedure.transition", "team.planned"})


@dataclass(frozen=True)
class Snapshot:
    """What the header, footer and inspector show. Unknown values are None, never a guess."""

    session_id: str = ""
    repo: str = ""
    branch: str = ""
    chat_only: bool = False
    model: str = ""
    engine_id: str = ""
    policy: str = "single"
    interaction: str = "agent"
    acceptance: str = "PROPOSED"
    waiting: int = 0  # commands that wait for the operator's yes
    procedure: str = "IDLE"
    ctx_used: int = 0
    ctx_window: int = 0
    reconcile_required: bool = False
    checkpoints: int = 0
    thoth: tuple[int, int] | None = None  # qualified competencies of this engine and model, of how many
    can_verify: bool = False  # an independent check can run here: a project, and the OS sandbox if wanted
    link_on: bool = False
    phones: int = 0
    telemetry: dict[str, Any] = field(default_factory=dict)
    receipt: str = ""  # of the independent check this session's state rests on
    receipts: tuple[dict[str, Any], ...] = ()  # the latest on this machine, whatever the project
    details_expanded: bool = False
    proposal_armed: tuple[str, int, str] | None = None  # (proposal_id, revision, digest12) when presented
    persistent_roster: tuple[dict[str, Any], ...] = ()
    team_missions: tuple[dict[str, Any], ...] = ()
    research_summary: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class News:
    """One thing for the screen: an `event`, a `snapshot`, or a finished job (`ready`, `done`)."""

    kind: str
    value: Any = None
    job: str = ""
    remote: bool = False  # another device did it


@dataclass(frozen=True)
class Opened:
    """A session is on screen: its conversation so far and the messages sent in it."""

    scrollback: tuple[dict[str, Any], ...] = ()
    history: tuple[str, ...] = ()
    reconcile_required: bool = False
    scan_incomplete: bool = False


@dataclass(frozen=True)
class Stopped:
    """The operator stopped the job. These files had changed by then."""

    files: tuple[str, ...] = ()
    diff: str = ""


@dataclass(frozen=True)
class Failed:
    """The job raised. The console goes on."""

    message: str


class WorkspaceEngine:
    def __init__(self, factory: Callable[[], HorusRuntimeController]) -> None:
        self._factory = factory
        self._pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="horus-engine")
        self._thread_id = 0
        self._stop = threading.Event()
        self._running: Future[Any] | None = None  # the job the engine thread is in
        self._polling = False
        self._last_snapshot = 0.0
        self._thoth: tuple[tuple[str, str], tuple[int, int] | None] | None = None
        self._workforce_cache: tuple[float, tuple[dict[str, Any], ...], tuple[dict[str, Any], ...], dict[str, Any]] | None = None
        self._jobs = 0
        self._closing = False
        self._jobs_lock = threading.Lock()
        self.controller: HorusRuntimeController | None = None
        self.news: queue.SimpleQueue[News] = queue.SimpleQueue()

    # The screen's side

    @property
    def busy(self) -> bool:
        return self._jobs > 0

    def start(self) -> Future[Any]:
        return self._pool.submit(self._open)

    def submit(self, job: str, work: Callable[[HorusRuntimeController], Any]) -> Future[Any]:
        """Run `work(controller)`; its result arrives as `News("done", result, job)`."""
        ticket: Future[Any] = Future()
        with self._jobs_lock:
            self._jobs += 1
        self._pool.submit(self._run, ticket, job, work)
        return ticket

    def stop(self, ticket: Future[Any] | None) -> None:
        """End that job if it is the one running now. Safe from any thread, and safe to repeat."""
        with self._jobs_lock:
            if ticket is None or ticket is not self._running:
                return
            self._stop.set()
        if self.controller is not None:
            self.controller.stop_running_work()

    def poll(self) -> None:
        """Look for what other devices did in this session, when nothing else is running."""
        if not self.busy and self.controller is not None:
            self._pool.submit(self._poll)

    def close(self, timeout_s: float = 15.0) -> dict[str, Any]:
        """Stop the running job, then close the controller on the thread that opened it. Returns what
        the session ended as, or {} if it did not end in time."""
        self._closing = True
        last = self._pool.submit(self._close)
        end = time.monotonic() + timeout_s
        while not last.done() and time.monotonic() < end:
            self.stop(self._running)
            time.sleep(0.05)
        self._pool.shutdown(wait=last.done(), cancel_futures=True)
        return last.result() if last.done() else {}

    # The engine thread's side

    def _open(self) -> None:
        self._thread_id = threading.get_ident()
        try:
            self.controller = self._factory()
        except BaseException as exc:  # noqa: BLE001 - the screen closes and the caller raises it again
            self.news.put(News("failed", exc))
            return
        self.controller.listener = self._heard
        self.news.put(News("ready", self._opened(self.controller)))
        self._send_snapshot(force=True)

    @staticmethod
    def _opened(c: HorusRuntimeController) -> Opened:
        return Opened(tuple(c.state.scrollback), tuple(c.prompt_history()),
                      c.state.reconcile_required and not c.chat_only, c.state.scan_incomplete)

    def _run(self, ticket: Future[Any], job: str, work: Callable[[HorusRuntimeController], Any]) -> None:
        controller = self.controller
        result: Any = None
        with self._jobs_lock:
            self._stop.clear()
            self._running = ticket
        session = controller.state.session_id if controller is not None else ""
        try:
            if controller is None or self._closing:
                result = Failed("HORUS has no open session.")
            else:
                result = work(controller)
        except KeyboardInterrupt:
            result = Stopped()
        except Exception as exc:  # noqa: BLE001 - one failed request must not end the console
            result = Failed(f"{type(exc).__name__}: {exc}")
        with self._jobs_lock:
            self._running = None
            self._jobs -= 1
            stopped = self._stop.is_set()
        if controller is not None:
            if stopped or isinstance(result, Stopped):
                controller.cancel_active()
                if isinstance(result, dict):  # it ended by itself just then: what it changed is still there to decide on
                    result = Stopped(tuple(result.get("changed_files") or ()), str(result.get("diff") or ""))
                elif not isinstance(result, Stopped):
                    result = Stopped()
            if controller.state.session_id != session:
                self.news.put(News("ready", self._opened(controller)))
        self._workforce_cache = None
        self._send_snapshot(force=True)
        self.news.put(News("done", result, job=job))
        ticket.set_result(result)

    def _poll(self) -> None:
        if self.controller is None:
            return
        self._polling = True
        try:
            self.controller.journal.poll()
        except OSError:
            pass
        finally:
            self._polling = False

    def _close(self) -> dict[str, Any]:
        c, self.controller = self.controller, None
        if c is None:
            return {}
        c.listener = None
        ended = {
            "session_id": c.state.session_id,
            "repo": str(c.repo),
            "model": c.model,
            "engine_id": c.engine_id,
            "acceptance_state": c.state.acceptance_state.value,
            "checkpoints": c.checkpointer.count,
        }
        c.close()
        return ended

    def _heard(self, ev: ProtocolEvent) -> None:
        self.news.put(News("event", ev, remote=self._polling))
        if ev.event_type in _WORTH_A_SNAPSHOT:
            self._send_snapshot()

    def _send_snapshot(self, *, force: bool = False) -> None:
        # An engine's output arrives on other threads, which must not touch the database.
        if self.controller is None or threading.get_ident() != self._thread_id:
            return
        now = time.monotonic()
        if force or now - self._last_snapshot >= SNAPSHOT_EVERY_S:
            self._last_snapshot = now
            self.news.put(News("snapshot", self._snapshot(self.controller)))

    def _snapshot(self, c: HorusRuntimeController) -> Snapshot:
        from horus.link import devices

        st = c.state
        rows = c.conn.execute(
            "SELECT receipt_id, outcome_class, passed_tests, collected_tests, created_at FROM verification_receipts "
            "ORDER BY created_at DESC LIMIT 5"
        ).fetchall()
        prop_armed: tuple[str, int, str] | None = None
        try:
            ch = c.proposals.gate.current
            if ch is not None:
                prop_armed = (str(ch.pid), int(ch.revision), str(ch.digest)[:12])
        except Exception:  # noqa: BLE001
            prop_armed = None
        roster_tup, missions_tup, res_sum = self._cached_workforce_and_research(c)
        return Snapshot(
            session_id=st.session_id,
            repo=str(c.repo),
            branch=st.repo_branch,
            chat_only=c.chat_only,
            model=c.model,
            engine_id=c.engine_id,
            policy=c.policy,
            interaction=c.interaction,
            acceptance=st.acceptance_state.value,
            waiting=len(st.pending_authorizations),
            procedure=st.procedure_state,
            ctx_used=c.context_tokens(),
            ctx_window=int(c.num_ctx or 0),
            reconcile_required=st.reconcile_required and not c.chat_only,  # without a project nothing is scanned
            checkpoints=c.checkpointer.count,
            thoth=self._qualifications(c),
            can_verify=not c.chat_only and (not c.use_os_sandbox or bool(probe_bwrap_sandbox().get("available"))),
            link_on=c._link is not None,
            phones=len(devices()),
            telemetry=dict(st.telemetry),
            receipt=str(st.evidence_receipts[-1]["receipt_id"]) if st.evidence_receipts and
            st.acceptance_state.value == "VERIFIED_SUCCESS" else "",
            receipts=tuple(dict(r) for r in rows),
            details_expanded=st.details_expanded,
            proposal_armed=prop_armed,
            persistent_roster=roster_tup,
            team_missions=missions_tup,
            research_summary=res_sum,
        )

    def _cached_workforce_and_research(
        self, c: HorusRuntimeController
    ) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...], dict[str, Any]]:
        now = time.monotonic()
        if self._workforce_cache is not None and (now - self._workforce_cache[0]) < 30.0:
            return self._workforce_cache[1], self._workforce_cache[2], self._workforce_cache[3]
        from horus.research import experiments as res_exp
        from horus.research.toolchain import discover as discover_dnalang
        from horus.workforce.service import ensure_persistent_workforce_roster, list_persistent_team_missions

        roster = tuple(ensure_persistent_workforce_roster(c.conn, default_model=c.model))
        missions = tuple(list_persistent_team_missions(c.conn, limit=8))
        tc = discover_dnalang()
        exps = res_exp.list_experiments()[:5]
        res_sum = {
            "available": tc.available,
            "version": tc.dnalang_version or "",
            "experiments_count": len(exps),
            "recent": [
                {"id": str(e.get("experiment_id") or ""), "circuit": str(e.get("circuit_name") or ""), "status": str(e.get("status") or "")}
                for e in exps
            ],
        }
        self._workforce_cache = (now, roster, missions, res_sum)
        return roster, missions, res_sum

    def _qualifications(self, c: HorusRuntimeController) -> tuple[int, int] | None:
        from horus.thoth.competencies import inspect_pairing_qualifications

        pair = (c.engine_id, c.model)
        if self._thoth is None or self._thoth[0] != pair:
            found = inspect_pairing_qualifications(c.conn, engine_id=c.engine_id, model=c.model)["competencies"]
            passed = sum(1 for v in found.values() if v["status"] == "QUALIFIED")
            self._thoth = (pair, (passed, len(found)) if found else None)
        return self._thoth[1]


# Jobs


def ask(text: str) -> Callable[[HorusRuntimeController], dict[str, Any]]:
    """One message to HORUS, streamed as events. Adds what it changed in the files."""

    def work(c: HorusRuntimeController) -> dict[str, Any] | Stopped:
        before = c.checkpointer.count
        try:
            res = dict(c.run_conversational_objective(text, on_delta=lambda _delta: None))
        except KeyboardInterrupt:
            files, diff = c.checkpointer.diff_since_last() if c.checkpointer.count > before else ([], "")
            return Stopped(tuple(files), diff)
        if c.checkpointer.count > before:  # only a turn that may write makes a checkpoint first
            res["changed_files"], res["diff"] = c.checkpointer.diff_since_last()
        return res

    return work


def answer_request(aid: str, *, approve: bool) -> Callable[[HorusRuntimeController], Any]:
    from horus.tui.commands.registry import decide_authorization

    return lambda c: decide_authorization(c, aid, "approve_once" if approve else "deny", by_key=True)


def catalogue(c: HorusRuntimeController) -> dict[str, list[str]]:
    """What the command palette can switch to: installed models, available engines, known projects."""
    from horus.tui.commands.registry import command_arguments, known_projects

    found: dict[str, list[str]] = {}
    for name in ("/model", "/engine"):
        try:
            found[name] = command_arguments(name, c)
        except Exception:  # noqa: BLE001 - Ollama is off: the palette still offers the rest
            found[name] = []
    found["/repo"] = [p for p in known_projects(c) if Path(p) != c.repo]
    return found
