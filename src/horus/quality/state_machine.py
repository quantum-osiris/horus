# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Deterministic Engineering Procedure Engine (Persistent Resumable State Machine).

Enforces the mandatory 10-stage engineering lifecycle:
  INTAKE -> REQUIREMENTS -> REPOSITORY_DISCOVERY -> BASELINE_REPRODUCTION ->
  LOCALIZATION -> IMPLEMENTATION -> STATIC_ANALYSIS -> REGRESSION_TESTING ->
  INDEPENDENT_VERIFICATION -> ACCEPTANCE

With bounded corrective transitions and explicit BLOCKED / FAILED / CANCELLED states.
Models and external coding engines NEVER control acceptance-state transitions: a worker's
completion claim is recorded strictly as an untrusted proposal, and every mandatory
transition requires machine-verifiable evidence checked by deterministic predicates.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping, Sequence

from horus.db import utc_now_iso


class ProcedureState(StrEnum):
    """Canonical S10 deterministic engineering lifecycle states."""

    INTAKE = "INTAKE"
    REQUIREMENTS = "REQUIREMENTS"
    REPOSITORY_DISCOVERY = "REPOSITORY_DISCOVERY"
    BASELINE_REPRODUCTION = "BASELINE_REPRODUCTION"
    LOCALIZATION = "LOCALIZATION"
    IMPLEMENTATION = "IMPLEMENTATION"
    STATIC_ANALYSIS = "STATIC_ANALYSIS"
    REGRESSION_TESTING = "REGRESSION_TESTING"
    INDEPENDENT_VERIFICATION = "INDEPENDENT_VERIFICATION"
    ACCEPTANCE = "ACCEPTANCE"
    BLOCKED = "BLOCKED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


MANDATORY_FORWARD_CHAIN: tuple[ProcedureState, ...] = (
    ProcedureState.INTAKE,
    ProcedureState.REQUIREMENTS,
    ProcedureState.REPOSITORY_DISCOVERY,
    ProcedureState.BASELINE_REPRODUCTION,
    ProcedureState.LOCALIZATION,
    ProcedureState.IMPLEMENTATION,
    ProcedureState.STATIC_ANALYSIS,
    ProcedureState.REGRESSION_TESTING,
    ProcedureState.INDEPENDENT_VERIFICATION,
    ProcedureState.ACCEPTANCE,
)

ALLOWED_FORWARD_EDGES: dict[ProcedureState, frozenset[ProcedureState]] = {
    ProcedureState.INTAKE: frozenset({ProcedureState.REQUIREMENTS}),
    ProcedureState.REQUIREMENTS: frozenset({ProcedureState.REPOSITORY_DISCOVERY}),
    ProcedureState.REPOSITORY_DISCOVERY: frozenset({ProcedureState.BASELINE_REPRODUCTION}),
    ProcedureState.BASELINE_REPRODUCTION: frozenset({ProcedureState.LOCALIZATION}),
    ProcedureState.LOCALIZATION: frozenset({ProcedureState.IMPLEMENTATION}),
    ProcedureState.IMPLEMENTATION: frozenset({ProcedureState.STATIC_ANALYSIS}),
    ProcedureState.STATIC_ANALYSIS: frozenset({ProcedureState.REGRESSION_TESTING}),
    ProcedureState.REGRESSION_TESTING: frozenset({ProcedureState.INDEPENDENT_VERIFICATION}),
    ProcedureState.INDEPENDENT_VERIFICATION: frozenset({ProcedureState.ACCEPTANCE}),
    ProcedureState.ACCEPTANCE: frozenset(),
    ProcedureState.BLOCKED: frozenset(
        {
            ProcedureState.REQUIREMENTS,
            ProcedureState.REPOSITORY_DISCOVERY,
            ProcedureState.LOCALIZATION,
            ProcedureState.IMPLEMENTATION,
            ProcedureState.CANCELLED,
        }
    ),
    ProcedureState.FAILED: frozenset(),
    ProcedureState.CANCELLED: frozenset(),
}

ALLOWED_CORRECTIVE_EDGES: dict[ProcedureState, frozenset[ProcedureState]] = {
    ProcedureState.IMPLEMENTATION: frozenset({ProcedureState.LOCALIZATION}),
    ProcedureState.STATIC_ANALYSIS: frozenset({ProcedureState.LOCALIZATION, ProcedureState.IMPLEMENTATION}),
    ProcedureState.REGRESSION_TESTING: frozenset(
        {ProcedureState.LOCALIZATION, ProcedureState.IMPLEMENTATION, ProcedureState.REGRESSION_TESTING}
    ),
    ProcedureState.INDEPENDENT_VERIFICATION: frozenset(
        {ProcedureState.LOCALIZATION, ProcedureState.IMPLEMENTATION, ProcedureState.REGRESSION_TESTING}
    ),
}

PROCEDURE_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS engineering_procedures (
    procedure_id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    workspace_path TEXT NOT NULL,
    objective TEXT NOT NULL,
    current_state TEXT NOT NULL,
    blocked_reason TEXT NOT NULL DEFAULT '',
    max_corrective_transitions INTEGER NOT NULL DEFAULT 6 CHECK (max_corrective_transitions >= 0),
    corrective_transitions_used INTEGER NOT NULL DEFAULT 0 CHECK (corrective_transitions_used >= 0),
    baseline_tree_sha256 TEXT NOT NULL DEFAULT '',
    latest_tree_sha256 TEXT NOT NULL DEFAULT '',
    untrusted_proposals_json TEXT NOT NULL DEFAULT '[]',
    context_json TEXT NOT NULL DEFAULT '{}',
    acceptance_receipt_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS engineering_procedure_transitions (
    transition_id TEXT PRIMARY KEY,
    procedure_id TEXT NOT NULL REFERENCES engineering_procedures(procedure_id),
    seq INTEGER NOT NULL CHECK (seq >= 1),
    from_state TEXT NOT NULL,
    to_state TEXT NOT NULL,
    transition_kind TEXT NOT NULL CHECK (transition_kind IN ('forward','corrective','block','unblock','fail','cancel')),
    actor TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    evidence_sha256 TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(procedure_id, seq)
);
"""


class ProcedureTransitionError(ValueError):
    """Raised when a proposed state transition violates transition rules, origin authority, or evidence gates."""


@dataclass(frozen=True)
class TransitionEvidence:
    """Machine-verifiable evidence bundle required for every deterministic state transition."""

    producer: str  # Must be a deterministic HORUS subsystem, NEVER "model" / "worker_claim"
    checks_passed: bool
    artifacts: dict[str, Any] = field(default_factory=dict)
    receipt_id: str | None = None
    notes: str = ""

    def canonical_sha256(self) -> str:
        payload = {
            "producer": self.producer,
            "checks_passed": self.checks_passed,
            "artifacts": self.artifacts,
            "receipt_id": self.receipt_id,
            "notes": self.notes,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()


_UNTRUSTED_PRODUCERS: frozenset[str] = frozenset(
    {"model", "llm", "worker", "worker_claim", "assistant_text", "external_engine_claim"}
)


def ensure_procedure_tables(conn: sqlite3.Connection) -> None:
    """Ensure SQLite persistence tables exist for resumable S10 procedures."""
    conn.executescript(PROCEDURE_SCHEMA_SQL)
    conn.commit()


def _validate_forward_evidence(target: ProcedureState, evidence: TransitionEvidence) -> tuple[bool, str]:
    """Enforce mandatory machine-verifiable evidence predicates for every forward transition."""
    if not evidence.checks_passed:
        return False, f"forward transition to {target.value} requires checks_passed=True"
    art = evidence.artifacts
    if target == ProcedureState.REQUIREMENTS:
        if not str(art.get("objective") or "").strip() or not str(art.get("workspace") or "").strip():
            return False, "INTAKE -> REQUIREMENTS requires non-empty objective and workspace path"
        return True, "ok"
    if target == ProcedureState.REPOSITORY_DISCOVERY:
        reqs = art.get("requirements")
        if not isinstance(reqs, list) or len(reqs) == 0:
            return False, "REQUIREMENTS -> REPOSITORY_DISCOVERY requires extracted non-empty requirements list"
        return True, "ok"
    if target == ProcedureState.BASELINE_REPRODUCTION:
        if int(art.get("file_count", -1)) < 0 or not str(art.get("baseline_tree_sha256") or "").strip():
            return False, "REPOSITORY_DISCOVERY -> BASELINE_REPRODUCTION requires indexed file_count and baseline_tree_sha256"
        return True, "ok"
    if target == ProcedureState.LOCALIZATION:
        if "baseline_returncode" not in art or "sandbox_mode" not in art:
            return False, "BASELINE_REPRODUCTION -> LOCALIZATION requires baseline_returncode and sandbox_mode"
        return True, "ok"
    if target == ProcedureState.IMPLEMENTATION:
        targets = art.get("target_files")
        expect_nc = bool(art.get("expect_no_change"))
        if not expect_nc and (not isinstance(targets, list) or len(targets) == 0):
            return False, "LOCALIZATION -> IMPLEMENTATION requires non-empty target_files (unless expect_no_change=True)"
        return True, "ok"
    if target == ProcedureState.STATIC_ANALYSIS:
        if "tree_sha256" not in art or "expect_no_change" not in art:
            return False, "IMPLEMENTATION -> STATIC_ANALYSIS requires tree_sha256 and expect_no_change flag"
        return True, "ok"
    if target == ProcedureState.REGRESSION_TESTING:
        if (
            not bool(art.get("syntax_clean"))
            or not bool(art.get("symbols_intact"))
            or not bool(art.get("scope_clean"))
            or not bool(art.get("protected_intact"))
        ):
            return (
                False,
                "STATIC_ANALYSIS -> REGRESSION_TESTING requires syntax_clean, symbols_intact, scope_clean, and protected_intact",
            )
        return True, "ok"
    if target == ProcedureState.INDEPENDENT_VERIFICATION:
        if not bool(art.get("pytest_passed")) or not bool(art.get("required_tests_ok")):
            return False, "REGRESSION_TESTING -> INDEPENDENT_VERIFICATION requires pytest_passed and required_tests_ok"
        return True, "ok"
    if target == ProcedureState.ACCEPTANCE:
        if (
            str(art.get("qca_verdict") or "") != "accepted"
            or not bool(art.get("deterministic_all_passed"))
            or not bool(art.get("protected_intact"))
            or not str(evidence.receipt_id or art.get("verification_receipt_id") or "").strip()
        ):
            return (
                False,
                "INDEPENDENT_VERIFICATION -> ACCEPTANCE requires qca_verdict=='accepted', deterministic_all_passed, protected_intact, and verification_receipt_id",
            )
        return True, "ok"
    return True, "ok"


@dataclass
class EngineeringProcedureRecord:
    procedure_id: str
    task_id: str
    workspace_path: str
    objective: str
    current_state: ProcedureState
    blocked_reason: str = ""
    max_corrective_transitions: int = 6
    corrective_transitions_used: int = 0
    baseline_tree_sha256: str = ""
    latest_tree_sha256: str = ""
    untrusted_proposals: list[dict[str, Any]] = field(default_factory=list)
    context: dict[str, Any] = field(default_factory=dict)
    acceptance_receipt_id: str | None = None
    transitions: list[dict[str, Any]] = field(default_factory=list)
    created_at: str = ""
    updated_at: str = ""


class EngineeringProcedureEngine:
    """Persistent, resumable deterministic engineering procedure controller."""

    def __init__(
        self,
        *,
        conn: sqlite3.Connection | None = None,
        journal_path: str | Path | None = None,
    ) -> None:
        self.conn = conn
        if self.conn is not None:
            ensure_procedure_tables(self.conn)
        self.journal_path = Path(journal_path).expanduser().resolve() if journal_path else None
        if self.journal_path is not None:
            self.journal_path.parent.mkdir(parents=True, exist_ok=True)
        self._mem_records: dict[str, EngineeringProcedureRecord] = {}

    def _append_journal(self, event: Mapping[str, Any]) -> None:
        if self.journal_path is None:
            return
        line = json.dumps(dict(event), sort_keys=True) + "\n"
        with self.journal_path.open("a", encoding="utf-8") as fh:
            fh.write(line)

    def create(
        self,
        *,
        task_id: str,
        workspace: str | Path,
        objective: str,
        max_corrective_transitions: int = 6,
        procedure_id: str | None = None,
        initial_context: dict[str, Any] | None = None,
    ) -> EngineeringProcedureRecord:
        pid = procedure_id or f"proc_{uuid.uuid4().hex[:14]}"
        ws = str(Path(workspace).expanduser().resolve())
        now = utc_now_iso()
        rec = EngineeringProcedureRecord(
            procedure_id=pid,
            task_id=str(task_id),
            workspace_path=ws,
            objective=str(objective),
            current_state=ProcedureState.INTAKE,
            max_corrective_transitions=max(0, int(max_corrective_transitions)),
            context=dict(initial_context or {}),
            created_at=now,
            updated_at=now,
        )
        self._mem_records[pid] = rec
        if self.conn is not None:
            self.conn.execute(
                """
                INSERT INTO engineering_procedures (
                    procedure_id, task_id, workspace_path, objective, current_state,
                    blocked_reason, max_corrective_transitions, corrective_transitions_used,
                    baseline_tree_sha256, latest_tree_sha256, untrusted_proposals_json,
                    context_json, acceptance_receipt_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, '', ?, 0, '', '', '[]', ?, NULL, ?, ?)
                """,
                (
                    pid,
                    rec.task_id,
                    ws,
                    rec.objective,
                    rec.current_state.value,
                    rec.max_corrective_transitions,
                    json.dumps(rec.context, sort_keys=True),
                    now,
                    now,
                ),
            )
            self.conn.commit()
        self._append_journal(
            {
                "schema_version": "horus.s10.procedure.v1",
                "event": "procedure_created",
                "procedure_id": pid,
                "task_id": rec.task_id,
                "workspace_path": ws,
                "state": rec.current_state.value,
                "ts": now,
            }
        )
        return rec

    def load(self, procedure_id: str) -> EngineeringProcedureRecord:
        """Load or resume an existing procedure record from SQLite or in-memory state."""
        if self.conn is not None:
            row = self.conn.execute(
                "SELECT * FROM engineering_procedures WHERE procedure_id = ?",
                (procedure_id,),
            ).fetchone()
            if row is not None:
                t_rows = self.conn.execute(
                    """
                    SELECT * FROM engineering_procedure_transitions
                    WHERE procedure_id = ?
                    ORDER BY seq ASC
                    """,
                    (procedure_id,),
                ).fetchall()
                rec = EngineeringProcedureRecord(
                    procedure_id=str(row["procedure_id"]),
                    task_id=str(row["task_id"]),
                    workspace_path=str(row["workspace_path"]),
                    objective=str(row["objective"]),
                    current_state=ProcedureState(str(row["current_state"])),
                    blocked_reason=str(row["blocked_reason"] or ""),
                    max_corrective_transitions=int(row["max_corrective_transitions"]),
                    corrective_transitions_used=int(row["corrective_transitions_used"]),
                    baseline_tree_sha256=str(row["baseline_tree_sha256"] or ""),
                    latest_tree_sha256=str(row["latest_tree_sha256"] or ""),
                    untrusted_proposals=json.loads(str(row["untrusted_proposals_json"] or "[]")),
                    context=json.loads(str(row["context_json"] or "{}")),
                    acceptance_receipt_id=str(row["acceptance_receipt_id"]) if row["acceptance_receipt_id"] else None,
                    transitions=[
                        {
                            "transition_id": str(tr["transition_id"]),
                            "seq": int(tr["seq"]),
                            "from_state": str(tr["from_state"]),
                            "to_state": str(tr["to_state"]),
                            "transition_kind": str(tr["transition_kind"]),
                            "actor": str(tr["actor"]),
                            "evidence": json.loads(str(tr["evidence_json"])),
                            "evidence_sha256": str(tr["evidence_sha256"]),
                            "created_at": str(tr["created_at"]),
                        }
                        for tr in t_rows
                    ],
                    created_at=str(row["created_at"]),
                    updated_at=str(row["updated_at"]),
                )
                self._mem_records[procedure_id] = rec
                return rec
        if procedure_id in self._mem_records:
            return self._mem_records[procedure_id]
        if self.journal_path is not None and self.journal_path.is_file():
            return self._replay_from_journal(procedure_id)
        raise KeyError(f"Unknown engineering procedure_id: {procedure_id!r}")

    def _replay_from_journal(self, procedure_id: str) -> EngineeringProcedureRecord:
        assert self.journal_path is not None
        rec: EngineeringProcedureRecord | None = None
        for ln in self.journal_path.read_text(encoding="utf-8").splitlines():
            if not ln.strip():
                continue
            ev = json.loads(ln)
            if ev.get("procedure_id") != procedure_id:
                continue
            kind = ev.get("event")
            if kind == "procedure_created":
                rec = EngineeringProcedureRecord(
                    procedure_id=procedure_id,
                    task_id=str(ev.get("task_id") or ""),
                    workspace_path=str(ev.get("workspace_path") or ""),
                    objective=str(ev.get("objective") or ""),
                    current_state=ProcedureState(str(ev["state"])),
                    created_at=str(ev.get("ts") or ""),
                    updated_at=str(ev.get("ts") or ""),
                )
            elif kind == "untrusted_proposal" and rec is not None:
                rec.untrusted_proposals.append(dict(ev.get("proposal") or {}))
            elif kind == "state_transition" and rec is not None:
                rec.current_state = ProcedureState(str(ev["to_state"]))
                rec.corrective_transitions_used = int(ev.get("corrective_transitions_used", rec.corrective_transitions_used))
                rec.blocked_reason = str(ev.get("blocked_reason") or "")
                rec.acceptance_receipt_id = ev.get("acceptance_receipt_id") or rec.acceptance_receipt_id
                rec.updated_at = str(ev.get("ts") or "")
                rec.transitions.append(dict(ev))
        if rec is None:
            raise KeyError(f"Procedure {procedure_id!r} not found in journal {self.journal_path}")
        self._mem_records[procedure_id] = rec
        return rec

    def record_untrusted_worker_proposal(
        self,
        procedure_id: str,
        *,
        worker_id: str,
        model: str,
        claimed_status: str,
        summary: str = "",
        changed_files: Sequence[str] = (),
    ) -> dict[str, Any]:
        """Record a worker's completion message strictly as an untrusted proposal WITHOUT advancing state."""
        rec = self.load(procedure_id)
        now = utc_now_iso()
        proposal = {
            "proposal_id": f"prop_{uuid.uuid4().hex[:10]}",
            "worker_id": str(worker_id),
            "model": str(model),
            "claimed_status": str(claimed_status),
            "trusted": False,
            "grants_acceptance": False,
            "state_at_proposal": rec.current_state.value,
            "changed_files": list(changed_files),
            "summary": str(summary)[:500],
            "recorded_at": now,
        }
        rec.untrusted_proposals.append(proposal)
        rec.updated_at = now
        if self.conn is not None:
            self.conn.execute(
                """
                UPDATE engineering_procedures
                SET untrusted_proposals_json = ?, updated_at = ?
                WHERE procedure_id = ?
                """,
                (json.dumps(rec.untrusted_proposals, sort_keys=True), now, procedure_id),
            )
            self.conn.commit()
        self._append_journal(
            {
                "schema_version": "horus.s10.procedure.v1",
                "event": "untrusted_proposal",
                "procedure_id": procedure_id,
                "proposal": proposal,
                "ts": now,
            }
        )
        return proposal

    def transition(
        self,
        procedure_id: str,
        to_state: ProcedureState | str,
        *,
        evidence: TransitionEvidence,
        context_updates: Mapping[str, Any] | None = None,
    ) -> EngineeringProcedureRecord:
        """Attempt a deterministic state transition backed by machine-verifiable `TransitionEvidence`."""
        rec = self.load(procedure_id)
        target = ProcedureState(str(to_state))
        src = rec.current_state

        producer_norm = str(evidence.producer or "").strip().lower()
        if not producer_norm or producer_norm in _UNTRUSTED_PRODUCERS:
            raise ProcedureTransitionError(
                f"Rejected transition {src.value} -> {target.value}: untrusted producer {evidence.producer!r} "
                "cannot control engineering procedure transitions"
            )

        if src in {ProcedureState.ACCEPTANCE, ProcedureState.FAILED, ProcedureState.CANCELLED}:
            raise ProcedureTransitionError(f"Cannot transition out of terminal state {src.value}")

        kind: str
        blocked_reason = ""
        if target == ProcedureState.BLOCKED:
            kind = "block"
            blocked_reason = str(evidence.notes or evidence.artifacts.get("reason") or "blocked_by_gate")
        elif target == ProcedureState.FAILED:
            kind = "fail"
        elif target == ProcedureState.CANCELLED:
            kind = "cancel"
        elif src == ProcedureState.BLOCKED:
            if target not in ALLOWED_FORWARD_EDGES[ProcedureState.BLOCKED]:
                raise ProcedureTransitionError(f"Illegal unblock target from BLOCKED: {target.value}")
            if not evidence.checks_passed:
                raise ProcedureTransitionError("Unblocking from BLOCKED requires checks_passed=True reconciliation evidence")
            kind = "unblock"
        elif target in ALLOWED_FORWARD_EDGES.get(src, frozenset()):
            ok, reason = _validate_forward_evidence(target, evidence)
            if not ok:
                raise ProcedureTransitionError(f"Evidence check failed for {src.value} -> {target.value}: {reason}")
            kind = "forward"
        elif target in ALLOWED_CORRECTIVE_EDGES.get(src, frozenset()):
            if rec.corrective_transitions_used >= rec.max_corrective_transitions:
                # Automatically route exhausted corrective budget to explicit BLOCKED state error
                raise ProcedureTransitionError(
                    f"Corrective transition budget exhausted ({rec.corrective_transitions_used}/{rec.max_corrective_transitions}) "
                    f"on {src.value} -> {target.value}; transition to BLOCKED or FAILED instead"
                )
            if not evidence.artifacts:
                raise ProcedureTransitionError(
                    f"Corrective transition {src.value} -> {target.value} requires diagnostic artifacts"
                )
            kind = "corrective"
        else:
            raise ProcedureTransitionError(f"Illegal engineering state transition: {src.value} -> {target.value}")

        now = utc_now_iso()
        if kind == "corrective":
            rec.corrective_transitions_used += 1
        rec.current_state = target
        rec.blocked_reason = blocked_reason if target == ProcedureState.BLOCKED else ""
        if context_updates:
            rec.context.update(dict(context_updates))
        if "baseline_tree_sha256" in evidence.artifacts:
            rec.baseline_tree_sha256 = str(evidence.artifacts["baseline_tree_sha256"])
        if "tree_sha256" in evidence.artifacts:
            rec.latest_tree_sha256 = str(evidence.artifacts["tree_sha256"])
        if target == ProcedureState.ACCEPTANCE:
            rec.acceptance_receipt_id = str(
                evidence.receipt_id or evidence.artifacts.get("verification_receipt_id") or ""
            )
        rec.updated_at = now

        seq = len(rec.transitions) + 1
        tid = f"tr_{uuid.uuid4().hex[:14]}"
        ev_dict = asdict(evidence)
        ev_sha = evidence.canonical_sha256()
        tr_entry = {
            "transition_id": tid,
            "seq": seq,
            "from_state": src.value,
            "to_state": target.value,
            "transition_kind": kind,
            "actor": evidence.producer,
            "evidence": ev_dict,
            "evidence_sha256": ev_sha,
            "created_at": now,
        }
        rec.transitions.append(tr_entry)

        if self.conn is not None:
            self.conn.execute(
                """
                UPDATE engineering_procedures
                SET current_state = ?,
                    blocked_reason = ?,
                    corrective_transitions_used = ?,
                    baseline_tree_sha256 = ?,
                    latest_tree_sha256 = ?,
                    context_json = ?,
                    acceptance_receipt_id = ?,
                    updated_at = ?
                WHERE procedure_id = ?
                """,
                (
                    rec.current_state.value,
                    rec.blocked_reason,
                    rec.corrective_transitions_used,
                    rec.baseline_tree_sha256,
                    rec.latest_tree_sha256,
                    json.dumps(rec.context, sort_keys=True),
                    rec.acceptance_receipt_id,
                    now,
                    procedure_id,
                ),
            )
            self.conn.execute(
                """
                INSERT INTO engineering_procedure_transitions (
                    transition_id, procedure_id, seq, from_state, to_state,
                    transition_kind, actor, evidence_json, evidence_sha256, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    tid,
                    procedure_id,
                    seq,
                    src.value,
                    target.value,
                    kind,
                    evidence.producer,
                    json.dumps(ev_dict, sort_keys=True),
                    ev_sha,
                    now,
                ),
            )
            self.conn.commit()

        self._append_journal(
            {
                "schema_version": "horus.s10.procedure.v1",
                "event": "state_transition",
                "procedure_id": procedure_id,
                **tr_entry,
                "corrective_transitions_used": rec.corrective_transitions_used,
                "blocked_reason": rec.blocked_reason,
                "acceptance_receipt_id": rec.acceptance_receipt_id,
                "ts": now,
            }
        )
        return rec
