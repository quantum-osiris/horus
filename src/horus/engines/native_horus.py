# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Native HORUS S9 EngineProvider adapter."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from horus import __version__ as HORUS_VERSION
from horus.engine.profiles import get_profile
from horus.engine.s9_native import run_s9_native_engineering
from horus.engines.base import (
    EngineCapabilities,
    EngineEvent,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
)
from horus.quality.procedures import classify_failure, validate_source_mutations


class NativeHorusEngine(EngineProvider):
    """Native HORUS S9 coding engine (zero external upstream CLI dependency)."""

    engine_id = "native_horus"
    display_name = "Native HORUS Engine (S9)"

    def __init__(
        self,
        *,
        audit_model: str | None = None,
        run_diff_audit: bool = True,
        chat_fn: Callable[..., dict[str, Any]] | None = None,
    ) -> None:
        self._audit_model = audit_model
        self._run_diff_audit = run_diff_audit
        self._chat_fn = chat_fn
        self._cancel_events: dict[str, threading.Event] = {}

    def probe_capabilities(self) -> EngineCapabilities:
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=True,
            status="AVAILABLE",
            binary_path="python3:-m horus.engine",
            version=HORUS_VERSION,
            license_spdx="Apache-2.0",
            runtime="Python >=3.12 stdlib core + bwrap sandbox",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=True,
            supported_languages=("python",),
        )

    def supports_model(self, model: str) -> tuple[bool, str]:
        prof = get_profile(model)
        measured = prof.get("measured") or {}
        if str(measured.get("status", "")).startswith("ENVIRONMENT_FAILURE"):
            return False, str(measured.get("note") or "model exceeds local VRAM budget")
        return True, "ok"

    def cancel(self, run_id: str) -> bool:
        ev = self._cancel_events.get(run_id)
        if ev is not None:
            ev.set()
            return True
        return False

    def execute(
        self,
        spec: EngineTaskSpec,
        *,
        on_event: Callable[[EngineEvent], None] | None = None,
        cancel_event: threading.Event | None = None,
        run_id: str | None = None,
    ) -> EngineRunResult:
        rid = run_id or f"nat_{uuid.uuid4().hex[:10]}"
        eff_cancel = cancel_event or threading.Event()
        self._cancel_events[rid] = eff_cancel

        sess_path = None
        if spec.artifact_dir is not None:
            art_dir = Path(spec.artifact_dir).expanduser().resolve()
            art_dir.mkdir(parents=True, exist_ok=True)
            sess_path = art_dir / "session.jsonl"
        else:
            art_dir = None

        def _forward(ev_dict: dict[str, Any]) -> None:
            if on_event is not None:
                et = str(ev_dict.get("event") or "event")
                on_event(EngineEvent(ts=time.time(), engine_id=self.engine_id, event_type=et, payload=ev_dict))

        try:
            stats = run_s9_native_engineering(
                repo=spec.workspace,
                objective=spec.objective,
                model=spec.model,
                audit_model=self._audit_model,
                session_path=sess_path,
                num_ctx=spec.num_ctx,
                timeout_s=float(spec.timeout_s),
                protected_tests=spec.protected_tests,
                required_new_tests=spec.required_new_tests,
                allow_new_tests=list(spec.required_new_tests) if spec.required_new_tests else False,
                permitted_files=spec.permitted_files,
                expect_no_change=spec.expect_no_change,
                corrective_instructions=spec.corrective_instructions,
                use_os_sandbox=spec.use_os_sandbox,
                run_diff_audit=self._run_diff_audit,
                chat_fn=self._chat_fn,
                on_event=_forward,
                cancel_event=eff_cancel,
            )
        finally:
            self._cancel_events.pop(rid, None)

        no_change_violated = bool(spec.expect_no_change and stats.changed_files)
        env_err = ""
        if stats.failure_class == "inference_error":
            env_err = "; ".join(stats.errors) or "Ollama inference error"
        elif stats.failure_class == "cancelled":
            env_err = "cancelled"

        outcome_str = classify_failure(
            available=True,
            provider_compatible=True,
            env_error=env_err,
            timed_out=(stats.failure_class == "timeout"),
            exit_code=0 if stats.verification_passed else 1,
            verification_passed=bool(stats.verification_passed and not no_change_violated),
            policy_violation=bool(stats.policy_violation or no_change_violated),
        )
        # Validate no_change cleanly
        val = validate_source_mutations(
            spec.workspace,
            {},  # used only when inspecting final metadata; real check done in s9_native
            protected_tests=spec.protected_tests,
            permitted_files=spec.permitted_files,
            required_new_tests=spec.required_new_tests,
        )
        return EngineRunResult(
            engine_id=self.engine_id,
            model=spec.model,
            outcome=EngineOutcome(outcome_str),
            wall_s=stats.wall_s,
            exit_code=0 if outcome_str == "VERIFIED_SUCCESS" else 1,
            prompt_tokens=stats.prompt_tokens,
            completion_tokens=stats.completion_tokens,
            changed_files=list(stats.changed_files),
            protected_tampered=False,
            session_path=str(sess_path) if sess_path else None,
            artifact_dir=str(art_dir) if art_dir else None,
            error="; ".join(stats.errors),
            metadata={
                "rounds": stats.rounds,
                "edits_applied": stats.edits_applied,
                "test_runs": stats.test_runs,
                "audit_ran": stats.audit_ran,
                "audit_triggered_revision": stats.audit_triggered_revision,
                "failure_class": stats.failure_class,
                "missing_required_tests": val["missing_required_tests"],
                "weak_tests": val["weak_tests"],
            },
        )
