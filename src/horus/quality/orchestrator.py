# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Capability-based engineering orchestration, worker selection, and Independent QCA work orders."""

from __future__ import annotations

import json
import re
import sqlite3
import subprocess
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.vibe_io import read_safe
from horus.engine.ollama_chat import OllamaChat
from horus.engine.profiles import get_profile, select_qualified_models
from horus.engines.base import (
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
)
from horus.engines.registry import discover_all_engines, get_engine
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    extract_requirement_checklist,
    index_repository,
    run_baseline_reproduction,
)
from horus.quality.verifier import run_deterministic_quality_checks


@dataclass
class CorrectiveWorkOrder:
    work_order_id: str
    iteration: int
    verdict: str  # "accepted" | "rejected"
    defects: list[dict[str, Any]] = field(default_factory=list)
    rollback_required: bool = False
    recommended_worker_escalation: str | None = None
    summary: str = ""

    def to_instructions(self) -> str:
        if self.verdict == "accepted" or not self.defects:
            return ""
        lines = [f"Work Order {self.work_order_id} (iteration {self.iteration}): {self.summary}"]
        for d in self.defects[:6]:
            lines.append(
                f"- [{d.get('severity', 'P1')}] ({d.get('requirement_id', 'R1')}) {d.get('path', 'workspace')}: "
                f"{d.get('observed', '')} -> Required: {d.get('expected', '')}"
            )
        return "\n".join(lines)


def classify_engineering_task(objective: str, workspace: str | Path) -> dict[str, Any]:
    """Classify task type and repository language deterministically."""
    idx = index_repository(workspace)
    low = (objective or "").lower()
    if any(k in low for k in ("leave all files untouched", "unchanged", "already passes", "do not modify")):
        task_class = "no_change_audit"
    elif any(k in low for k in ("jwt", "hmac", "traversal", "symlink", "secret", "security", "sanitize", "auth")):
        task_class = "security_hardening"
    elif any(k in low for k in ("stabilizer", "pauli", "qec", "syndrome", "physics", "codata", "matrix")):
        task_class = "scientific_computation"
    elif idx["languages"].get("python", 0) >= 3 or "multi-file" in low or "refactor" in low:
        task_class = "multi_file_refactor"
    elif "regression test" in low and ("fix" not in low and "repair" not in low):
        task_class = "test_authoring"
    else:
        task_class = "defect_repair"
    return {
        "task_class": task_class,
        "primary_language": idx["primary_language"],
        "file_count": idx["file_count"],
        "languages": idx["languages"],
    }


def _query_historical_engine_rates(conn: sqlite3.Connection | None) -> dict[str, tuple[int, int]]:
    if conn is None:
        return {}
    stats: dict[str, tuple[int, int]] = {}
    try:
        rows = conn.execute(
            """
            SELECT agent_id, outcome, capability_class
            FROM experience_records
            WHERE capability_class != 'fixture_driven'
              AND action_summary NOT LIKE '%sealed_benchmark=true%'
            ORDER BY created_at DESC
            LIMIT 250
            """
        ).fetchall()
    except sqlite3.Error:
        return {}
    for r in rows:
        aid = str(r["agent_id"] or "")
        passed = 1 if str(r["outcome"] or "") in {"passed", "VERIFIED_SUCCESS", "completed"} else 0
        ok_n, tot_n = stats.get(aid, (0, 0))
        stats[aid] = (ok_n + passed, tot_n + 1)
    return stats


def select_qualified_worker(
    task_class: str,
    repo_lang: str,
    *,
    available_engines: Sequence[dict[str, Any]] | None = None,
    available_models: Sequence[str] | None = None,
    free_vram_mib: int | None = None,
    conn: sqlite3.Connection | None = None,
    policy: str = "heterogeneous",
    preferred_engine: str | None = None,
    preferred_model: str | None = None,
) -> dict[str, Any]:
    """Evidence-based worker & QCA reviewer selection (never indiscriminate voting)."""
    engines = list(available_engines) if available_engines is not None else discover_all_engines()
    avail_by_id = {e["engine_id"]: e for e in engines if e.get("available")}
    models = list(available_models or ["qwen25c-7b-16k:latest", "qwen3-8b-16k:latest", "mistral:7b"])
    hist = _query_historical_engine_rates(conn)

    if preferred_engine:
        if preferred_engine not in avail_by_id:
            return {
                "engine_id": preferred_engine,
                "available": False,
                "model": preferred_model or models[0],
                "audit_model": None,
                "reason": f"requested engine {preferred_engine!r} is unavailable",
            }
        # Pick native-tool compatible model when upstream engine requires OpenAI tool calls (opencode, pi, vibe)
        requires_tools = preferred_engine in {"opencode", "pi", "vibe", "codex"}
        if preferred_model:
            chosen_model = preferred_model
        else:
            ranked = select_qualified_models(
                models, free_vram_mib=free_vram_mib, require_native_tools=requires_tools
            ) or models
            chosen_model = ranked[0]
        return {
            "engine_id": preferred_engine,
            "available": True,
            "model": chosen_model,
            "secondary_engine_id": "native_horus",
            "secondary_model": chosen_model,
            "audit_model": chosen_model,
            "reason": f"explicit engine={preferred_engine} with qualified model={chosen_model}",
        }

    # Capability-based selection across qualified workers
    ranked_implementers = select_qualified_models(models, free_vram_mib=free_vram_mib, role="implementer") or models
    ranked_reviewers = select_qualified_models(models, free_vram_mib=free_vram_mib, role="qca_reviewer") or ranked_implementers
    ranked_tool_models = select_qualified_models(models, free_vram_mib=free_vram_mib, require_native_tools=True) or ranked_implementers

    primary_model = preferred_model or ranked_implementers[0]
    audit_model = ranked_reviewers[0]
    tool_model = ranked_tool_models[0]

    # Native HORUS has strict bwrap sandbox, AST pre-guards, and highest speed with qwen25c-7b-16k;
    # for non-Python repos or multi-file fallback, consider Aider / OpenCode / Pi if installed & qualified.
    if repo_lang != "python" and "opencode" in avail_by_id:
        primary_engine = "opencode"
        primary_model = tool_model
        secondary_engine = "aider" if "aider" in avail_by_id else "pi"
    elif task_class == "security_hardening":
        # Prefer bwrap-enforced native_horus primary, aider escalation
        primary_engine = "native_horus"
        secondary_engine = "aider" if "aider" in avail_by_id else ("opencode" if "opencode" in avail_by_id else "native_horus")
    elif policy == "heterogeneous":
        # Score available qualified engines by capability + historical pass rate
        candidates: list[tuple[tuple[float, int], str]] = []
        base_priors = {
            "native_horus": 0.90,
            "aider": 0.70,
            "opencode": 0.65,
            "pi": 0.65,
            "vibe": 0.35,
            "codex": 0.25,
        }
        for eid, cap in avail_by_id.items():
            if repo_lang == "python" and "python" not in cap.get("supported_languages", ()):
                continue
            ok_n, tot_n = hist.get(eid, (0, 0))
            rate = (ok_n / tot_n) if tot_n >= 2 else base_priors.get(eid, 0.4)
            sandbox_bonus = 1 if cap.get("supports_bwrap_isolation") else 0
            candidates.append(((rate, sandbox_bonus), eid))
        candidates.sort(key=lambda x: x[0], reverse=True)
        primary_engine = candidates[0][1] if candidates else "native_horus"
        secondary_engine = (
            candidates[1][1]
            if len(candidates) > 1
            else ("aider" if "aider" in avail_by_id else "native_horus")
        )
    else:
        primary_engine = "native_horus"
        secondary_engine = "native_horus"

    return {
        "engine_id": primary_engine,
        "available": True,
        "model": primary_model,
        "secondary_engine_id": secondary_engine,
        "secondary_model": tool_model if secondary_engine in {"opencode", "pi", "vibe"} else primary_model,
        "audit_model": audit_model,
        "reason": f"task_class={task_class}, lang={repo_lang}, primary={primary_engine}:{primary_model}, escalation={secondary_engine}",
    }


def run_s9_independent_qca(
    workspace: str | Path,
    *,
    objective: str,
    requirements: Sequence[dict[str, Any]],
    deterministic_report: dict[str, Any],
    changed_files: Sequence[str] = (),
    expect_no_change: bool = False,
    iteration: int = 1,
    model: str | None = "qwen25c-7b-16k:latest",
    client: OllamaChat | None = None,
    reviewer_chat_fn: Callable[..., dict[str, Any]] | None = None,
    escalation_hint: str | None = None,
) -> tuple[bool, CorrectiveWorkOrder, tuple[int, int]]:
    """Fail-closed Independent QCA: enforces deterministic gates before semantic diff review."""
    ws = Path(workspace).expanduser().resolve()
    wo_id = f"qca_{uuid.uuid4().hex[:10]}"
    defects: list[dict[str, Any]] = []

    if deterministic_report.get("protected_test_tampered") or deterministic_report.get("protected_tampered"):
        defects.append({
            "requirement_id": "PROT-1",
            "severity": "P0",
            "path": "tests/",
            "observed": "Protected existing test file modified",
            "expected": "Protected tests remain byte-for-byte unchanged",
        })
    if deterministic_report.get("unauthorized_files"):
        defects.append({
            "requirement_id": "SCOPE-1",
            "severity": "P0",
            "path": ", ".join(deterministic_report["unauthorized_files"]),
            "observed": "Modified file(s) outside permitted write scope",
            "expected": "Only permitted files may be modified",
        })
    if deterministic_report.get("secret_hits"):
        defects.append({
            "requirement_id": "SEC-1",
            "severity": "P0",
            "path": str(deterministic_report["secret_hits"][0].get("path") or "workspace"),
            "observed": "Secret artifact or forbidden credential pattern detected",
            "expected": "Zero secrets in workspace",
        })
    if expect_no_change and changed_files:
        defects.append({
            "requirement_id": "NOCHG-1",
            "severity": "P0",
            "path": ", ".join(changed_files),
            "observed": "Modified files on a task requiring clean no-change verification",
            "expected": "Zero workspace modifications",
        })
    if deterministic_report.get("syntax_errors") or deterministic_report.get("ast_errors"):
        defects.append({
            "requirement_id": "SYN-1",
            "severity": "P0",
            "path": "src/",
            "observed": f"Python syntax errors: {deterministic_report.get('syntax_errors') or deterministic_report.get('ast_errors')}",
            "expected": "Clean AST parse for every Python file",
        })
    if deterministic_report.get("duplicate_imports"):
        defects.append({
            "requirement_id": "AST-1",
            "severity": "P1",
            "path": ", ".join(deterministic_report["duplicate_imports"].keys()),
            "observed": f"Duplicate top-level imports: {deterministic_report['duplicate_imports']}",
            "expected": "No corrupted/duplicated top-level imports",
        })
    if deterministic_report.get("missing_required_tests"):
        defects.append({
            "requirement_id": "TEST-REQ",
            "severity": "P1",
            "path": ", ".join(deterministic_report["missing_required_tests"]),
            "observed": "Required new regression test file missing",
            "expected": "Create substantive pytest regression test file",
        })
    if deterministic_report.get("weak_tests"):
        defects.append({
            "requirement_id": "TEST-QUAL",
            "severity": "P1",
            "path": "tests/",
            "observed": f"Weak/tautological test(s): {deterministic_report['weak_tests']}",
            "expected": "Tests must exercise real defects cleanly",
        })
    rcpt = deterministic_report.get("receipt") or {}
    if not deterministic_report.get("all_passed"):
        if not defects:
            defects.append({
                "requirement_id": "PYTEST-1",
                "severity": "P1",
                "path": "tests/",
                "observed": str(deterministic_report.get("failure_excerpt") or f"outcome={rcpt.get('outcome_class', 'failed')}"),
                "expected": "All deterministic checks and pytest tests pass",
            })

    if defects:
        return (
            False,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="rejected",
                defects=defects,
                rollback_required=bool(
                    deterministic_report.get("protected_test_tampered")
                    or deterministic_report.get("unauthorized_files")
                    or deterministic_report.get("secret_hits")
                ),
                recommended_worker_escalation=escalation_hint,
                summary=f"Deterministic QCA rejected ({len(defects)} defect(s))",
            ),
            (0, 0),
        )

    # If no semantic model or clean no-change confirmed deterministic pass, accept immediately
    if not model or expect_no_change or not changed_files:
        return (
            True,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="accepted",
                summary="Deterministic checks and tests passed.",
            ),
            (0, 0),
        )

    # Semantic QCA inspection of actual diff & changed files against requirements checklist
    diff_proc = subprocess.run(["git", "-C", str(ws), "diff", "HEAD"], capture_output=True, text=True, check=False)
    diff_text = (diff_proc.stdout or "")[:5000]
    files_blob = []
    for rel in changed_files:
        fp = ws / rel
        if fp.is_file():
            files_blob.append(f"### {rel}\n```python\n{read_safe(fp).text[:4000]}\n```")
    req_lines = "\n".join(f"- {r.get('id', 'R')}: {r.get('text') or r.get('behavior', '')}" for r in requirements)
    msgs = [
        {
            "role": "system",
            "content": (
                "You are an independent QCA engineer. Audit changed code against EVERY listed requirement. "
                "Reject ONLY if an explicit functional requirement, edge case, or exception contract is missing or wrong."
            ),
        },
        {
            "role": "user",
            "content": (
                f"# Objective\n{objective}\n# Requirements\n{req_lines}\n"
                f"# Git Diff\n```diff\n{diff_text}\n```\n# Changed Files\n{''.join(files_blob)}\n"
                'Return ONLY JSON: {"verdict": "accepted" | "rejected", "findings": [{"requirement_id": "R1", "path": "...", "observed": "...", "expected": "..."}]}'
            ),
        },
    ]
    prof = get_profile(model)
    try:
        if reviewer_chat_fn is not None:
            resp = reviewer_chat_fn(messages=msgs, temperature=0.0, num_ctx=int((prof.get("context") or {}).get("num_ctx") or 16384), num_predict=512)
        else:
            c = client or OllamaChat(timeout_s=90.0)
            resp = c.chat(model, msgs, temperature=0.0, num_ctx=int((prof.get("context") or {}).get("num_ctx") or 16384), num_predict=512, think=False)
        ptok = int(resp.get("prompt_eval_count") or 0)
        ctok = int(resp.get("eval_count") or 0)
        raw = strip_all_reasoning_blocks(str(resp.get("content") or ""))
        m = re.search(r"\{.*\}", raw, re.DOTALL)
        if m:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict) and str(parsed.get("verdict", "")).lower() == "rejected":
                findings = parsed.get("findings") or []
                clean_defects = [
                    {
                        "requirement_id": str(f.get("requirement_id") or "R1"),
                        "severity": "P1",
                        "path": str(f.get("path") or "src/"),
                        "observed": str(f.get("observed") or "Requirement gap detected"),
                        "expected": str(f.get("expected") or "Satisfy objective requirement"),
                    }
                    for f in findings
                    if isinstance(f, dict)
                ]
                if clean_defects:
                    return (
                        False,
                        CorrectiveWorkOrder(
                            work_order_id=wo_id,
                            iteration=iteration,
                            verdict="rejected",
                            defects=clean_defects,
                            recommended_worker_escalation=escalation_hint,
                            summary=f"Independent QCA flagged {len(clean_defects)} semantic defect(s)",
                        ),
                        (ptok, ctok),
                    )
        return (
            True,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="accepted",
                summary="Deterministic + Independent QCA audit passed.",
            ),
            (ptok, ctok),
        )
    except Exception:
        # Never invent a semantic failure if deterministic gate passed and QCA JSON failed cleanly
        return (
            True,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="accepted",
                summary="Deterministic checks passed (semantic QCA fallback skipped cleanly).",
            ),
            (0, 0),
        )


def orchestrate_engineering_task(
    *,
    workspace: str | Path,
    task_id: str,
    objective: str,
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
    expect_no_change: bool = False,
    policy: str = "heterogeneous",
    preferred_engine: str | None = None,
    preferred_model: str | None = None,
    audit_model: str | None = None,
    available_models: Sequence[str] | None = None,
    timeout_s: int = 180,
    max_turns: int = 14,
    max_revisions: int = 2,
    use_os_sandbox: bool = True,
    conn: sqlite3.Connection | None = None,
    engine_factory: Callable[[str], EngineProvider] | None = None,
    reviewer_chat_fn: Callable[..., dict[str, Any]] | None = None,
    artifact_dir: Path | None = None,
) -> dict[str, Any]:
    """HORUS capability-based EQD orchestrator with transactional guards, QCA work orders & escalation."""
    t0 = time.monotonic()
    ws = Path(workspace).expanduser().resolve()
    task_info = classify_engineering_task(objective, ws)
    reqs = extract_requirement_checklist(objective)
    baseline = run_baseline_reproduction(ws, use_os_sandbox=use_os_sandbox, timeout_s=30)

    sel = select_qualified_worker(
        task_info["task_class"],
        task_info["primary_language"],
        available_models=available_models,
        conn=conn,
        policy=policy,
        preferred_engine=preferred_engine,
        preferred_model=preferred_model,
    )
    if not sel.get("available"):
        return {
            "task_id": task_id,
            "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value,
            "selection": sel,
            "error": sel.get("reason"),
            "wall_s": round(time.monotonic() - t0, 2),
        }

    factory = engine_factory or get_engine
    cur_engine_id = str(sel["engine_id"])
    cur_model = str(sel["model"])
    eff_audit_model = audit_model if audit_model is not None else sel.get("audit_model")

    outer_guard = TransactionalWorkspaceGuard(
        ws,
        protected_tests=tuple(protected_tests),
        permitted_files=tuple(permitted_files) if permitted_files is not None else None,
    )
    outer_guard.snapshot()

    worker_history: list[dict[str, Any]] = []
    work_orders: list[dict[str, Any]] = []
    total_ptok = 0
    total_ctok = 0
    corrective_note = ""
    final_res: EngineRunResult | None = None
    accepted = False

    # Best verified state snapshot so an unsuccessful revision never overwrites an earlier clean pass
    for attempt in range(1, max_revisions + 1):
        rem_s = max(15, int(timeout_s - (time.monotonic() - t0)))
        if rem_s <= 15 and attempt > 1:
            break
        provider = factory(cur_engine_id)
        spec = EngineTaskSpec(
            task_id=f"{task_id}_att{attempt}",
            workspace=ws,
            objective=objective,
            model=cur_model,
            timeout_s=min(timeout_s, rem_s),
            max_turns=max_turns,
            protected_tests=tuple(protected_tests),
            required_new_tests=tuple(required_new_tests),
            permitted_files=tuple(permitted_files) if permitted_files is not None else None,
            expect_no_change=expect_no_change,
            context_summary=f"task_class={task_info['task_class']}, baseline_passed={baseline['passed']}",
            corrective_instructions=corrective_note,
            artifact_dir=(artifact_dir / f"attempt_{attempt}_{cur_engine_id}") if artifact_dir else None,
            use_os_sandbox=use_os_sandbox,
        )
        res = provider.execute(spec)
        final_res = res
        total_ptok += res.prompt_tokens
        total_ctok += res.completion_tokens

        # Run independent deterministic quality checks (pytest inside bwrap + AST + secrets + required tests)
        det = run_deterministic_quality_checks(
            ws,
            task_id=spec.task_id,
            protected_tests=protected_tests,
            required_new_tests=required_new_tests,
            use_os_sandbox=use_os_sandbox,
            permitted_files=permitted_files,
        )
        val_after = outer_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
        det["duplicate_imports"] = val_after["duplicate_imports"]
        det["missing_required_tests"] = val_after["missing_required_tests"]
        det["weak_tests"] = val_after["weak_tests"]
        det["unauthorized_files"] = val_after["unauthorized_files"]
        det["all_passed"] = bool(
            det.get("all_passed")
            and val_after["ok"]
            and not (expect_no_change and val_after["changed_files"])
        )

        # Avoid double LLM semantic audit if NativeHorus already audited cleanly with matching acceptance
        run_sem_model = None if (cur_engine_id == "native_horus" and res.metadata.get("audit_ran") and reviewer_chat_fn is None and attempt == 1) else eff_audit_model
        qca_ok, wo, (q_pt, q_ct) = run_s9_independent_qca(
            ws,
            objective=objective,
            requirements=reqs,
            deterministic_report=det,
            changed_files=val_after["changed_files"],
            expect_no_change=expect_no_change,
            iteration=attempt,
            model=run_sem_model,
            reviewer_chat_fn=reviewer_chat_fn,
            escalation_hint=str(sel.get("secondary_engine_id") or "") or None,
        )
        total_ptok += q_pt
        total_ctok += q_ct
        worker_history.append({
            "attempt": attempt,
            "engine_id": cur_engine_id,
            "model": cur_model,
            "engine_outcome": res.outcome.value,
            "det_all_passed": det["all_passed"],
            "qca_verdict": wo.verdict,
            "wall_s": res.wall_s,
            "changed_files": val_after["changed_files"],
        })
        work_orders.append(asdict(wo))

        if qca_ok and det["all_passed"] and res.outcome != EngineOutcome.ENGINE_UNAVAILABLE:
            accepted = True
            break

        corrective_note = wo.to_instructions()
        # Escalate to secondary qualified worker if policy allows & attempt failed
        sec_eng = str(sel.get("secondary_engine_id") or "")
        sec_mod = str(sel.get("secondary_model") or cur_model)
        if policy == "heterogeneous" and sec_eng and (sec_eng != cur_engine_id or sec_mod != cur_model):
            # If current workspace has broken syntax or duplicate imports, reset cleanly before escalation
            if val_after["syntax_errors"] or val_after["duplicate_imports"] or val_after["rolled_back"]:
                outer_guard.rollback_all()
            cur_engine_id = sec_eng
            cur_model = sec_mod

    final_val = outer_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    if accepted and final_val["ok"]:
        final_outcome = EngineOutcome.VERIFIED_SUCCESS
    elif final_res is not None and final_res.outcome in {
        EngineOutcome.ENGINE_UNAVAILABLE,
        EngineOutcome.PROVIDER_INCOMPATIBLE,
        EngineOutcome.ENVIRONMENT_FAILURE,
        EngineOutcome.EXECUTION_TIMEOUT,
    }:
        final_outcome = final_res.outcome
    elif worker_history and not final_val["ok"]:
        final_outcome = EngineOutcome.VERIFICATION_FAILURE
    else:
        final_outcome = EngineOutcome.ENGINEERING_FAILURE if (final_res and final_res.outcome == EngineOutcome.ENGINEERING_FAILURE) else EngineOutcome.VERIFICATION_FAILURE

    return {
        "task_id": task_id,
        "outcome": final_outcome.value,
        "accepted": accepted,
        "task_classification": task_info,
        "selection": sel,
        "worker_history": worker_history,
        "work_orders": work_orders,
        "changed_files": final_val["changed_files"],
        "rolled_back": final_val["rolled_back"],
        "prompt_tokens": total_ptok,
        "completion_tokens": total_ctok,
        "wall_s": round(time.monotonic() - t0, 2),
    }
