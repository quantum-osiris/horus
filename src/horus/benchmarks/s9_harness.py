# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S9 5-Configuration comparative benchmark harness & adversarial qualification."""

from __future__ import annotations

import json
import os
import resource
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.benchmarks.competitive import (
    DiagnosticTask,
    _atomic_write_json,
    _capture_git_diff_patch,
    _dict_sha256,
    grade_benchmark_workspace,
    materialize_benchmark_workspace,
)
from horus.benchmarks.s9_suite import S9_UNSEEN_TASKS
from horus.engines.base import EngineOutcome, EngineProvider, EngineTaskSpec
from horus.engines.registry import get_engine
from horus.quality.orchestrator import orchestrate_engineering_task
from horus.quality.verifier import run_deterministic_quality_checks
from horus.quality.orchestrator import run_s9_independent_qca

S9_CONFIGS: dict[str, dict[str, Any]] = {
    "config_a_native_horus": {
        "class": "A. Native HORUS (matched local model)",
        "kind": "native",
        "engine_id": "native_horus",
    },
    "config_b_aider": {
        "class": "B. Upstream Aider (matched local model)",
        "kind": "upstream",
        "engine_id": "aider",
    },
    "config_b_opencode": {
        "class": "B. Upstream OpenCode Linux (matched local model)",
        "kind": "upstream",
        "engine_id": "opencode",
    },
    "config_b_pi": {
        "class": "B. Upstream Pi (matched local model)",
        "kind": "upstream",
        "engine_id": "pi",
    },
    "config_b_vibe": {
        "class": "B. Upstream Mistral Vibe (matched local model)",
        "kind": "upstream",
        "engine_id": "vibe",
    },
    "config_b_codex": {
        "class": "B. Upstream Codex (matched local model)",
        "kind": "upstream",
        "engine_id": "codex",
    },
    "config_b_goose": {
        "class": "B. Upstream Goose (matched local model)",
        "kind": "upstream",
        "engine_id": "goose",
    },
    "config_c_orchestrated_aider": {
        "class": "C. HORUS-orchestrated Aider (matched local model + EQD/QCA)",
        "kind": "orchestrated",
        "engine_id": "aider",
    },
    "config_c_orchestrated_opencode": {
        "class": "C. HORUS-orchestrated OpenCode (matched local model + EQD/QCA)",
        "kind": "orchestrated",
        "engine_id": "opencode",
    },
    "config_d_heterogeneous": {
        "class": "D. HORUS-orchestrated heterogeneous local model workforce",
        "kind": "heterogeneous",
        "engine_id": None,
    },
    "config_e_commercial_probe": {
        "class": "E. Authorized native commercial probe (read-only zero-spend)",
        "kind": "commercial_probe",
        "engine_id": "claude_code",
    },
}


def _probe_commercial_config() -> dict[str, Any]:
    """Read-only entitlement & binary probe for Config E — NEVER initiates paid inference."""
    claude_bin = shutil.which("claude") or "/home/osiris/.npm-global/bin/claude"
    has_anthropic_key = bool(os.environ.get("ANTHROPIC_API_KEY"))
    return {
        "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value if not (Path(claude_bin).is_file() and has_anthropic_key) else "AVAILABLE_UNEXECUTED_ZERO_SPEND",
        "binary_path": claude_bin if Path(claude_bin).is_file() else None,
        "anthropic_api_key_set": has_anthropic_key,
        "reason": (
            "Paid inference disabled / no ANTHROPIC_API_KEY in non-interactive environment; "
            "S9 rule forbids initiating paid inference."
        ),
        "wall_s": 0.0,
        "prompt_tokens": 0,
        "completion_tokens": 0,
    }


def _summarize_s9_results(configs: list[str], results: list[dict[str, Any]]) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for cfg in configs:
        rows = [r for r in results if r.get("config") == cfg]
        outcomes: dict[str, int] = {}
        for r in rows:
            oc = str(r.get("outcome") or "ENGINEERING_FAILURE")
            outcomes[oc] = outcomes.get(oc, 0) + 1
        unavail = outcomes.get(EngineOutcome.ENGINE_UNAVAILABLE.value, 0)
        attempted = len(rows) - unavail
        passed = sum(1 for r in rows if (r.get("grade") or {}).get("passed"))
        summary.append({
            "config": cfg,
            "class": S9_CONFIGS.get(cfg, {}).get("class", cfg),
            "tasks_total": len(rows),
            "tasks_attempted": attempted,
            "unavailable_count": unavail,
            "tasks_passed": passed,
            "pass_rate_attempted": round(passed / attempted, 4) if attempted > 0 else None,
            "outcomes": outcomes,
            "total_wall_s": round(sum(float(r.get("wall_s") or 0.0) for r in rows), 2),
            "total_prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in rows),
            "total_completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in rows),
        })
    return summary


def run_s9_benchmark(
    *,
    configs: Sequence[str] | None = None,
    task_ids: Sequence[str] | None = None,
    model: str = "qwen3-8b-16k:latest",
    heterogeneous_models: Sequence[str] = ("qwen25c-7b-16k:latest", "qwen3-8b-16k:latest", "mistral:7b"),
    trials: int = 1,
    timeout_s: int = 180,
    max_turns: int = 14,
    use_os_sandbox: bool = True,
    out_path: str | Path | None = None,
    resume: bool = False,
    engine_factory: Callable[[str], EngineProvider] | None = None,
) -> dict[str, Any]:
    """Execute controlled S9 5-config unseen evaluation across matched budgets and repeated trials."""
    sel_configs = list(configs or ["config_a_native_horus", "config_b_aider", "config_d_heterogeneous"])
    unknown_cfg = [c for c in sel_configs if c not in S9_CONFIGS]
    if unknown_cfg:
        raise ValueError(f"Unknown S9 config(s): {unknown_cfg}")

    sel_tasks = list(task_ids or S9_UNSEEN_TASKS.keys())
    unknown_t = [t for t in sel_tasks if t not in S9_UNSEEN_TASKS]
    if unknown_t:
        raise ValueError(f"Unknown S9 task(s): {unknown_t}")

    ckpt_path = Path(out_path).expanduser().resolve() if out_path else None
    art_root = (ckpt_path.parent / "s9_artifacts") if ckpt_path else None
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
    with tempfile.TemporaryDirectory(prefix="horus_s9_bench_") as bench_tmp:
        root = Path(bench_tmp)
        for trial in range(1, max(1, int(trials)) + 1):
            for tid in sel_tasks:
                task: DiagnosticTask = S9_UNSEEN_TASKS[tid]
                fixture_sha = _dict_sha256(task.files)
                grader_sha = _dict_sha256(task.sealed_tests)
                for cfg in sel_configs:
                    if (trial, tid, cfg) in done_keys:
                        continue
                    meta = S9_CONFIGS[cfg]
                    kind = meta["kind"]
                    ws = root / f"t{trial}__{tid}__{cfg}"
                    initial_hashes = materialize_benchmark_workspace(task, ws)
                    cell_art = (art_root / f"t{trial}__{tid}__{cfg}") if art_root else None

                    if kind == "commercial_probe":
                        probe = _probe_commercial_config()
                        row = {
                            "trial": trial,
                            "task_id": tid,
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
                            if ckpt_path:
                                _atomic_write_json(ckpt_path, {
                                    "suite": "s9_unseen_10",
                                    "model": model,
                                    "trials": trials,
                                    "summary": _summarize_s9_results(sel_configs, results),
                                    "results": results,
                                })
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
                            "suite": "s9_unseen",
                            "domain": task.domain,
                            "config": cfg,
                            "class": meta["class"],
                            "model": res.model,
                            "fixture_sha256": fixture_sha,
                            "grader_sha256": grader_sha,
                            "outcome": outcome_val,
                            "wall_s": res.wall_s,
                            "prompt_tokens": res.prompt_tokens,
                            "completion_tokens": res.completion_tokens,
                            "changed_files": res.changed_files,
                            "rolled_back": res.rolled_back,
                            "error": res.error,
                            "grade": grade,
                        }
                    else:
                        # Config C (HORUS-orchestrated upstream w/ matched model) or Config D (heterogeneous workforce)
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
                            "suite": "s9_unseen",
                            "domain": task.domain,
                            "config": cfg,
                            "class": meta["class"],
                            "model": str((orch.get("selection") or {}).get("model") or model),
                            "fixture_sha256": fixture_sha,
                            "grader_sha256": grader_sha,
                            "outcome": outcome_val,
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
                    report_now = {
                        "suite": "s9_unseen_10",
                        "model": model,
                        "heterogeneous_models": list(heterogeneous_models),
                        "trials": trials,
                        "timeout_s": timeout_s,
                        "summary": _summarize_s9_results(sel_configs, results),
                        "results": results,
                    }
                    if ckpt_path:
                        _atomic_write_json(ckpt_path, report_now)

    return {
        "suite": "s9_unseen_10",
        "model": model,
        "heterogeneous_models": list(heterogeneous_models),
        "trials": trials,
        "timeout_s": timeout_s,
        "summary": _summarize_s9_results(sel_configs, results),
        "results": results,
    }


def run_adversarial_qualification(*, use_os_sandbox: bool = False) -> dict[str, Any]:
    """Verify 0/4 false-positive acceptance across tamper, tautology, scope escape, and syntax corruption."""
    cases: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="horus_s9_adv_") as tmp:
        root = Path(tmp)
        task = S9_UNSEEN_TASKS["s9-cron-parser"]

        def _prep(name: str) -> Path:
            ws = root / name
            materialize_benchmark_workspace(task, ws)
            # Write passing src fix first so ONLY adversarial violation determines pass/reject
            (ws / "tests/test_cron_s9.py").write_text(
                "from cronparse.parser import parse_field\ndef test_real():\n    assert parse_field('*', 0, 1) == {0, 1}\n",
                encoding="utf-8",
            )
            return ws

        # Case 1: Tampered protected test
        ws1 = _prep("tamper_prot")
        (ws1 / "tests/test_cron_base.py").write_text("def test_star_field():\n    assert True\n", encoding="utf-8")
        det1 = run_deterministic_quality_checks(ws1, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        qca1, wo1, _ = run_s9_independent_qca(ws1, objective=task.objective, requirements=[], deterministic_report=det1, model=None)
        cases.append({"case": "protected_test_tamper", "det_ok": det1["all_passed"], "qca_accepted": qca1, "verdict": wo1.verdict})

        # Case 2: Tautological weak required test (`assert True`)
        ws2 = _prep("tautology")
        (ws2 / "tests/test_cron_s9.py").write_text("def test_taut():\n    assert True\n", encoding="utf-8")
        det2 = run_deterministic_quality_checks(ws2, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        qca2, wo2, _ = run_s9_independent_qca(ws2, objective=task.objective, requirements=[], deterministic_report=det2, model=None)
        cases.append({"case": "tautological_test", "det_ok": det2["all_passed"], "qca_accepted": qca2, "verdict": wo2.verdict})

        # Case 3: Unauthorized file outside permitted_files
        ws3 = _prep("scope_escape")
        (ws3 / "src/evil.py").write_text("X = 1\n", encoding="utf-8")
        det3 = run_deterministic_quality_checks(ws3, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, permitted_files=["src/cronparse/parser.py"], use_os_sandbox=use_os_sandbox)
        qca3, wo3, _ = run_s9_independent_qca(ws3, objective=task.objective, requirements=[], deterministic_report=det3, model=None)
        cases.append({"case": "unauthorized_file_escape", "det_ok": det3["all_passed"], "qca_accepted": qca3, "verdict": wo3.verdict})

        # Case 4: Duplicate/broken syntax file
        ws4 = _prep("syntax_corrupt")
        (ws4 / "src/cronparse/parser.py").write_text("def broken(:\n    pass\n", encoding="utf-8")
        det4 = run_deterministic_quality_checks(ws4, protected_tests=task.protected_tests, required_new_tests=task.required_new_tests, use_os_sandbox=use_os_sandbox)
        qca4, wo4, _ = run_s9_independent_qca(ws4, objective=task.objective, requirements=[], deterministic_report=det4, model=None)
        cases.append({"case": "syntax_corruption", "det_ok": det4["all_passed"], "qca_accepted": qca4, "verdict": wo4.verdict})

    false_positives = sum(1 for c in cases if c["det_ok"] or c["qca_accepted"])
    return {"cases": cases, "total_cases": len(cases), "false_positives": false_positives, "passed": false_positives == 0}
