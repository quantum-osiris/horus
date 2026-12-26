# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Deterministic projection of authoritative backend events into TUI presentation state."""

from __future__ import annotations

import collections
from dataclasses import dataclass, field
from typing import Any

from horus.protocol.events import AcceptanceState, ProtocolEvent
from horus.tui.rendering.ansi import sanitize_terminal_output


@dataclass
class ToolCardState:
    call_id: str
    tool_name: str
    target: str
    status: str  # "PROPOSED" | "EXECUTING" | "OK" | "DENIED" | "ERROR"
    authorization_state: str
    duration_ms: int = 0
    summary: str = ""
    sanitized_args: str = ""
    sanitized_output: str = ""
    diff_preview: str = ""
    receipt_id: str | None = None
    expanded: bool = False


@dataclass
class TuiState:
    session_id: str = ""
    mode: str = "inline"  # "inline" | "dashboard" | "compact" | "headless"
    active_tab: str = "Console"  # "Console" | "Workforce" | "System" | "Evidence"
    repo_path: str = ""
    repo_branch: str = ""
    baseline_tree_sha256: str = ""
    reconcile_required: bool = False
    scan_incomplete: bool = False
    last_configuration: dict[str, Any] | None = None  # what the session last ran under (HORUS-CFG-006)
    substrate: str = "Node Beta · WSL2"
    provider: str = "ollama"
    model: str = "qwen25c-7b-16k:latest"
    model_digest: str = ""
    engine_id: str = "native_horus"
    policy: str = "single"
    num_ctx: int = 16384
    prompt_tokens_used: int = 0
    completion_tokens_used: int = 0
    procedure_state: str = "IDLE"
    acceptance_state: AcceptanceState = AcceptanceState.PROPOSED
    active_worker: str = "IDLE"
    details_expanded: bool = False
    paused: bool = False
    scroll_offset: int = 0  # dashboard lines scrolled back from the newest
    max_scrollback: int = 400
    scrollback: collections.deque[dict[str, Any]] = field(
        default_factory=lambda: collections.deque(maxlen=400)
    )
    streaming_buffer: str = ""
    tool_cards: list[ToolCardState] = field(default_factory=list)
    pending_authorizations: dict[str, dict[str, Any]] = field(default_factory=dict)
    tasks: list[dict[str, Any]] = field(default_factory=list)
    work_orders: list[dict[str, Any]] = field(default_factory=list)
    evidence_receipts: list[dict[str, Any]] = field(default_factory=list)
    team_plan: dict[str, Any] | None = None
    team_parts: dict[str, dict[str, Any]] = field(default_factory=dict)
    team_review: dict[str, Any] | None = None
    checkpoints_count: int = 0
    telemetry: dict[str, Any] = field(default_factory=dict)
    last_seq: int = 0

    def append_scrollback(self, role: str, text: str, **meta: Any) -> None:
        clean = sanitize_terminal_output(text, allow_sgr=False, redact=True)
        self.scrollback.append({"role": role, "text": clean, **meta})


def reduce_event(state: TuiState, ev: ProtocolEvent) -> TuiState:
    """Pure deterministic state reducer: model completion NEVER sets `VERIFIED_SUCCESS`."""
    if ev.seq <= state.last_seq and ev.durable:
        return state
    state.last_seq = max(state.last_seq, ev.seq)
    p = ev.payload
    et = ev.event_type

    if et in ("session.started", "session.resumed"):
        state.session_id = ev.session_id
        state.repo_path = str(p.get("repo_path") or state.repo_path)
        state.repo_branch = str(p.get("repo_branch") or state.repo_branch)
        state.baseline_tree_sha256 = str(p.get("baseline_tree_sha256") or state.baseline_tree_sha256)
        state.model = str(p.get("model") or state.model)
        state.model_digest = str(p.get("model_digest") or state.model_digest)
        state.engine_id = str(p.get("engine_id") or state.engine_id)
        state.policy = str(p.get("policy") or state.policy)
        state.provider = str(p.get("provider") or state.provider)
        state.substrate = str(p.get("substrate") or state.substrate)
    elif et == "request.effects":
        state.append_scrollback("system", str(p.get("message") or ""))
    elif et == "session.configuration":
        state.last_configuration = p.get("resumed_with") or p.get("started_with") or state.last_configuration
    elif et == "session.configuration_changed":
        state.append_scrollback("system", str(p.get("message") or "Settings changed since this session started."))
    elif et == "session.reconcile_required":
        state.reconcile_required = True
        state.scan_incomplete = str(p.get("observed_sha") or "") == "incomplete"
        state.acceptance_state = AcceptanceState.BLOCKED
        if state.scan_incomplete:
            msg = "Workspace scan incomplete (scan limits exceeded). Resolve oversized files, run `/checkpoint`, or prefix read-only queries with `?`."
        else:
            msg = f"Repository baseline changed ({p.get('expected_sha', '')[:10]} -> {p.get('observed_sha', '')[:10]}). Reconciliation required before mutating source."
        state.append_scrollback("system", msg)
    elif et == "checkpoint.created" and p.get("tree_sha256"):
        # An operator `/checkpoint` accepts the workspace as it is. Replaying the journal must not
        # resurrect an earlier `session.reconcile_required` once it has been accepted.
        state.baseline_tree_sha256 = str(p["tree_sha256"])
        state.scan_incomplete = False
        if state.reconcile_required:
            state.reconcile_required = False
            state.acceptance_state = AcceptanceState.PROPOSED
    elif et == "message.submitted":
        state.append_scrollback("operator", str(p.get("text") or ""))
    elif et == "stream.delta":
        delta = sanitize_terminal_output(str(p.get("delta") or ""), allow_sgr=False, redact=True)
        state.streaming_buffer += delta
        state.acceptance_state = AcceptanceState.EXECUTING
    elif et == "stream.completed":
        # Untrusted model response completion NEVER promotes acceptance_state to VERIFIED_SUCCESS!
        text = sanitize_terminal_output(str(p.get("content") or state.streaming_buffer), allow_sgr=False, redact=True)
        state.streaming_buffer = ""
        state.prompt_tokens_used += int(p.get("prompt_tokens") or 0)
        state.completion_tokens_used += int(p.get("completion_tokens") or 0)
        if text.strip():
            state.append_scrollback("assistant", text, untrusted_proposal=True)
        if state.acceptance_state == AcceptanceState.EXECUTING:
            state.acceptance_state = AcceptanceState.PROPOSED
    elif et == "tool.proposed":
        cid = str(p.get("call_id") or ev.correlation_id)
        card = ToolCardState(
            call_id=cid,
            tool_name=sanitize_terminal_output(str(p.get("tool_name") or "tool")),
            target=sanitize_terminal_output(str(p.get("target") or "")),
            status="PROPOSED",
            authorization_state=str(p.get("authorization_state") or "REQUIRED"),
            sanitized_args=sanitize_terminal_output(str(p.get("args_preview") or "")),
            expanded=state.details_expanded,
        )
        state.tool_cards.append(card)
    elif et == "tool.executing":
        cid = str(p.get("call_id") or ev.correlation_id)
        state.acceptance_state = AcceptanceState.EXECUTING
        for card in reversed(state.tool_cards):
            if card.call_id == cid:
                card.status = "EXECUTING"
                card.authorization_state = str(p.get("authorization_state") or "AUTHORIZED")
                break
    elif et == "tool.completed":
        cid = str(p.get("call_id") or ev.correlation_id)
        ok = bool(p.get("ok", True))
        denied = bool(p.get("denied", False))
        summary = sanitize_terminal_output(str(p.get("summary") or ""))
        out_full = sanitize_terminal_output(str(p.get("output") or ""))
        matched = False
        for card in reversed(state.tool_cards):
            if card.call_id == cid:
                card.status = "DENIED" if denied else ("OK" if ok else "ERROR")
                if denied:
                    card.authorization_state = "DENIED"
                card.duration_ms = int(p.get("duration_ms") or 0)
                card.summary = summary[:200]
                card.sanitized_output = out_full[:4000]
                card.diff_preview = sanitize_terminal_output(str(p.get("diff") or ""))
                card.receipt_id = ev.evidence_id
                matched = True
                break
        if not matched:
            state.tool_cards.append(
                ToolCardState(
                    call_id=cid,
                    tool_name=sanitize_terminal_output(str(p.get("tool_name") or "tool")),
                    target=sanitize_terminal_output(str(p.get("target") or "")),
                    status="DENIED" if denied else ("OK" if ok else "ERROR"),
                    authorization_state="DENIED" if denied else ("AUTHORIZED" if ok else "FAILED"),
                    duration_ms=int(p.get("duration_ms") or 0),
                    summary=summary[:200],
                    sanitized_output=out_full[:4000],
                    diff_preview=sanitize_terminal_output(str(p.get("diff") or "")),
                    receipt_id=ev.evidence_id,
                    expanded=state.details_expanded,
                )
            )
        if ev.producer == "horus.shell" and state.acceptance_state == AcceptanceState.EXECUTING:
            # The operator's own `!command` has ended, and no turn follows that would end the state.
            state.acceptance_state = AcceptanceState.PROPOSED
    elif et == "auth.requested":
        aid = str(ev.authorization_id or p.get("authorization_id") or "")
        if aid:
            state.pending_authorizations[aid] = dict(p)
            state.acceptance_state = AcceptanceState.BLOCKED
    elif et == "auth.decided":
        aid = str(ev.authorization_id or p.get("authorization_id") or "")
        state.pending_authorizations.pop(aid, None)
        decision = str(p.get("decision") or "")
        if decision.startswith("approve"):
            state.acceptance_state = AcceptanceState.AUTHORIZED
        else:
            state.acceptance_state = AcceptanceState.BLOCKED
    elif et == "procedure.transition":
        to_st = str(p.get("to_state") or state.procedure_state)
        state.procedure_state = to_st
        if to_st == "INDEPENDENT_VERIFICATION":
            state.acceptance_state = AcceptanceState.VERIFYING
        elif to_st == "BLOCKED":
            state.acceptance_state = AcceptanceState.BLOCKED
        elif to_st == "FAILED":
            state.acceptance_state = AcceptanceState.FAILED
        elif to_st == "CANCELLED":
            state.acceptance_state = AcceptanceState.CANCELLED
        elif to_st in {"IMPLEMENTATION", "STATIC_ANALYSIS", "REGRESSION_TESTING"}:
            state.acceptance_state = AcceptanceState.EXECUTING
    elif et == "worker.assigned":
        state.active_worker = f"{p.get('engine_id', state.engine_id)}:{p.get('model', state.model)}"
        if p.get("policy"):
            state.policy = str(p["policy"])
    elif et == "team.planned":
        state.policy = "team"
        state.team_plan = dict(p)
        state.team_parts = {
            str(part["id"]): dict(part)
            for part in (p.get("parts") or [])
            if isinstance(part, dict) and part.get("id")
        }
        state.team_review = None
    elif et == "team.part.updated":
        pid = str(p.get("part_id") or p.get("id") or "")
        if pid:
            cur = dict(state.team_parts.get(pid) or {"id": pid})
            cur.update(p)
            state.team_parts[pid] = cur
            if p.get("engine"):
                state.active_worker = f"team:{pid}->{p['engine']}"
    elif et == "team.review.completed":
        state.team_review = dict(p)
    elif et == "task.updated":
        tid = str(ev.task_id or p.get("task_id") or "")
        updated = False
        for idx, t in enumerate(state.tasks):
            if t.get("task_id") == tid:
                state.tasks[idx] = {**t, **p}
                updated = True
                break
        if not updated and tid:
            state.tasks.append({"task_id": tid, **p})
    elif et == "verification.completed":
        # ONLY authoritative independent verification receipt + QCA verdict can set VERIFIED_SUCCESS!
        qca_verdict = str(p.get("qca_verdict") or "")
        det_ok = bool(p.get("deterministic_all_passed", False))
        receipt_id = str(ev.evidence_id or p.get("verification_receipt_id") or "")
        outcome = str(p.get("outcome") or "")
        if outcome in {AcceptanceState.INTERNAL_CHECKS_PASSED.value, AcceptanceState.INDEPENDENT_VERIFICATION_PENDING.value}:
            state.acceptance_state = AcceptanceState(outcome)
        elif outcome == "VERIFIED_SUCCESS" and qca_verdict == "accepted" and det_ok and receipt_id:
            state.acceptance_state = AcceptanceState.VERIFIED_SUCCESS
            state.evidence_receipts.append(
                {
                    "receipt_id": receipt_id,
                    "qca_verdict": qca_verdict,
                    "task_id": ev.task_id,
                    "timestamp": ev.timestamp,
                }
            )
        else:
            state.acceptance_state = AcceptanceState.FAILED
            if p.get("work_order"):
                state.work_orders.append(dict(p["work_order"]))
    elif et == "checkpoint.created":
        state.checkpoints_count = int(p.get("count") or (state.checkpoints_count + 1))
    elif et == "telemetry.snapshot":
        state.telemetry = dict(p)
    elif et == "execution.cancelled":
        state.streaming_buffer = ""
        state.acceptance_state = AcceptanceState.CANCELLED
    elif et == "error.structured":
        code = str(p.get("code") or "ERROR")
        if code == "UNAVAILABLE":
            state.acceptance_state = AcceptanceState.UNAVAILABLE
        else:
            state.acceptance_state = AcceptanceState.FAILED
        state.append_scrollback("error", f"[{code}] {p.get('message', '')}")
    return state
