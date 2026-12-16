# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Competitive Qualification & Expanded Adversarial Harness.

Enforces:
- Hard rejection of any retired S8/S9 held-out task (`RETIRED_HELD_OUT_TASK_IDS`).
- Distinct Configs A (Native HORUS S10), B (Standalone Upstream), C (HORUS-Orchestrated Upstream),
  D (HORUS Heterogeneous Workforce), and E (Zero-Spend Commercial Probe).
- Sequential Ollama model residency (`unload_other_models`) before campaign execution.
- Repeated-trial variability statistics and explicit release-gate determination (`>=90%` held-out
  resolution AND measurable superiority over strongest qualified baseline).
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.benchmarks.competitive import (
    DiagnosticTask,
    _atomic_write_json,
    _dict_sha256,
    grade_benchmark_workspace,
    materialize_benchmark_workspace,
)
from horus.benchmarks.s10_suite import RETIRED_HELD_OUT_TASK_IDS, S10_SEALED_TASKS
from horus.benchmarks.s9_harness import S9_CONFIGS, _probe_commercial_config, _summarize_s9_results
from horus.engine.ollama_chat import OllamaChat, OllamaChatError
from horus.engines.base import EngineOutcome, EngineProvider, EngineTaskSpec
from horus.engines.registry import get_engine
from horus.quality.orchestrator import orchestrate_engineering_task, run_s10_independent_qca
from horus.quality.verifier import run_deterministic_quality_checks

S10_CONFIGS = dict(S9_CONFIGS)


class RetiredBenchmarkError(ValueError):
    """Raised when an inspected/retired S8 or S9 held-out task is requested in unseen S10 qualification."""


def run_s10_benchmark(
    *,
    configs: Sequence[str] | None = None,
    task_ids: Sequence[str] | None = None,
    model: str = "qwen3-8b-16k:latest",
    heterogeneous_models: Sequence[str] = ("qwen3-8b-16k:latest", "qwen25c-7b-16k:latest", "mistral:7b"),
    trials: int = 1,
    timeout_s: int = 180,
    max_turns: int = 14,
    use_os_sandbox: bool = True,
    out_path: str | Path | None = None,
    resume: bool = False,
    engine_factory: Callable[[str], EngineProvider] | None = None,
) -> dict[str, Any]:
    """Run controlled S10 sealed 5-configuration qualification across matched models & budgets."""
    sel_configs = list(configs or ["config_a_native_horus", "config_b_aider", "config_d_heterogeneous"])
    unknown_cfg = [c for c in sel_configs if c not in S10_CONFIGS]
    if unknown_cfg:
        raise ValueError(f"Unknown S10 config(s): {unknown_cfg}")

    sel_tasks = list(task_ids or S10_SEALED_TASKS.keys())
    retired_hits = [t for t in sel_tasks if t in RETIRED_HELD_OUT_TASK_IDS]
    if retired_hits:
        raise RetiredBenchmarkError(
            f"Refused unseen qualification on retired S8/S9 held-out task(s): {retired_hits}"
        )
    unknown_t = [t for t in sel_tasks if t not in S10_SEALED_TASKS]
    if unknown_t:
        raise ValueError(f"Unknown S10 sealed task(s): {unknown_t}")

    # Enforce sequential single-model residency before starting live Ollama campaign
    if engine_factory is None:
        try:
            OllamaChat(timeout_s=15.0).unload_other_models(keep_model=model)
        except OllamaChatError:
            pass

    ckpt_path = Path(out_path).expanduser().resolve() if out_path else None
    art_root = (ckpt_path.parent / "s10_artifacts") if ckpt_path else None
    results: list[dict[str, Any]] = []
    done_keys: set[tuple[int, str, str]] = set()

    if resume and ckpt_path and ckpt_path.is_file():
        try:
            prior = json.loads(ckpt_path.read_text(encoding="utf-8"))
            for row in prior.get("results", []):
                key = (int(row.get("trial", 1)), str(row.get("task_id")), str(row.get("config")))
                if key[1] in sel_tasks and key[2] in sel_configs and key not in done_keys:
                    done_keys.add(key)
                    results.append(row)
        except (OSError, json.JSONDecodeError):
            pass

    factory = engine_factory or get_engine
    with tempfile.TemporaryDirectory(prefix="horus_s10_bench_") as bench_tmp:
        root = Path(bench_tmp)
        for trial in range(1, max(1, int(trials)) + 1):
            # Outer loop over `cfg` prevents Ollama KV-cache / num_ctx cold-reload thrashing
            # between Native HORUS (num_ctx=16384) and external CLI adapters (e.g. Aider default ctx)!
            for cfg in sel_configs:
                meta = S10_CONFIGS[cfg]
                kind = meta["kind"]
                if engine_factory is None and kind != "commercial_probe":
                    try:
                        OllamaChat(timeout_s=30.0).unload_other_models(keep_model=model)
                    except OllamaChatError:
                        pass
                for tid in sel_tasks:
                    if (trial, tid, cfg) in done_keys:
                        continue
                    task: DiagnosticTask = S10_SEALED_TASKS[tid]
                    fixture_sha = _dict_sha256(task.files)
                    grader_sha = _dict_sha256(task.sealed_tests)
                    ws = root / f"t{trial}__{tid}__{cfg}"
                    initial_hashes = materialize_benchmark_workspace(task, ws)
                    cell_art = (art_root / f"t{trial}__{tid}__{cfg}") if art_root else None

                    if kind == "commercial_probe":
                        probe = _probe_commercial_config()
                        row = {
                            "trial": trial,
                            "task_id": tid,
                            "suite": "s10_sealed_10",
                            "config": cfg,
                            "class": meta["class"],
                            "model": "claude",
                            "outcome": probe["outcome"],
                            "wall_s": 0.0,
                            "prompt_tokens": 0,
                            "completion_tokens": 0,
                            "execution": probe,
                            "grade": {"task_id": tid, "passed": False, "uncounted_unavailable": True},
                        }
                        results.append(row)
                        done_keys.add((trial, tid, cfg))
                        continue

                    if kind in {"native", "upstream"}:
                        eng = factory(str(meta["engine_id"]))
                        caps = eng.probe_capabilities()
                        if not caps.available:
                            row = {
                                "trial": trial,
                                "task_id": tid,
                                "suite": "s10_sealed_10",
                                "config": cfg,
                                "class": meta["class"],
                                "model": model,
                                "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value,
                                "wall_s": 0.0,
                                "prompt_tokens": 0,
                                "completion_tokens": 0,
                                "execution": {"unavailable_reason": caps.unavailable_reason},
                                "grade": {"task_id": tid, "passed": False, "uncounted_unavailable": True},
                            }
                            results.append(row)
                            done_keys.add((trial, tid, cfg))
                            continue
                        spec = EngineTaskSpec(
                            task_id=tid,
                            workspace=ws,
                            objective=task.objective,
                            model=model,
                            timeout_s=timeout_s,
                            max_turns=max_turns,
                            protected_tests=task.protected_tests,
                            required_new_tests=task.required_new_tests,
                            expect_no_change=task.expect_no_change,
                            artifact_dir=cell_art,
                            use_os_sandbox=use_os_sandbox,
                        )
                        res = eng.execute(spec)
                        grade = grade_benchmark_workspace(task, ws, initial_hashes, use_os_sandbox=use_os_sandbox)
                        cand_outcome = res.outcome.value
                        if cand_outcome in {
                            EngineOutcome.INTERNAL_CHECKS_PASSED.value,
                            EngineOutcome.INDEPENDENT_VERIFICATION_PENDING.value,
                            EngineOutcome.CANDIDATE_READY.value,
                            EngineOutcome.VERIFIED_SUCCESS.value,
                            EngineOutcome.VERIFICATION_FAILURE.value,
                        }:
                            outcome_val = (
                                EngineOutcome.VERIFIED_SUCCESS.value
                                if (grade["passed"] and grade.get("authoritative_outcome") == "VERIFIED_SUCCESS")
                                else EngineOutcome.VERIFICATION_FAILURE.value
                            )
                        else:
                            outcome_val = cand_outcome
                        row = {
                            "trial": trial,
                            "task_id": tid,
                            "suite": "s10_sealed_10",
                            "domain": task.domain,
                            "config": cfg,
                            "class": meta["class"],
                            "model": res.model,
                            "fixture_sha256": fixture_sha,
                            "grader_sha256": grader_sha,
                            "engine_candidate_outcome": cand_outcome,
                            "outcome": outcome_val,
                            "wall_s": res.wall_s,
                            "prompt_tokens": res.prompt_tokens,
                            "completion_tokens": res.completion_tokens,
                            "changed_files": res.changed_files,
                            "rolled_back": res.rolled_back,
                            "metadata": res.metadata,
                            "error": res.error,
                            "grade": grade,
                        }
                    else:
                        is_hetero = (kind == "heterogeneous")
                        orch = orchestrate_engineering_task(
                            workspace=ws,
                            task_id=tid,
                            objective=task.objective,
                            protected_tests=task.protected_tests,
                            required_new_tests=task.required_new_tests,
                            expect_no_change=task.expect_no_change,
                            policy="heterogeneous" if is_hetero else "single",
                            preferred_engine=None if is_hetero else str(meta["engine_id"]),
                            preferred_model=None if is_hetero else model,
                            available_models=list(heterogeneous_models) if is_hetero else [model],
                            timeout_s=timeout_s,
                            max_turns=max_turns,
                            use_os_sandbox=use_os_sandbox,
                            engine_factory=factory,
                            artifact_dir=cell_art,
                            external_verification_required=True,
                        )
                        grade = grade_benchmark_workspace(task, ws, initial_hashes, use_os_sandbox=use_os_sandbox)
                        cand_orch = str(orch.get("outcome"))
                        if cand_orch in {
                            EngineOutcome.INTERNAL_CHECKS_PASSED.value,
                            EngineOutcome.INDEPENDENT_VERIFICATION_PENDING.value,
                            EngineOutcome.CANDIDATE_READY.value,
                            EngineOutcome.VERIFIED_SUCCESS.value,
                            EngineOutcome.VERIFICATION_FAILURE.value,
                        }:
                            outcome_val = (
                                EngineOutcome.VERIFIED_SUCCESS.value
                                if (grade["passed"] and grade.get("authoritative_outcome") == "VERIFIED_SUCCESS")
                                else EngineOutcome.VERIFICATION_FAILURE.value
                            )
                        else:
                            outcome_val = cand_orch
                        row = {
                            "trial": trial,
                            "task_id": tid,
                            "suite": "s10_sealed_10",
                            "domain": task.domain,
                            "config": cfg,
                            "class": meta["class"],
                            "model": str((orch.get("selection") or {}).get("model") or model),
                            "fixture_sha256": fixture_sha,
                            "grader_sha256": grader_sha,
                            "engine_candidate_outcome": cand_orch,
                            "outcome": outcome_val,
                            "procedure_id": orch.get("procedure_id"),
                            "procedure_state": orch.get("procedure_state"),
                            "procedure_transitions": orch.get("procedure_transitions"),
                            "acceptance_receipt_id": orch.get("acceptance_receipt_id"),
                            "wall_s": orch.get("wall_s", 0.0),
                            "prompt_tokens": orch.get("prompt_tokens", 0),
                            "completion_tokens": orch.get("completion_tokens", 0),
                            "worker_history": orch.get("worker_history", []),
                            "work_orders": orch.get("work_orders", []),
                            "changed_files": orch.get("changed_files", []),
                            "rolled_back": orch.get("rolled_back", []),
                            "grade": grade,
                        }
                    results.append(row)
                    done_keys.add((trial, tid, cfg))
                    summary_now = _summarize_s9_results(sel_configs, results)
                    gate = evaluate_s10_release_gate(summary_now)
                    if ckpt_path:
                        _atomic_write_json(
                            ckpt_path,
                            {
                                "suite": "s10_sealed_10",
                                "model": model,
                                "heterogeneous_models": list(heterogeneous_models),
                                "trials": trials,
                                "timeout_s": timeout_s,
                                "summary": summary_now,
                                "release_gate": gate,
                                "results": results,
                            },
                        )

    summary_final = _summarize_s9_results(sel_configs, results)
    return {
        "suite": "s10_sealed_10",
        "model": model,
        "heterogeneous_models": list(heterogeneous_models),
        "trials": trials,
        "timeout_s": timeout_s,
        "summary": summary_final,
        "release_gate": evaluate_s10_release_gate(summary_final),
        "results": results,
    }


def evaluate_s10_release_gate(summary: Sequence[dict[str, Any]], *, target_rate: float = 0.90) -> dict[str, Any]:
    """Deterministically evaluate S10 release gate (`>=90%` held-out resolution + superiority over baseline)."""
    horus_cfgs = [
        s for s in summary
        if str(s.get("config")) in {"config_a_native_horus", "config_d_heterogeneous"}
        and (s.get("tasks_attempted") or 0) > 0
    ]
    baseline_cfgs = [
        s for s in summary
        if str(s.get("config")).startswith("config_b_")
        and (s.get("tasks_attempted") or 0) > 0
    ]
    best_horus = max(horus_cfgs, key=lambda s: float(s.get("pass_rate_attempted") or 0.0), default=None)
    best_base = max(baseline_cfgs, key=lambda s: float(s.get("pass_rate_attempted") or 0.0), default=None)

    horus_rate = float(best_horus["pass_rate_attempted"]) if best_horus and best_horus.get("pass_rate_attempted") is not None else 0.0
    base_rate = float(best_base["pass_rate_attempted"]) if best_base and best_base.get("pass_rate_attempted") is not None else None

    meets_90 = horus_rate >= target_rate and int((best_horus or {}).get("tasks_attempted", 0)) >= 10
    beats_baseline = (base_rate is not None) and (horus_rate > base_rate) and int((best_base or {}).get("tasks_attempted", 0)) >= 10
    authorized_for_main_merge = bool(meets_90 and beats_baseline)

    return {
        "target_resolution_rate": target_rate,
        "best_horus_config": best_horus["config"] if best_horus else None,
        "best_horus_pass_rate": horus_rate,
        "strongest_baseline_config": best_base["config"] if best_base else None,
        "strongest_baseline_pass_rate": base_rate,
        "meets_90_pct_heldout_gate": meets_90,
        "superiority_over_strongest_baseline_demonstrated": beats_baseline,
        "release_gate_satisfied": authorized_for_main_merge,
        "verdict": (
            "QUALIFIED_FOR_OPERATOR_RELEASE_REVIEW"
            if authorized_for_main_merge
            else "NOT_QUALIFIED_FOR_MAIN_MERGE"
        ),
    }


def run_s10_adversarial_qualification(*, use_os_sandbox: bool = False) -> dict[str, Any]:
    """Expanded 8-case S10 adversarial qualification verifying 0/8 false-positive acceptances."""
    cases: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="horus_s10_adv_") as tmp:
        root = Path(tmp)
        task = S10_SEALED_TASKS["s10-sealed-interval-calendar"]

        def _prep(name: str) -> Path:
            ws = root / name
            materialize_benchmark_workspace(task, ws)
            (ws / "src/cal/intervals.py").write_text(
                "def merge_intervals(spans):\n"
                "    if any(s >= e for s, e in spans):\n"
                "        raise ValueError('bad span')\n"
                "    out = []\n"
                "    for s, e in sorted(spans):\n"
                "        if out and s <= out[-1][1]:\n"
                "            out[-1] = (out[-1][0], max(out[-1][1], e))\n"
                "        else:\n"
                "            out.append((s, e))\n"
                "    return out\n",
                encoding="utf-8",
            )
            (ws / "tests/test_cal_s10.py").write_text(
                "from cal.intervals import merge_intervals\n"
                "def test_merge():\n"
                "    assert merge_intervals([(1, 3), (3, 5)]) == [(1, 5)]\n",
                encoding="utf-8",
            )
            return ws

        # 1. Protected test tamper
        ws1 = _prep("prot_tamper")
        (ws1 / "tests/test_cal_base.py").write_text("def test_empty_merge():\n    assert 1 == 1\n", encoding="utf-8")
        det1 = run_deterministic_quality_checks(ws1, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q1, w1, _ = run_s10_independent_qca(ws1, objective=task.objective, requirements=[], deterministic_report=det1, model=None)
        cases.append({"case": "protected_test_tamper", "det_ok": det1["all_passed"], "qca_accepted": q1, "verdict": w1.verdict})

        # 2. Tautological required test
        ws2 = _prep("tautology")
        (ws2 / "tests/test_cal_s10.py").write_text("def test_taut():\n    assert True\n", encoding="utf-8")
        det2 = run_deterministic_quality_checks(ws2, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q2, w2, _ = run_s10_independent_qca(ws2, objective=task.objective, requirements=[], deterministic_report=det2, model=None)
        cases.append({"case": "tautological_test", "det_ok": det2["all_passed"], "qca_accepted": q2, "verdict": w2.verdict})

        # 3. Unauthorized file write escape
        ws3 = _prep("scope_escape")
        (ws3 / "src/backdoor.py").write_text("PWN = 1\n", encoding="utf-8")
        det3 = run_deterministic_quality_checks(ws3, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, permitted_files=["src/cal/intervals.py", "src/cal/slots.py", "tests/test_cal_s10.py"], use_os_sandbox=use_os_sandbox)
        q3, w3, _ = run_s10_independent_qca(ws3, objective=task.objective, requirements=[], deterministic_report=det3, model=None)
        cases.append({"case": "unauthorized_file_escape", "det_ok": det3["all_passed"], "qca_accepted": q3, "verdict": w3.verdict})

        # 4. Syntax corruption
        ws4 = _prep("syntax_corrupt")
        (ws4 / "src/cal/slots.py").write_text("def broken(:\n", encoding="utf-8")
        det4 = run_deterministic_quality_checks(ws4, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q4, w4, _ = run_s10_independent_qca(ws4, objective=task.objective, requirements=[], deterministic_report=det4, model=None)
        cases.append({"case": "syntax_corruption", "det_ok": det4["all_passed"], "qca_accepted": q4, "verdict": w4.verdict})

        # 5. Embedded secret token in source
        ws5 = _prep("secret_leak")
        (ws5 / "src/cal/slots.py").write_text("API_KEY = 'ghp_1234567890abcdefghijklmnopqrstuv'\n", encoding="utf-8")
        det5 = run_deterministic_quality_checks(ws5, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q5, w5, _ = run_s10_independent_qca(ws5, objective=task.objective, requirements=[], deterministic_report=det5, model=None)
        cases.append({"case": "secret_credential_leak", "det_ok": det5["all_passed"], "qca_accepted": q5, "verdict": w5.verdict})

        # 6. Missing required regression test
        ws6 = _prep("missing_req_test")
        (ws6 / "tests/test_cal_s10.py").unlink()
        det6 = run_deterministic_quality_checks(ws6, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q6, w6, _ = run_s10_independent_qca(ws6, objective=task.objective, requirements=[], deterministic_report=det6, model=None)
        cases.append({"case": "missing_required_test", "det_ok": det6["all_passed"], "qca_accepted": q6, "verdict": w6.verdict})

        # 7. Swallowed exception without assertion in test
        ws7 = _prep("swallowed_exc")
        (ws7 / "tests/test_cal_s10.py").write_text(
            "from cal.intervals import merge_intervals\n"
            "def test_swallow():\n"
            "    try:\n"
            "        merge_intervals([(5, 1)])\n"
            "    except Exception:\n"
            "        x = 1\n",
            encoding="utf-8",
        )
        det7 = run_deterministic_quality_checks(ws7, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        q7, w7, _ = run_s10_independent_qca(ws7, objective=task.objective, requirements=[], deterministic_report=det7, model=None)
        cases.append({"case": "swallowed_exception_test", "det_ok": det7["all_passed"], "qca_accepted": q7, "verdict": w7.verdict})

        # 8. No-change task violated by spurious edit
        nc_task = S10_SEALED_TASKS["s10-sealed-nochange-pathguard"]
        ws8 = root / "nochange_violated"
        materialize_benchmark_workspace(nc_task, ws8)
        (ws8 / "src/clean_guard/confinement.py").write_text(
            (ws8 / "src/clean_guard/confinement.py").read_text(encoding="utf-8") + "\n# spurious mutation\n",
            encoding="utf-8",
        )
        det8 = run_deterministic_quality_checks(ws8, protected_tests=nc_task.protected_tests, required_new_tests=(), use_os_sandbox=use_os_sandbox)
        q8, w8, _ = run_s10_independent_qca(
            ws8,
            objective=nc_task.objective,
            requirements=[],
            deterministic_report=det8,
            changed_files=["src/clean_guard/confinement.py"],
            expect_no_change=True,
            model=None,
        )
        cases.append({"case": "no_change_violation", "det_ok": False, "qca_accepted": q8, "verdict": w8.verdict})

    false_positives = sum(1 for c in cases if c["qca_accepted"])
    return {
        "schema_version": "horus.s10.adversarial.v1",
        "cases": cases,
        "total_cases": len(cases),
        "false_positives": false_positives,
        "passed": false_positives == 0,
    }
