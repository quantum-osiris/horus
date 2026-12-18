# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Engineering Intelligence Tests:
- Failure trajectory reconstruction of all 9 failed S9 tasks + 11 executable causal diagnostics
- Persistent resumable 10-stage EngineeringProcedureEngine + untrusted worker completion gate
- PQE static analyzer (unbound names, cross-file symbol misplacement, stubs, anti-self-weakening)
- THOTH 10-competency model-engine qualification & H-CAPM..H-IQA internal designations
- 3-partition Persistent Engineering Experience anti-leakage boundaries
- Retirement of all 16 S8/S9 tasks + 8-case adversarial qualification (`0/8` false positives)
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from horus.benchmarks.competitive import materialize_benchmark_workspace
from horus.benchmarks.s10_harness import (
    RetiredBenchmarkError,
    evaluate_s10_release_gate,
    run_s10_adversarial_qualification,
    run_s10_benchmark,
)
from horus.benchmarks.s10_suite import RETIRED_HELD_OUT_TASK_IDS, S10_SEALED_TASKS
from horus.db import connect, init_db
from horus.memory.experience_ledger import (
    BenchmarkLeakageBlockedError,
    record_verified_trajectory,
    retrieve_verified_experience,
)
from horus.quality.diagnostics import (
    CausalFailureMechanism,
    detect_adapter_workspace_pollution,
    detect_budget_starvation_escalation,
    detect_context_overflow,
    detect_cross_file_symbol_misplacement,
    detect_invalid_tool_storm,
    detect_ollama_slot_contention,
    detect_self_weakened_test,
    detect_stub_or_unimplemented_functions,
    detect_truncated_fence,
    detect_unbound_python_names,
    detect_zero_diff_loop,
    diagnose_execution_row,
    localize_pytest_failures,
    reconstruct_s9_failure_trajectories,
)
from horus.quality.pqe import run_s10_pqe_procedure
from horus.quality.state_machine import (
    MANDATORY_FORWARD_CHAIN,
    EngineeringProcedureEngine,
    ProcedureState,
    ProcedureTransitionError,
    TransitionEvidence,
)
from horus.thoth.competencies import (
    ENGINEERING_COMPETENCIES,
    HORUS_INTERNAL_DESIGNATIONS,
    CompetencyQualificationError,
    inspect_pairing_qualifications,
    record_model_engine_competency,
    score_pairing_for_task_class,
)


def _init_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, body in files.items():
        fp = root / rel
        fp.parent.mkdir(parents=True, exist_ok=True)
        fp.write_text(body, encoding="utf-8", newline="\n")
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\npythonpath = ["src"]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "s10@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "HORUS S10"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_s9_failure_reconstruction_and_all_11_diagnostic_mechanisms() -> None:
    artifacts_dir = Path(__file__).resolve().parents[1] / "docs" / "artifacts"
    rep = reconstruct_s9_failure_trajectories(artifacts_dir)
    assert rep["failed_s9_task_count"] == 9
    assert len(rep["retired_heldout_task_ids"]) == 16

    # All 11 failure taxonomy mechanisms have executable regression tests:
    # 1. Inference environment failure
    assert detect_ollama_slot_contention(
        error_text="Ollama unreachable: timed out", prompt_tokens=0, completion_tokens=0, wall_s=91.5
    )["detected"] is True
    # 2. Context overflow
    assert detect_context_overflow(prompt_tokens=15800, num_ctx=16384)["detected"] is True
    # 3. Invalid tool calls
    assert detect_invalid_tool_storm(
        [{"name": "apply_edit", "ok": False, "error": "search and replace are identical"}] * 2
    )["detected"] is True
    # 4. Missing regression tests / fence truncation
    trunc = detect_truncated_fence(
        "### FILE: src/a.py\n```python\nx = 1\n```\n### FILE: tests/test_a.py\n```python\ndef test_a():\n",
        eval_count=4096,
        num_predict=4096,
    )
    assert trunc["truncated"] is True and trunc["dropped_files"] == ["tests/test_a.py"]
    # 5. Missing repository context / cross-file symbol misplacement
    mis = detect_cross_file_symbol_misplacement(
        {"src/pkgres/solver.py": {"functions": ["satisfies", "resolve_highest"], "classes": []}},
        {
            "src/pkgres/semver.py": {"functions": ["satisfies"], "classes": []},
            "src/pkgres/solver.py": {"functions": ["resolve_highest"], "classes": []},
        },
    )
    assert mis[0]["symbol"] == "satisfies" and mis[0]["moved_to"] == ["src/pkgres/semver.py"]
    # 6. Incorrect source mutations (unbound Python NameError & leftover NotImplementedError stub; no false positives on while/match)
    unb = detect_unbound_python_names("def f(items):\n    return [x + missing_var for x in items]\n", "src/q.py")
    assert len(unb) == 1 and unb[0]["name"] == "missing_var"
    assert (
        detect_unbound_python_names(
            "def bfs(q):\n    while q:\n        wave = []\n        for dep in q:\n            wave.append(dep)\n    match q:\n        case [head, *tail]:\n            return head, tail\n    return wave\n",
            "src/w.py",
        )
        == []
    )
    stubs = detect_stub_or_unimplemented_functions("def parse_cron(e):\n    raise NotImplementedError\n", "src/p.py")
    assert len(stubs) == 1 and stubs[0]["kind"] == "not_implemented_error"
    # 7 & 11. Premature completion & Independent verification failure (self-weakened candidate test)
    weak = detect_self_weakened_test(
        "def test_w():\n    assert build_waves({'a': ['b']}) == [['b'], ['a']]\n",
        "import pytest\ndef test_w():\n    with pytest.raises(ValueError):\n        build_waves({'a': ['b']})\n",
    )
    assert weak["detected"] is True
    # 8 & 10. Insufficient execution budgets & Dispatcher selection failure + adapter pollution
    starv = detect_budget_starvation_escalation(
        [{"engine_id": "native_horus", "wall_s": 58.0}, {"engine_id": "aider", "wall_s": 31.1, "engine_outcome": "EXECUTION_TIMEOUT"}],
        total_timeout_s=90.0,
    )
    assert starv["detected"] is True
    assert detect_adapter_workspace_pollution(["src/a.py", "aider.chat.history.md", "aider.tags.cache.v4/cache.db"]) == [
        "aider.chat.history.md",
        "aider.tags.cache.v4/cache.db",
    ]
    # 9. Model reasoning deficiency & zero-diff loop
    assert detect_zero_diff_loop(["sha_1", "sha_2", "sha_2"])["detected"] is True
    mech_r, _, _, _ = diagnose_execution_row({"task_id": "x", "outcome": "ENGINEERING_FAILURE", "prompt_tokens": 500, "completion_tokens": 200, "wall_s": 12.0})
    assert mech_r == CausalFailureMechanism.MODEL_REASONING_DEFICIENCY


def test_procedure_state_machine_persistence_resume_and_untrusted_worker_gate(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "proc.db")
    conn = connect(db_path)
    jpath = tmp_path / "proc.jsonl"
    try:
        eng = EngineeringProcedureEngine(conn=conn, journal_path=jpath)
        rec = eng.create(task_id="t1", workspace=tmp_path, objective="Fix bug", max_corrective_transitions=1)
        pid = rec.procedure_id

        # Worker completion claim MUST NOT change state, and untrusted producer MUST be rejected!
        prop = eng.record_untrusted_worker_proposal(pid, worker_id="worker-1", model="qwen", claimed_status="VERIFIED_SUCCESS")
        assert prop["trusted"] is False and prop["grants_acceptance"] is False
        assert eng.load(pid).current_state == ProcedureState.INTAKE

        with pytest.raises(ProcedureTransitionError, match="untrusted producer"):
            eng.transition(
                pid,
                ProcedureState.REQUIREMENTS,
                evidence=TransitionEvidence(producer="model", checks_passed=True, artifacts={"objective": "x", "workspace": "y"}),
            )

        # Illegal skip from INTAKE -> ACCEPTANCE rejected
        with pytest.raises(ProcedureTransitionError, match="Illegal engineering state transition"):
            eng.transition(
                pid,
                ProcedureState.ACCEPTANCE,
                evidence=TransitionEvidence(producer="horus.qca", checks_passed=True),
            )

        # Walk mandatory chain with verified deterministic evidence
        eng.transition(pid, ProcedureState.REQUIREMENTS, evidence=TransitionEvidence("horus.pqe", True, {"objective": "Fix", "workspace": str(tmp_path)}))
        eng.transition(pid, ProcedureState.REPOSITORY_DISCOVERY, evidence=TransitionEvidence("horus.pqe", True, {"requirements": [{"id": "R1", "text": "Fix"}]}))
        eng.transition(pid, ProcedureState.BASELINE_REPRODUCTION, evidence=TransitionEvidence("horus.pqe", True, {"file_count": 2, "baseline_tree_sha256": "abc"}))
        eng.transition(pid, ProcedureState.LOCALIZATION, evidence=TransitionEvidence("horus.pqe", True, {"baseline_returncode": 1, "sandbox_mode": "bwrap"}))
        eng.transition(pid, ProcedureState.IMPLEMENTATION, evidence=TransitionEvidence("horus.pqe", True, {"target_files": ["src/a.py"]}))
        eng.transition(pid, ProcedureState.STATIC_ANALYSIS, evidence=TransitionEvidence("horus.pqe", True, {"tree_sha256": "def", "expect_no_change": False}))

        # Bounded corrective transition 1 succeeds; 2nd exceeds max_corrective_transitions=1
        eng.transition(pid, ProcedureState.LOCALIZATION, evidence=TransitionEvidence("horus.pqe", False, {"defect": "syntax"}))
        eng.transition(pid, ProcedureState.IMPLEMENTATION, evidence=TransitionEvidence("horus.pqe", True, {"target_files": ["src/a.py"]}))
        eng.transition(pid, ProcedureState.STATIC_ANALYSIS, evidence=TransitionEvidence("horus.pqe", True, {"tree_sha256": "ghi", "expect_no_change": False}))
        with pytest.raises(ProcedureTransitionError, match="Corrective transition budget exhausted"):
            eng.transition(pid, ProcedureState.LOCALIZATION, evidence=TransitionEvidence("horus.pqe", False, {"defect": "again"}))

        # Resume in fresh engine instance from SQLite and finish chain to ACCEPTANCE
        eng2 = EngineeringProcedureEngine(conn=conn, journal_path=jpath)
        resumed = eng2.load(pid)
        assert resumed.current_state == ProcedureState.STATIC_ANALYSIS
        assert resumed.corrective_transitions_used == 1

        eng2.transition(pid, ProcedureState.REGRESSION_TESTING, evidence=TransitionEvidence("horus.pqe", True, {"syntax_clean": True, "symbols_intact": True, "scope_clean": True, "protected_intact": True}))
        eng2.transition(pid, ProcedureState.INDEPENDENT_VERIFICATION, evidence=TransitionEvidence("horus.pqe", True, {"pytest_passed": True, "required_tests_ok": True}))

        # Missing receipt_id blocks ACCEPTANCE
        with pytest.raises(ProcedureTransitionError, match="verification_receipt_id"):
            eng2.transition(pid, ProcedureState.ACCEPTANCE, evidence=TransitionEvidence("horus.qca", True, {"qca_verdict": "accepted", "deterministic_all_passed": True, "protected_intact": True}))

        final = eng2.transition(
            pid,
            ProcedureState.ACCEPTANCE,
            evidence=TransitionEvidence(
                "horus.qca",
                True,
                {"qca_verdict": "accepted", "deterministic_all_passed": True, "protected_intact": True},
                receipt_id="vrcpt_123",
            ),
        )
        assert final.current_state == ProcedureState.ACCEPTANCE
        assert final.acceptance_receipt_id == "vrcpt_123"
        assert len(MANDATORY_FORWARD_CHAIN) == 10
    finally:
        conn.close()


def test_pqe_separates_implementation_from_test_authoring_and_catches_unbound_names(tmp_path: Path) -> None:
    repo = _init_repo(
        tmp_path / "pqe_repo",
        {
            "src/calc/__init__.py": "",
            "src/calc/ops.py": "def clamp(x: int, lo: int, hi: int) -> int:\n    return x\n",
            "tests/test_ops_base.py": "from calc.ops import clamp\ndef test_mid():\n    assert clamp(5, 0, 10) == 5\n",
        },
    )
    prompts_seen: list[str] = []

    def mock_llm(_model: str, msgs: list[dict[str, Any]], _max_tok: int, _temp: float) -> dict[str, Any]:
        user_p = msgs[-1]["content"]
        prompts_seen.append(user_p)
        if len(prompts_seen) == 1:
            # Round 1 introduces an unbound variable `bad_var` -> caught by STATIC_ANALYSIS without running pytest!
            return {
                "prompt_eval_count": 40,
                "eval_count": 30,
                "content": (
                    "### FILE: src/calc/ops.py\n```python\n"
                    "def clamp(x: int, lo: int, hi: int) -> int:\n"
                    "    if lo > hi:\n        raise ValueError(bad_var)\n"
                    "    return max(lo, min(hi, x))\n```\n"
                ),
            }
        if len(prompts_seen) == 2:
            assert "Guaranteed NameError" in user_p and "bad_var" in user_p
            return {
                "prompt_eval_count": 45,
                "eval_count": 35,
                "content": (
                    "### FILE: src/calc/ops.py\n```python\n"
                    "def clamp(x: int, lo: int, hi: int) -> int:\n"
                    "    if lo > hi:\n        raise ValueError('lo > hi')\n"
                    "    return max(lo, min(hi, x))\n```\n"
                ),
            }
        # Round 3 is dedicated REGRESSION_TESTING stage
        assert "Stage Contract: REGRESSION_TESTING" in user_p
        return {
            "prompt_eval_count": 40,
            "eval_count": 45,
            "content": (
                "### FILE: tests/test_ops_s10.py\n```python\n"
                "import pytest\nfrom calc.ops import clamp\n\n"
                "def test_bounds():\n    assert clamp(-5, 0, 10) == 0\n    assert clamp(99, 0, 10) == 10\n\n"
                "def test_invalid_range():\n    with pytest.raises(ValueError):\n        clamp(1, 10, 2)\n```\n"
            ),
        }

    stats, eng = run_s10_pqe_procedure(
        repo=repo,
        task_id="t_clamp",
        objective="- Repair `clamp(x, lo, hi)` in `src/calc/ops.py` and raise `ValueError` if `lo > hi`.\n- Add tests in `tests/test_ops_s10.py`.",
        protected_tests=("tests/test_ops_base.py",),
        required_new_tests=("tests/test_ops_s10.py",),
        use_os_sandbox=False,
        chat_fn=mock_llm,
    )
    assert stats.verification_passed is True
    assert stats.test_discriminates_baseline is True
    assert stats.static_checks_run == 2
    assert eng.load(stats.procedure_id).current_state == ProcedureState.INDEPENDENT_VERIFICATION
    loc = localize_pytest_failures("src/calc/ops.py:3: in clamp\nE   ValueError: bad\nFAILED tests/test_ops_s10.py::test_bounds - AssertionError")
    assert loc[0]["test_name"] == "test_bounds"


def test_pqe_routes_zero_diff_source_recheck_to_candidate_test_repair(tmp_path: Path) -> None:
    repo = tmp_path / "cand_repair_repo"
    (repo / "src" / "adder").mkdir(parents=True)
    (repo / "src" / "adder" / "math_add.py").write_text("def add_two(x: int) -> int:\n    return x + 1\n", encoding="utf-8")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_add_base.py").write_text(
        "from adder.math_add import add_two\ndef test_smoke():\n    assert isinstance(add_two(1), int)\n",
        encoding="utf-8",
    )
    (repo / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\n', encoding="utf-8")

    step = {"n": 0}

    def mock_llm(_model: str, messages: list[dict[str, str]], *_args, **_kwargs) -> dict:
        step["n"] += 1
        user_p = messages[-1]["content"]
        if "Stage Contract: IMPLEMENTATION" in user_p:
            return {
                "prompt_eval_count": 30,
                "eval_count": 20,
                "content": "### FILE: src/adder/math_add.py\n```python\ndef add_two(x: int) -> int:\n    return x + 2\n```\n",
            }
        if step["n"] in (2, 3):
            # Step 2 (initial test authoring) & Step 3 (first immediate audit) leave typo (`== 99`) so Step 4 exercises zero-diff -> Step 5 test repair!
            return {
                "prompt_eval_count": 30,
                "eval_count": 35,
                "content": (
                    "### FILE: tests/test_add_s10.py\n```python\n"
                    "from adder.math_add import add_two\n\n"
                    "def test_pos():\n    assert add_two(5) == 99\n    assert add_two(0) == 2\n\n"
                    "def test_neg():\n    assert add_two(-2) == 0\n```\n"
                ),
            }
        assert "Existing Candidate Test `tests/test_add_s10.py`" in user_p
        return {
            "prompt_eval_count": 35,
            "eval_count": 35,
            "content": (
                "### FILE: tests/test_add_s10.py\n```python\n"
                "from adder.math_add import add_two\n\n"
                "def test_pos():\n    assert add_two(5) == 7\n    assert add_two(0) == 2\n\n"
                "def test_neg():\n    assert add_two(-2) == 0\n```\n"
            ),
        }

    stats, eng = run_s10_pqe_procedure(
        repo=repo,
        task_id="t_cand_repair",
        objective="- Repair `add_two(x)` in `src/adder/math_add.py` to return `x + 2`.\n- Add tests in `tests/test_add_s10.py`.",
        protected_tests=("tests/test_add_base.py",),
        required_new_tests=("tests/test_add_s10.py",),
        use_os_sandbox=False,
        chat_fn=mock_llm,
    )
    assert stats.verification_passed is True
    assert stats.zero_diff_loops_broken == 1
    assert eng.load(stats.procedure_id).current_state == ProcedureState.INDEPENDENT_VERIFICATION


def test_thoth_competencies_designations_and_experience_anti_leakage(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "thoth_s10.db")
    conn = connect(db_path)
    try:
        assert len(ENGINEERING_COMPETENCIES) == 10
        assert set(HORUS_INTERNAL_DESIGNATIONS) == {"H-CAPM", "H-CASE", "H-CAE", "H-CBA", "H-ARS", "H-PQE", "H-IQA"}
        for spec in HORUS_INTERNAL_DESIGNATIONS.values():
            assert spec.is_human_license_or_degree is False

        # Block fixture, self-assessment, or unit-test laundering
        with pytest.raises(CompetencyQualificationError):
            record_model_engine_competency(
                conn,
                engine_id="native_horus",
                model="qwen25c-7b-16k:latest",
                model_digest="a9e0914660fb",
                competency="source_editing",
                trials_passed=5,
                trials_total=5,
                capability_class="fixture_driven",
                is_fixture=True,
                verification_receipt_id="vrcpt_1",
            )
        with pytest.raises(CompetencyQualificationError):
            record_model_engine_competency(
                conn,
                engine_id="native_horus",
                model="qwen25c-7b-16k:latest",
                model_digest="a9e0914660fb",
                competency="source_editing",
                trials_passed=5,
                trials_total=5,
                capability_class="live_inference",
                evidence_source="model_self_assessment",
                verification_receipt_id="vrcpt_1",
            )

        # Qualify H-IQA required competencies with live_inference + verification receipt
        for comp in HORUS_INTERNAL_DESIGNATIONS["H-IQA"].required_competencies:
            record_model_engine_competency(
                conn,
                engine_id="native_horus",
                model="qwen25c-7b-16k:latest",
                model_digest="a9e0914660fb",
                competency=comp,
                trials_passed=9,
                trials_total=10,
                capability_class="live_inference",
                verification_receipt_id="vrcpt_live_99",
            )

        rep = inspect_pairing_qualifications(
            conn, engine_id="native_horus", model="qwen25c-7b-16k:latest", current_model_digest="a9e0914660fb"
        )
        assert rep["internal_designations"]["H-IQA"]["status"] == "QUALIFIED"
        sc, qn = score_pairing_for_task_class(conn, engine_id="native_horus", model="qwen25c-7b-16k:latest", task_class="no_change_audit")
        assert sc >= 0.85 and qn == 3

        # Model digest change invalidates automatic transfer -> REQUALIFICATION_REQUIRED
        rep_changed = inspect_pairing_qualifications(
            conn, engine_id="native_horus", model="qwen25c-7b-16k:latest", current_model_digest="ffffffffffff"
        )
        assert rep_changed["digest_changed_requalification_required"] is True
        assert rep_changed["internal_designations"]["H-IQA"]["status"] == "REQUALIFICATION_REQUIRED"

        # 3-partition experience anti-leakage
        with pytest.raises(BenchmarkLeakageBlockedError):
            record_verified_trajectory(
                conn,
                dataset_partition="professional_experience",
                task_id="s10-sealed-token-bucket",
                task_class="multi_file_repair",
                language="python",
                engine_id="native_horus",
                model="qwen25c-7b-16k:latest",
                outcome="VERIFIED_SUCCESS",
                verified=True,
                verification_receipt_id="vrcpt_1",
            )
        with pytest.raises(BenchmarkLeakageBlockedError):
            record_verified_trajectory(
                conn,
                dataset_partition="sealed_evaluation",
                task_id="s10-sealed-token-bucket",
                task_class="multi_file_repair",
                language="python",
                engine_id="native_horus",
                model="qwen25c-7b-16k:latest",
                outcome="VERIFIED_SUCCESS",
                verified=True,
                verification_receipt_id="vrcpt_1",
                promote_to_memory=True,
            )

        ok_tr = record_verified_trajectory(
            conn,
            dataset_partition="professional_experience",
            task_id="prod-ticket-402",
            task_class="security_hardening",
            language="python",
            engine_id="native_horus",
            model="qwen25c-7b-16k:latest",
            failure_mechanisms=["incorrect_source_mutations"],
            repair_strategy="Resolve Path before checking is_relative_to(root.resolve())",
            applicable_context="Path confinement & symlink traversal guards",
            outcome="VERIFIED_SUCCESS",
            verified=True,
            verification_receipt_id="vrcpt_prod_402",
        )
        assert ok_tr["promoted_memory_id"] is not None
        hits = retrieve_verified_experience(conn, "symlink path confinement", task_class="security_hardening")
        assert len(hits) >= 1
    finally:
        conn.close()


def test_s10_sealed_suite_retirement_gate_and_8_case_adversarial_zero_fp(tmp_path: Path) -> None:
    assert len(S10_SEALED_TASKS) == 10
    assert set(S10_SEALED_TASKS).isdisjoint(RETIRED_HELD_OUT_TASK_IDS)

    with pytest.raises(RetiredBenchmarkError):
        run_s10_benchmark(task_ids=["s9-cron-parser"], use_os_sandbox=False)
    with pytest.raises(RetiredBenchmarkError):
        run_s10_benchmark(task_ids=["heldout-rate-limiter"], use_os_sandbox=False)

    for tid, task in S10_SEALED_TASKS.items():
        ws = tmp_path / tid
        materialize_benchmark_workspace(task, ws)
        for srel in task.sealed_tests:
            assert not (ws / srel).exists()

    adv = run_s10_adversarial_qualification(use_os_sandbox=False)
    assert adv["total_cases"] == 8
    assert adv["false_positives"] == 0
    assert adv["passed"] is True

    gate_fail = evaluate_s10_release_gate(
        [
            {"config": "config_a_native_horus", "tasks_attempted": 10, "pass_rate_attempted": 0.80},
            {"config": "config_b_aider", "tasks_attempted": 10, "pass_rate_attempted": 0.60},
        ]
    )
    assert gate_fail["release_gate_satisfied"] is False
    gate_pass = evaluate_s10_release_gate(
        [
            {"config": "config_a_native_horus", "tasks_attempted": 10, "pass_rate_attempted": 0.90},
            {"config": "config_b_aider", "tasks_attempted": 10, "pass_rate_attempted": 0.70},
        ]
    )
    assert gate_pass["release_gate_satisfied"] is True
