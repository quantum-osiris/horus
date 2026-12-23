# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Headless Structured Execution (`horus run --json`) emitting `horus.protocol.v1` JSONL events."""

from __future__ import annotations

import json
import sys
from typing import Any, Callable, Sequence

from horus.protocol.events import PROTOCOL_SCHEMA_VERSION, ProtocolEvent
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController


def run_headless_json(
    controller: HorusRuntimeController,
    objective: str,
    *,
    procedure_mode: bool = False,
    acceptance_tests: Sequence[str] = (),
    request_id: str | None = None,
    emit_fn: Callable[[str], None] | None = None,
    resumes: str | None = None,
    accept_current_files: bool = False,
) -> int:
    """Execute a single command or engineering objective headlessly, streaming `horus.protocol.v1` JSONL."""
    controller.mode = "headless"
    controller.state.mode = "headless"
    out = emit_fn or (lambda line: print(line, flush=True))

    def _on_event(ev: ProtocolEvent) -> None:
        out(ev.to_jsonl())

    controller.journal.subscribe(_on_event)
    text = (objective or "").strip()
    if not text:
        err = {
            "schema_version": PROTOCOL_SCHEMA_VERSION,
            "event_type": "result.summary",
            "ok": False,
            "code": "INVALID_ARGS",
            "message": "Headless `horus run` requires a non-empty `--task` / objective.",
        }
        out(json.dumps(err, sort_keys=True))
        return 2

    if text.startswith("/"):
        prof = detect_render_profile(force_plain=True)
        res = execute_slash_command(text, controller, prof, transport_provenance="typed")
        summary = {
            "schema_version": PROTOCOL_SCHEMA_VERSION,
            "event_type": "result.summary",
            "session_id": controller.state.session_id,
            "command": res.command,
            "ok": res.ok,
            "code": res.code,
            "acceptance_state": controller.state.acceptance_state.value,
            "text": res.text,
            "data": res.data,
        }
        out(json.dumps(summary, sort_keys=True))
        return 0 if res.ok else 1

    if procedure_mode:
        work_res = controller.dispatch_procedure_work(
            objective, acceptance_tests=acceptance_tests, request_id=request_id, resumes=resumes,
            accept_current_files=accept_current_files,
        )
        ok = work_res.get("outcome") == "VERIFIED_SUCCESS"
        summary = {
            "schema_version": PROTOCOL_SCHEMA_VERSION,
            "event_type": "result.summary",
            "session_id": controller.state.session_id,
            "mode": "procedure",
            "policy": controller.policy,
            "engine_id": controller.engine_id,
            "ok": ok,
            "outcome": work_res.get("outcome"),
            "verification_note": work_res.get("verification_note"),
            "procedure_id": work_res.get("procedure_id"),
            "procedure_state": work_res.get("procedure_state"),
            "acceptance_state": controller.state.acceptance_state.value,
            "acceptance_receipt_id": work_res.get("acceptance_receipt_id"),
            "changed_files": work_res.get("changed_files", []),
            "wall_s": work_res.get("wall_s"),
            **{
                k: work_res[k]
                for k in ("mission_id", "assignment_id", "request_sha256", "duplicate", "code", "error", "team_plan_digest", "team_parts", "team_review")
                if k in work_res
            },
        }
        out(json.dumps(summary, sort_keys=True))
        return 0 if ok else 1

    # Asking for deltas is what makes the model stream; the journal subscriber prints them.
    conv_res = controller.run_conversational_objective(
        objective, on_delta=lambda _d: None, request_id=request_id, resumes=resumes,
        accept_current_files=accept_current_files,
    )
    ok = bool(conv_res.get("ok"))
    summary = {
        "schema_version": PROTOCOL_SCHEMA_VERSION,
        "event_type": "result.summary",
        "session_id": controller.state.session_id,
        "mode": "conversational",
        "policy": controller.policy,
        "engine_id": controller.engine_id,
        "ok": ok,
        "code": conv_res.get("code", "OK" if ok else "ERROR"),
        "acceptance_state": controller.state.acceptance_state.value,
        "untrusted_proposal": True,
        "content": conv_res.get("content", ""),
        "error": conv_res.get("error", ""),
        **{k: conv_res[k] for k in ("mission_id", "assignment_id", "request_sha256", "duplicate") if k in conv_res},
    }
    out(json.dumps(summary, sort_keys=True))
    return 0 if ok else 2
