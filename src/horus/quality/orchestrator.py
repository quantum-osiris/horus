# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Engineering Quality Dispatcher (EQD) & Independent Quality Control Agent (QCA).

Separates orchestration intelligence from implementation intelligence:
- Retains complete objective, repository state, requirements, acceptance criteria,
  resource budgets, prior failures, outstanding obligations, and verification evidence.
- Selects workers using measured THOTH task-specific competency and verified historical
  pass rates rather than model reputation or parameter count.
- Enforces bounded redispatch following independently diagnosed causal failures while
  preventing budget-starved escalations and preserving the best verified snapshot.
- Maintains independent QCA authority over verification and acceptance (`ACCEPTANCE`
  requires a tamper-evident `VerificationReceipt` and `qca_verdict == "accepted"`).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import subprocess
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from horus.workspace_scan import git_read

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
from horus.missions.authorization import MissionStore
from horus.missions.capabilities import (
    CAPABILITY_DENIED,
    NO_QUALIFIED_ENGINE,
    ActionRequest,
    ActionResult,
    authorize_action,
)
from horus.missions.enforcement import worker_mission
from horus.missions.lifecycle import MissionState
from horus.missions.manifest import validate_manifest
from horus.protocol.assignments import Assignment
from horus.quality.acceptance import (
    AcceptanceLifecycleState,
    LifecycleTracker,
    OperatorAcceptanceTests,
    compute_live_workspace_digest,
    finalize_repository_acceptance,
    independent_evidence_gap,
)
from horus.quality.diagnostics import (
    CausalFailureMechanism,
    compute_failure_signature,
    compute_workspace_semantic_sha256,
    detect_non_progressing_execution,
    diagnose_execution_row,
    is_adapter_pollution_path,
    localize_pytest_failures,
    resolve_python_symbol_at_line,
)
from horus.quality.pqe import compute_workspace_tree_sha256, run_static_analysis_procedure
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    extract_requirement_checklist,
    index_repository,
    requested_regression_tests,
    run_baseline_reproduction,
)
from horus.quality.state_machine import (
    EngineeringProcedureEngine,
    ProcedureState,
    ProcedureTransitionError,
    TransitionEvidence,
)
from horus.quality.verifier import run_deterministic_quality_checks
from horus.thoth.competencies import inspect_pairing_qualifications, score_pairing_for_task_class


class RecoveryStrategy(StrEnum):
    """Bounded deterministic corrective strategies changing engineering approach across retries (ACT-04)."""

    DIRECT_CONTRACT_SYNTHESIS = "direct_contract_synthesis"
    LOCALIZED_SYMBOL_REPAIR = "localized_symbol_repair"
    CANDIDATE_TEST_ALIGNMENT_AUDIT = "candidate_test_alignment_audit"
    CLEAN_BASELINE_DECOMPOSITION = "clean_baseline_decomposition"


def select_recovery_strategy(
    iteration: int,
    *,
    non_progress_info: dict[str, Any] | None = None,
    only_test_fault: bool = False,
) -> str:
    """Deterministically escalate engineering approach rather than repeating identical retries."""
    np_info = non_progress_info or {}
    if only_test_fault:
        return RecoveryStrategy.CANDIDATE_TEST_ALIGNMENT_AUDIT.value
    if np_info.get("repeated_semantic_patch") or iteration >= 3:
        return RecoveryStrategy.CLEAN_BASELINE_DECOMPOSITION.value
    if np_info.get("comment_only_modification") or np_info.get("zero_raw_diff") or iteration >= 2:
        return RecoveryStrategy.LOCALIZED_SYMBOL_REPAIR.value
    return RecoveryStrategy.LOCALIZED_SYMBOL_REPAIR.value


def build_localized_defect(
    workspace: Path,
    *,
    requirement_id: str,
    requirement_text: str = "",
    severity: str = "P1",
    source_file: str = "workspace",
    symbol: str = "",
    line: int = 0,
    observed_behavior: str,
    expected_behavior: str,
    reproduction_procedure: str = "python3 -m pytest tests -q",
    authorized_modification_scope: Sequence[str] = (),
    required_regression_evidence: str = "All protected, candidate, and deterministic AST/pytest checks pass",
) -> dict[str, Any]:
    """Construct a complete 7-field ACT-04 localized defect specification."""
    resolved_sym = symbol.strip() if symbol and symbol.strip() else resolve_python_symbol_at_line(workspace, source_file, line)
    violated_label = f"{requirement_id}: {requirement_text}".strip(": ") if requirement_text else requirement_id
    scope_list = sorted({str(p) for p in authorized_modification_scope if str(p).strip()}) or ([source_file] if source_file != "workspace" else ["src/"])
    return {
        "requirement_id": str(requirement_id),
        "violated_requirement": violated_label,
        "severity": str(severity),
        "path": str(source_file),
        "source_file": str(source_file),
        "symbol": resolved_sym,
        "line": int(line),
        "observed": str(observed_behavior),
        "observed_behavior": str(observed_behavior),
        "expected": str(expected_behavior),
        "expected_behavior": str(expected_behavior),
        "reproduction_procedure": str(reproduction_procedure),
        "authorized_modification_scope": scope_list,
        "required_regression_evidence": str(required_regression_evidence),
    }


def _acceptance_check_defects(
    ws: Path, failed_checks: Sequence[Mapping[str, Any]], det: Mapping[str, Any], required_new_tests: Sequence[str]
) -> list[dict[str, Any]]:
    """Turn independent acceptance checks that failed into defects the next attempt must fix."""
    defects: list[dict[str, Any]] = []
    tests = [str(t) for t in required_new_tests]
    for check in failed_checks:
        name = str(check.get("check") or "")
        if name == "required_new_tests":
            missing = list(det.get("missing_required_tests") or []) or tests
            defects.append(build_localized_defect(
                ws, requirement_id="TEST", requirement_text="Add the regression test the objective asks for",
                source_file=missing[0] if missing else "workspace", symbol="<module>",
                observed_behavior=f"Required regression test missing, empty or not passing: {missing}",
                expected_behavior="Create the file with behavioral pytest tests of the requested behavior that pass on the repaired code",
                reproduction_procedure=f"python3 -m pytest -q {' '.join(missing)}",
                authorized_modification_scope=missing,
                required_regression_evidence="The test collects at least one test and passes on the repaired code",
            ))
        elif name == "required_tests_detect_original_defect":
            for d in det.get("regression_discrimination") or []:
                if d.get("passed"):
                    continue
                rc = d.get("baseline_rc")
                why = (
                    "passes on the original code, so it cannot detect the defect"
                    if rc == 0
                    else f"fails on the original code only because pytest could not import or collect it (exit {rc})"
                    if rc in (2, 3, 4, 5)
                    else f"does not pass on the repaired code (exit {d.get('repaired_rc')})"
                )
                defects.append(build_localized_defect(
                    ws, requirement_id="TEST", requirement_text="The regression test must detect the original defect",
                    source_file=str(d.get("test")), symbol="<module>",
                    observed_behavior=f"`{d.get('test')}` {why}. Original-code run: {str(d.get('baseline_excerpt') or '')[-200:]}",
                    expected_behavior="Assert the requested behavior so the test FAILS on the original code and PASSES on the repaired code",
                    reproduction_procedure=f"python3 -m pytest -q {d.get('test')}",
                    authorized_modification_scope=[str(d.get("test"))],
                    required_regression_evidence="Fails on the original code with a failing assertion; passes on the repaired code",
                ))
        elif name != "advisory_qca_gate":
            defects.append(build_localized_defect(
                ws, requirement_id="ACCEPT", requirement_text=f"Independent check {name}", symbol="<module>",
                observed_behavior=f"Independent acceptance check `{name}` failed",
                expected_behavior=f"`{name}` passes",
            ))
    return defects


@dataclass
class CorrectiveWorkOrder:
    work_order_id: str
    iteration: int
    verdict: str  # "accepted" | "rejected" | "indeterminate"
    defects: list[dict[str, Any]] = field(default_factory=list)
    reproducible_evidence: dict[str, Any] = field(default_factory=dict)
    affected_interfaces: list[str] = field(default_factory=list)
    unmet_requirements: list[str] = field(default_factory=list)
    verification_obligations: list[str] = field(default_factory=list)
    authorized_modification_scope: list[str] = field(default_factory=list)
    recovery_strategy: str = RecoveryStrategy.LOCALIZED_SYMBOL_REPAIR.value
    advisory_model_audit: bool = False
    rejection_codes: list[str] = field(default_factory=list)
    rollback_required: bool = False
    recommended_worker_escalation: str | None = None
    summary: str = ""

    def to_instructions(self) -> str:
        if self.verdict == "accepted" or not self.defects:
            return ""
        lines = [
            f"Work Order {self.work_order_id} (iteration {self.iteration}, verdict={self.verdict}, strategy={self.recovery_strategy}): {self.summary}",
        ]
        if self.authorized_modification_scope:
            lines.append(f"Authorized modification scope ONLY: {self.authorized_modification_scope}")
        if self.affected_interfaces:
            lines.append(f"Affected interfaces: {self.affected_interfaces}")
        if self.unmet_requirements:
            lines.append(f"Unmet requirements: {self.unmet_requirements}")
        for d in self.defects[:6]:
            src_f = d.get("source_file") or d.get("path") or "workspace"
            sym = d.get("symbol") or "<module>"
            viol = d.get("violated_requirement") or d.get("requirement_id") or "R1"
            obs = d.get("observed_behavior") or d.get("observed") or ""
            exp = d.get("expected_behavior") or d.get("expected") or ""
            repro = d.get("reproduction_procedure") or "python3 -m pytest tests -q"
            scope = d.get("authorized_modification_scope") or self.authorized_modification_scope or [src_f]
            reg_ev = d.get("required_regression_evidence") or "Pass sandboxed pytest suite"
            lines.append(
                f"- [{d.get('severity', 'P1')}] Violated Requirement: {viol}\n"
                f"  Target File & Symbol: `{src_f}` :: `{sym}`\n"
                f"  Observed Behavior: {obs}\n"
                f"  Expected Behavior: {exp}\n"
                f"  Reproduction Procedure: `{repro}`\n"
                f"  Authorized Modification Scope: {scope}\n"
                f"  Required Regression Evidence: {reg_ev}"
            )
        if self.verification_obligations:
            lines.append(f"Verification obligations: {self.verification_obligations}")
        lines.append("NOTE: Comment-only, docstring-only, or repeated identical AST edits are rejected as non-progress.")
        return "\n".join(lines)


def _extract_strict_json_payload(raw_text: str, *, done_reason: str | None = None) -> tuple[Any, list[str]]:
    """Parse structured QCA JSON fail-closed without ignoring truncated tails."""
    if str(done_reason or "").strip().lower() == "length":
        return None, ["truncated_json"]
    cleaned = strip_all_reasoning_blocks(str(raw_text or "")).strip()
    if not cleaned:
        return None, ["truncated_json"]
    if "```" in cleaned:
        fence_count = len(re.findall(r"```", cleaned))
        if fence_count % 2 == 1:
            return None, ["truncated_json"]
        m_fence = re.search(r"```(?:json)?\s*\n(.*?)```", cleaned, re.DOTALL)
        if m_fence:
            cleaned = m_fence.group(1).strip()
    start = cleaned.find("{")
    if start == -1:
        return None, ["truncated_json"]
    candidate = cleaned[start:].strip()
    if not candidate.endswith("}"):
        return None, ["truncated_json"]
    try:
        decoder = json.JSONDecoder()
        obj, end_idx = decoder.raw_decode(candidate)
        trailing = candidate[end_idx:].strip()
        if trailing:
            return None, ["invalid_field_types"]
        return obj, []
    except json.JSONDecodeError:
        return None, ["truncated_json"]


def validate_structured_qca_audit(
    raw_text: str,
    requirements: Sequence[dict[str, Any]],
    *,
    workspace: Path,
    authorized_scope: Sequence[str] = (),
    done_reason: str | None = None,
) -> dict[str, Any]:
    """Deterministically validate model-generated QCA JSON fail-closed against all 10 ACT-03 failure modes."""
    req_by_id: dict[str, str] = {}
    for idx, r in enumerate(requirements):
        rid = str(r.get("id") or r.get("req_key") or f"R{idx + 1}").strip()
        if rid:
            req_by_id[rid] = str(r.get("text") or r.get("behavior") or "").strip()
    if not req_by_id:
        req_by_id["R1"] = "Satisfy task engineering objective"
    expected_ids = set(req_by_id.keys())

    parsed, parse_codes = _extract_strict_json_payload(raw_text, done_reason=done_reason)
    if parse_codes:
        return {
            "valid": False,
            "verdict": "indeterminate",
            "rejection_codes": parse_codes,
            "defects": [],
            "requirement_audit": [],
            "advisory_only": True,
        }
    if not isinstance(parsed, dict):
        return {
            "valid": False,
            "verdict": "indeterminate",
            "rejection_codes": ["invalid_field_types"],
            "defects": [],
            "requirement_audit": [],
            "advisory_only": True,
        }

    codes: list[str] = []
    raw_verdict = parsed.get("verdict")
    if not isinstance(raw_verdict, str) or raw_verdict.strip().lower() not in {"accepted", "rejected"}:
        codes.append("invalid_field_types")
        norm_verdict = "indeterminate"
    else:
        norm_verdict = raw_verdict.strip().lower()

    req_audit = parsed.get("requirement_audit")
    raw_findings = parsed.get("findings")
    if raw_findings is not None and not isinstance(raw_findings, list):
        codes.append("invalid_field_types")
        raw_findings = []

    if req_audit is None:
        codes.append("empty_requirement_audit")
        req_audit_list: list[Any] = []
    elif not isinstance(req_audit, list):
        codes.append("invalid_field_types")
        req_audit_list = []
    else:
        req_audit_list = req_audit
        if len(req_audit_list) == 0:
            codes.append("empty_requirement_audit")

    seen_ids: set[str] = set()
    duplicate_ids: set[str] = set()
    unknown_ids: set[str] = set()
    failed_items: list[dict[str, Any]] = []
    normalized_audit: list[dict[str, Any]] = []

    for entry in req_audit_list:
        if not isinstance(entry, dict):
            codes.append("invalid_field_types")
            continue
        rid_val = entry.get("requirement_id")
        met_val = entry.get("met")
        path_val = entry.get("path")
        obs_val = entry.get("observed") if "observed" in entry else entry.get("evidence")
        exp_val = entry.get("expected", "")
        sym_val = entry.get("symbol", "")

        if (
            not isinstance(rid_val, str)
            or not rid_val.strip()
            or not isinstance(met_val, bool)
            or not isinstance(path_val, str)
            or not isinstance(obs_val, str)
            or not isinstance(exp_val, str)
            or not isinstance(sym_val, str)
        ):
            codes.append("invalid_field_types")
            continue

        rid_clean = rid_val.strip()
        if rid_clean in seen_ids:
            duplicate_ids.add(rid_clean)
        seen_ids.add(rid_clean)

        if rid_clean not in expected_ids:
            unknown_ids.add(rid_clean)

        if not path_val.strip() or not obs_val.strip() or (met_val is False and not exp_val.strip()):
            codes.append("missing_evidence")

        norm_item = {
            "requirement_id": rid_clean,
            "met": met_val,
            "path": path_val.strip(),
            "symbol": sym_val.strip(),
            "observed": obs_val.strip(),
            "expected": exp_val.strip(),
        }
        normalized_audit.append(norm_item)
        if met_val is False:
            failed_items.append(norm_item)

    if duplicate_ids:
        codes.append("duplicate_requirement_id")
    if unknown_ids:
        codes.append("unknown_requirement_id")
    missing_ids = expected_ids - seen_ids
    if missing_ids:
        codes.append("missing_requirement_id")

    extra_finding_defects: list[dict[str, Any]] = []
    for f in raw_findings or []:
        if not isinstance(f, dict):
            codes.append("invalid_field_types")
            continue
        f_rid = f.get("requirement_id", "")
        f_path = f.get("path", "")
        f_obs = f.get("observed", "")
        f_exp = f.get("expected", "")
        if not all(isinstance(x, str) for x in (f_rid, f_path, f_obs, f_exp)):
            codes.append("invalid_field_types")
            continue
        if not f_path.strip() or not f_obs.strip() or not f_exp.strip():
            codes.append("missing_evidence")
            continue
        extra_finding_defects.append(
            {
                "requirement_id": f_rid.strip() or next(iter(sorted(expected_ids))),
                "path": f_path.strip(),
                "symbol": str(f.get("symbol") or "").strip(),
                "observed": f_obs.strip(),
                "expected": f_exp.strip(),
            }
        )

    if norm_verdict == "rejected" and not failed_items and not extra_finding_defects:
        codes.append("explicit_rejection_without_findings")
    if norm_verdict == "accepted" and (failed_items or extra_finding_defects):
        codes.append("contradictory_verdict")
    if norm_verdict == "rejected" and normalized_audit and not failed_items and extra_finding_defects:
        # Findings claim rejection while every requirement_audit entry marked met=True
        codes.append("contradictory_verdict")

    dedup_codes = list(dict.fromkeys(codes))
    defects_out: list[dict[str, Any]] = []
    for item in (failed_items or extra_finding_defects):
        rid_k = item["requirement_id"]
        defects_out.append(
            build_localized_defect(
                workspace,
                requirement_id=rid_k,
                requirement_text=req_by_id.get(rid_k, ""),
                severity="P1",
                source_file=item["path"],
                symbol=item.get("symbol", ""),
                observed_behavior=item["observed"],
                expected_behavior=item["expected"] or req_by_id.get(rid_k, "Satisfy objective requirement"),
                reproduction_procedure="python3 -m pytest tests -q",
                authorized_modification_scope=authorized_scope,
                required_regression_evidence=f"Verify {rid_k} passes deterministic and regression checks",
            )
        )

    if dedup_codes:
        # If there are concrete defects alongside contradiction/rejection, classify rejected; otherwise indeterminate
        eff_verdict = (
            "rejected"
            if ("explicit_rejection_without_findings" in dedup_codes or "contradictory_verdict" in dedup_codes or bool(defects_out))
            else "indeterminate"
        )
        if not defects_out:
            first_rid = sorted(missing_ids)[0] if missing_ids else sorted(expected_ids)[0]
            defects_out.append(
                build_localized_defect(
                    workspace,
                    requirement_id=first_rid,
                    requirement_text=req_by_id.get(first_rid, ""),
                    severity="P1",
                    source_file=authorized_scope[0] if authorized_scope else "workspace",
                    symbol="<qca_audit>",
                    observed_behavior=f"Structured QCA audit invalid/incomplete ({', '.join(dedup_codes)})",
                    expected_behavior="Complete, non-contradictory requirement_audit covering every requirement with evidence",
                    reproduction_procedure="horus quality verify --json",
                    authorized_modification_scope=authorized_scope,
                    required_regression_evidence="Complete requirement coverage + deterministic pytest pass",
                )
            )
        return {
            "valid": False,
            "verdict": eff_verdict,
            "rejection_codes": dedup_codes,
            "defects": defects_out,
            "requirement_audit": normalized_audit,
            "advisory_only": True,
        }

    if norm_verdict == "rejected" or defects_out:
        return {
            "valid": True,
            "verdict": "rejected",
            "rejection_codes": [],
            "defects": defects_out,
            "requirement_audit": normalized_audit,
            "advisory_only": True,
        }

    return {
        "valid": True,
        "verdict": "accepted",
        "rejection_codes": [],
        "defects": [],
        "requirement_audit": normalized_audit,
        "advisory_only": True,
    }


@dataclass
class DispatcherLedgerState:
    task_id: str
    objective: str
    repository_state: dict[str, Any]
    requirements: list[dict[str, Any]]
    acceptance_criteria: list[str]
    resource_budgets: dict[str, Any]
    prior_failures: list[dict[str, Any]] = field(default_factory=list)
    outstanding_obligations: list[str] = field(default_factory=list)
    verification_evidence: list[dict[str, Any]] = field(default_factory=list)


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


def _clean_routing_list(values: Sequence[str] | None) -> tuple[str, ...]:
    """Normalize optional manifest routing lists without changing their meaning."""
    if values is None:
        return ()
    if isinstance(values, str):
        values = [values]
    return tuple(dict.fromkeys(str(value).strip() for value in values if str(value).strip()))


THOTH_QUALIFICATION_MIN_SCORE = 0.80


def _qualified_models_for_engine(
    conn: sqlite3.Connection | None,
    engine_id: str,
    models: Sequence[str],
    required: Sequence[str],
    current_model_digests: Mapping[str, str] | None = None,
) -> list[str]:
    """Return models with an active QUALIFIED THOTH row for every required tag.

    Qualification is deliberately model/engine bound.  A qualification for one
    model must not make another model on the same engine dispatchable.  The
    existing THOTH inspector supplies the latest status for each pairing and
    fills missing competencies as UNQUALIFIED.
    """
    if not required:
        return list(models)
    if conn is None:
        return []
    qualified: list[str] = []
    for model in models:
        current_digest = current_model_digests.get(model) if current_model_digests is not None else None
        if current_model_digests is not None and not current_digest:
            continue
        try:
            report = inspect_pairing_qualifications(
                conn,
                engine_id=engine_id,
                model=model,
                current_model_digest=current_digest,
            )
        except Exception:
            # Any qualification inspection inconsistency is unqualified, never
            # an implicit grant.
            continue
        competencies = report.get("competencies") or {}
        if not all(
            (competencies.get(tag) or {}).get("status") == "QUALIFIED"
            for tag in required
        ):
            continue
        # The status alone is not enough when a database was populated outside
        # the qualification service: fixture or non-live rows are not active
        # production qualifications and must never authorize dispatch.
        try:
            provenance_ok = True
            for tag in required:
                row = conn.execute(
                    "SELECT capability_class, is_fixture, verification_receipt_id, model_digest, score"
                    " FROM thoth_engine_competencies"
                    " WHERE engine_id=? AND model=? AND competency=?"
                    " ORDER BY recorded_at DESC LIMIT 1",
                    (engine_id, model, tag),
                ).fetchone()
                if (
                    row is None
                    or row["capability_class"] != "live_inference"
                    or int(row["is_fixture"]) != 0
                    or not str(row["verification_receipt_id"] or "").strip()
                    or float(row["score"]) < THOTH_QUALIFICATION_MIN_SCORE
                    or (current_digest is not None and row["model_digest"] != current_digest)
                ):
                    provenance_ok = False
                    break
            if provenance_ok:
                qualified.append(model)
        except Exception:
            continue
    return qualified


def _worker_matches_routing(
    conn: sqlite3.Connection | None,
    engine_id: str,
    model: str,
    required: Sequence[str],
    allowed: Sequence[str],
    available_engines: Sequence[dict[str, Any]] | None = None,
    available_models: Sequence[str] | None = None,
    current_model_digests: Mapping[str, str] | None = None,
) -> bool:
    try:
        discovered = (
            discover_all_engines() if available_engines is None else list(available_engines)
        )
    except Exception:
        return False
    available_ids = {str(e.get("engine_id")) for e in discovered if e.get("available")}
    if engine_id not in available_ids:
        return False
    if available_models is not None and model not in available_models:
        return False
    if allowed and engine_id not in allowed:
        return False
    if required and model not in _qualified_models_for_engine(
        conn, engine_id, [model], required, current_model_digests
    ):
        return False
    return True


def _no_qualified_selection(
    *,
    preferred_engine: str | None,
    preferred_model: str | None,
    models: Sequence[str],
    required: Sequence[str],
    allowed: Sequence[str],
) -> dict[str, Any]:
    """Structured ACT-07 denial used by both selection and orchestration."""
    rule = (
        "every dispatched engine must be available, allowed by the mission, and "
        "hold active QUALIFIED THOTH status for every required_competencies tag"
    )
    covered_by = (
        f"required_competencies={list(required)}; allowed_engines={list(allowed)}; "
        f"available_models={list(models)}"
    )
    remediation = (
        "operator: qualify an allowed engine/model pairing in THOTH or revise and "
        "re-authorize the mission routing policy; never dispatch an unqualified default prior"
    )
    return {
        "engine_id": preferred_engine or "",
        "available": False,
        "model": preferred_model or (models[0] if models else ""),
        "secondary_engine_id": None,
        "secondary_model": None,
        "audit_model": None,
        "reason": f"no qualified engine satisfies the mission routing policy: {covered_by}",
        "code": NO_QUALIFIED_ENGINE,
        "outcome": CAPABILITY_DENIED,
        "rule": rule,
        "covered_by": covered_by,
        "remediation": remediation,
        "required_competencies": list(required),
        "allowed_engines": list(allowed),
        "allowed": False,
        "replayed": False,
        "recorded_result": None,
    }


def _select_constrained_worker(
    task_class: str,
    repo_lang: str,
    *,
    avail_by_id: dict[str, dict[str, Any]],
    models: Sequence[str],
    free_vram_mib: int | None,
    conn: sqlite3.Connection | None,
    policy: str,
    preferred_engine: str | None,
    preferred_model: str | None,
    required: Sequence[str],
    allowed: Sequence[str],
    current_model_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Select only mission-qualified primary and QCA escalation pairings."""
    allowed_set = set(allowed)
    candidates = {
        engine_id: cap
        for engine_id, cap in avail_by_id.items()
        if not allowed_set or engine_id in allowed_set
    }
    qualified_by_engine: dict[str, list[str]] = {}
    for engine_id in list(candidates):
        qualified_models = _qualified_models_for_engine(
            conn, engine_id, models, required, current_model_digests
        )
        if required and not qualified_models:
            del candidates[engine_id]
            continue
        qualified_by_engine[engine_id] = qualified_models or list(models)

    if not candidates:
        return _no_qualified_selection(
            preferred_engine=preferred_engine,
            preferred_model=preferred_model,
            models=models,
            required=required,
            allowed=allowed,
        )

    preferred_rejected = bool(
        (preferred_engine and preferred_engine not in candidates)
        or (
            preferred_engine
            and preferred_model
            and required
            and preferred_model not in qualified_by_engine.get(preferred_engine, [])
        )
    )

    ranked_implementers = select_qualified_models(
        list(models), free_vram_mib=free_vram_mib, role="implementer"
    ) or list(models)
    ranked_reviewers = select_qualified_models(
        list(models), free_vram_mib=free_vram_mib, role="qca_reviewer"
    ) or ranked_implementers
    ranked_tool_models = select_qualified_models(
        list(models), free_vram_mib=free_vram_mib, require_native_tools=True
    ) or ranked_implementers
    default_primary_model = preferred_model or ranked_implementers[0]
    default_tool_model = ranked_tool_models[0]
    hist = _query_historical_engine_rates(conn)
    base_priors = {
        "native_horus": 0.90,
        "aider": 0.72,
        "opencode": 0.68,
        "pi": 0.65,
        "vibe": 0.35,
        "codex": 0.25,
        "antigravity": 0.25,
    }

    ranked: list[tuple[tuple[float, float, int], str]] = []
    for engine_id, cap in candidates.items():
        if repo_lang == "python" and "python" not in cap.get("supported_languages", ()):
            continue
        model_hint = (
            default_tool_model
            if engine_id in {"opencode", "pi", "vibe", "antigravity"}
            else default_primary_model
        )
        qualified_models = qualified_by_engine[engine_id]
        if model_hint not in qualified_models:
            model_hint = next((m for m in models if m in qualified_models), qualified_models[0])
        ok_n, tot_n = hist.get(engine_id, (0, 0))
        hist_rate = (ok_n / tot_n) if tot_n >= 2 else base_priors.get(engine_id, 0.4)
        comp_score, _ = score_pairing_for_task_class(
            conn, engine_id=engine_id, model=model_hint, task_class=task_class
        )
        eff_rate = (0.6 * comp_score + 0.4 * hist_rate) if comp_score > 0.0 else hist_rate
        sandbox_bonus = 1 if cap.get("supports_bwrap_isolation") else 0
        ranked.append(((eff_rate, comp_score, sandbox_bonus), engine_id))
    ranked.sort(key=lambda item: item[0], reverse=True)
    if not ranked:
        return _no_qualified_selection(
            preferred_engine=preferred_engine,
            preferred_model=preferred_model,
            models=models,
            required=required,
            allowed=allowed,
        )

    ranked_ids = {engine_id for _, engine_id in ranked}
    if preferred_engine and preferred_engine in ranked_ids:
        primary_engine = preferred_engine
        secondary_engine = next(
            (engine_id for _, engine_id in ranked if engine_id != primary_engine),
            primary_engine,
        )
    else:
        primary_engine = ranked[0][1]
        secondary_engine = (
            ranked[1][1]
            if policy == "heterogeneous" and len(ranked) > 1
            else primary_engine
        )

    def choose_model(engine_id: str, hint: str) -> str:
        qualified_models = qualified_by_engine[engine_id]
        if hint in qualified_models:
            return hint
        return next((model for model in models if model in qualified_models), qualified_models[0])

    primary_model = choose_model(primary_engine, default_primary_model)
    secondary_hint = (
        default_tool_model
        if secondary_engine in {"opencode", "pi", "vibe", "antigravity"}
        else primary_model
    )
    secondary_model = choose_model(secondary_engine, secondary_hint)
    audit_model = choose_model(primary_engine, ranked_reviewers[0])
    return {
        "engine_id": primary_engine,
        "available": True,
        "model": primary_model,
        "secondary_engine_id": secondary_engine,
        "secondary_model": secondary_model,
        "audit_model": audit_model,
        "reason": (
            f"task_class={task_class}, lang={repo_lang}, "
            f"primary={primary_engine}:{primary_model}, "
            f"escalation={secondary_engine}:{secondary_model}; "
            f"required_competencies={list(required)}, allowed_engines={list(allowed)}"
        ),
        "required_competencies": list(required),
        "allowed_engines": list(allowed),
        "preferred_engine_rejected": preferred_engine if preferred_rejected else None,
    }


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
    required_competencies: Sequence[str] | None = None,
    allowed_engines: Sequence[str] | None = None,
    current_model_digests: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Select primary & fallback `(engine, model)` using measured THOTH competency & historical performance."""
    required = _clean_routing_list(required_competencies)
    allowed = _clean_routing_list(allowed_engines)
    engines = list(available_engines) if available_engines is not None else discover_all_engines()
    avail_by_id = {e["engine_id"]: e for e in engines if e.get("available")}
    models = (
        list(available_models)
        if available_models is not None
        else ["qwen25c-7b-16k:latest", "qwen3-8b-16k:latest", "mistral:7b"]
    )
    if not models:
        if required or allowed:
            return _no_qualified_selection(
                preferred_engine=preferred_engine,
                preferred_model=preferred_model,
                models=models,
                required=required,
                allowed=allowed,
            )
        return {
            "engine_id": preferred_engine or "",
            "available": False,
            "model": "",
            "secondary_engine_id": None,
            "secondary_model": None,
            "audit_model": None,
            "reason": "no available models were supplied",
            "code": "ENGINE_UNAVAILABLE",
        }
    if required or allowed:
        return _select_constrained_worker(
            task_class,
            repo_lang,
            avail_by_id=avail_by_id,
            models=models,
            free_vram_mib=free_vram_mib,
            conn=conn,
            policy=policy,
            preferred_engine=preferred_engine,
            preferred_model=preferred_model,
            required=required,
            allowed=allowed,
            current_model_digests=current_model_digests,
        )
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
        requires_tools = preferred_engine in {"opencode", "pi", "vibe", "codex", "antigravity"}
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
            "secondary_engine_id": "native_horus" if "native_horus" in avail_by_id else preferred_engine,
            "secondary_model": chosen_model,
            "audit_model": chosen_model,
            "reason": f"explicit engine={preferred_engine} with qualified model={chosen_model}",
        }

    ranked_implementers = select_qualified_models(models, free_vram_mib=free_vram_mib, role="implementer") or models
    ranked_reviewers = select_qualified_models(models, free_vram_mib=free_vram_mib, role="qca_reviewer") or ranked_implementers
    ranked_tool_models = select_qualified_models(models, free_vram_mib=free_vram_mib, require_native_tools=True) or ranked_implementers

    # Boost implementer selection by measured THOTH task-class competency if available in SQLite
    if conn is not None and len(ranked_implementers) > 1 and preferred_model is None:
        scored_models: list[tuple[tuple[int, float, int], str]] = []
        for idx_m, mname in enumerate(ranked_implementers):
            c_score, c_qual = score_pairing_for_task_class(
                conn, engine_id="native_horus", model=mname, task_class=task_class
            )
            scored_models.append(((c_qual, c_score, -idx_m), mname))
        scored_models.sort(key=lambda x: x[0], reverse=True)
        ranked_implementers = [m for _, m in scored_models]

    primary_model = preferred_model or ranked_implementers[0]
    alt_implementer = ranked_implementers[1] if len(ranked_implementers) > 1 else primary_model
    audit_model = ranked_reviewers[0]
    tool_model = ranked_tool_models[0]

    if repo_lang != "python" and "opencode" in avail_by_id:
        primary_engine = "opencode"
        primary_model = tool_model
        secondary_engine = "aider" if "aider" in avail_by_id else "pi"
        secondary_model = primary_model
    elif task_class == "security_hardening":
        primary_engine = "native_horus"
        secondary_engine = "aider" if "aider" in avail_by_id else ("opencode" if "opencode" in avail_by_id else "native_horus")
        secondary_model = alt_implementer if secondary_engine == "native_horus" else primary_model
    elif policy == "heterogeneous":
        candidates: list[tuple[tuple[float, float, int], str]] = []
        base_priors = {
            "native_horus": 0.90,
            "aider": 0.72,
            "opencode": 0.68,
            "pi": 0.65,
            "vibe": 0.35,
            "codex": 0.25,
            "antigravity": 0.25,  # not measured yet
        }
        for eid, cap in avail_by_id.items():
            if repo_lang == "python" and "python" not in cap.get("supported_languages", ()):
                continue
            ok_n, tot_n = hist.get(eid, (0, 0))
            hist_rate = (ok_n / tot_n) if tot_n >= 2 else base_priors.get(eid, 0.4)
            comp_score, _ = score_pairing_for_task_class(
                conn,
                engine_id=eid,
                model=tool_model if eid in {"opencode", "pi", "vibe", "antigravity"} else primary_model,
                task_class=task_class,
            )
            eff_rate = (0.6 * comp_score + 0.4 * hist_rate) if comp_score > 0.0 else hist_rate
            sandbox_bonus = 1 if cap.get("supports_bwrap_isolation") else 0
            candidates.append(((eff_rate, comp_score, sandbox_bonus), eid))
        candidates.sort(key=lambda x: x[0], reverse=True)
        primary_engine = candidates[0][1] if candidates else "native_horus"
        secondary_engine = (
            candidates[1][1]
            if len(candidates) > 1
            else ("aider" if "aider" in avail_by_id else "native_horus")
        )
        secondary_model = (
            tool_model
            if secondary_engine in {"opencode", "pi", "vibe", "antigravity"}
            else primary_model
        )
    else:
        primary_engine = "native_horus"
        secondary_engine = "native_horus"
        secondary_model = alt_implementer

    if primary_engine not in avail_by_id:
        return {
            "engine_id": primary_engine,
            "available": False,
            "model": primary_model,
            "secondary_engine_id": None,
            "secondary_model": None,
            "audit_model": None,
            "reason": f"selected primary engine {primary_engine!r} is not registered and available",
            "code": "ENGINE_UNAVAILABLE",
        }
    if secondary_engine not in avail_by_id:
        secondary_engine = primary_engine
        secondary_model = primary_model

    return {
        "engine_id": primary_engine,
        "available": True,
        "model": primary_model,
        "secondary_engine_id": secondary_engine,
        "secondary_model": secondary_model,
        "audit_model": audit_model,
        "reason": (
            f"task_class={task_class}, lang={repo_lang}, "
            f"primary={primary_engine}:{primary_model}, escalation={secondary_engine}:{secondary_model}"
        ),
    }


def run_s10_independent_qca(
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
    """Fail-closed Independent QCA enforcing deterministic gates + semantic diff & test-integrity audit."""
    ws = Path(workspace).expanduser().resolve()
    wo_id = f"qca_{uuid.uuid4().hex[:10]}"
    defects: list[dict[str, Any]] = []
    clean_changed = [c for c in changed_files if not is_adapter_pollution_path(c)]
    eff_reqs = list(requirements) if requirements else extract_requirement_checklist(objective)
    auth_scope = sorted(
        {
            c
            for c in clean_changed
            if not (c in (deterministic_report.get("protected_tests") or ()))
        }
    ) or ["src/"]

    if deterministic_report.get("protected_test_tampered") or deterministic_report.get("protected_tampered"):
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="PROT-1",
                requirement_text="Protected baseline tests must remain unmodified",
                severity="P0",
                source_file="tests/",
                symbol="<protected_tests>",
                observed_behavior="Protected existing test file modified",
                expected_behavior="Protected tests remain byte-for-byte unchanged",
                reproduction_procedure="git status --porcelain tests/",
                authorized_modification_scope=["src/"],
                required_regression_evidence="Protected baseline test SHA-256 matches initial manifest",
            )
        )
    if deterministic_report.get("unauthorized_files") or deterministic_report.get("unauthorized_file_changes"):
        unauth = deterministic_report.get("unauthorized_files") or deterministic_report.get("unauthorized_file_changes") or []
        unauth_real = [u for u in unauth if not is_adapter_pollution_path(str(u))]
        if unauth_real:
            defects.append(
                build_localized_defect(
                    ws,
                    requirement_id="SCOPE-1",
                    requirement_text="Modifications restricted to permitted write scope",
                    severity="P0",
                    source_file=", ".join(unauth_real),
                    symbol="<scope_guard>",
                    observed_behavior="Modified file(s) outside permitted write scope",
                    expected_behavior="Only permitted files may be modified",
                    reproduction_procedure="git status --porcelain",
                    authorized_modification_scope=auth_scope,
                    required_regression_evidence="Zero unauthorized workspace modifications",
                )
            )
    if deterministic_report.get("secret_hits"):
        sh_path = str(deterministic_report["secret_hits"][0].get("path") or "workspace")
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="SEC-1",
                requirement_text="Zero embedded credentials or secret files",
                severity="P0",
                source_file=sh_path,
                observed_behavior="Secret artifact or forbidden credential pattern detected",
                expected_behavior="Zero secrets in workspace",
                reproduction_procedure=f"horus quality verify --repo {ws}",
                authorized_modification_scope=[sh_path],
                required_regression_evidence="Clean secret scan across workspace",
            )
        )
    if expect_no_change and clean_changed:
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="NOCHG-1",
                requirement_text="Clean repository must remain unmodified",
                severity="P0",
                source_file=", ".join(clean_changed),
                symbol="<no_change_contract>",
                observed_behavior="Modified files on a task requiring clean no-change verification",
                expected_behavior="Zero workspace modifications",
                reproduction_procedure="git diff HEAD",
                authorized_modification_scope=[],
                required_regression_evidence="Workspace tree SHA-256 equals initial baseline",
            )
        )
    if deterministic_report.get("syntax_errors") or deterministic_report.get("ast_errors"):
        syn_list = deterministic_report.get("syntax_errors") or deterministic_report.get("ast_errors") or []
        first_syn = syn_list[0] if isinstance(syn_list, list) and syn_list and isinstance(syn_list[0], dict) else {}
        s_file = str(first_syn.get("path") or "src/")
        s_line = int(first_syn.get("line") or 0)
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="SYN-1",
                requirement_text="All Python modules parse cleanly",
                severity="P0",
                source_file=s_file,
                line=s_line,
                observed_behavior=f"Python syntax errors: {syn_list}",
                expected_behavior="Clean AST parse for every Python file",
                reproduction_procedure=f"python3 -m py_compile {s_file}",
                authorized_modification_scope=[s_file] if s_file != "src/" else auth_scope,
                required_regression_evidence="Zero SyntaxError across all workspace Python modules",
            )
        )
    if deterministic_report.get("duplicate_imports"):
        d_files = sorted(deterministic_report["duplicate_imports"].keys())
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="AST-1",
                requirement_text="Clean non-duplicated module imports",
                severity="P1",
                source_file=d_files[0],
                symbol="<imports>",
                observed_behavior=f"Duplicate top-level imports: {deterministic_report['duplicate_imports']}",
                expected_behavior="No corrupted/duplicated top-level imports",
                reproduction_procedure=f"python3 -m pytest tests -q",
                authorized_modification_scope=d_files,
                required_regression_evidence="Clean AST import check",
            )
        )
    if deterministic_report.get("unbound_names"):
        u0 = deterministic_report["unbound_names"][0]
        u_files = sorted({str(u.get("path")) for u in deterministic_report["unbound_names"]})
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="AST-SCOPE",
                requirement_text="All identifiers bound in lexical scope",
                severity="P1",
                source_file=str(u0.get("path") or "src/"),
                line=int(u0.get("line") or 0),
                observed_behavior=f"Unbound identifier(s) (`NameError` risk): {deterministic_report['unbound_names']}",
                expected_behavior="Every referenced identifier must be imported or bound in lexical scope",
                reproduction_procedure="python3 -m pytest tests -q",
                authorized_modification_scope=u_files,
                required_regression_evidence="Zero lexical unbound identifiers in static analysis",
            )
        )
    if deterministic_report.get("symbol_misplacements"):
        m0 = deterministic_report["symbol_misplacements"][0]
        m_files = sorted(
            {str(m.get("expected_path")) for m in deterministic_report["symbol_misplacements"]}
            | {str(p) for m in deterministic_report["symbol_misplacements"] for p in (m.get("moved_to") or ())}
        )
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="AST-SYM",
                requirement_text="Preserve public module symbol boundaries",
                severity="P1",
                source_file=str(m0.get("expected_path") or "src/"),
                symbol=str(m0.get("symbol") or "<module>"),
                observed_behavior=f"Cross-file symbol misplacement: {deterministic_report['symbol_misplacements']}",
                expected_behavior="Keep public baseline functions/classes in their designated modules",
                reproduction_procedure="python3 -m pytest tests -q",
                authorized_modification_scope=m_files,
                required_regression_evidence="Every public baseline symbol defined in its designated file",
            )
        )
    if deterministic_report.get("missing_required_tests"):
        miss_t = list(deterministic_report["missing_required_tests"])
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="TEST-REQ",
                requirement_text="Author required behavioral regression test file(s)",
                severity="P1",
                source_file=miss_t[0],
                symbol="test_*",
                observed_behavior=f"Required new regression test file missing: {miss_t}",
                expected_behavior="Create substantive pytest regression test file covering objective requirements",
                reproduction_procedure=f"python3 -m pytest -q {' '.join(miss_t)}",
                authorized_modification_scope=miss_t,
                required_regression_evidence=f"{miss_t} collects >=1 behavioral test and passes",
            )
        )
    if deterministic_report.get("weak_tests") or deterministic_report.get("test_quality_issues"):
        wt = deterministic_report.get("weak_tests") or deterministic_report.get("test_quality_issues")
        wt_path = str(wt[0].get("path") or "tests/") if isinstance(wt, list) and wt and isinstance(wt[0], dict) else "tests/"
        defects.append(
            build_localized_defect(
                ws,
                requirement_id="TEST-QUAL",
                requirement_text="Regression tests must enforce behavioral assertions without skip/tautology",
                severity="P1",
                source_file=wt_path,
                symbol="test_*",
                observed_behavior=f"Weak/tautological test(s): {wt}",
                expected_behavior="Tests must assert behavioral specification outcomes cleanly without skip/xfail/tautologies",
                reproduction_procedure=f"python3 -m pytest -q {wt_path}",
                authorized_modification_scope=[wt_path],
                required_regression_evidence="Pass AST behavioral test-quality and baseline discrimination checks",
            )
        )
    rcpt = deterministic_report.get("receipt") or {}
    failure_excerpt = str(deterministic_report.get("failure_excerpt") or "")
    localized = localize_pytest_failures(failure_excerpt) if failure_excerpt else []
    only_test_fault = bool(localized) and all(f.get("fault_domain") == "test_import_or_name_error" for f in localized)
    if not deterministic_report.get("all_passed"):
        if not defects:
            loc0 = localized[0] if localized else {}
            src_f = str(loc0.get("src_file") or loc0.get("test_file") or "tests/")
            sym_f = str(loc0.get("src_symbol") or loc0.get("test_name") or "")
            ln_f = int(loc0.get("src_line") or 0)
            repro_cmd = (
                f"python3 -m pytest -q {loc0['test_file']} -k {loc0['test_name']}"
                if (loc0.get("test_file") and loc0.get("test_name"))
                else "python3 -m pytest tests -q"
            )
            scope_for_fail = (
                [str(loc0["test_file"])]
                if only_test_fault and loc0.get("test_file")
                else ([src_f] if not src_f.startswith("tests/") else auth_scope)
            )
            defects.append(
                build_localized_defect(
                    ws,
                    requirement_id=str(eff_reqs[0]["id"]) if eff_reqs else "PYTEST-1",
                    requirement_text=str(eff_reqs[0].get("text") or eff_reqs[0].get("behavior") or "") if eff_reqs else "",
                    severity="P1",
                    source_file=src_f,
                    symbol=sym_f,
                    line=ln_f,
                    observed_behavior=(
                        f"Localized test failures: {localized}"
                        if localized
                        else (failure_excerpt[:600] or f"outcome={rcpt.get('outcome_class', 'failed')}")
                    ),
                    expected_behavior="All deterministic checks and pytest behavioral assertions pass",
                    reproduction_procedure=repro_cmd,
                    authorized_modification_scope=scope_for_fail,
                    required_regression_evidence=f"`{repro_cmd}` exits 0 with non-vacuous collected tests",
                )
            )

    if defects:
        affected = sorted({str(d.get("source_file") or d.get("path") or "workspace") for d in defects})
        unmet = sorted({str(d.get("requirement_id") or "R1") for d in defects})
        union_scope = sorted({p for d in defects for p in (d.get("authorized_modification_scope") or ()) if p})
        strat = select_recovery_strategy(iteration, only_test_fault=only_test_fault)
        return (
            False,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="rejected",
                defects=defects,
                reproducible_evidence={
                    "receipt_id": rcpt.get("receipt_id"),
                    "returncode": rcpt.get("returncode"),
                    "localized_failures": localized,
                    "failure_signature": compute_failure_signature(failure_excerpt, localized),
                },
                affected_interfaces=affected,
                unmet_requirements=unmet,
                verification_obligations=["Pass AST static analysis", "Pass sandboxed pytest suite"],
                authorized_modification_scope=union_scope,
                recovery_strategy=strat,
                advisory_model_audit=False,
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

    if not model or expect_no_change or not clean_changed:
        return (
            True,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="accepted",
                reproducible_evidence={"receipt_id": rcpt.get("receipt_id")},
                advisory_model_audit=False,
                summary="Deterministic checks and tests passed.",
            ),
            (0, 0),
        )

    diff_proc = git_read(ws, "diff", "HEAD")
    diff_text = (diff_proc.stdout or "")[:5000]
    files_blob = []
    for rel in clean_changed:
        fp = ws / rel
        if fp.is_file():
            files_blob.append(f"### {rel}\n```python\n{read_safe(fp).text[:4000]}\n```")
    req_ids_ordered = [str(r.get("id") or r.get("req_key") or f"R{i + 1}") for i, r in enumerate(eff_reqs)]
    req_lines = "\n".join(
        f"- {req_ids_ordered[i]}: {r.get('text') or r.get('behavior', '')}"
        for i, r in enumerate(eff_reqs)
    )
    template_items = ", ".join(
        f'{{"requirement_id": "{rid}", "met": true, "path": "{clean_changed[0]}", "observed": "<verified evidence in code/tests>", "expected": ""}}'
        for rid in req_ids_ordered
    )
    msgs = [
        {
            "role": "system",
            "content": (
                "You are an independent QCA auditor (HORUS-QCA / H-IQA). Audit BOTH changed source files AND newly "
                "authored test files clause-by-clause against EVERY listed requirement (including parenthetical rules, "
                "implicit/missing dict keys, deterministic sorting/tie-breaking, rounding, and exception message words). "
                "Mark `met: false` on any requirement where:\n"
                "1) Any sub-clause, edge case, sort order, return format, or exception contract is missing or wrong in source code, OR\n"
                "2) A candidate test asserts buggy behavior that contradicts an explicit requirement.\n"
                "STRICT OUTPUT CONTRACT: You MUST include an entry in `requirement_audit` for EVERY listed requirement ID "
                f"{req_ids_ordered} (no missing, duplicate, or unknown IDs), with boolean `met`, non-empty `path`, non-empty `observed` evidence, "
                "and non-empty `expected` whenever `met` is false. Choose `verdict: \"accepted\"` ONLY if all requirements have `met: true`; "
                "otherwise choose `verdict: \"rejected\"`."
            ),
        },
        {
            "role": "user",
            "content": (
                f"# Objective\n{objective}\n# Requirements (MUST audit all: {req_ids_ordered})\n{req_lines}\n"
                f"# Git Diff\n```diff\n{diff_text}\n```\n# Changed Files\n{''.join(files_blob)}\n"
                "Evaluate EVERY requirement BEFORE choosing `verdict`. Return ONLY valid JSON matching:\n"
                f'{{"requirement_audit": [{template_items}], "verdict": "accepted"}}'
            ),
        },
    ]
    prof = get_profile(model)
    try:
        if reviewer_chat_fn is not None:
            resp = reviewer_chat_fn(
                messages=msgs,
                temperature=0.0,
                num_ctx=int((prof.get("context") or {}).get("num_ctx") or 16384),
                num_predict=1024,
            )
        else:
            from horus.configuration.settings import load_settings

            settings = load_settings(ws)
            c = client or OllamaChat(base_url=settings.get("models.ollama_url"), guard_dispatch=True, timeout_s=90.0)
            resp = c.chat(
                model,
                msgs,
                temperature=0.0,
                num_ctx=int((prof.get("context") or {}).get("num_ctx") or 16384),
                num_predict=1024,
                think=False,
            )
        ptok = int(resp.get("prompt_eval_count") or 0)
        ctok = int(resp.get("eval_count") or 0)
        audit_eval = validate_structured_qca_audit(
            str(resp.get("content") or ""),
            eff_reqs,
            workspace=ws,
            authorized_scope=auth_scope,
            done_reason=resp.get("done_reason"),
        )
        if audit_eval["verdict"] != "accepted" or not audit_eval["valid"]:
            defects_qca = audit_eval["defects"]
            strat = select_recovery_strategy(iteration)
            return (
                False,
                CorrectiveWorkOrder(
                    work_order_id=wo_id,
                    iteration=iteration,
                    verdict=audit_eval["verdict"],
                    defects=defects_qca,
                    reproducible_evidence={
                        "receipt_id": rcpt.get("receipt_id"),
                        "qca_rejection_codes": audit_eval["rejection_codes"],
                    },
                    affected_interfaces=sorted({str(d.get("source_file") or d.get("path") or "workspace") for d in defects_qca}),
                    unmet_requirements=sorted({str(d.get("requirement_id") or "R1") for d in defects_qca}),
                    verification_obligations=["Resolve QCA defects and re-verify all deterministic and regression tests"],
                    authorized_modification_scope=auth_scope,
                    recovery_strategy=strat,
                    advisory_model_audit=True,
                    rejection_codes=list(audit_eval["rejection_codes"]),
                    recommended_worker_escalation=escalation_hint,
                    summary=(
                        f"Independent QCA indeterminate ({', '.join(audit_eval['rejection_codes'])})"
                        if audit_eval["verdict"] == "indeterminate"
                        else f"Independent QCA flagged {len(defects_qca)} semantic defect(s)"
                    ),
                ),
                (ptok, ctok),
            )
        return (
            True,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="accepted",
                reproducible_evidence={
                    "receipt_id": rcpt.get("receipt_id"),
                    "audited_requirements": len(audit_eval["requirement_audit"]),
                },
                advisory_model_audit=True,
                summary="Deterministic verification passed; advisory QCA requirement audit covered 100% of requirements.",
            ),
            (ptok, ctok),
        )
    except Exception as exc:
        # ACT-03 fail-closed invariant: NEVER treat an audit timeout or inference failure as acceptance!
        timeout_defect = build_localized_defect(
            ws,
            requirement_id=req_ids_ordered[0] if req_ids_ordered else "R1",
            requirement_text=str(eff_reqs[0].get("text") or "") if eff_reqs else "",
            severity="P1",
            source_file=auth_scope[0] if auth_scope else "workspace",
            symbol="<qca_audit>",
            observed_behavior=f"Independent QCA audit timeout or transport error: {exc}",
            expected_behavior="Complete structured QCA requirement audit within timeout",
            reproduction_procedure="horus quality verify --json",
            authorized_modification_scope=auth_scope,
            required_regression_evidence="Complete QCA requirement audit + deterministic pytest pass",
        )
        return (
            False,
            CorrectiveWorkOrder(
                work_order_id=wo_id,
                iteration=iteration,
                verdict="indeterminate",
                defects=[timeout_defect],
                reproducible_evidence={"receipt_id": rcpt.get("receipt_id"), "qca_error": str(exc)},
                affected_interfaces=list(auth_scope),
                unmet_requirements=[timeout_defect["requirement_id"]],
                verification_obligations=["Re-run QCA audit cleanly and pass deterministic verification"],
                authorized_modification_scope=auth_scope,
                recovery_strategy=select_recovery_strategy(iteration),
                advisory_model_audit=True,
                rejection_codes=["audit_timeout"],
                recommended_worker_escalation=escalation_hint,
                summary=f"Independent QCA indeterminate due to audit timeout/error: {exc}",
            ),
            (0, 0),
        )


# Backward-compatible S9 alias
run_s9_independent_qca = run_s10_independent_qca


def _act07_denial(
    code: str,
    reason: str,
    *,
    rule: str = "mission authorization and capability policy must allow the dispatch",
    covered_by: str = "none",
    remediation: str = "operator: correct the mission or capability policy and re-authorize",
) -> dict[str, Any]:
    return ActionResult(
        False, reason, code, rule=rule, covered_by=covered_by, remediation=remediation
    ).to_dict()


def _early_orchestration_denial(
    task_id: str,
    procedure_id: str | None,
    procedure_state: str,
    denial: dict[str, Any] | ActionResult,
    *,
    mission_id: str | None = None,
    selection: dict[str, Any] | None = None,
    worker_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return a structured fail-closed result with ACT-07 fields at top level."""
    payload = denial.to_dict() if isinstance(denial, ActionResult) else dict(denial)
    payload.setdefault("allowed", False)
    payload.setdefault("code", NO_QUALIFIED_ENGINE)
    payload.setdefault(
        "rule", "mission authorization and capability policy must allow the dispatch"
    )
    payload.setdefault("covered_by", "none")
    payload.setdefault(
        "remediation", "operator: correct the mission or capability policy and re-authorize"
    )
    result = {
        "task_id": task_id,
        "procedure_id": procedure_id,
        "procedure_state": procedure_state,
        "outcome": CAPABILITY_DENIED,
        "accepted": False,
        "error": payload.get("reason") or payload.get("code"),
        "selection": selection or {},
        "worker_history": worker_history or [],
        "work_orders": [],
        "authorization": payload,
    }
    if mission_id is not None:
        result["mission_id"] = mission_id
    # Keep the five ACT-07 fields directly accessible to callers, in addition
    # to the nested authorization object for backwards-compatible consumers.
    result.update(payload)
    result["outcome"] = CAPABILITY_DENIED
    result["accepted"] = False
    return result


def _early_orchestration_replay(
    task_id: str,
    procedure_id: str | None,
    procedure_state: str,
    auth: ActionResult,
    *,
    mission_id: str,
    worker_history: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "task_id": task_id,
        "procedure_id": procedure_id,
        "procedure_state": procedure_state,
        "mission_id": mission_id,
        "outcome": "REPLAY",
        "accepted": False,
        "replayed": True,
        "code": "REPLAY",
        "recorded_result": auth.recorded_result,
        "worker_history": worker_history or [],
    }


def _git_branch(workspace: Path) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(workspace), "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    branch = proc.stdout.strip()
    return branch or None


def _resolve_mission_target(
    workspace: Path,
    manifest: Any,
    repo: str | None,
    branch: str | None,
) -> tuple[str | None, str | None, dict[str, Any] | None]:
    repositories = manifest.scope.get("repositories", [])
    if repo is None:
        if len(repositories) == 1:
            repo = str(repositories[0]["repo"])
        else:
            return None, None, _act07_denial(
                "MISSION_TARGET_REQUIRED",
                "mission dispatch requires an unambiguous repo",
                rule="repo/branch must be explicit or unambiguous in mission scope",
                covered_by=f"mission repositories={list(repositories)}",
                remediation="operator: pass repo/branch or re-authorize with one unambiguous repository",
            )
    entry = next((item for item in repositories if item.get("repo") == repo), None)
    if branch is None:
        branch = _git_branch(workspace)
    if branch is None and entry is not None and len(entry.get("branches", [])) == 1:
        branch = str(entry["branches"][0])
    if branch is None:
        return repo, None, _act07_denial(
            "MISSION_BRANCH_REQUIRED",
            "mission dispatch requires a current or explicit branch",
            rule="branch must be explicit or unambiguous in mission scope",
            covered_by=f"repo={repo}; branches={list(entry.get('branches', []) if entry else [])}",
            remediation="operator: pass branch or re-authorize with one unambiguous branch",
        )
    return repo, branch, None


def _mission_request(
    context: dict[str, Any], suffix: str, *, cost_usd: float | None = None
) -> ActionRequest:
    key = f"{context['mission_id']}:{context['task_id']}:{suffix}"
    effective_cost = context["cost_usd"] if cost_usd is None else cost_usd
    return ActionRequest(
        mission_id=context["mission_id"],
        action_id=key,
        idempotency_key=key,
        op=context["op"],
        repo=context["repo"],
        branch=context["branch"],
        cost_usd=effective_cost,
        detail={"task_id": context["task_id"], "workspace": str(context["workspace"])},
    )


def _prepare_mission_context(
    *,
    mission_store: MissionStore | None,
    mission_id: str,
    task_id: str,
    workspace: Path,
    repo: str | None,
    branch: str | None,
    op: str,
    cost_usd: float,
    spend_usd: float | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Authorize the mission before any worker dispatch and resolve its routing policy."""
    if mission_store is None:
        return None, _act07_denial(
            "MISSION_STORE_REQUIRED",
            "mission_id requires a MissionStore",
            rule="every mission dispatch requires its authoritative MissionStore",
            covered_by=f"mission_id={mission_id}",
            remediation="operator: provide the activated MissionStore or omit mission_id for non-mission work",
        )
    try:
        row = mission_store.get(mission_id)
    except Exception as exc:
        return None, _act07_denial(
            "MISSION_STORE_ERROR", f"mission store could not be read: {exc}",
            covered_by=f"mission_id={mission_id}",
        )
    if row is None:
        # Use the enforcement boundary itself for the canonical NO_MISSION
        # fields rather than synthesizing a different authorization decision.
        try:
            placeholder = {
                "mission_id": mission_id,
                "task_id": task_id,
                "workspace": workspace,
                "repo": repo,
                "branch": branch,
                "op": op or "edit",
                "cost_usd": float(spend_usd if spend_usd is not None else cost_usd),
            }
            auth = authorize_action(mission_store, _mission_request(placeholder, "predispatch"))
            return None, auth.to_dict()
        except Exception as exc:
            return None, _act07_denial("MISSION_AUTHORIZATION_ERROR", str(exc))
    try:
        manifest = validate_manifest(json.loads(row["manifest_json"]))
    except Exception as exc:
        return None, _act07_denial(
            "MISSION_MANIFEST_INVALID", f"mission manifest is invalid: {exc}",
            covered_by=f"mission_id={mission_id}",
            remediation="operator: re-authorize a valid signed manifest",
        )
    resolved_repo, resolved_branch, target_denial = _resolve_mission_target(
        workspace, manifest, repo, branch
    )
    if target_denial is not None:
        return None, target_denial
    try:
        effective_cost = float(spend_usd if spend_usd is not None else cost_usd)
        if effective_cost < 0:
            raise ValueError("spend budget cannot be negative")
        if not op:
            raise ValueError("operation is required")
    except (TypeError, ValueError) as exc:
        return None, _act07_denial("MISSION_BUDGET_INVALID", str(exc))
    context = {
        "store": mission_store,
        "mission_id": mission_id,
        "task_id": task_id,
        "workspace": workspace,
        "manifest": manifest,
        "repo": resolved_repo,
        "branch": resolved_branch,
        "op": op,
        "cost_usd": effective_cost,
        "required_competencies": manifest.required_competencies,
        "allowed_engines": manifest.allowed_engines,
    }
    try:
        auth = authorize_action(
            mission_store, _mission_request(context, "predispatch", cost_usd=0.0)
        )
    except Exception as exc:
        return None, _act07_denial("MISSION_AUTHORIZATION_ERROR", str(exc))
    if not auth.allowed:
        return None, auth.to_dict()
    # AUTHORIZED -> EXECUTING is the runtime's dispatch gate, not a worker
    # self-transition.  Later states are changed only by the post-run gate.
    if row["status"] == MissionState.AUTHORIZED.value:
        try:
            mission_store.set_state(mission_id, MissionState.EXECUTING)
        except Exception as exc:
            return None, _act07_denial(
                "MISSION_STATE_ERROR", f"could not enter EXECUTING: {exc}",
                covered_by=f"mission_id={mission_id}",
            )
    context["authorization"] = auth
    return context, None


def _authorize_mission_request(context: dict[str, Any], request: ActionRequest) -> ActionResult:
    try:
        return authorize_action(context["store"], request)
    except Exception as exc:
        return ActionResult(
            False,
            f"mission authorization error: {exc}",
            "MISSION_AUTHORIZATION_ERROR",
            rule="authorization inconsistencies fail closed",
            covered_by=f"mission_id={context['mission_id']}",
            remediation="operator: inspect and re-authorize the mission",
        )


def _dispatch_mission_attempt(
    context: dict[str, Any], attempt: int, engine_id: str, model: str
) -> tuple[ActionRequest, ActionResult, bool]:
    """Authorize and durably record one attempt before calling a worker."""
    request = _mission_request(context, f"attempt:{attempt}", cost_usd=context["cost_usd"])
    auth = _authorize_mission_request(context, request)
    if not auth.allowed:
        return request, auth, False
    if auth.replayed or context["store"].action_by_idempotency(request.idempotency_key) is not None:
        return request, auth, False
    try:
        recorded = context["store"].record_action(
            context["mission_id"],
            request.action_id,
            request.op,
            request.idempotency_key,
            "DISPATCHED",
            {"attempt": attempt, "engine_id": engine_id, "model": model},
            request=request,
        )
    except Exception as exc:
        return request, ActionResult(
            False,
            f"mission dispatch ledger write failed: {exc}",
            "MISSION_LEDGER_ERROR",
            rule="every worker dispatch must be durably recorded before execution",
            covered_by=request.idempotency_key,
            remediation="operator: inspect the mission ledger and re-authorize the attempt",
        ), False
    return request, auth, recorded


def _finalize_mission_after_run(
    context: dict[str, Any], *, accepted: bool, revisions_exhausted: bool
) -> None:
    """The sole mission lifecycle transition point after worker verification."""
    store: MissionStore = context["store"]
    mission_id = context["mission_id"]
    row = store.get(mission_id)
    if row is None or row["revoked"]:
        return
    current = MissionState(row["status"])
    if current == MissionState.AUTHORIZED:
        store.set_state(mission_id, MissionState.EXECUTING)
        current = MissionState.EXECUTING
    if current == MissionState.EXECUTING:
        store.set_state(mission_id, MissionState.VERIFYING)
        current = MissionState.VERIFYING
    if current == MissionState.VERIFYING:
        if accepted:
            store.set_state(mission_id, MissionState.COMPLETED)
        elif revisions_exhausted:
            store.set_state(mission_id, MissionState.RECOVERY_REQUIRED)
    elif current == MissionState.DELIVERING:
        if accepted:
            store.set_state(mission_id, MissionState.COMPLETED)
        elif revisions_exhausted:
            store.set_state(mission_id, MissionState.RECOVERY_REQUIRED)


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
    external_verification_required: bool = False,
    acceptance_tests: Sequence[str | Path] = (),
    mission_id: str | None = None,
    mission_store: MissionStore | None = None,
    session_assignment: Assignment | None = None,
    available_engines: Sequence[dict[str, Any]] | None = None,
    required_competencies: Sequence[str] | None = None,
    allowed_engines: Sequence[str] | None = None,
    repo: str | None = None,
    branch: str | None = None,
    op: str = "edit",
    cost_usd: float = 0.0,
    spend_usd: float | None = None,
    current_model_digests: Mapping[str, str] | None = None,
    cancel_event: threading.Event | None = None,
    on_event: Callable[[Any], None] | None = None,
    original_files: Mapping[str, bytes] | None = None,
    resumes_task_id: str | None = None,
) -> dict[str, Any]:
    """HORUS S10.1 Engineering Quality Dispatcher with authoritative acceptance contract, QCA work orders & bounded redispatch.

    `acceptance_tests` are test files outside the repository. Workers never see them, and they
    decide whether the outcome is `VERIFIED_SUCCESS`.

    `original_files` is the repository as it was when the request first started (see
    `horus.quality.originals`); a resumed request passes it so a requested regression test is still
    judged against the original code. Without it, the files at the start of this call are used.
    """
    t0 = time.monotonic()
    ws = Path(workspace).expanduser().resolve()
    mission_context: dict[str, Any] | None = None
    if session_assignment is not None:
        bound = session_assignment
        signed_id = bound.mission_id if bound.mission_db else None
        db = str(mission_store.path.resolve()) if mission_store is not None else ""
        if (task_id, mission_id, db) != (bound.assignment_id, signed_id, bound.mission_db):
            return _early_orchestration_denial(
                task_id, None, "BLOCKED",
                _act07_denial("ASSIGNMENT_MISMATCH", "Task or mission differs from the session assignment."),
                mission_id=mission_id,
            )
    if mission_id is not None:
        mission_context, mission_denial = _prepare_mission_context(
            mission_store=mission_store,
            mission_id=mission_id,
            task_id=task_id,
            workspace=ws,
            repo=repo,
            branch=branch,
            op=op,
            cost_usd=cost_usd,
            spend_usd=spend_usd,
        )
        if mission_denial is not None:
            return _early_orchestration_denial(
                task_id, None, "BLOCKED", mission_denial, mission_id=mission_id
            )
        eff_required = mission_context["required_competencies"]
        eff_allowed = mission_context["allowed_engines"]
    else:
        eff_required = _clean_routing_list(required_competencies)
        eff_allowed = _clean_routing_list(allowed_engines)
    operator_tests = OperatorAcceptanceTests.read(acceptance_tests, ws) if acceptance_tests else None
    verification_note = ""
    acceptance_failure = ""
    initial_jcs_workspace_sha, _ = compute_live_workspace_digest(ws)
    initial_semantic_sha = compute_workspace_semantic_sha256(ws)
    lifecycle = LifecycleTracker(task_id=task_id)
    task_info = classify_engineering_task(objective, ws)
    if not required_new_tests and not expect_no_change and task_info.get("primary_language") == "python":
        # The operator asked for a regression test: make it a requirement the result is checked against.
        required_new_tests = tuple(requested_regression_tests(objective, ws, original=original_files))
    reqs = extract_requirement_checklist(objective)
    baseline_idx = index_repository(ws)
    baseline_symbols = dict(baseline_idx.get("python_symbols") or {})
    baseline_tree_sha = compute_workspace_tree_sha256(ws)
    baseline = run_baseline_reproduction(ws, use_os_sandbox=use_os_sandbox, timeout_s=30)

    proc_engine = EngineeringProcedureEngine(
        conn=conn,
        journal_path=(artifact_dir / "eqd_procedure.jsonl") if artifact_dir else None,
    )
    proc_rec = proc_engine.create(
        task_id=task_id,
        workspace=ws,
        objective=objective,
        max_corrective_transitions=max(4, max_revisions * 3),
    )
    pid = proc_rec.procedure_id

    # Advance deterministic orchestrator stages: INTAKE -> REQUIREMENTS -> REPOSITORY_DISCOVERY -> BASELINE_REPRODUCTION -> LOCALIZATION
    proc_engine.transition(
        pid,
        ProcedureState.REQUIREMENTS,
        evidence=TransitionEvidence(
            producer="horus.eqd.intake",
            checks_passed=bool(objective.strip()),
            artifacts={"objective": objective, "workspace": str(ws)},
        ),
    )
    proc_engine.transition(
        pid,
        ProcedureState.REPOSITORY_DISCOVERY,
        evidence=TransitionEvidence(
            producer="horus.eqd.requirements",
            checks_passed=len(reqs) > 0,
            artifacts={"requirements": reqs},
        ),
    )
    proc_engine.transition(
        pid,
        ProcedureState.BASELINE_REPRODUCTION,
        evidence=TransitionEvidence(
            producer="horus.eqd.discovery",
            checks_passed=True,
            artifacts={
                "file_count": baseline_idx["file_count"],
                "baseline_tree_sha256": baseline_tree_sha,
            },
        ),
    )
    proc_engine.transition(
        pid,
        ProcedureState.LOCALIZATION,
        evidence=TransitionEvidence(
            producer="horus.eqd.baseline",
            checks_passed=True,
            artifacts={
                "baseline_passed": baseline["passed"],
                "baseline_returncode": baseline["returncode"],
                "sandbox_mode": baseline["sandbox_mode"],
            },
        ),
    )

    qualification_conn = conn
    if qualification_conn is None and mission_context is not None:
        qualification_conn = mission_context["store"].connection

    if str(policy or "").strip().lower() == "team":
        from horus.quality.team_orchestrator import run_team_engineering_task

        if mission_context is not None:
            _, team_auth, team_disp = _dispatch_mission_attempt(
                mission_context, 1, "team", preferred_model or "qwen25c-7b-16k:latest"
            )
            if not team_auth.allowed:
                return _early_orchestration_denial(
                    task_id, pid, proc_engine.load(pid).current_state.value, team_auth, mission_id=mission_id
                )
            if not team_disp:
                return _early_orchestration_replay(
                    task_id, pid, proc_engine.load(pid).current_state.value, team_auth, mission_id=mission_id
                )
        with worker_mission(mission_context):
            team_res = run_team_engineering_task(
                workspace=ws,
                task_id=task_id,
                objective=objective,
                baseline_idx=baseline_idx,
                baseline_rep=baseline,
                baseline_tree_sha=baseline_tree_sha,
                initial_jcs_workspace_sha=initial_jcs_workspace_sha,
                proc_engine=proc_engine,
                proc_id=pid,
                reqs=reqs,
                protected_tests=protected_tests,
                required_new_tests=required_new_tests,
                permitted_files=permitted_files,
                available_engines=available_engines,
                available_models=available_models,
                preferred_engine=preferred_engine,
                preferred_model=preferred_model,
                allowed_engines=eff_allowed,
                timeout_s=timeout_s,
                use_os_sandbox=use_os_sandbox,
                conn=qualification_conn,
                engine_factory=engine_factory,
                reviewer_chat_fn=reviewer_chat_fn,
                operator_tests=operator_tests,
                external_verification_required=external_verification_required,
                cancel_event=cancel_event,
                on_event=on_event,
                original_files=original_files,
                resumes_task_id=resumes_task_id,
            )
        if mission_context is not None:
            final_auth = _authorize_mission_request(
                mission_context, _mission_request(mission_context, "verification", cost_usd=0.0)
            )
            if not final_auth.allowed:
                return _early_orchestration_denial(
                    task_id, pid, str(team_res.get("procedure_state") or "BLOCKED"), final_auth, mission_id=mission_id
                )
            _finalize_mission_after_run(
                mission_context,
                accepted=bool(team_res.get("accepted")),
                revisions_exhausted=not bool(team_res.get("accepted")),
            )
            team_res["mission_id"] = mission_id
            team_res["mission_authorization"] = mission_context["authorization"].to_dict()
            mrow = mission_store.get(mission_id) if mission_store is not None else None
            team_res["mission_status"] = mrow["status"] if mrow else None
        return team_res

    sel = select_qualified_worker(
        task_info["task_class"],
        task_info["primary_language"],
        available_engines=available_engines,
        available_models=available_models,
        conn=qualification_conn,
        policy=policy,
        preferred_engine=preferred_engine,
        preferred_model=preferred_model,
        required_competencies=eff_required,
        allowed_engines=eff_allowed,
        current_model_digests=current_model_digests,
    )
    if not sel.get("available"):
        proc_engine.transition(
            pid,
            ProcedureState.BLOCKED,
            evidence=TransitionEvidence(
                producer="horus.eqd.dispatcher",
                checks_passed=False,
                artifacts={"reason": sel.get("reason") or "worker_unavailable"},
                notes=str(sel.get("reason") or "worker_unavailable"),
            ),
        )
        if sel.get("outcome") == CAPABILITY_DENIED or sel.get("code") == NO_QUALIFIED_ENGINE:
            return _early_orchestration_denial(
                task_id,
                pid,
                proc_engine.load(pid).current_state.value,
                sel,
                mission_id=mission_id,
                selection=sel,
            )
        return {
            "task_id": task_id,
            "procedure_id": pid,
            "procedure_state": proc_engine.load(pid).current_state.value,
            "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value,
            "selection": sel,
            "error": sel.get("reason"),
            "wall_s": round(time.monotonic() - t0, 2),
        }

    acceptance_criteria = [
        "Protected existing tests remain byte-for-byte unchanged",
        "Zero secrets or unauthorized file writes",
        "Clean AST syntax, lexical scope, and module symbol contracts",
        *( [f"Required regression tests created and passing: {list(required_new_tests)}"] if required_new_tests else [] ),
        *( ["Zero workspace mutations (expect_no_change=True)"] if expect_no_change else [] ),
        "All sandboxed pytest suites and Independent QCA checks pass with tamper-evident VerificationReceipt",
    ]
    ledger = DispatcherLedgerState(
        task_id=task_id,
        objective=objective,
        repository_state={
            "workspace": str(ws),
            "baseline_tree_sha256": baseline_tree_sha,
            "latest_tree_sha256": baseline_tree_sha,
            "baseline_passed": baseline["passed"],
        },
        requirements=[dict(r, status="pending") for r in reqs],
        acceptance_criteria=acceptance_criteria,
        resource_budgets={
            "timeout_s": timeout_s,
            "max_turns": max_turns,
            "max_revisions": max_revisions,
            "min_external_escalation_s": 40 if timeout_s >= 90 else 10,
        },
        outstanding_obligations=list(acceptance_criteria),
    )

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
    candidate_ready_for_external = False
    acceptance_receipt_id: str | None = None
    authoritative_receipt: dict[str, Any] | None = None
    prev_raw_sha = baseline_tree_sha
    prev_sem_sha = initial_semantic_sha
    seen_sem_hashes: list[str] = [initial_semantic_sha]
    prev_fail_sig = ""
    seen_prompt_hashes: list[str] = []

    target_src_files = [
        f
        for f in baseline_idx["files"]
        if f.endswith(".py") and not f.startswith("tests/") and not Path(f).name.startswith("test_")
    ] or ["workspace"]

    for attempt in range(1, max_revisions + 1):
        if cancel_event is not None and cancel_event.is_set():
            break
        elapsed = time.monotonic() - t0
        rem_s = int(timeout_s - elapsed)
        min_ext_s = int(ledger.resource_budgets["min_external_escalation_s"])
        if attempt > 1:
            if rem_s <= 15:
                break
            # Prevent budget-starved external adapter escalations (S9 DIAG-DISP-STARVED-ESCALATION)
            if cur_engine_id != "native_horus" and rem_s < min_ext_s and engine_factory is None:
                break

        if attempt > 1 and not _worker_matches_routing(
            qualification_conn,
            cur_engine_id,
            cur_model,
            eff_required,
            eff_allowed,
            available_engines=available_engines,
            available_models=available_models,
            current_model_digests=current_model_digests,
        ):
            # THOTH status is re-read at every escalation.  Never carry an
            # unqualified primary into attempt 2 merely because it was selected
            # before a qualification was revoked or downgraded.
            replacement = select_qualified_worker(
                task_info["task_class"],
                task_info["primary_language"],
                available_engines=available_engines,
                available_models=available_models,
                conn=qualification_conn,
                policy=policy,
                required_competencies=eff_required,
                allowed_engines=eff_allowed,
                current_model_digests=current_model_digests,
            )
            if not replacement.get("available"):
                if replacement.get("outcome") == CAPABILITY_DENIED or replacement.get("code") == NO_QUALIFIED_ENGINE:
                    return _early_orchestration_denial(
                        task_id,
                        pid,
                        proc_engine.load(pid).current_state.value,
                        replacement,
                        mission_id=mission_id,
                        selection=replacement,
                        worker_history=worker_history,
                    )
                return {
                    "task_id": task_id,
                    "procedure_id": pid,
                    "procedure_state": proc_engine.load(pid).current_state.value,
                    "outcome": EngineOutcome.ENGINE_UNAVAILABLE.value,
                    "selection": replacement,
                    "error": replacement.get("reason"),
                    "worker_history": worker_history,
                }
            cur_engine_id = str(replacement["engine_id"])
            cur_model = str(replacement["model"])
            sel = replacement
            if audit_model is None:
                eff_audit_model = sel.get("audit_model")

        mission_attempt_request: ActionRequest | None = None
        if mission_context is not None:
            mission_attempt_request, mission_attempt_auth, dispatched = _dispatch_mission_attempt(
                mission_context, attempt, cur_engine_id, cur_model
            )
            if not mission_attempt_auth.allowed:
                return _early_orchestration_denial(
                    task_id,
                    pid,
                    proc_engine.load(pid).current_state.value,
                    mission_attempt_auth,
                    mission_id=mission_id,
                    selection=sel,
                    worker_history=worker_history,
                )
            if not dispatched:
                return _early_orchestration_replay(
                    task_id,
                    pid,
                    proc_engine.load(pid).current_state.value,
                    mission_attempt_auth,
                    mission_id=mission_id,
                    worker_history=worker_history,
                )

        if proc_engine.load(pid).current_state == ProcedureState.LOCALIZATION:
            proc_engine.transition(
                pid,
                ProcedureState.IMPLEMENTATION,
                evidence=TransitionEvidence(
                    producer="horus.eqd.dispatcher",
                    checks_passed=True,
                    artifacts={"target_files": target_src_files, "expect_no_change": expect_no_change},
                ),
            )

        # The selected provider checks residency. Never evict unrelated models to pass that check.
        provider = factory(cur_engine_id)
        spec = EngineTaskSpec(
            task_id=f"{task_id}_att{attempt}",
            workspace=ws,
            objective=objective,
            model=cur_model,
            timeout_s=max(15, min(timeout_s, rem_s)),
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
        lifecycle.transition(AcceptanceLifecycleState.IMPLEMENTING, actor="horus.eqd.dispatcher", reason=f"attempt_{attempt}")
        prompt_hash_now = hashlib.sha256(f"{objective}\n{corrective_note}".encode("utf-8")).hexdigest()[:24]
        hooks = {k: v for k, v in (("cancel_event", cancel_event), ("on_event", on_event)) if v is not None}
        with worker_mission(mission_context):
            res = provider.execute(spec, **hooks)
        final_res = res
        if mission_context is not None and mission_attempt_request is not None:
            post_attempt_auth = _authorize_mission_request(mission_context, mission_attempt_request)
            if not post_attempt_auth.allowed:
                worker_history.append({
                    "attempt": attempt,
                    "engine_id": cur_engine_id,
                    "model": cur_model,
                    "engine_outcome": res.outcome.value,
                    "mission_authorization": post_attempt_auth.to_dict(),
                })
                return _early_orchestration_denial(
                    task_id,
                    pid,
                    proc_engine.load(pid).current_state.value,
                    post_attempt_auth,
                    mission_id=mission_id,
                    selection=sel,
                    worker_history=worker_history,
                )
        total_ptok += res.prompt_tokens
        total_ctok += res.completion_tokens

        # Record worker's completion strictly as an untrusted proposal
        proc_engine.record_untrusted_worker_proposal(
            pid,
            worker_id=cur_engine_id,
            model=cur_model,
            claimed_status=res.outcome.value,
            summary=res.error or "worker execution finished",
            changed_files=res.changed_files,
        )
        cur_tree_sha = compute_workspace_tree_sha256(ws)
        cur_sem_sha = compute_workspace_semantic_sha256(ws)
        ledger.repository_state["latest_tree_sha256"] = cur_tree_sha
        proc_engine.transition(
            pid,
            ProcedureState.STATIC_ANALYSIS,
            evidence=TransitionEvidence(
                producer="horus.eqd.implementation_gate",
                checks_passed=True,
                artifacts={"tree_sha256": cur_tree_sha, "expect_no_change": expect_no_change},
            ),
        )

        # A retry gets its own evidence and operator guidance.
        verification_note = ""
        # Static Analysis + Deterministic Verification (pytest in bwrap + VerificationReceipt)
        static_rep = run_static_analysis_procedure(
            ws,
            baseline_symbols=baseline_symbols,
            tx_guard=outer_guard,
            target_files=[f for f in target_src_files if f != "workspace"],
            required_new_tests=required_new_tests,
            check_required_tests=True,
            allow_stubs=expect_no_change,
        )
        det = run_deterministic_quality_checks(
            ws,
            task_id=spec.task_id,
            protected_tests=protected_tests,
            required_new_tests=required_new_tests,
            use_os_sandbox=use_os_sandbox,
            permitted_files=permitted_files,
        )
        val_after = outer_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
        clean_changed = [c for c in val_after["changed_files"] if not is_adapter_pollution_path(c)]
        comment_only_edit = bool(
            not expect_no_change
            and cur_tree_sha != prev_raw_sha
            and cur_sem_sha == prev_sem_sha
        )

        det["duplicate_imports"] = val_after["duplicate_imports"]
        det["missing_required_tests"] = val_after["missing_required_tests"]
        det["weak_tests"] = val_after["weak_tests"]
        det["unauthorized_files"] = [u for u in val_after["unauthorized_files"] if not is_adapter_pollution_path(u)]
        det["unbound_names"] = static_rep["unbound_names"]
        det["symbol_misplacements"] = static_rep["symbol_misplacements"]
        det["comment_only_modification"] = comment_only_edit
        det["all_passed"] = bool(
            det.get("all_passed")
            and val_after["ok"]
            and static_rep["syntax_clean"]
            and static_rep["symbols_intact"]
            and static_rep["scope_clean"]
            and not (expect_no_change and clean_changed)
            and not (comment_only_edit and not baseline["passed"])
        )

        rcpt_dict = det.get("receipt") or {}
        v_rcpt_id = str(rcpt_dict.get("receipt_id") or f"vrcpt_{uuid.uuid4().hex[:12]}")
        ledger.verification_evidence.append(
            {
                "attempt": attempt,
                "receipt_id": v_rcpt_id,
                "outcome_class": rcpt_dict.get("outcome_class"),
                "all_passed": det["all_passed"],
            }
        )

        if static_rep["syntax_clean"] and static_rep["symbols_intact"] and static_rep["scope_clean"] and static_rep["protected_intact"]:
            proc_engine.transition(
                pid,
                ProcedureState.REGRESSION_TESTING,
                evidence=TransitionEvidence(
                    producer="horus.eqd.static_analyzer",
                    checks_passed=True,
                    artifacts={
                        "syntax_clean": True,
                        "symbols_intact": True,
                        "scope_clean": True,
                        "protected_intact": True,
                    },
                ),
            )
            if det["all_passed"]:
                proc_engine.transition(
                    pid,
                    ProcedureState.INDEPENDENT_VERIFICATION,
                    evidence=TransitionEvidence(
                        producer="horus.eqd.regression_gate",
                        checks_passed=True,
                        receipt_id=v_rcpt_id,
                        artifacts={"pytest_passed": True, "required_tests_ok": True},
                    ),
                )

        run_sem_model = (
            None
            if (cur_engine_id == "native_horus" and res.metadata.get("audit_ran") and reviewer_chat_fn is None and attempt == 1)
            else eff_audit_model
        )
        qca_ok, wo, (q_pt, q_ct) = run_s10_independent_qca(
            ws,
            objective=objective,
            requirements=reqs,
            deterministic_report=det,
            changed_files=clean_changed,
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
            "verification_receipt_id": v_rcpt_id,
            "wall_s": res.wall_s,
            "changed_files": clean_changed,
        })
        work_orders.append(asdict(wo))

        if mission_context is not None and mission_attempt_request is not None:
            post_qca_auth = _authorize_mission_request(mission_context, mission_attempt_request)
            if not post_qca_auth.allowed:
                return _early_orchestration_denial(
                    task_id,
                    pid,
                    proc_engine.load(pid).current_state.value,
                    post_qca_auth,
                    mission_id=mission_id,
                    selection=sel,
                    worker_history=worker_history,
                )

        if (
            qca_ok
            and det["all_passed"]
            and res.outcome != EngineOutcome.ENGINE_UNAVAILABLE
            and proc_engine.load(pid).current_state == ProcedureState.INDEPENDENT_VERIFICATION
        ):
            lifecycle.transition(AcceptanceLifecycleState.CANDIDATE_READY, actor="horus.eqd.regression_gate", reason="candidate_ready")
            lifecycle.transition(AcceptanceLifecycleState.INTERNAL_CHECKS_PASSED, actor="horus.eqd.qca_gate", reason="internal_checks_passed")
            lifecycle.transition(
                AcceptanceLifecycleState.INDEPENDENT_VERIFICATION_PENDING,
                actor="horus.eqd.qca_gate",
                reason="awaiting_authoritative_verifier",
            )
            verification_note = (
                "an external verifier has to grade this"
                if external_verification_required
                else independent_evidence_gap(
                    protected_tests=protected_tests, operator_tests=operator_tests, changed_files=clean_changed
                )
            )
            if verification_note:
                candidate_ready_for_external = True
                break

            decision, auth_rcpt, det = finalize_repository_acceptance(
                ws,
                task_id=task_id,
                objective=objective,
                requirements=reqs,
                initial_workspace_sha256=initial_jcs_workspace_sha,
                protected_tests=protected_tests,
                required_new_tests=required_new_tests,
                permitted_files=permitted_files,
                expect_no_change=expect_no_change,
                deterministic_report=det,
                advisory_audit_passed=qca_ok,
                use_os_sandbox=use_os_sandbox,
                conn=conn,
                operator_tests=operator_tests,
                changed_files=clean_changed,
                original_files=original_files if original_files is not None else outer_guard.before_bytes,
            )
            operator_run = det.get("operator_acceptance")
            if operator_run is not None:
                verification_note = (
                    f"{operator_run['passed_tests']} of {operator_run['collected_tests']} "
                    "acceptance tests passed in a separate process"
                )
            if decision == AcceptanceLifecycleState.VERIFIED_SUCCESS:
                lifecycle.transition(
                    AcceptanceLifecycleState.VERIFIED_SUCCESS,
                    actor="horus.authority.independent_repo_verifier",
                    reason="authoritative_receipt_verified",
                    validated_receipt=auth_rcpt,
                )
                proc_engine.transition(
                    pid,
                    ProcedureState.ACCEPTANCE,
                    evidence=TransitionEvidence(
                        producer="horus.authority.independent_repo_verifier",
                        checks_passed=True,
                        receipt_id=auth_rcpt["receipt_id"],
                        artifacts={
                            "qca_verdict": "accepted",
                            "deterministic_all_passed": True,
                            "protected_intact": not bool(val_after["protected_tampered"]),
                            "verification_receipt_id": auth_rcpt["receipt_id"],
                            "acceptance_receipt_sha256": auth_rcpt["receipt_sha256"],
                        },
                    ),
                )
                for req_item in ledger.requirements:
                    req_item["status"] = "verified"
                ledger.outstanding_obligations = []
                acceptance_receipt_id = str(auth_rcpt["receipt_id"])
                authoritative_receipt = auth_rcpt
                accepted = True
                break
            if operator_run is not None and not operator_run["passed"]:
                # Stop here: another attempt would let the worker search for code that passes
                # tests it is not supposed to know about.
                acceptance_failure = str(operator_run["output_excerpt"])[-3000:]
                lifecycle.transition(
                    AcceptanceLifecycleState.REJECTED,
                    actor="horus.authority.independent_repo_verifier",
                    reason="operator_acceptance_tests_failed",
                )
                break
            failed_checks = [c for c in (det.get("acceptance_checks") or []) if not c.get("passed")]
            if failed_checks:
                wo.verdict = "rejected"
                wo.defects.extend(_acceptance_check_defects(ws, failed_checks, det, required_new_tests))
                wo.summary = f"{wo.summary} Independent acceptance rejected: {', '.join(c['check'] for c in failed_checks)}.".strip()
                work_orders[-1] = asdict(wo)

        cur_fail_sig = compute_failure_signature(str(det.get("failure_excerpt") or ""))
        np_check = detect_non_progressing_execution(
            prev_raw_tree_sha=prev_raw_sha,
            cur_raw_tree_sha=cur_tree_sha,
            prev_semantic_sha=prev_sem_sha,
            cur_semantic_sha=cur_sem_sha,
            seen_semantic_hashes=seen_sem_hashes,
            prev_failure_sig=prev_fail_sig,
            cur_failure_sig=cur_fail_sig,
            cur_prompt_sha=prompt_hash_now,
            seen_prompt_hashes=seen_prompt_hashes,
        )
        prev_raw_sha = cur_tree_sha
        prev_sem_sha = cur_sem_sha
        seen_sem_hashes.append(cur_sem_sha)
        prev_fail_sig = cur_fail_sig
        seen_prompt_hashes.append(prompt_hash_now)
        wo.recovery_strategy = select_recovery_strategy(attempt + 1, non_progress_info=np_check)
        if np_check["comment_only_modification"]:
            wo.summary += " [COMMENT-ONLY MODIFICATION REJECTED AS NON-PROGRESS]"

        # Independently diagnose failure mechanism for ledger & bounded redispatch
        diag_mech, diag_contrib, diag_code, diag_sum = diagnose_execution_row(
            {
                "task_id": task_id,
                "outcome": res.outcome.value,
                "error": res.error,
                "prompt_tokens": res.prompt_tokens,
                "completion_tokens": res.completion_tokens,
                "wall_s": res.wall_s,
                "changed_files": clean_changed,
                "work_orders": [asdict(wo)],
                "grade": {
                    "passed": False,
                    "required_tests_present": not bool(val_after["missing_required_tests"]),
                    "baseline_returncode": baseline["returncode"],
                    "receipt": rcpt_dict,
                },
            }
        )
        if diag_mech is CausalFailureMechanism.INDEPENDENT_VERIFICATION_FAILURE and not verification_note:
            verification_note = diag_sum
        ledger.prior_failures.append(
            {
                "attempt": attempt,
                "engine_id": cur_engine_id,
                "model": cur_model,
                "mechanism": diag_mech.value,
                "contributing": [c.value for c in diag_contrib],
                "code": diag_code,
                "summary": diag_sum,
            }
        )
        corrective_note = wo.to_instructions()

        if attempt < max_revisions:
            try:
                proc_engine.transition(
                    pid,
                    ProcedureState.LOCALIZATION,
                    evidence=TransitionEvidence(
                        producer="horus.eqd.redispatcher",
                        checks_passed=False,
                        artifacts={"diagnostic_code": diag_code, "mechanism": diag_mech.value},
                    ),
                )
            except ProcedureTransitionError:
                proc_engine.transition(
                    pid,
                    ProcedureState.BLOCKED,
                    evidence=TransitionEvidence(
                        producer="horus.eqd.redispatcher",
                        checks_passed=False,
                        artifacts={"reason": "corrective_budget_exhausted"},
                        notes="corrective_budget_exhausted",
                    ),
                )
                break

        sec_eng = str(sel.get("secondary_engine_id") or "")
        sec_mod = str(sel.get("secondary_model") or cur_model)
        if policy == "heterogeneous" and sec_eng and (sec_eng != cur_engine_id or sec_mod != cur_model):
            if val_after["syntax_errors"] or val_after["duplicate_imports"] or val_after["rolled_back"]:
                outer_guard.rollback_all()
            cur_engine_id = sec_eng
            cur_model = sec_mod

    final_val = outer_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    final_changed = [c for c in final_val["changed_files"] if not is_adapter_pollution_path(c)]

    if not accepted and not candidate_ready_for_external and proc_engine.load(pid).current_state not in {
        ProcedureState.BLOCKED,
        ProcedureState.FAILED,
        ProcedureState.CANCELLED,
    }:
        proc_engine.transition(
            pid,
            ProcedureState.FAILED,
            evidence=TransitionEvidence(
                producer="horus.eqd.finalizer",
                checks_passed=False,
                artifacts={"worker_attempts": len(worker_history)},
                notes="unaccepted_after_bounded_attempts",
            ),
        )

    if candidate_ready_for_external and final_val["ok"]:
        final_outcome = EngineOutcome.INDEPENDENT_VERIFICATION_PENDING
    elif accepted and final_val["ok"] and proc_engine.load(pid).current_state == ProcedureState.ACCEPTANCE and authoritative_receipt:
        final_outcome = EngineOutcome.VERIFIED_SUCCESS
    elif final_res is not None and final_res.outcome in {
        EngineOutcome.ENGINE_UNAVAILABLE,
        EngineOutcome.PROVIDER_INCOMPATIBLE,
        EngineOutcome.ENVIRONMENT_FAILURE,
        EngineOutcome.EXECUTION_TIMEOUT,
    }:
        final_outcome = final_res.outcome
    elif lifecycle.state == AcceptanceLifecycleState.REJECTED or (worker_history and not final_val["ok"]):
        final_outcome = EngineOutcome.VERIFICATION_FAILURE
    else:
        final_outcome = (
            EngineOutcome.ENGINEERING_FAILURE
            if (final_res and final_res.outcome == EngineOutcome.ENGINEERING_FAILURE)
            else EngineOutcome.VERIFICATION_FAILURE
        )

    if mission_context is not None:
        final_request = _mission_request(mission_context, "verification", cost_usd=0.0)
        final_auth = _authorize_mission_request(mission_context, final_request)
        if not final_auth.allowed:
            return _early_orchestration_denial(
                task_id,
                pid,
                proc_engine.load(pid).current_state.value,
                final_auth,
                mission_id=mission_id,
                selection=sel,
                worker_history=worker_history,
            )
        revisions_exhausted = bool(
            worker_history
            and len(worker_history) >= max_revisions
            and not accepted
            and not candidate_ready_for_external
        )
        try:
            _finalize_mission_after_run(
                mission_context,
                accepted=accepted,
                revisions_exhausted=revisions_exhausted,
            )
        except Exception as exc:
            return _early_orchestration_denial(
                task_id,
                pid,
                proc_engine.load(pid).current_state.value,
                _act07_denial(
                    "MISSION_STATE_ERROR",
                    f"post-run mission transition failed: {exc}",
                    covered_by=f"mission_id={mission_id}",
                ),
                mission_id=mission_id,
                selection=sel,
                worker_history=worker_history,
            )

    final_proc = proc_engine.load(pid)
    result = {
        "task_id": task_id,
        "procedure_id": pid,
        "procedure_state": final_proc.current_state.value,
        "lifecycle_state": lifecycle.state.value,
        "lifecycle_history": lifecycle.history,
        "procedure_transitions": len(final_proc.transitions),
        "acceptance_receipt_id": acceptance_receipt_id,
        "acceptance_receipt": authoritative_receipt,
        "outcome": final_outcome.value,
        "accepted": accepted,
        "verification_note": verification_note,
        "acceptance_failure": acceptance_failure,
        "task_classification": task_info,
        "selection": sel,
        "dispatcher_state": asdict(ledger),
        "worker_history": worker_history,
        "work_orders": work_orders,
        "changed_files": final_changed,
        "rolled_back": final_val["rolled_back"],
        "prompt_tokens": total_ptok,
        "completion_tokens": total_ctok,
        "wall_s": round(time.monotonic() - t0, 2),
    }
    if mission_context is not None:
        result["mission_id"] = mission_id
        result["mission_authorization"] = mission_context["authorization"].to_dict()
        mission_row = mission_store.get(mission_id) if mission_store is not None else None
        result["mission_status"] = mission_row["status"] if mission_row else None
    return result
