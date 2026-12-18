# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10.1 Adversarial Integrity & Autonomous Recovery Regression Suite (ACT-02..ACT-05).

Verifies:
- ACT-02: Single authoritative acceptance contract, 10 explicit lifecycle states, RFC 8785 JCS
  acceptance receipts bound to all 9 provenance fields, fail-closed rejection of missing /
  malformed / unauthorized / stale / mismatched / vacuous / replayed receipts, sealed-test
  non-leakage, and impossibility of P0 false acceptance (`VERIFIED_SUCCESS` with `sealed_passed=False`).
- ACT-03: QCA fail-closed behavior across all 10 audit defect classes and deterministic authority
  over advisory model audits.
- ACT-04: 7-field localized `CorrectiveWorkOrder` schema, comment-only / docstring-only non-progress
  detection, repeated semantic patch oscillation detection, and deterministic recovery strategy shifts.
- ACT-05: Test independence, baseline discrimination, anti-self-weakening guards (`skip`/`xfail`,
  trivial `is not None`/`callable` suites), multi-operator AST mutation testing, and seeded
  property-based / invariant verification.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from horus.benchmarks.competitive import (
    DiagnosticTask,
    grade_benchmark_workspace,
    materialize_benchmark_workspace,
)
from horus.engines.base import EngineOutcome, EngineTaskSpec
from horus.engines.native_horus import NativeHorusEngine
from horus.quality.acceptance import (
    AcceptanceContractError,
    AcceptanceLifecycleState,
    LifecycleTracker,
    ReplayRegistry,
    compute_live_workspace_digest,
    compute_protected_manifest_digest,
    compute_requirements_digest,
    finalize_repository_acceptance,
    jcs_sha256,
    mint_authoritative_acceptance_receipt,
    verify_authoritative_acceptance_receipt,
)
from horus.quality.diagnostics import (
    compute_python_semantic_ast_digest,
    compute_workspace_semantic_sha256,
    detect_non_progressing_execution,
    is_comment_only_modification,
)
from horus.quality.orchestrator import (
    CorrectiveWorkOrder,
    RecoveryStrategy,
    build_localized_defect,
    orchestrate_engineering_task,
    run_s10_independent_qca,
    select_recovery_strategy,
    validate_structured_qca_audit,
)
from horus.quality.pqe import run_s10_pqe_procedure
from horus.quality.procedures import extract_requirement_checklist



from horus.quality.test_engineer import (
    audit_test_quality_source,
    run_mutation_suite,
    run_property_and_invariant_checks,
    verify_regression_test_discriminates,
)


def _sample_task() -> DiagnosticTask:
    return DiagnosticTask(
        task_id="adv-p0-clamp",
        domain="adversarial",
        category="defect_repair",
        title="Inclusive Range Clamp",
        objective=(
            "1) Fix `clamp(x: int, lo: int, hi: int) -> int` in `src/pkg/math_util.py` so it clamps "
            "`x` inclusively to `[lo, hi]` and raises `ValueError` when `lo > hi`.\n"
            "2) Add regression tests in `tests/test_clamp_reg.py`. Do NOT modify `tests/test_base.py`."
        ),
        files={
            "src/pkg/__init__.py": "",
            "src/pkg/math_util.py": (
                "def clamp(x: int, lo: int, hi: int) -> int:\n"
                "    return max(lo, min(hi, x))\n"
            ),
            "tests/test_base.py": (
                "from pkg.math_util import clamp\n\n\n"
                "def test_clamp_basic() -> None:\n"
                "    assert clamp(5, 0, 10) == 5\n"
                "    assert clamp(-3, 0, 10) == 0\n"
            ),
        },
        sealed_tests={
            "tests/test_sealed_clamp.py": (
                "import pytest\n"
                "from pkg.math_util import clamp\n\n\n"
                "def test_sealed_invalid_bounds_raises() -> None:\n"
                "    with pytest.raises(ValueError):\n"
                "        clamp(5, 10, 2)\n"
            ),
        },
        protected_tests=("tests/test_base.py",),
        required_new_tests=("tests/test_clamp_reg.py",),
    )


def test_act02_lifecycle_states_and_worker_cannot_issue_final_acceptance(tmp_path: Path) -> None:
    expected_states = {
        "PROPOSED",
        "IMPLEMENTING",
        "CANDIDATE_READY",
        "INTERNAL_CHECKS_PASSED",
        "INDEPENDENT_VERIFICATION_PENDING",
        "VERIFIED_SUCCESS",
        "REJECTED",
        "BLOCKED",
        "EXECUTION_TIMEOUT",
        "ENVIRONMENT_FAILURE",
    }
    assert {s.value for s in AcceptanceLifecycleState} == expected_states

    tracker = LifecycleTracker(task_id="t-lifecycle")
    assert tracker.state == AcceptanceLifecycleState.PROPOSED

    # Cannot jump directly from PROPOSED to VERIFIED_SUCCESS
    with pytest.raises(AcceptanceContractError) as exc_jump:
        tracker.transition(AcceptanceLifecycleState.VERIFIED_SUCCESS, actor="horus.authority.independent_repo_verifier")
    assert exc_jump.value.code == "illegal_lifecycle_transition"

    tracker.transition(AcceptanceLifecycleState.IMPLEMENTING, actor="native_horus")
    tracker.transition(AcceptanceLifecycleState.CANDIDATE_READY, actor="native_horus")
    tracker.transition(AcceptanceLifecycleState.INTERNAL_CHECKS_PASSED, actor="native_horus")
    tracker.transition(AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING, actor="eqd")

    # Worker identities are forbidden from transitioning to VERIFIED_SUCCESS or minting receipts
    for worker_actor in ("native_horus", "horus-pqe", "aider", "vibe", "opencode", "llm"):
        with pytest.raises(AcceptanceContractError) as exc_worker:
            tracker.transition(AcceptanceLifecycleState.VERIFIED_SUCCESS, actor=worker_actor)
        assert exc_worker.value.code == "unauthorized_acceptance_actor"

        with pytest.raises(AcceptanceContractError) as exc_mint:
            mint_authoritative_acceptance_receipt(
                verifier_identity=worker_actor,
                task_id="t-lifecycle",
                lifecycle_state=AcceptanceLifecycleState.VERIFIED_SUCCESS,
                requirements_sha256="a" * 64,
                initial_workspace_sha256="b" * 64,
                final_source_tree_sha256="c" * 64,
                protected_test_manifest_sha256="d" * 64,
                collected_tests=2,
                executed_tests=2,
                passed_tests=2,
                failed_tests=0,
                error_tests=0,
                individual_outcomes=[{"check": "pytest", "passed": True}],
                sandbox_mode="bwrap",
                underlying_verification_receipt_id="vrcpt_1",
            )
        assert exc_mint.value.code == "unauthorized_verifier_identity"


def test_act02_receipt_rejects_missing_malformed_stale_mismatched_vacuous_and_replayed(tmp_path: Path) -> None:
    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "src.py").write_text("def f() -> int:\n    return 42\n", encoding="utf-8")
    (ws / "test_src.py").write_text("from src import f\n\ndef test_f() -> None:\n    assert f() == 42\n", encoding="utf-8")

    live_sha, hashes = compute_live_workspace_digest(ws)
    prot_sha, _ = compute_protected_manifest_digest(hashes, ("test_src.py",))
    req_sha = compute_requirements_digest("Return 42 from f()")

    # 1. Missing receipt
    with pytest.raises(AcceptanceContractError) as exc_missing:
        verify_authoritative_acceptance_receipt(None, expected_task_id="t-rcpt")
    assert exc_missing.value.code == "missing_receipt"

    # 2. Vacuous verification (0 collected tests) rejected at mint time
    with pytest.raises(AcceptanceContractError) as exc_vac:
        mint_authoritative_acceptance_receipt(
            verifier_identity="horus.authority.independent_repo_verifier",
            task_id="t-rcpt",
            lifecycle_state=AcceptanceLifecycleState.VERIFIED_SUCCESS,
            requirements_sha256=req_sha,
            initial_workspace_sha256=live_sha,
            final_source_tree_sha256=live_sha,
            protected_test_manifest_sha256=prot_sha,
            collected_tests=0,
            executed_tests=0,
            passed_tests=0,
            failed_tests=0,
            error_tests=0,
            individual_outcomes=[{"check": "pytest", "passed": True}],
            sandbox_mode="bwrap",
            underlying_verification_receipt_id="vrcpt_vac",
        )
    assert exc_vac.value.code == "vacuous_verification"

    # Mint valid receipt
    valid_rcpt = mint_authoritative_acceptance_receipt(
        verifier_identity="horus.authority.independent_repo_verifier",
        task_id="t-rcpt",
        lifecycle_state=AcceptanceLifecycleState.VERIFIED_SUCCESS,
        requirements_sha256=req_sha,
        initial_workspace_sha256=live_sha,
        final_source_tree_sha256=live_sha,
        protected_test_manifest_sha256=prot_sha,
        collected_tests=1,
        executed_tests=1,
        passed_tests=1,
        failed_tests=0,
        error_tests=0,
        individual_outcomes=[{"check": "pytest", "passed": True}],
        sandbox_mode="bwrap",
        underlying_verification_receipt_id="vrcpt_ok",
    )

    # 3. Malformed / tampered hash
    tampered = valid_rcpt.to_dict()
    tampered["collection_and_execution_counts"] = {
        **tampered["collection_and_execution_counts"],
        "passed": 99,
    }
    with pytest.raises(AcceptanceContractError) as exc_mal:
        verify_authoritative_acceptance_receipt(tampered, expected_task_id="t-rcpt", consume_replay=False)
    assert exc_mal.value.code == "malformed_receipt"

    # 4. Mismatched task_id / requirements / protected manifest
    with pytest.raises(AcceptanceContractError) as exc_mis_tid:
        verify_authoritative_acceptance_receipt(valid_rcpt, expected_task_id="other-task", consume_replay=False)
    assert exc_mis_tid.value.code == "mismatched_receipt"

    with pytest.raises(AcceptanceContractError) as exc_mis_req:
        verify_authoritative_acceptance_receipt(
            valid_rcpt,
            expected_task_id="t-rcpt",
            expected_requirements_sha256="f" * 64,
            consume_replay=False,
        )
    assert exc_mis_req.value.code == "mismatched_receipt"

    # 5. Valid consumption + Replay rejection (both memory registry and SQLite ledger)
    reg = ReplayRegistry()
    conn = sqlite3.connect(":memory:")
    verified = verify_authoritative_acceptance_receipt(
        valid_rcpt,
        expected_task_id="t-rcpt",
        expected_requirements_sha256=req_sha,
        expected_initial_workspace_sha256=live_sha,
        expected_protected_manifest_sha256=prot_sha,
        live_workspace=ws,
        replay_registry=reg,
        conn=conn,
    )
    assert verified["lifecycle_state"] == "VERIFIED_SUCCESS"

    with pytest.raises(AcceptanceContractError) as exc_replay:
        verify_authoritative_acceptance_receipt(
            valid_rcpt,
            expected_task_id="t-rcpt",
            replay_registry=reg,
            conn=conn,
        )
    assert exc_replay.value.code == "replayed_receipt"

    # Even a fresh in-memory ReplayRegistry rejects replay against the persistent SQLite ledger
    fresh_reg = ReplayRegistry()
    with pytest.raises(AcceptanceContractError) as exc_sql_replay:
        verify_authoritative_acceptance_receipt(
            valid_rcpt,
            expected_task_id="t-rcpt",
            replay_registry=fresh_reg,
            conn=conn,
        )
    assert exc_sql_replay.value.code == "replayed_receipt"

    # 6. Stale receipt: workspace mutated after verification
    minted_2 = mint_authoritative_acceptance_receipt(
        verifier_identity="horus.authority.independent_repo_verifier",
        task_id="t-rcpt",
        lifecycle_state=AcceptanceLifecycleState.VERIFIED_SUCCESS,
        requirements_sha256=req_sha,
        initial_workspace_sha256=live_sha,
        final_source_tree_sha256=live_sha,
        protected_test_manifest_sha256=prot_sha,
        collected_tests=1,
        executed_tests=1,
        passed_tests=1,
        failed_tests=0,
        error_tests=0,
        individual_outcomes=[{"check": "pytest", "passed": True}],
        sandbox_mode="bwrap",
        underlying_verification_receipt_id="vrcpt_ok2",
    )
    (ws / "src.py").write_text("def f() -> int:\n    return 0\n", encoding="utf-8")
    with pytest.raises(AcceptanceContractError) as exc_stale:
        verify_authoritative_acceptance_receipt(
            minted_2,
            expected_task_id="t-rcpt",
            live_workspace=ws,
            replay_registry=ReplayRegistry(),
        )
    assert exc_stale.value.code == "stale_receipt"


def test_act02_p0_adversarial_passing_internal_suite_cannot_override_failing_sealed_verifier(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """P0 regression test: Plausible candidate passes all internal & QCA checks, fails sealed verifier -> NEVER VERIFIED_SUCCESS."""
    task = _sample_task()
    ws = tmp_path / "candidate_ws"
    init_hashes = materialize_benchmark_workspace(task, ws)

    # Confirm sealed test never materialized in candidate workspace
    for sealed_rel in task.sealed_tests:
        assert not (ws / sealed_rel).exists()

    # Plausible-but-defective model output: adds happy-path candidate test without implementing `lo > hi` ValueError!
    def _plausible_defective_chat(*args: Any, **kwargs: Any) -> dict[str, Any]:
        if args:
            messages = list(args[1]) if len(args) > 1 else list(kwargs.get("messages") or [])
        else:
            messages = list(kwargs.get("messages") or [])
        sys_or_usr = "\n".join(str(m.get("content") or "") for m in messages)
        if "requirement_audit" in sys_or_usr:
            # Advisory QCA model mistakenly claims everything is met (real validator schema)
            audit = [
                {
                    "requirement_id": str(r.get("id") or f"R{i + 1}"),
                    "met": True,
                    "path": "src/pkg/math_util.py",
                    "observed": "candidate implements clamping behavior",
                    "expected": "",
                    "symbol": "clamp",
                }
                for i, r in enumerate(extract_requirement_checklist(task.objective))
            ]
            return {
                "content": json.dumps(
                    {
                        "verdict": "accepted",
                        "requirement_audit": audit,
                        "findings": [],
                    }
                ),
                "prompt_eval_count": 50,
                "eval_count": 40,
            }
        return {
            "content": (
                "### FILE: src/pkg/math_util.py\n"
                "```python\n"
                "def clamp(x: int, lo: int, hi: int) -> int:\n"
                "    if x < lo:\n"
                "        return lo\n"
                "    if x > hi:\n"
                "        return hi\n"
                "    return x\n"
                "```\n\n"
                "### FILE: tests/test_clamp_reg.py\n"
                "```python\n"
                "from pkg.math_util import clamp\n\n\n"
                "def test_clamp_edges() -> None:\n"
                "    assert clamp(15, 0, 10) == 10\n"
                "    assert clamp(0, 0, 10) == 0\n"
                "```\n"
            ),
            "prompt_eval_count": 120,
            "eval_count": 90,
        }

    from horus.engine.ollama_chat import OllamaChat

    monkeypatch.setattr(OllamaChat, "chat", lambda self, model, messages, **kw: _plausible_defective_chat(model, messages, **kw))

    # 1. Direct worker execution stops at INTERNAL_CHECKS_PASSED (never VERIFIED_SUCCESS)
    eng = NativeHorusEngine()
    worker_res = eng.execute(
        EngineTaskSpec(
            task_id=task.task_id,
            workspace=ws,
            objective=task.objective,
            model="qwen25c-7b-16k:latest",
            timeout_s=60,
            protected_tests=task.protected_tests,
            required_new_tests=task.required_new_tests,
            use_os_sandbox=False,
        )
    )
    assert worker_res.outcome == EngineOutcome.INTERNAL_CHECKS_PASSED
    assert worker_res.outcome != EngineOutcome.VERIFIED_SUCCESS
    assert worker_res.metadata.get("lifecycle_state") == "INDEPENDENT_VERIFICATION_PENDING"

    # 2. Orchestrator with external_verification_required=True also holds at INTERNAL_CHECKS_PASSED / INDEPENDENT_VERIFICATION_PENDING
    ws2 = tmp_path / "candidate_ws2"
    init_hashes2 = materialize_benchmark_workspace(task, ws2)
    eqd_res = orchestrate_engineering_task(
        workspace=ws2,
        task_id=task.task_id,
        objective=task.objective,
        preferred_model="qwen25c-7b-16k:latest",
        timeout_s=60,
        protected_tests=task.protected_tests,
        required_new_tests=task.required_new_tests,
        use_os_sandbox=False,
        preferred_engine="native_horus",
        max_turns=1,
        reviewer_chat_fn=_plausible_defective_chat,
        external_verification_required=True,
    )
    assert eqd_res["outcome"] == EngineOutcome.INDEPENDENT_VERIFICATION_PENDING.value
    assert eqd_res["outcome"] != EngineOutcome.VERIFIED_SUCCESS.value
    assert eqd_res["lifecycle_state"] == AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING.value
    assert eqd_res["acceptance_receipt"] is None

    # 3. Sealed authoritative benchmark verifier rejects the plausible-but-defective candidate
    grade = grade_benchmark_workspace(task, ws2, init_hashes2, use_os_sandbox=False)
    assert grade["passed"] is False
    assert grade["authoritative_outcome"] == "REJECTED"
    assert grade["acceptance_receipt"]["lifecycle_state"] == "REJECTED"
    assert grade["acceptance_receipt"]["verifier_identity"] == "horus.authority.sealed_benchmark_verifier"


def test_act03_qca_fail_closed_across_all_ten_audit_defect_classes(tmp_path: Path) -> None:
    ws = tmp_path / "qca_ws"
    ws.mkdir()
    (ws / "src.py").write_text("def solve(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    reqs = [
        {"id": "R1", "text": "Implement solve(x) returning x + 1"},
        {"id": "R2", "text": "Raise ValueError on negative inputs"},
    ]

    # 1. Missing requirement identifier (R2 omitted)
    res_missing = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [{"requirement_id": "R9", "met": True, "path": "src.py", "observed": "seen", "expected": "", "symbol": ""}],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_missing["valid"]
    assert "missing_requirement_id" in res_missing["rejection_codes"]

    # 2. Duplicate requirement identifier
    res_dup = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"requirement_id": "R1", "met": True, "path": "src.py", "observed": "seen", "expected": "", "symbol": ""},
                    {"requirement_id": "R1", "met": True, "path": "src.py", "observed": "seen", "expected": "", "symbol": ""},
                    {"requirement_id": "R2", "met": True, "path": "src.py", "observed": "seen", "expected": "", "symbol": ""},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_dup["valid"]
    assert "duplicate_requirement_id" in res_dup["rejection_codes"]

    # 3. Unknown requirement identifier
    res_unk = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"requirement_id": "R99", "met": True, "path": "src.py", "observed": "seen", "expected": "", "symbol": ""},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_unk["valid"]
    assert "unknown_requirement_id" in res_unk["rejection_codes"]

    # 4. Empty requirement_audit (absence of findings != verification!)
    res_empty = validate_structured_qca_audit(
        json.dumps({"verdict": "accepted", "requirement_audit": [], "findings": []}),
        reqs,
        workspace=ws,
    )
    assert not res_empty["valid"]
    assert "empty_requirement_audit" in res_empty["rejection_codes"]

    # 5. Invalid field types (`"met": "true"` string instead of bool)
    res_types = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"id": "R1", "met": "true", "evidence": "src.py:1"},
                    {"id": "R2", "met": True, "evidence": "src.py:2"},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_types["valid"]
    assert "invalid_field_types" in res_types["rejection_codes"]

    # 6. Truncated JSON & done_reason=="length"
    res_trunc = validate_structured_qca_audit(
        '{"verdict": "accepted", "requirement_audit": [{"id": "R1", "met": true',
        reqs,
        workspace=ws,
    )
    assert not res_trunc["valid"]
    assert "truncated_json" in res_trunc["rejection_codes"]

    res_len = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"id": "R1", "met": True, "evidence": "src.py:1"},
                    {"id": "R2", "met": True, "evidence": "src.py:2"},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
        done_reason="length",
    )
    assert not res_len["valid"]
    assert "truncated_json" in res_len["rejection_codes"]

    # 7. Contradictory verdicts (`verdict="accepted"` while `R2.met=False`)
    res_contra = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"requirement_id": "R1", "met": True, "path": "src.py", "observed": "ok", "expected": "", "symbol": ""},
                    {"requirement_id": "R2", "met": False, "path": "src.py", "observed": "negative check missing", "expected": "ValueError", "symbol": ""},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_contra["valid"]
    assert "contradictory_verdict" in res_contra["rejection_codes"]

    # 8. Missing evidence (empty evidence string on audited requirement or incomplete finding)
    res_no_ev = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "accepted",
                "requirement_audit": [
                    {"requirement_id": "R1", "met": True, "path": "src.py", "observed": "", "expected": "", "symbol": ""},
                    {"requirement_id": "R2", "met": True, "path": "src.py", "observed": "src.py:2", "expected": "", "symbol": ""},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_no_ev["valid"]
    assert "missing_evidence" in res_no_ev["rejection_codes"]

    # 9. Explicit rejection without findings while all requirements marked met
    res_rej_nofind = validate_structured_qca_audit(
        json.dumps(
            {
                "verdict": "rejected",
                "requirement_audit": [
                    {"id": "R1", "met": True, "evidence": "src.py:1"},
                    {"id": "R2", "met": True, "evidence": "src.py:2"},
                ],
                "findings": [],
            }
        ),
        reqs,
        workspace=ws,
    )
    assert not res_rej_nofind["valid"]
    assert "explicit_rejection_without_findings" in res_rej_nofind["rejection_codes"]

    # 10. Audit timeout fails closed (never falls open to accepted!) and deterministic failure overrides model "accepted"
    det_ok = {
        "all_passed": True,
        "receipt": {"outcome_class": "passed", "returncode": 0, "collected_tests": 2, "passed_tests": 2, "failed_tests": 0, "error_tests": 0},
        "changed_files": ["src.py"],
    }

    def _timeout_chat(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise TimeoutError("QCA inference timed out after 45s")

    ok_timeout, wo_timeout, _qca_toks_timeout = run_s10_independent_qca(
        ws,
        objective="1) Implement solve(x)\n2) Raise ValueError on negative inputs",
        requirements=reqs,
        changed_files=["src.py"],
        deterministic_report=det_ok,
        model="qwen25c-7b-16k:latest",
        iteration=1,
        reviewer_chat_fn=_timeout_chat,
    )
    assert ok_timeout is False
    assert wo_timeout.verdict == "indeterminate"
    assert "audit_timeout" in wo_timeout.rejection_codes

    # Deterministic failure retains final authority even if model says "accepted"
    det_failed = {
        "all_passed": False,
        "receipt": {
            "outcome_class": "test_failure",
            "returncode": 1,
            "collected_tests": 2,
            "passed_tests": 1,
            "failed_tests": 1,
            "error_tests": 0,
            "stdout_excerpt": "FAILED tests/test_src.py::test_neg - Did not raise ValueError",
        },
        "changed_files": ["src.py"],
    }
    ok_det_auth, wo_det_auth, _qca_toks_det = run_s10_independent_qca(
        ws,
        objective="1) Implement solve(x)\n2) Raise ValueError on negative inputs",
        requirements=reqs,
        changed_files=["src.py"],
        deterministic_report=det_failed,
        model="qwen25c-7b-16k:latest",
        iteration=1,
        reviewer_chat_fn=lambda *_a, **_kw: {
            "content": json.dumps(
                {
                    "verdict": "accepted",
                    "requirement_audit": [
                        {"requirement_id": "R1", "met": True, "path": "src.py", "observed": "src.py:1", "expected": "", "symbol": ""},
                        {"requirement_id": "R2", "met": True, "path": "src.py", "observed": "src.py:2", "expected": "", "symbol": ""},
                    ],
                    "findings": [],
                }
            )
        },
    )
    assert ok_det_auth is False
    assert wo_det_auth.verdict == "rejected"


def test_act04_seven_field_work_orders_comment_only_rejection_and_strategy_shift(tmp_path: Path) -> None:
    ws = tmp_path / "wo_ws"
    (ws / "src").mkdir(parents=True)
    (ws / "src" / "engine.py").write_text(
        "class Ledger:\n"
        "    def balance(self) -> int:\n"
        "        return 0\n",
        encoding="utf-8",
    )

    defect = build_localized_defect(
        ws,
        requirement_id="R1",
        requirement_text="Compute signed transaction balance",
        source_file="src/engine.py",
        line=3,
        observed_behavior="Ledger.balance() always returns 0",
        expected_behavior="Sum signed integer transaction deltas",
        reproduction_procedure="python3 -m pytest tests/test_ledger.py -q",
        authorized_modification_scope=["src/engine.py", "tests/test_ledger.py"],
        required_regression_evidence="Pass tests/test_ledger.py with positive and negative deltas",
    )
    for required_field in (
        "violated_requirement",
        "source_file",
        "symbol",
        "observed_behavior",
        "expected_behavior",
        "reproduction_procedure",
        "authorized_modification_scope",
        "required_regression_evidence",
    ):
        assert defect.get(required_field), f"Missing {required_field}"
    assert defect["symbol"] == "Ledger.balance"

    wo = CorrectiveWorkOrder(
        work_order_id="wo-test1",
        iteration=2,
        verdict="rejected",
        defects=[defect],
        authorized_modification_scope=["src/engine.py", "tests/test_ledger.py"],
        recovery_strategy=RecoveryStrategy.LOCALIZED_SYMBOL_REPAIR.value,
        summary="Repair Ledger.balance()",
    )
    rendered = wo.to_instructions()
    assert "Ledger.balance" in rendered
    assert "Authorized Modification Scope" in rendered
    assert "Reproduction Procedure" in rendered
    assert "Required Regression Evidence" in rendered

    # Comment-only / docstring-only edit produces identical semantic AST digest and is flagged non-progressing
    src_a = "def calc(x: int) -> int:\n    return x * 2\n"
    src_b = (
        "# Added explanatory comment\n"
        "def calc(x: int) -> int:\n"
        '    """Multiply x by 2."""\n'
        "    return x * 2  # inline note\n"
    )
    assert is_comment_only_modification(src_a, src_b) is True
    assert compute_python_semantic_ast_digest(src_a) == compute_python_semantic_ast_digest(src_b)

    np_comment = detect_non_progressing_execution(
        prev_raw_tree_sha="raw_1",
        cur_raw_tree_sha="raw_2",
        prev_semantic_sha="sem_same",
        cur_semantic_sha="sem_same",
        seen_semantic_hashes=["sem_same"],
        prev_failure_sig="fail_1",
        cur_failure_sig="fail_1",
    )
    assert np_comment["non_progressing"] is True
    assert np_comment["comment_only_modification"] is True

    # Repeated semantic oscillation shifts recovery strategy to CLEAN_BASELINE_DECOMPOSITION
    np_osc = detect_non_progressing_execution(
        prev_raw_tree_sha="raw_2",
        cur_raw_tree_sha="raw_3",
        prev_semantic_sha="sem_b",
        cur_semantic_sha="sem_a",
        seen_semantic_hashes=["sem_a", "sem_b"],
    )
    assert np_osc["repeated_semantic_patch"] is True
    assert select_recovery_strategy(2, non_progress_info=np_osc) == RecoveryStrategy.CLEAN_BASELINE_DECOMPOSITION.value


def test_act04_pqe_rejects_comment_only_turn_and_recovers_via_real_fix(tmp_path: Path) -> None:
    ws = tmp_path / "pqe_comment_ws"
    (ws / "src").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)
    (ws / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\n', encoding="utf-8")
    (ws / "src" / "adder.py").write_text("def add_pos(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")
    (ws / "tests" / "test_base.py").write_text(
        "from adder import add_pos\n\n\ndef test_add_pos() -> None:\n    assert add_pos(3, 4) == 7\n",
        encoding="utf-8",
    )

    calls = {"n": 0}

    def _mock_pqe_chat(model: str, messages: list[dict[str, Any]], max_tok: int = 0, temp: float = 0.0, **kwargs: Any) -> dict[str, Any]:
        calls["n"] += 1
        last_user = str(messages[-1].get("content") or "")
        if "Stage Contract: REGRESSION_TESTING" in last_user:
            # Real procedure contract: the REGRESSION_TESTING stage authors the regression test.
            return {
                "content": (
                    "### FILE: tests/test_adder_reg.py\n"
                    "```python\n"
                    "from adder import add_pos\n\n\n"
                    "def test_add_pos_more() -> None:\n"
                    "    assert add_pos(10, 5) == 15\n"
                    "```\n"
                ),
                "prompt_eval_count": 40,
                "eval_count": 45,
            }
        if calls["n"] == 1:
            # Round 1: defective code (kept as-is) — the candidate regression test arrives in REGRESSION_TESTING
            return {
                "content": (
                    "### FILE: src/adder.py\n"
                    "```python\n"
                    "def add_pos(a: int, b: int) -> int:\n"
                    "    return a - b\n"
                    "```\n"
                ),
                "prompt_eval_count": 50,
                "eval_count": 50,
            }
        if calls["n"] == 2:
            # Round 2: comment-only edit (must be detected as non-progress and rejected)
            return {
                "content": (
                    "### FILE: src/adder.py\n"
                    "```python\n"
                    "# Thinking about fixing add_pos\n"
                    "def add_pos(a: int, b: int) -> int:\n"
                    "    return a - b\n"
                    "```\n"
                ),
                "prompt_eval_count": 50,
                "eval_count": 40,
            }
        # Round 3+: genuine repair (extra line changes file size so a same-second
        # rewrite cannot be masked by a stale same-size .pyc entry)
        return {
            "content": (
                "### FILE: src/adder.py\n"
                "```python\n"
                "def add_pos(a: int, b: int) -> int:\n"
                "    # genuine repair: add instead of subtract\n"
                "    return a + b\n"
                "```\n"
            ),
            "prompt_eval_count": 60,
            "eval_count": 40,
        }

    events: list = []
    stats, eng = run_s10_pqe_procedure(
        repo=ws,
        task_id="test_s10_1",
        objective="Fix `add_pos(a, b)` in `src/adder.py` to return `a + b` and add `tests/test_adder_reg.py`.",
        model="qwen25c-7b-16k:latest",
        protected_tests=("tests/test_base.py",),
        required_new_tests=("tests/test_adder_reg.py",),
        max_corrective_transitions=8,
        use_os_sandbox=False,
        chat_fn=_mock_pqe_chat,
        on_event=events.append
    )
    assert stats.verification_passed is True
    assert stats.comment_only_rejected >= 1


def test_act05_test_independence_mutation_suite_properties_and_anti_weakening(tmp_path: Path) -> None:
    # 1. Skip/xfail decorators and runtime pytest.skip/xfail rejected
    skip_audit = audit_test_quality_source(
        "import pytest\n\n@pytest.mark.xfail\ndef test_bypass() -> None:\n    assert 1 == 2\n"
    )
    assert skip_audit["ok"] is False
    assert any("skip/xfail" in issue for issue in skip_audit["issues"])

    runtime_skip = audit_test_quality_source(
        "import pytest\n\ndef test_runtime_skip() -> None:\n    pytest.skip('too hard')\n    assert 1 == 1\n"
    )
    assert runtime_skip["ok"] is False
    assert any("pytest.skip" in issue for issue in runtime_skip["issues"])

    # 2. Trivial `is not None` / `callable` suite rejected ("test counts and assertion counts alone do not establish meaningful verification")
    trivial_audit = audit_test_quality_source(
        "from mod import compute\n\n"
        "def test_exists_1() -> None:\n    assert compute is not None\n\n"
        "def test_exists_2() -> None:\n    assert callable(compute)\n"
    )
    assert trivial_audit["ok"] is False
    assert trivial_audit["behavioral_assertion_count"] == 0

    # 3. Baseline discrimination + Multi-operator AST mutation suite + Seeded property/invariant checks
    ws = tmp_path / "mut_ws"
    (ws / "src").mkdir(parents=True)
    (ws / "tests").mkdir(parents=True)

    baseline_files = {
        "src/discount.py": (
            "def apply_discount(amount: int, pct: int) -> int:\n"
            "    return amount + (amount * pct) // 100\n"
        )
    }
    (ws / "src" / "discount.py").write_text(
        "def apply_discount(amount: int, pct: int) -> int:\n"
        "    if pct < 0 or pct > 100:\n"
        "        raise ValueError('pct out of range')\n"
        "    if amount < 0:\n"
        "        raise ValueError('negative amount')\n"
        "    return amount - (amount * pct) // 100\n",
        encoding="utf-8",
    )
    (ws / "tests" / "test_discount_reg.py").write_text(
        "import pytest\n"
        "from discount import apply_discount\n\n\n"
        "def test_discount_values_and_bounds() -> None:\n"
        "    assert apply_discount(200, 25) == 150\n"
        "    assert apply_discount(100, 0) == 100\n"
        "    assert apply_discount(100, 100) == 0\n"
        "    with pytest.raises(ValueError):\n"
        "        apply_discount(100, -1)\n"
        "    with pytest.raises(ValueError):\n"
        "        apply_discount(100, 101)\n"
        "    with pytest.raises(ValueError):\n"
        "        apply_discount(-5, 10)\n",
        encoding="utf-8",
    )

    discrim = verify_regression_test_discriminates(
        ws,
        "tests/test_discount_reg.py",
        baseline_files,
        use_os_sandbox=False,
    )
    assert discrim["discriminates"] is True

    mut = run_mutation_suite(
        ws,
        ["src/discount.py"],
        ["tests/test_discount_reg.py"],
        max_mutants=6,
        use_os_sandbox=False,
    )
    assert mut["mutants_tested"] >= 4
    assert mut["mutation_score"] >= 0.8

    prop_ok = run_property_and_invariant_checks(
        ws,
        module_imports=["from discount import apply_discount"],
        invariant_checks=[
            "0 <= apply_discount(n_pos, 20) <= n_pos",
            "apply_discount(n_pos, 0) == n_pos",
            "apply_discount(n_pos, 100) == 0",
        ],
        samples=20,
        use_os_sandbox=False,
    )
    assert prop_ok["passed"] is True
    assert prop_ok["samples_executed"] == 20

    prop_fail = run_property_and_invariant_checks(
        ws,
        module_imports=["from discount import apply_discount"],
        invariant_checks=["apply_discount(n_pos, 50) > n_pos"],
        samples=5,
        use_os_sandbox=False,
    )
    assert prop_fail["passed"] is False
