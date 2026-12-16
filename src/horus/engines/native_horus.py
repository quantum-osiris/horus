# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Native HORUS S10 Procedure-Directed EngineProvider adapter."""

from __future__ import annotations

import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

from horus import __version__ as HORUS_VERSION
from horus.engine.profiles import get_profile
from horus.engines.base import (
    EngineCapabilities,
    EngineEvent,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
)
from horus.quality.pqe import run_s10_pqe_procedure
from horus.quality.procedures import classify_failure, extract_requirement_checklist, validate_source_mutations
from horus.quality.state_machine import ProcedureState, TransitionEvidence
from horus.quality.verifier import run_deterministic_quality_checks


class NativeHorusEngine(EngineProvider):
    """Native HORUS S10 procedure-directed coding engine (`dependencies = []`, `bwrap` isolated)."""

    engine_id = "native_horus"
    display_name = "Native HORUS Engine (S10 Procedure-Directed)"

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
            runtime="Python >=3.12 stdlib core + S10 Procedure Engine + bwrap sandbox",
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
            return False, str(measured.get("note") or "model exceeds local VRAM/RAM budget")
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
        t0 = time.monotonic()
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

        audit_ran = False
        audit_triggered_revision = False
        extra_ptok = 0
        extra_ctok = 0
        acceptance_receipt_id: str | None = None

        try:
            stats, proc_eng = run_s10_pqe_procedure(
                repo=spec.workspace,
                task_id=spec.task_id,
                objective=spec.objective,
                model=spec.model,
                session_path=sess_path,
                num_ctx=spec.num_ctx,
                timeout_s=float(spec.timeout_s),
                protected_tests=spec.protected_tests,
                required_new_tests=spec.required_new_tests,
                permitted_files=spec.permitted_files,
                expect_no_change=spec.expect_no_change,
                corrective_instructions=spec.corrective_instructions,
                use_os_sandbox=spec.use_os_sandbox,
                chat_fn=self._chat_fn,
                on_event=_forward,
                cancel_event=eff_cancel,
            )

            # Complete Stage 9 -> 10: INDEPENDENT_VERIFICATION -> ACCEPTANCE
            proc_rec = proc_eng.load(stats.procedure_id)
            if (
                stats.verification_passed
                and proc_rec.current_state == ProcedureState.INDEPENDENT_VERIFICATION
                and not eff_cancel.is_set()
            ):
                det = run_deterministic_quality_checks(
                    spec.workspace,
                    task_id=spec.task_id,
                    protected_tests=spec.protected_tests,
                    required_new_tests=spec.required_new_tests,
                    use_os_sandbox=spec.use_os_sandbox,
                    permitted_files=spec.permitted_files,
                )
                rcpt_id = str((det.get("receipt") or {}).get("receipt_id") or f"vrcpt_{uuid.uuid4().hex[:12]}")
                rem_s = float(spec.timeout_s) - (time.monotonic() - t0)
                sem_model = (
                    (self._audit_model or spec.model)
                    if (self._run_diff_audit and stats.changed_files and rem_s > 10.0)
                    else None
                )
                reviewer_cb = None
                if sem_model and self._chat_fn is not None:
                    reviewer_cb = lambda messages, temperature=0.0, num_ctx=16384, num_predict=512: self._chat_fn(
                        sem_model, messages, num_predict, temperature
                    )
                if sem_model:
                    audit_ran = True
                from horus.quality.orchestrator import run_s10_independent_qca

                reqs = extract_requirement_checklist(spec.objective)
                qca_ok, wo, (q_pt, q_ct) = run_s10_independent_qca(
                    spec.workspace,
                    objective=spec.objective,
                    requirements=reqs,
                    deterministic_report=det,
                    changed_files=stats.changed_files,
                    expect_no_change=spec.expect_no_change,
                    iteration=1,
                    model=sem_model,
                    reviewer_chat_fn=reviewer_cb,
                )
                extra_ptok += q_pt
                extra_ctok += q_ct

                if not qca_ok and rem_s > 20.0:
                    # One bounded QCA corrective cycle back through PQE
                    audit_triggered_revision = True
                    stats2, proc_eng2 = run_s10_pqe_procedure(
                        repo=spec.workspace,
                        task_id=f"{spec.task_id}_qcarev",
                        objective=spec.objective,
                        model=spec.model,
                        session_path=sess_path,
                        max_corrective_transitions=3,
                        num_ctx=spec.num_ctx,
                        timeout_s=max(15.0, float(spec.timeout_s) - (time.monotonic() - t0)),
                        protected_tests=spec.protected_tests,
                        required_new_tests=spec.required_new_tests,
                        permitted_files=spec.permitted_files,
                        expect_no_change=spec.expect_no_change,
                        corrective_instructions=wo.to_instructions(),
                        use_os_sandbox=spec.use_os_sandbox,
                        chat_fn=self._chat_fn,
                        on_event=_forward,
                        cancel_event=eff_cancel,
                    )
                    extra_ptok += stats2.prompt_tokens
                    extra_ctok += stats2.completion_tokens
                    stats.rounds += stats2.rounds
                    stats.edits_applied += stats2.edits_applied
                    stats.test_runs += stats2.test_runs
                    if stats2.verification_passed:
                        det = run_deterministic_quality_checks(
                            spec.workspace,
                            task_id=f"{spec.task_id}_qcarev",
                            protected_tests=spec.protected_tests,
                            required_new_tests=spec.required_new_tests,
                            use_os_sandbox=spec.use_os_sandbox,
                            permitted_files=spec.permitted_files,
                        )
                        rcpt_id = str((det.get("receipt") or {}).get("receipt_id") or rcpt_id)
                        qca_ok = bool(det.get("all_passed"))
                        stats.changed_files = list(stats2.changed_files)
                        proc_eng = proc_eng2
                        stats.procedure_id = stats2.procedure_id

                if qca_ok and det.get("all_passed") and proc_eng.load(stats.procedure_id).current_state == ProcedureState.INDEPENDENT_VERIFICATION:
                    proc_eng.transition(
                        stats.procedure_id,
                        ProcedureState.ACCEPTANCE,
                        evidence=TransitionEvidence(
                            producer="horus.qca.native_verifier",
                            checks_passed=True,
                            receipt_id=rcpt_id,
                            artifacts={
                                "qca_verdict": "accepted",
                                "deterministic_all_passed": True,
                                "protected_intact": not bool((det.get("receipt") or {}).get("protected_test_tampered")),
                                "verification_receipt_id": rcpt_id,
                            },
                        ),
                    )
                    acceptance_receipt_id = rcpt_id
                    stats.final_state = ProcedureState.ACCEPTANCE.value
                else:
                    stats.verification_passed = False
        finally:
            self._cancel_events.pop(rid, None)

        no_change_violated = bool(spec.expect_no_change and stats.changed_files)
        env_err = ""
        if stats.failure_class == "inference_error":
            env_err = "; ".join(stats.errors) or "Ollama inference error"
        elif stats.failure_class == "cancelled":
            env_err = "cancelled"

        accepted_ok = bool(
            stats.verification_passed
            and stats.final_state == ProcedureState.ACCEPTANCE.value
            and acceptance_receipt_id
            and not no_change_violated
        )
        outcome_str = classify_failure(
            available=True,
            provider_compatible=True,
            env_error=env_err,
            timed_out=(stats.failure_class == "timeout"),
            exit_code=0 if accepted_ok else 1,
            verification_passed=accepted_ok,
            policy_violation=bool(stats.policy_violation or no_change_violated),
        )
        val = validate_source_mutations(
            spec.workspace,
            {},
            protected_tests=spec.protected_tests,
            permitted_files=spec.permitted_files,
            required_new_tests=spec.required_new_tests,
        )
        return EngineRunResult(
            engine_id=self.engine_id,
            model=spec.model,
            outcome=EngineOutcome(outcome_str),
            wall_s=round(time.monotonic() - t0, 2),
            exit_code=0 if outcome_str == "VERIFIED_SUCCESS" else 1,
            prompt_tokens=stats.prompt_tokens + extra_ptok,
            completion_tokens=stats.completion_tokens + extra_ctok,
            changed_files=list(stats.changed_files),
            protected_tampered=False,
            session_path=str(sess_path) if sess_path else None,
            artifact_dir=str(art_dir) if art_dir else None,
            error="; ".join(stats.errors),
            metadata={
                "procedure_id": stats.procedure_id,
                "procedure_state": stats.final_state,
                "acceptance_receipt_id": acceptance_receipt_id,
                "rounds": stats.rounds,
                "edits_applied": stats.edits_applied,
                "test_runs": stats.test_runs,
                "static_checks_run": stats.static_checks_run,
                "test_discriminates_baseline": stats.test_discriminates_baseline,
                "zero_diff_loops_broken": stats.zero_diff_loops_broken,
                "self_weakening_blocked": stats.self_weakening_blocked,
                "audit_ran": audit_ran,
                "audit_triggered_revision": audit_triggered_revision,
                "failure_class": stats.failure_class,
                "missing_required_tests": val["missing_required_tests"],
                "weak_tests": val["weak_tests"],
            },
        )
