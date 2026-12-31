# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Versioned bidirectional event contract (`horus.protocol.v1`), bounded queues, and crash-safe replay."""

from __future__ import annotations

import collections
import hashlib
import json
import os
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from horus.assimilated.vibe_io import ensure_private_dir
from horus.db import utc_now_iso

try:
    import fcntl
except ImportError:  # native Windows; HORUS runs under WSL there
    fcntl = None  # type: ignore[assignment]

PROTOCOL_SCHEMA_VERSION = "horus.protocol.v1"


class AcceptanceState(StrEnum):
    """Canonical S10.1 engineering execution & independent verification states."""

    PROPOSED = "PROPOSED"
    IMPLEMENTING = "IMPLEMENTING"
    CANDIDATE_READY = "CANDIDATE_READY"
    INTERNAL_CHECKS_PASSED = "INTERNAL_CHECKS_PASSED"
    INDEPENDENT_VERIFICATION_PENDING = "INDEPENDENT_VERIFICATION_PENDING"
    AUTHORIZED = "AUTHORIZED"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    VERIFIED_SUCCESS = "VERIFIED_SUCCESS"
    REJECTED = "REJECTED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    EXECUTION_TIMEOUT = "EXECUTION_TIMEOUT"
    ENVIRONMENT_FAILURE = "ENVIRONMENT_FAILURE"
    CANCELLED = "CANCELLED"
    UNAVAILABLE = "UNAVAILABLE"


TRANSIENT_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "stream.delta",
        "reasoning.delta",
        "worker.progress",
        "telemetry.snapshot",
        "ui.redraw",
    }
)

VALID_EVENT_TYPES: frozenset[str] = frozenset(
    {
        "session.started",
        "session.resumed",
        "session.reconcile_required",
        "session.configuration",  # what the session started (or resumed) under: HORUS-CFG-006
        "session.configuration_changed",
    "request.effects",  # settings differ from the session's start; says what it keeps
        "session.closed",
        "proposal.revision",  # a paste proposal revision was stored (id, revision, digest, status, model)
        "proposal.approval",  # an Approve-once gesture was granted or refused, with the executed count
        "message.submitted",
        "stream.delta",
        "reasoning.delta",  # the model's thinking, shown live and never written to the journal
        "stream.completed",
        "tool.proposed",
        "tool.executing",
        "tool.completed",
        "auth.requested",
        "auth.decided",
        "procedure.transition",
        "worker.assigned",
        "worker.progress",  # what a running engine is doing now, shown live and never written to the journal
        "team.planning",
        "team.planned",
        "team.part.updated",
        "team.tool.updated",
        "team.review.completed",
        "task.updated",
        "source.mutated",
        "verification.completed",
        "telemetry.snapshot",
        "checkpoint.created",
        "checkpoint.restored",
        "command.executed",
        "execution.cancelled",
        "error.structured",
    }
)


@dataclass(frozen=True)
class ProtocolEvent:
    """Authoritative backend-to-frontend protocol event."""

    schema_version: str
    event_id: str
    session_id: str
    seq: int
    timestamp: str
    producer: str
    event_type: str
    correlation_id: str
    durable: bool
    payload: dict[str, Any] = field(default_factory=dict)
    task_id: str | None = None
    worker_id: str | None = None
    execution_node: str | None = None
    authorization_id: str | None = None
    evidence_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_jsonl(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_dict(cls, raw: Mapping[str, Any]) -> ProtocolEvent:
        ver = str(raw.get("schema_version") or "")
        if ver != PROTOCOL_SCHEMA_VERSION:
            raise ValueError(f"Unsupported protocol schema_version {ver!r}; expected {PROTOCOL_SCHEMA_VERSION!r}")
        ev_type = str(raw.get("event_type") or "")
        if ev_type not in VALID_EVENT_TYPES:
            raise ValueError(f"Unknown protocol event_type {ev_type!r}")
        return cls(
            schema_version=ver,
            event_id=str(raw["event_id"]),
            session_id=str(raw["session_id"]),
            seq=int(raw["seq"]),
            timestamp=str(raw["timestamp"]),
            producer=str(raw["producer"]),
            event_type=ev_type,
            correlation_id=str(raw.get("correlation_id") or ""),
            durable=bool(raw.get("durable", ev_type not in TRANSIENT_EVENT_TYPES)),
            payload=dict(raw.get("payload") or {}),
            task_id=str(raw["task_id"]) if raw.get("task_id") is not None else None,
            worker_id=str(raw["worker_id"]) if raw.get("worker_id") is not None else None,
            execution_node=str(raw["execution_node"]) if raw.get("execution_node") is not None else None,
            authorization_id=str(raw["authorization_id"]) if raw.get("authorization_id") is not None else None,
            evidence_id=str(raw["evidence_id"]) if raw.get("evidence_id") is not None else None,
        )


@dataclass(frozen=True)
class FrontendIntent:
    """Structured frontend-to-backend operator request."""

    schema_version: str
    intent_id: str
    session_id: str
    intent_type: str  # "objective" | "slash_command" | "shell_command" | "auth_decision" | "cancel"
    raw_input: str
    transport_provenance: str = "typed"  # "typed" | "bracketed_paste" | "headless"
    arguments: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=utc_now_iso)


class BoundedEventStream:
    """Thread-safe bounded event queue with streaming backpressure coalescing, deduplication & out-of-order buffering."""

    def __init__(self, *, max_queue_size: int = 512, max_reorder_window: int = 32) -> None:
        if max_queue_size < 8:
            raise ValueError("max_queue_size must be >= 8")
        self.max_queue_size = int(max_queue_size)
        self.max_reorder_window = int(max_reorder_window)
        self._lock = threading.Condition()
        self._queue: collections.deque[ProtocolEvent] = collections.deque()
        self._seen_ids: collections.OrderedDict[str, None] = collections.OrderedDict()
        self._reorder_buf: dict[int, ProtocolEvent] = {}
        self._next_expected_seq: int = 1
        self.coalesced_deltas: int = 0
        self.dropped_transient: int = 0
        self.deduplicated_count: int = 0
        self.reordered_count: int = 0

    @property
    def next_expected_seq(self) -> int:
        return self._next_expected_seq

    def reset_sequence(self, next_seq: int = 1) -> None:
        with self._lock:
            self._next_expected_seq = max(1, int(next_seq))
            self._reorder_buf.clear()

    def _remember_id(self, event_id: str) -> bool:
        if event_id in self._seen_ids:
            self.deduplicated_count += 1
            return False
        self._seen_ids[event_id] = None
        while len(self._seen_ids) > self.max_queue_size * 4:
            self._seen_ids.popitem(last=False)
        return True

    def _enqueue_ordered_locked(self, ev: ProtocolEvent) -> None:
        # Coalesce adjacent streaming deltas for the same correlation_id under backpressure
        if (
            ev.event_type == "stream.delta"
            and self._queue
            and self._queue[-1].event_type == "stream.delta"
            and self._queue[-1].correlation_id == ev.correlation_id
        ):
            prev = self._queue.pop()
            merged_text = str(prev.payload.get("delta") or "") + str(ev.payload.get("delta") or "")
            merged = ProtocolEvent(
                schema_version=ev.schema_version,
                event_id=ev.event_id,
                session_id=ev.session_id,
                seq=ev.seq,
                timestamp=ev.timestamp,
                producer=ev.producer,
                event_type="stream.delta",
                correlation_id=ev.correlation_id,
                durable=False,
                payload={**prev.payload, **ev.payload, "delta": merged_text, "coalesced": True},
                task_id=ev.task_id,
                worker_id=ev.worker_id,
                execution_node=ev.execution_node,
            )
            self._queue.append(merged)
            self.coalesced_deltas += 1
            return

        if len(self._queue) >= self.max_queue_size:
            if not ev.durable:
                self.dropped_transient += 1
                return
            # Evict oldest transient event first to preserve durable engineering evidence
            evicted = False
            for idx, item in enumerate(self._queue):
                if not item.durable:
                    del self._queue[idx]
                    self.dropped_transient += 1
                    evicted = True
                    break
            if not evicted:
                self._queue.popleft()
        self._queue.append(ev)

    def publish(self, ev: ProtocolEvent) -> bool:
        """Publish an event with duplicate rejection, sequence ordering, and backpressure coalescing."""
        with self._lock:
            if not self._remember_id(ev.event_id):
                return False
            if ev.seq < self._next_expected_seq:
                # Stale out-of-order sequence already passed; drop if transient, accept only if unseen durable
                if not ev.durable:
                    return False
                self._enqueue_ordered_locked(ev)
                self._lock.notify_all()
                return True
            if ev.seq > self._next_expected_seq:
                self.reordered_count += 1
                self._reorder_buf[ev.seq] = ev
                if len(self._reorder_buf) > self.max_reorder_window:
                    lowest = min(self._reorder_buf)
                    forced = self._reorder_buf.pop(lowest)
                    self._enqueue_ordered_locked(forced)
                    self._next_expected_seq = lowest + 1
            else:
                self._enqueue_ordered_locked(ev)
                self._next_expected_seq = ev.seq + 1

            while self._next_expected_seq in self._reorder_buf:
                nxt = self._reorder_buf.pop(self._next_expected_seq)
                self._enqueue_ordered_locked(nxt)
                self._next_expected_seq += 1

            self._lock.notify_all()
            return True

    def drain(self, max_items: int = 128) -> list[ProtocolEvent]:
        with self._lock:
            out: list[ProtocolEvent] = []
            while self._queue and len(out) < max_items:
                out.append(self._queue.popleft())
            return out

    def __len__(self) -> int:
        with self._lock:
            return len(self._queue)


class SessionEventJournal:
    """Crash-safe durable JSONL event persistence, replay, and workspace baseline reconciliation."""

    def __init__(
        self,
        journal_path: str | Path,
        *,
        session_id: str | None = None,
        stream: BoundedEventStream | None = None,
    ) -> None:
        self.path = Path(journal_path).expanduser().resolve()
        ensure_private_dir(self.path.parent)
        self.stream = stream or BoundedEventStream()
        self._lock = threading.Lock()
        self._subscribers: list[Callable[[ProtocolEvent], None]] = []
        self._read_to = self.path.stat().st_size if self.path.is_file() else 0
        existing = self.load_durable_events()
        if existing:
            self.session_id = existing[0].session_id
            self._seq = max(e.seq for e in existing)
            self.stream.reset_sequence(self._seq + 1)
        else:
            self.session_id = session_id or f"hsess_{uuid.uuid4().hex[:12]}"
            self._seq = 0

    def subscribe(self, fn: Callable[[ProtocolEvent], None]) -> None:
        self._subscribers.append(fn)

    def emit(
        self,
        event_type: str,
        *,
        producer: str,
        payload: dict[str, Any] | None = None,
        correlation_id: str = "",
        durable: bool | None = None,
        task_id: str | None = None,
        worker_id: str | None = None,
        execution_node: str | None = None,
        authorization_id: str | None = None,
        evidence_id: str | None = None,
    ) -> ProtocolEvent:
        if event_type not in VALID_EVENT_TYPES:
            raise ValueError(f"Unsupported event_type {event_type!r}")
        is_durable = (event_type not in TRANSIENT_EVENT_TYPES) if durable is None else bool(durable)
        # Several processes write one session's journal: the console and the server's workers. The file
        # lock makes each take the next number in turn.
        others: list[ProtocolEvent] = []
        with self._lock, self._locked_file(is_durable, others) as fd:
            self._seq += 1
            ev = ProtocolEvent(
                schema_version=PROTOCOL_SCHEMA_VERSION,
                event_id=f"hev_{uuid.uuid4().hex[:14]}",
                session_id=self.session_id,
                seq=self._seq,
                timestamp=utc_now_iso(),
                producer=producer,
                event_type=event_type,
                correlation_id=correlation_id or f"corr_{self._seq}",
                durable=is_durable,
                payload=dict(payload or {}),
                task_id=task_id,
                worker_id=worker_id,
                execution_node=execution_node,
                authorization_id=authorization_id,
                evidence_id=evidence_id,
            )
            if fd is not None:
                os.write(fd, (ev.to_jsonl() + "\n").encode("utf-8"))
                os.fsync(fd)
                self._read_to = os.fstat(fd).st_size
        self._deliver([*others, ev])
        return ev

    def _deliver(self, events: list[ProtocolEvent]) -> None:
        for ev in events:
            self.stream.publish(ev)
            for sub in list(self._subscribers):
                sub(ev)

    def poll(self) -> list[ProtocolEvent]:
        """Deliver and return the events that other processes wrote since the last look."""
        if not self.path.is_file() or self.path.stat().st_size == self._read_to:
            return []
        others: list[ProtocolEvent] = []
        with self._lock, self._locked_file(True, others):
            pass
        self._deliver(others)
        return others

    @contextmanager
    def _locked_file(self, durable: bool, others: list[ProtocolEvent]) -> Iterator[int | None]:
        """Hold the journal, and add to `others` what other processes wrote since the last look."""
        if not durable:
            yield None
            return
        fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT | os.O_APPEND, 0o600)
        try:
            if fcntl is not None:
                fcntl.flock(fd, fcntl.LOCK_EX)
            size = os.fstat(fd).st_size
            if size > self._read_to:
                new = os.pread(fd, size - self._read_to, self._read_to)
                if not new.endswith(b"\n"):
                    os.write(fd, b"\n")  # a killed writer left half a line; keep it apart from ours
                for line in new.splitlines():
                    try:
                        others.append(ProtocolEvent.from_dict(json.loads(line)))
                    except (KeyError, ValueError):
                        continue
                self._seq = max([self._seq, *(ev.seq for ev in others)])
                self._read_to = os.fstat(fd).st_size
            yield fd
        finally:
            os.close(fd)

    def load_durable_events(self, *, after_seq: int = 0) -> list[ProtocolEvent]:
        """Replay crash-safe durable events from disk, tolerating a truncated trailing crash line."""
        if not self.path.is_file():
            return []
        events: list[ProtocolEvent] = []
        seen: set[str] = set()
        raw_lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        for idx, ln in enumerate(raw_lines):
            stripped = ln.strip()
            if not stripped:
                continue
            try:
                obj = json.loads(stripped)
                if isinstance(obj, dict) and obj.get("event_type") not in VALID_EVENT_TYPES:
                    continue  # written by a newer HORUS: skip it rather than refuse the whole journal
                ev = ProtocolEvent.from_dict(obj)
            except json.JSONDecodeError:
                continue  # half a line from a killed writer, wherever later events left it
            except (KeyError, ValueError):
                if idx == len(raw_lines) - 1:
                    continue
                raise
            if ev.event_id in seen or ev.seq <= after_seq:
                continue
            seen.add(ev.event_id)
            events.append(ev)
        events.sort(key=lambda e: e.seq)
        return events

    def journal_sha256(self) -> str:
        if not self.path.is_file():
            return hashlib.sha256(b"").hexdigest()
        return hashlib.sha256(self.path.read_bytes()).hexdigest()
