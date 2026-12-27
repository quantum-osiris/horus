# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Production Quality Engineering Agent (PQE).

Executes deterministic procedure-directed software engineering driven by
`EngineeringProcedureEngine`:
  1. Repository & symbol indexing + topological dependency ordering
  2. Baseline reproduction inside OS sandbox
  3. Failure localization & exact per-module symbol contract extraction
  4. Relevant context & verified experience acquisition (leakage-free)
  5. Minimal source-only implementation (strictly separated from test authoring)
  6. AST static analysis (syntax, duplicate imports, cross-file symbol placement,
     lexical unbound-name `NameError` detection, stub/NotImplementedError guard)
  7. Dedicated regression-test generation, anti-self-weakening guard & execution
  8. Patch validation & clean no-change verification
"""

from __future__ import annotations

import ast
import hashlib
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.aider_udiff import apply_unified_diff_to_content, find_diffs
from horus.assimilated.gemini_guards import detect_omission_placeholders
from horus.assimilated.vibe_io import atomic_replace, read_safe
from horus.configuration.enforcement import prompt_source, read_gate
from horus.engine.edits import apply_edit_to_content, parse_search_replace_blocks
from horus.engine.transaction import EditTransaction, TransactionError
from horus.engine.ollama_chat import OllamaChat
from horus.engine.profiles import get_profile
from horus.engine.session import Session
from horus.quality.diagnostics import (
    compute_failure_signature,
    compute_workspace_semantic_sha256,
    detect_cross_file_symbol_misplacement,
    detect_non_progressing_execution,
    detect_self_weakened_test,
    detect_stub_or_unimplemented_functions,
    detect_truncated_fence,
    detect_unbound_python_names,
    detect_zero_diff_loop,
    is_adapter_pollution_path,
    localize_pytest_failures,
)
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    _snapshot_hashes,
    _snapshot_workspace_bytes,
    discover_dependencies,
    extract_requirement_checklist,
    find_duplicate_top_level_imports,
    index_repository,
    run_baseline_reproduction,
    select_relevant_tests,
)
from horus.quality.state_machine import (
    EngineeringProcedureEngine,
    ProcedureState,
    ProcedureTransitionError,
    TransitionEvidence,
)
from horus.quality.test_engineer import audit_test_quality, verify_regression_test_discriminates
from horus.quality.verifier import _normalize_rel_posix
from horus.sandbox_os import host_test_env, run_in_os_sandbox
from horus.security import SafePathError, SafePathGuard

_FILE_BLOCK_RE = re.compile(
    r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n```[A-Za-z0-9_+-]*\n(.*?)```",
    re.DOTALL,
)
_UNCLOSED_TAIL_FILE_RE = re.compile(
    r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n```[A-Za-z0-9_+-]*\n(.*)$",
    re.DOTALL,
)
_SINGLE_FENCE_RE = re.compile(r"```(?:python|py)?\s*\n(.*?)```", re.DOTALL)
_NO_CHANGE_RE = re.compile(r"\bNO_CHANGE_NEEDED\b")
_BACKTICK_PY_PATH_RE = re.compile(r"`([A-Za-z0-9_./-]+?\.(?:py|ts|js|rs|toml|json))`")


@dataclass
class PQEExecutionStats:
    procedure_id: str = ""
    final_state: str = "INTAKE"
    rounds: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    wall_s: float = 0.0
    edits_applied: int = 0
    test_runs: int = 0
    static_checks_run: int = 0
    changed_files: list[str] = field(default_factory=list)
    verification_passed: bool = False
    test_discriminates_baseline: bool = False
    policy_violation: bool = False
    zero_diff_loops_broken: int = 0
    comment_only_rejected: int = 0
    semantic_loops_broken: int = 0
    self_weakening_blocked: int = 0
    recovery_strategies: list[str] = field(default_factory=list)
    failure_class: str = ""
    errors: list[str] = field(default_factory=list)
    pre_work_memory_ids: list[str] = field(default_factory=list)


def compute_workspace_tree_sha256(workspace: Path) -> str:
    """Compute canonical SHA-256 tree digest across all regular workspace files."""
    hashes = _snapshot_hashes(_snapshot_workspace_bytes(workspace))
    items = [f"{k}:{hashes[k]}" for k in sorted(hashes) if not is_adapter_pollution_path(k)]
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest()


def order_source_files_topologically(
    idx: dict[str, Any],
    deps: dict[str, Any],
    objective: str = "",
    *,
    permitted_files: Sequence[str] | None = None,
) -> list[str]:
    """Order mutable source files leaf-first so base modules precede dependent modules."""
    all_files = [str(f) for f in (idx.get("files") or [])]
    src_files = [
        f
        for f in all_files
        if f.endswith(".py")
        and not f.startswith("tests/")
        and not Path(f).name.startswith("test_")
        and Path(f).name != "__init__.py"
    ]
    if permitted_files is not None:
        perm_set = {_normalize_rel_posix(p) for p in permitted_files if str(p).strip()}
        filtered = [f for f in src_files if f in perm_set]
        if filtered:
            src_files = filtered

    mentioned = [
        _normalize_rel_posix(m.group(1))
        for m in _BACKTICK_PY_PATH_RE.finditer(objective or "")
    ]
    mentioned_src = [
        m
        for m in mentioned
        if m.endswith(".py") and not m.startswith("tests/") and not Path(m).name.startswith("test_")
    ]
    for m in mentioned_src:
        if m not in src_files:
            src_files.append(m)

    mod_to_file: dict[str, str] = {}
    for rel in src_files:
        mod = rel[:-3]
        if mod.startswith("src/"):
            mod = mod[4:]
        mod_to_file[mod.replace("/", ".")] = rel

    local_edges = deps.get("local_edges") or {}
    prereqs: dict[str, set[str]] = {rel: set() for rel in src_files}
    for rel in src_files:
        for imp in local_edges.get(rel, ()):
            for mname, target_rel in mod_to_file.items():
                if target_rel != rel and (imp == mname or imp.startswith(mname + ".")):
                    prereqs[rel].add(target_rel)

    ordered: list[str] = []
    remaining = set(src_files)
    while remaining:
        ready = sorted(f for f in remaining if not (prereqs.get(f, set()) & remaining))
        if not ready:
            ordered.extend(sorted(remaining))
            break
        ordered.extend(ready)
        remaining -= set(ready)
    return ordered


def build_symbol_contract_summary(
    workspace: Path,
    baseline_idx: dict[str, Any],
    target_files: Sequence[str],
) -> str:
    """Build exact module -> import path & public symbol contract table to prevent cross-file misplacement."""
    py_syms = baseline_idx.get("python_symbols") or {}
    lines: list[str] = []
    for rel in target_files:
        mod = rel[:-3] if rel.endswith(".py") else rel
        if mod.startswith("src/"):
            mod = mod[4:]
        import_name = mod.replace("/", ".")
        info = py_syms.get(rel) or {}
        funcs = list(info.get("functions") or [])
        classes = list(info.get("classes") or [])
        sigs: list[str] = []
        fp = workspace / rel
        if fp.is_file():
            try:
                tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=rel)
                for node in tree.body:
                    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        args_txt = ast.unparse(node.args)
                        ret_txt = f" -> {ast.unparse(node.returns)}" if node.returns else ""
                        sigs.append(f"def {node.name}({args_txt}){ret_txt}")
                    elif isinstance(node, ast.ClassDef):
                        methods = [
                            m.name
                            for m in node.body
                            if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and not m.name.startswith("__")
                        ]
                        sigs.append(f"class {node.name} (methods: {methods or ['__init__']})")
            except (OSError, SyntaxError):
                sigs = [*funcs, *classes]
        lines.append(
            f"- `{rel}` (importable as `{import_name}`): MUST define {sigs if sigs else (funcs + classes or ['per objective'])}"
        )
    return "\n".join(lines)


def run_static_analysis_procedure(
    workspace: Path,
    *,
    baseline_symbols: dict[str, dict[str, Any]],
    tx_guard: TransactionalWorkspaceGuard,
    target_files: Sequence[str],
    required_new_tests: Sequence[str] = (),
    check_required_tests: bool = False,
    allow_stubs: bool = False,
) -> dict[str, Any]:
    """Run deterministic Python AST static analysis across syntax, imports, symbols, scope, and stubs."""
    val = tx_guard.verify_and_enforce(
        required_new_tests=required_new_tests if check_required_tests else (),
        rollback_on_violation=True,
    )
    cur_idx = index_repository(workspace)
    cur_symbols = cur_idx.get("python_symbols") or {}

    symbol_misplacements = detect_cross_file_symbol_misplacement(baseline_symbols, cur_symbols)
    unbound_names: list[dict[str, Any]] = []
    stub_functions: list[dict[str, Any]] = []

    inspect_paths = sorted(set(target_files) | set(val.get("changed_files") or []))
    for rel in inspect_paths:
        if not rel.endswith(".py") or is_adapter_pollution_path(rel):
            continue
        fp = workspace / rel
        if not fp.is_file():
            continue
        src = read_safe(fp).text
        unbound_names.extend(detect_unbound_python_names(src, rel_path=rel))
        if not allow_stubs and not rel.startswith("tests/") and not Path(rel).name.startswith("test_"):
            stub_functions.extend(detect_stub_or_unimplemented_functions(src, rel_path=rel))

    syntax_clean = len(val["syntax_errors"]) == 0 and len(val["duplicate_imports"]) == 0
    symbols_intact = len(symbol_misplacements) == 0
    scope_clean = len(unbound_names) == 0 and len(stub_functions) == 0
    protected_intact = len(val["protected_tampered"]) == 0 and len(val["unauthorized_files"]) == 0 and len(val["secret_hits"]) == 0

    diagnostics: list[str] = []
    for syn in val["syntax_errors"]:
        diagnostics.append(f"SyntaxError in `{syn['path']}` line {syn['line']}: {syn['msg']}")
    for rpath, dups in val["duplicate_imports"].items():
        diagnostics.append(f"Duplicate top-level imports in `{rpath}`: {dups}")
    for mis in symbol_misplacements:
        if mis["moved_to"]:
            diagnostics.append(
                f"Cross-file symbol misplacement: `{mis['symbol']}` MUST remain defined in `{mis['expected_path']}` "
                f"(found instead in `{mis['moved_to']}`). Keep `{mis['symbol']}` in `{mis['expected_path']}`!"
            )
        else:
            diagnostics.append(f"Missing required baseline symbol `{mis['symbol']}` in `{mis['expected_path']}`.")
    for unb in unbound_names:
        diagnostics.append(
            f"Guaranteed NameError in `{unb['path']}` line {unb['line']}: unbound identifier `{unb['name']}` "
            "(missing import or out-of-scope variable)."
        )
    for stb in stub_functions:
        diagnostics.append(
            f"Unimplemented stub `{stb['function']}` ({stb['kind']}) left in `{stb['path']}` line {stb['line']} — "
            "implement complete working logic."
        )

    return {
        "ok": bool(syntax_clean and symbols_intact and scope_clean and protected_intact),
        "syntax_clean": syntax_clean,
        "symbols_intact": symbols_intact,
        "scope_clean": scope_clean,
        "protected_intact": protected_intact,
        "symbol_misplacements": symbol_misplacements,
        "unbound_names": unbound_names,
        "stub_functions": stub_functions,
        "validation": val,
        "diagnostics": diagnostics,
    }


def _extract_file_blocks(
    raw_content: str,
    *,
    default_single_target: str | None = None,
) -> tuple[list[tuple[str, str]], bool]:
    cleaned = strip_all_reasoning_blocks(raw_content or "")
    writes: list[tuple[str, str]] = []
    seen: dict[str, int] = {}

    for m in _FILE_BLOCK_RE.finditer(cleaned):
        raw_path = m.group(1).strip().strip("`'\"")
        body = m.group(2)
        if not raw_path:
            continue
        if not body.endswith("\n") and body:
            body += "\n"
        if raw_path in seen:
            writes[seen[raw_path]] = (raw_path, body)
        else:
            seen[raw_path] = len(writes)
            writes.append((raw_path, body))

    # Safe unclosed-fence recovery ONLY when the truncated tail still parses cleanly as valid Python AST
    trunc = detect_truncated_fence(cleaned)
    if trunc["unclosed_fence"]:
        m_tail = _UNCLOSED_TAIL_FILE_RE.search(cleaned)
        if m_tail:
            t_path = m_tail.group(1).strip().strip("`'\"")
            t_body = m_tail.group(2)
            if t_path and t_path not in seen and t_path.endswith(".py") and t_body.strip():
                candidate = t_body if t_body.endswith("\n") else (t_body + "\n")
                try:
                    ast.parse(candidate, filename=t_path)
                    seen[t_path] = len(writes)
                    writes.append((t_path, candidate))
                except SyntaxError:
                    pass

    if not writes and default_single_target:
        m_single = _SINGLE_FENCE_RE.search(cleaned)
        if m_single:
            body = m_single.group(1)
            if not body.endswith("\n") and body:
                body += "\n"
            writes.append((default_single_target, body))

    no_change = bool(_NO_CHANGE_RE.search(cleaned)) and not writes
    return writes, no_change


def apply_pqe_mutations(
    repo: Path,
    raw_content: str,
    *,
    protected_tests: Sequence[str],
    allowed_write_paths: Sequence[str] | None,
    default_single_target: str | None = None,
) -> tuple[list[str], list[str]]:
    """Apply FILE blocks / SEARCH-REPLACE / udiff mutations restricted to `allowed_write_paths`.

    Files outside the stage's scope are refused and skipped. The remaining edits are written together,
    or not at all when one of them cannot be applied.
    """
    guard = SafePathGuard(repo)
    prot_set = {_normalize_rel_posix(p) for p in protected_tests if str(p).strip()}
    allow_set = (
        {_normalize_rel_posix(p) for p in allowed_write_paths if str(p).strip()}
        if allowed_write_paths is not None
        else None
    )
    applied: list[str] = []
    errors: list[str] = []
    rejected: list[str] = []  # edits that were allowed but could not be applied
    tx = EditTransaction(repo)

    def _can_write(rel: str) -> tuple[bool, Path | None, str]:
        norm = _normalize_rel_posix(rel)
        if not norm:
            errors.append(f"invalid empty path: {rel!r}")
            return False, None, ""
        if norm in prot_set:
            errors.append(f"refused protected test modification: {norm}")
            return False, None, norm
        if allow_set is not None and norm not in allow_set:
            errors.append(f"path outside active procedure stage write scope ({sorted(allow_set)}): {norm}")
            return False, None, norm
        try:
            return True, guard.resolve_safe(norm, allow_nonexistent=True).resolve(), norm
        except SafePathError as exc:
            errors.append(str(exc))
            return False, None, norm

    def _write_validated(target: Path, norm: str, body: str) -> bool:
        placeholders = detect_omission_placeholders(body)
        if placeholders and target.is_file():
            rejected.append(f"omission placeholder rejected in `{norm}`: {placeholders[0]!r}")
            return False
        if target.suffix == ".py":
            try:
                ast.parse(body, filename=norm)
            except SyntaxError as exc:
                rejected.append(f"SyntaxError in `{norm}` line {exc.lineno}: {exc.msg}")
                return False
            dups = find_duplicate_top_level_imports(body)
            if dups:
                rejected.append(f"duplicate top-level imports in `{norm}`: {dups}")
                return False
        tx.write(target, body)
        if norm not in applied:
            applied.append(norm)
        return True

    def _finish() -> tuple[list[str], list[str]]:
        if not rejected:
            try:
                tx.commit()
                return applied, errors
            except TransactionError as exc:
                rejected.append(str(exc))
        elif applied:
            rejected.append("no file was changed, because the edits in a reply are applied together")
        return [], errors + rejected

    writes, _ = _extract_file_blocks(raw_content, default_single_target=default_single_target)
    if writes:
        for rel, body in writes:
            ok, target, norm = _can_write(rel)
            if ok and target is not None:
                _write_validated(target, norm, body)
        return _finish()

    cleaned = strip_all_reasoning_blocks(raw_content or "")
    sr_blocks = parse_search_replace_blocks(cleaned)
    if sr_blocks:
        for rel, search, replace in sr_blocks:
            eff_rel = rel or default_single_target or ""
            if not eff_rel:
                continue
            ok, target, norm = _can_write(eff_rel)
            if not ok or target is None:
                continue
            cur = tx.read(target) or ""
            try:
                nxt = apply_edit_to_content(cur, search, replace)
            except ValueError as exc:
                rejected.append(f"SEARCH/REPLACE mismatch in `{norm}`: {exc}")
                continue
            _write_validated(target, norm, nxt)
        return _finish()

    for rel, hunk in find_diffs(cleaned):
        eff_rel = rel or default_single_target or ""
        if not eff_rel:
            continue
        ok, target, norm = _can_write(eff_rel)
        if not ok or target is None:
            continue
        cur = tx.read(target)
        try:
            nxt = apply_unified_diff_to_content(cur, hunk)
        except Exception as exc:
            rejected.append(f"udiff error in `{norm}`: {exc}")
            continue
        _write_validated(target, norm, nxt)
    return _finish()


def _run_pytest_targets(
    repo: Path,
    targets: Sequence[str] | None = None,
    *,
    use_os_sandbox: bool = True,
    timeout_s: int = 45,
) -> tuple[bool, int, str]:
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "--tb=short", "-vv"]
    valid_targets = [str(t) for t in (targets or ()) if (repo / str(t)).exists()]
    if valid_targets:
        argv.extend(valid_targets)
    elif (repo / "tests").is_dir():
        argv.append("tests")
    from horus.verifier import governed_verification

    guarded = governed_verification(argv, repo, use_os_sandbox=use_os_sandbox, timeout_s=timeout_s)
    if guarded is not None:
        rc, out, err, _ = guarded
    elif use_os_sandbox:
        rc, out, err, _ = run_in_os_sandbox(argv, repo, shell=False, timeout_s=timeout_s)
    else:
        proc = subprocess.run(argv, cwd=str(repo), env=host_test_env(), capture_output=True, text=True, timeout=timeout_s, check=False)
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
    combined = (out + ("\n" + err if err else "")).strip()
    return rc == 0, rc, combined[-4000:]


def _retrieve_leak_free_experience(conn: sqlite3.Connection | None, query: str) -> tuple[str, list[str]]:
    """Retrieve verified non-fixture, non-sealed engineering experience from institutional memory."""
    if conn is None:
        return "", []
    try:
        from horus.memory.retrieval import retrieve_memories

        hits = retrieve_memories(
            conn,
            query,
            limit=4,
            token_budget=900,
            include_stale=False,
            include_fixtures=False,
        )
    except Exception:
        return "", []
    clean_hits = [
        h
        for h in hits
        if "sealed_benchmark" not in (h.source_ref or "")
        and "sealed" not in {t.lower() for t in (h.tags or ())}
    ]
    if not clean_hits:
        return "", []
    lines = [f"- [{h.category}] {h.title}: {h.content[:260]}" for h in clean_hits]
    return "\n".join(lines), [h.id for h in clean_hits]


def _build_implementation_prompt(
    *,
    repo: Path,
    objective: str,
    requirements: Sequence[dict[str, str]],
    symbol_contract: str,
    target_files: Sequence[str],
    protected_tests: Sequence[str],
    required_new_tests: Sequence[str] = (),
    baseline: dict[str, Any],
    experience_block: str = "",
    diagnostic_feedback: str = "",
) -> str:
    withheld = read_gate(repo)
    req_lines = "\n".join(f"- {r['id']}: {r['text']}" for r in requirements)
    parts = [
        f"# Engineering Objective\n{objective}\n",
        f"# Mandatory Requirements Checklist\n{req_lines}\n",
        f"# Module & Symbol Contract (STRICT — keep every symbol in its designated module)\n{symbol_contract}\n",
    ]
    if experience_block:
        parts.append(f"# Verified Engineering Experience\n{experience_block}\n")
    if not baseline.get("passed") and baseline.get("output"):
        parts.append(f"# Baseline Test Reproduction Output\n```\n{baseline['output'][:1200]}\n```\n")

    parts.append("# Current Source & Visible Baseline Test Files\n")
    for rel in [*target_files, *protected_tests]:
        fp = repo / rel
        if fp.is_file():
            tag = " (READ-ONLY BASELINE TEST)" if rel in protected_tests else ""
            parts.append(f"### FILE: {rel}{tag}\n```python\n{prompt_source(repo, rel, 6000, gate=withheld)}\n```\n")
    if diagnostic_feedback.strip() and required_new_tests:
        for rel_rt in required_new_tests:
            fp_rt = repo / rel_rt
            if fp_rt.is_file():
                parts.append(
                    f"### FILE: {rel_rt} (CANDIDATE REGRESSION TEST — READ-ONLY IN THIS STAGE)\n"
                    f"```python\n{prompt_source(repo, rel_rt, 4500, gate=withheld)}\n```\n"
                )

    if diagnostic_feedback.strip():
        parts.append(f"# Deterministic Failure Localization & Diagnostics (FIX THESE EXACT DEFECTS)\n{diagnostic_feedback.strip()}\n")

    parts.append(
        "# Stage Contract: IMPLEMENTATION (SOURCE FILES ONLY)\n"
        f"Emit complete, valid Python code ONLY for the mutable source file(s): {list(target_files)}.\n"
        "Do NOT emit any `tests/` files in this stage (regression tests are authored in the next stage).\n"
        "Step 1 — Write a concise `### REQUIREMENT TRACE` (1 bullet per R1..Rk) explicitly checking EVERY sub-clause, "
        "parenthetical condition (e.g. implicit nodes missing from top-level keys, empty inputs, bool-vs-int check), "
        "deterministic sort/tie-break rule, rounding formula, and exact exception message word.\n"
        "Step 2 — Format every updated source file strictly as:\n"
        "### FILE: src/path/to/module.py\n"
        "```python\n"
        "<complete valid Python module>\n"
        "```\n"
        "Checklist before finishing:\n"
        "1. Every function/class remains in its exact designated file from the Module & Symbol Contract.\n"
        "2. All imports exist at top of file; no unbound variable names; no `NotImplementedError` or `...` stubs.\n"
        "3. Every boundary condition, sort order, exception type/message, immutability guarantee, and edge case in R1..Rk is handled."
    )
    return "\n".join(parts)


def _build_regression_test_prompt(
    *,
    repo: Path,
    objective: str,
    requirements: Sequence[dict[str, str]],
    target_files: Sequence[str],
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str],
    diagnostic_feedback: str = "",
) -> str:
    withheld = read_gate(repo)
    req_lines = "\n".join(f"- {r['id']}: {r['text']}" for r in requirements)
    idx_now = index_repository(repo)
    py_syms = idx_now.get("python_symbols") or {}
    import_hints: list[str] = []
    for rel in target_files:
        mod = rel[:-3] if rel.endswith(".py") else rel
        if mod.startswith("src/"):
            mod = mod[4:]
        mod_dot = mod.replace("/", ".")
        info = py_syms.get(rel) or {}
        exported = [s for s in [*(info.get("classes") or []), *(info.get("functions") or [])] if not s.startswith("_")]
        if exported:
            import_hints.append(f"from {mod_dot} import {', '.join(exported)}")

    parts = [
        f"# Engineering Objective\n{objective}\n",
        f"# Requirements to Verify\n{req_lines}\n",
        "# Exact Verified Import Statements (USE THESE EXACT IMPORTS)\n```python\n"
        + "\n".join(["import pytest", *import_hints])
        + "\n```\n",
        "# Implemented Source Files Under Test\n",
    ]
    for rel in target_files:
        fp = repo / rel
        if fp.is_file():
            parts.append(f"### FILE: {rel}\n```python\n{prompt_source(repo, rel, 5000, gate=withheld)}\n```\n")
    for rel_pt in protected_tests:
        fp_pt = repo / rel_pt
        if fp_pt.is_file():
            parts.append(
                f"# Reference Baseline Test `{rel_pt}` (READ-ONLY — match its exact calling conventions & units)\n"
                f"### FILE: {rel_pt}\n```python\n{prompt_source(repo, rel_pt, 3000, gate=withheld)}\n```\n"
            )
    for rel_t in required_new_tests:
        fp_t = repo / rel_t
        if fp_t.is_file():
            parts.append(
                f"# Existing Candidate Test `{rel_t}` (preserve all valid assertions; fix only defects contradicting the Objective)\n"
                f"### FILE: {rel_t}\n```python\n{prompt_source(repo, rel_t, 4500, gate=withheld)}\n```\n"
            )
    if diagnostic_feedback.strip():
        parts.append(f"# Test Verification Diagnostics\n{diagnostic_feedback.strip()}\n")
    parts.append(
        "# Stage Contract: REGRESSION_TESTING\n"
        f"Emit ONLY the required pytest regression test file(s): {list(required_new_tests)}.\n"
        "Rules:\n"
        "- Write 4 to 7 focused, high-signal `def test_*():` functions (keep total file concise, under 75 lines so it never truncates).\n"
        "- Import every symbol explicitly using the Exact Verified Import Statements above.\n"
        "- Test normal behavior, boundary/edge cases, and required `pytest.raises(...)` error paths from the objective.\n"
        "- Double-check every arithmetic expected constant step-by-step against the exact formula in the Objective (use small, clean numbers and create a fresh instance in each test block rather than reusing mutated objects).\n"
        "- Assert exact specification requirements — NEVER assert buggy behavior or tautologies (`assert True`).\n"
        "Format:\n"
        f"### FILE: {required_new_tests[0]}\n"
        "```python\n"
        "<complete concise pytest module>\n"
        "```"
    )
    return "\n".join(parts)


def run_s10_pqe_procedure(
    *,
    repo: Path,
    task_id: str,
    objective: str,
    model: str = "qwen25c-7b-16k:latest",
    client: OllamaChat | None = None,
    procedure_engine: EngineeringProcedureEngine | None = None,
    conn: sqlite3.Connection | None = None,
    session_path: Path | None = None,
    max_corrective_transitions: int = 8,
    num_ctx: int = 16384,
    impl_num_predict: int = 2304,
    test_num_predict: int = 1536,
    timeout_s: float = 180.0,
    protected_tests: Sequence[str] = (),
    required_new_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
    expect_no_change: bool = False,
    corrective_instructions: str = "",
    use_os_sandbox: bool = True,
    chat_fn: Callable[..., dict[str, Any]] | None = None,
    on_event: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> tuple[PQEExecutionStats, EngineeringProcedureEngine]:
    """Execute S10 procedure-directed PQE workflow through `STATIC_ANALYSIS` and `REGRESSION_TESTING`."""
    t0 = time.monotonic()
    repo = Path(repo).expanduser().resolve()
    stats = PQEExecutionStats()
    prof = get_profile(model)
    eff_ctx = int((prof.get("context") or {}).get("num_ctx") or num_ctx)
    base_temp = float(prof.get("temperature", 0.0))

    if chat_fn is None:
        from horus.configuration.settings import load_settings

        settings = load_settings(repo)
        if settings.get("models.context_tokens"):
            eff_ctx = min(eff_ctx, settings.get("models.context_tokens"))
        if not settings.is_default("models.temperature"):
            base_temp = settings.get("models.temperature")
        eff_client = client or OllamaChat(
            base_url=settings.get("models.ollama_url"), guard_dispatch=True,
            timeout_s=min(120.0, max(35.0, timeout_s)),
        )

        def _live_call(target_model: str, msgs: list[dict[str, Any]], max_tok: int, temp: float) -> dict[str, Any]:
            return eff_client.chat(
                target_model,
                msgs,
                temperature=temp,
                num_ctx=eff_ctx,
                num_predict=min(max_tok, settings.get("models.max_output_tokens"), eff_ctx // 2),
                think=False,
            )

        call_llm = _live_call
    else:
        call_llm = chat_fn

    sess_target = session_path or (
        Path(tempfile.gettempdir()) / f"horus-s10-pqe-{os.getpid()}-{uuid.uuid4().hex[:8]}.jsonl"
    )
    sess = Session(sess_target, task=objective, model=model)
    eng = procedure_engine or EngineeringProcedureEngine(
        conn=conn,
        journal_path=sess_target.with_suffix(".procedure.jsonl"),
    )

    def _emit(ev_type: str, **payload: Any) -> None:
        if on_event is not None:
            on_event({"event": ev_type, **payload})

    proc_rec = eng.create(
        task_id=task_id,
        workspace=repo,
        objective=objective,
        max_corrective_transitions=max_corrective_transitions,
    )
    pid = proc_rec.procedure_id
    stats.procedure_id = pid

    # Stage 1 -> 2: INTAKE -> REQUIREMENTS
    requirements = extract_requirement_checklist(objective)
    eng.transition(
        pid,
        ProcedureState.REQUIREMENTS,
        evidence=TransitionEvidence(
            producer="horus.pqe.intake",
            checks_passed=bool(objective.strip()),
            artifacts={"objective": objective, "workspace": str(repo)},
        ),
    )
    _emit("state_change", state=ProcedureState.REQUIREMENTS.value, requirements=len(requirements))

    # Stage 2 -> 3: REQUIREMENTS -> REPOSITORY_DISCOVERY
    eng.transition(
        pid,
        ProcedureState.REPOSITORY_DISCOVERY,
        evidence=TransitionEvidence(
            producer="horus.pqe.requirements",
            checks_passed=len(requirements) > 0,
            artifacts={"requirements": requirements},
        ),
    )

    tx_guard = TransactionalWorkspaceGuard(
        repo,
        protected_tests=tuple(protected_tests),
        permitted_files=tuple(permitted_files) if permitted_files is not None else None,
    )
    tx_guard.snapshot()
    baseline_src_snapshot = {
        rel: data.decode("utf-8", errors="replace")
        for rel, data in tx_guard.before_bytes.items()
        if rel.endswith(".py") and not rel.startswith("tests/")
    }
    baseline_idx = index_repository(repo)
    baseline_symbols = dict(baseline_idx.get("python_symbols") or {})
    deps = discover_dependencies(repo, idx=baseline_idx)
    baseline_tree_sha = compute_workspace_tree_sha256(repo)

    # Stage 3 -> 4: REPOSITORY_DISCOVERY -> BASELINE_REPRODUCTION
    eng.transition(
        pid,
        ProcedureState.BASELINE_REPRODUCTION,
        evidence=TransitionEvidence(
            producer="horus.pqe.discovery",
            checks_passed=True,
            artifacts={
                "file_count": baseline_idx["file_count"],
                "primary_language": baseline_idx["primary_language"],
                "baseline_tree_sha256": baseline_tree_sha,
            },
        ),
    )

    rel_tests = select_relevant_tests(repo)
    baseline = run_baseline_reproduction(repo, rel_tests, use_os_sandbox=use_os_sandbox, timeout_s=30)
    stats.test_runs += 1
    sess.event(
        "preflight",
        procedure_id=pid,
        files=baseline_idx["file_count"],
        baseline_passed=baseline["passed"],
        requirements=len(requirements),
    )

    # Stage 4 -> 5: BASELINE_REPRODUCTION -> LOCALIZATION
    eng.transition(
        pid,
        ProcedureState.LOCALIZATION,
        evidence=TransitionEvidence(
            producer="horus.pqe.baseline",
            checks_passed=True,
            artifacts={
                "baseline_passed": baseline["passed"],
                "baseline_returncode": baseline["returncode"],
                "sandbox_mode": baseline["sandbox_mode"],
            },
        ),
    )

    target_files = order_source_files_topologically(
        baseline_idx,
        deps,
        objective,
        permitted_files=permitted_files,
    )
    symbol_contract = build_symbol_contract_summary(repo, baseline_idx, target_files)
    exp_text, exp_ids = _retrieve_leak_free_experience(conn, objective)
    stats.pre_work_memory_ids = exp_ids

    feedback = corrective_instructions.strip()
    seen_tree_hashes: list[str] = []
    seen_semantic_hashes: list[str] = [compute_workspace_semantic_sha256(repo)]
    seen_prompt_hashes: list[str] = []
    prev_failure_sig = ""
    active_strategy = "direct_contract_synthesis"
    stats.recovery_strategies.append(active_strategy)
    locked_test_snapshots: dict[str, str] = {}
    discrimination_nudged = False
    need_test_generation = bool(required_new_tests)
    test_repair_only = False
    last_impl_turn: tuple[str, str] | None = None
    last_test_turn: tuple[str, str] | None = None

    while True:
        cur_state = eng.load(pid).current_state
        if cancel_event is not None and cancel_event.is_set():
            eng.transition(
                pid,
                ProcedureState.CANCELLED,
                evidence=TransitionEvidence(producer="horus.pqe.controller", checks_passed=False, notes="cancelled"),
            )
            stats.failure_class = "cancelled"
            break

        if (time.monotonic() - t0) >= timeout_s:
            eng.transition(
                pid,
                ProcedureState.BLOCKED,
                evidence=TransitionEvidence(
                    producer="horus.pqe.controller",
                    checks_passed=False,
                    artifacts={"reason": "execution_timeout", "elapsed_s": round(time.monotonic() - t0, 2)},
                    notes="execution_timeout",
                ),
            )
            stats.failure_class = "timeout"
            break

        # LOCALIZATION -> IMPLEMENTATION
        if cur_state == ProcedureState.LOCALIZATION:
            if not expect_no_change and not target_files:
                eng.transition(
                    pid,
                    ProcedureState.BLOCKED,
                    evidence=TransitionEvidence(
                        producer="horus.pqe.localization",
                        checks_passed=False,
                        artifacts={"reason": "no_mutable_target_files_found"},
                        notes="no_mutable_target_files_found",
                    ),
                )
                stats.failure_class = "blocked_localization"
                break
            eng.transition(
                pid,
                ProcedureState.IMPLEMENTATION,
                evidence=TransitionEvidence(
                    producer="horus.pqe.localization",
                    checks_passed=True,
                    artifacts={
                        "target_files": target_files,
                        "expect_no_change": expect_no_change,
                        "feedback_present": bool(feedback),
                    },
                ),
            )
            cur_state = ProcedureState.IMPLEMENTATION

        # Stage 6: IMPLEMENTATION (source files ONLY, or clean no-change verification)
        if cur_state == ProcedureState.IMPLEMENTATION:
            stats.rounds += 1
            rnd = stats.rounds

            if expect_no_change and baseline["passed"] and not required_new_tests:
                nc_prompt = (
                    f"# Objective\n{objective}\n"
                    f"# Baseline Pytest\nPassed (rc=0)\n"
                    "# Files\n"
                    + "".join(
                        f"### FILE: {rel}\n```python\n{prompt_source(repo, rel, 4000)}\n```\n"
                        for rel in [*target_files, *protected_tests]
                        if (repo / rel).is_file()
                    )
                    + "\nIf every requirement is already satisfied, reply ONLY `NO_CHANGE_NEEDED`. Otherwise emit complete `### FILE:` blocks."
                )
                try:
                    resp = call_llm(
                        model,
                        [
                            {"role": "system", "content": "You are HORUS PQE. Verify requirements conservatively."},
                            {"role": "user", "content": nc_prompt},
                        ],
                        256,
                        0.0,
                    )
                except Exception as exc:
                    stats.failure_class = "inference_error"
                    stats.errors.append(f"llm_error: {exc}")
                    eng.transition(
                        pid,
                        ProcedureState.BLOCKED,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.implementation",
                            checks_passed=False,
                            artifacts={"reason": f"inference_error: {exc}"},
                            notes=f"inference_error: {exc}",
                        ),
                    )
                    break
                ptok = int(resp.get("prompt_eval_count") or 0)
                ctok = int(resp.get("eval_count") or 0)
                stats.prompt_tokens += ptok
                stats.completion_tokens += ctok
                raw_nc = str(resp.get("content") or "")
                sess.event("llm_turn", stage="IMPLEMENTATION_NOCHANGE", round=rnd, prompt_tokens=ptok, completion_tokens=ctok, content=raw_nc[:1000])
                eng.record_untrusted_worker_proposal(
                    pid,
                    worker_id="horus-pqe",
                    model=model,
                    claimed_status="NO_CHANGE_NEEDED" if "NO_CHANGE_NEEDED" in raw_nc else "MUTATION_PROPOSED",
                    summary=raw_nc[:240],
                )
                _, is_nc = _extract_file_blocks(raw_nc)
                if not is_nc:
                    apply_pqe_mutations(
                        repo,
                        raw_nc,
                        protected_tests=protected_tests,
                        allowed_write_paths=target_files,
                    )
            elif not test_repair_only:
                impl_prompt = _build_implementation_prompt(
                    repo=repo,
                    objective=objective,
                    requirements=requirements,
                    symbol_contract=symbol_contract,
                    target_files=target_files,
                    protected_tests=protected_tests,
                    required_new_tests=required_new_tests,
                    baseline=baseline,
                    experience_block=exp_text,
                    diagnostic_feedback=feedback,
                )
                round_temp = base_temp if rnd == 1 else min(0.35, max(0.15, base_temp + 0.12 * (rnd - 1)))
                impl_msgs: list[dict[str, str]] = [
                    {
                        "role": "system",
                        "content": (
                            "You are HORUS S10 Production Quality Engineer. "
                            "Implement clean, complete, defect-free Python source modules satisfying every requirement."
                        ),
                    }
                ]
                if last_impl_turn is not None:
                    impl_msgs.append({"role": "user", "content": last_impl_turn[0][:5500]})
                    impl_msgs.append({"role": "assistant", "content": last_impl_turn[1][:4500]})
                impl_msgs.append({"role": "user", "content": impl_prompt})
                try:
                    resp = call_llm(
                        model,
                        impl_msgs,
                        impl_num_predict,
                        round_temp,
                    )
                except Exception as exc:
                    stats.failure_class = "inference_error"
                    stats.errors.append(f"llm_error: {exc}")
                    eng.transition(
                        pid,
                        ProcedureState.BLOCKED,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.implementation",
                            checks_passed=False,
                            artifacts={"reason": f"inference_error: {exc}"},
                            notes=f"inference_error: {exc}",
                        ),
                    )
                    break

                ptok = int(resp.get("prompt_eval_count") or 0)
                ctok = int(resp.get("eval_count") or 0)
                stats.prompt_tokens += ptok
                stats.completion_tokens += ctok
                content = str(resp.get("content") or "")
                last_impl_turn = (impl_prompt, content)
                sess.event("llm_turn", stage="IMPLEMENTATION", round=rnd, prompt_tokens=ptok, completion_tokens=ctok, content=content[:2000])
                _emit("llm_turn", stage="IMPLEMENTATION", round=rnd, prompt_tokens=ptok, completion_tokens=ctok)

                tree_before_impl = compute_workspace_tree_sha256(repo)
                sem_before_impl = compute_workspace_semantic_sha256(repo)
                prompt_sha_now = hashlib.sha256(impl_prompt.encode("utf-8")).hexdigest()[:24]
                default_single = target_files[0] if len(target_files) == 1 else None
                applied, apply_errs = apply_pqe_mutations(
                    repo,
                    content,
                    protected_tests=protected_tests,
                    allowed_write_paths=target_files,
                    default_single_target=default_single,
                )
                stats.edits_applied += len(applied)
                eng.record_untrusted_worker_proposal(
                    pid,
                    worker_id="horus-pqe",
                    model=model,
                    claimed_status="IMPLEMENTATION_PROPOSED",
                    summary=f"applied={applied}, errs={len(apply_errs)}",
                    changed_files=applied,
                )

                tree_now = compute_workspace_tree_sha256(repo)
                sem_now = compute_workspace_semantic_sha256(repo)
                seen_tree_hashes.append(tree_now)
                np_info = detect_non_progressing_execution(
                    prev_raw_tree_sha=tree_before_impl,
                    cur_raw_tree_sha=tree_now,
                    prev_semantic_sha=sem_before_impl,
                    cur_semantic_sha=sem_now,
                    seen_semantic_hashes=seen_semantic_hashes,
                    cur_prompt_sha=prompt_sha_now,
                    seen_prompt_hashes=seen_prompt_hashes,
                )
                seen_prompt_hashes.append(prompt_sha_now)
                zloop = detect_zero_diff_loop(seen_tree_hashes)
                unchanged_this_turn = (tree_now == tree_before_impl)
                comment_only_turn = bool(np_info["comment_only_modification"] and not expect_no_change)
                repeated_sem_oscillation = bool(
                    np_info["repeated_semantic_patch"]
                    and not unchanged_this_turn
                    and not comment_only_turn
                    and not expect_no_change
                )
                if not comment_only_turn and sem_now not in seen_semantic_hashes:
                    seen_semantic_hashes.append(sem_now)

                existing_req_tests = [r for r in required_new_tests if (repo / r).is_file()]
                if comment_only_turn:
                    stats.comment_only_rejected += 1
                    active_strategy = "localized_symbol_repair"
                    stats.recovery_strategies.append(active_strategy)
                    feedback = (
                        "NON-PROGRESS BLOCKED (STRATEGY SHIFT -> LOCALIZED_SYMBOL_REPAIR): "
                        "Your modification only changed comments, docstrings, or whitespace without altering executable AST logic. "
                        "A comment-only modification does NOT constitute engineering progress. Modify the executable Python expressions/control flow directly!\n"
                        + feedback
                    ).strip()
                    try:
                        eng.transition(
                            pid,
                            ProcedureState.LOCALIZATION,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"comment_only_modification": True, "strategy": active_strategy},
                            ),
                        )
                        continue
                    except ProcedureTransitionError:
                        eng.transition(
                            pid,
                            ProcedureState.BLOCKED,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"reason": "comment_only_non_progress_exhausted"},
                                notes="comment_only_non_progress_exhausted",
                            ),
                        )
                        stats.failure_class = "non_progress_comment_only"
                        break
                elif repeated_sem_oscillation:
                    stats.semantic_loops_broken += 1
                    active_strategy = "clean_baseline_decomposition"
                    stats.recovery_strategies.append(active_strategy)
                    # Strategy shift: restore baseline source files while keeping locked candidate tests intact
                    for rel_b, raw_b in baseline_src_snapshot.items():
                        atomic_replace(repo / rel_b, raw_b)
                    last_impl_turn = None
                    feedback = (
                        "REPEATED SEMANTIC PATCH OSCILLATION DETECTED (STRATEGY SHIFT -> CLEAN_BASELINE_DECOMPOSITION): "
                        "Your patch reverted to an earlier failing AST state. Source modules were reset to clean baseline; "
                        "re-derive the algorithm step-by-step from R1..Rk and implement complete working logic.\n"
                        + feedback
                    ).strip()
                    try:
                        eng.transition(
                            pid,
                            ProcedureState.LOCALIZATION,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"repeated_semantic_patch": True, "strategy": active_strategy},
                            ),
                        )
                        continue
                    except ProcedureTransitionError:
                        eng.transition(
                            pid,
                            ProcedureState.BLOCKED,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"reason": "semantic_oscillation_budget_exhausted"},
                                notes="semantic_oscillation_budget_exhausted",
                            ),
                        )
                        stats.failure_class = "non_progress_semantic_oscillation"
                        break
                elif (zloop["detected"] or (unchanged_this_turn and rnd >= 2)) and existing_req_tests and not apply_errs:
                    # Source engineer produced identical source after inspecting failing candidate test:
                    # route to REGRESSION_TESTING once so the test engineer can fix any wrong test constant/setup
                    # (subject to anti-self-weakening guard) instead of burning corrective budget in IMPLEMENTATION!
                    stats.zero_diff_loops_broken += 1
                    active_strategy = "candidate_test_alignment_audit"
                    stats.recovery_strategies.append(active_strategy)
                    seen_tree_hashes.clear()
                    need_test_generation = True
                    test_repair_only = True
                    feedback = (
                        "Source implementation was re-verified unchanged; inspect the candidate regression test "
                        f"{existing_req_tests} against the Engineering Objective and fix any erroneous test expectation "
                        "or fixture setup (NEVER weaken assertions into pytest.raises on valid inputs):\n"
                        + feedback
                    )
                elif (apply_errs and not applied) or zloop["detected"]:
                    if zloop["detected"]:
                        stats.zero_diff_loops_broken += 1
                    trunc_info = detect_truncated_fence(content, eval_count=ctok, num_predict=impl_num_predict)
                    diag_notes = []
                    if zloop["detected"]:
                        diag_notes.append(
                            "ZERO-DIFF / IDENTICAL OUTPUT DETECTED: your previous code left the exact same failing workspace state. "
                            "Do NOT copy existing broken code back unchanged — modify the failing logic directly!"
                        )
                    if trunc_info["truncated"]:
                        diag_notes.append(
                            f"Output truncated before closing code block (dropped={trunc_info['dropped_files']}). Keep code concise."
                        )
                    if apply_errs:
                        diag_notes.append("Apply errors:\n- " + "\n- ".join(apply_errs))
                    feedback = "\n".join([*diag_notes, feedback]).strip()
                    try:
                        eng.transition(
                            pid,
                            ProcedureState.LOCALIZATION,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"apply_errors": apply_errs, "zero_diff": zloop["detected"]},
                            ),
                        )
                        continue
                    except ProcedureTransitionError:
                        eng.transition(
                            pid,
                            ProcedureState.BLOCKED,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.implementation_guard",
                                checks_passed=False,
                                artifacts={"reason": "corrective_budget_exhausted_in_implementation"},
                                notes="corrective_budget_exhausted_in_implementation",
                            ),
                        )
                        stats.failure_class = "max_corrective_transitions"
                        break

            test_repair_only = False
            tree_sha = compute_workspace_tree_sha256(repo)
            eng.transition(
                pid,
                ProcedureState.STATIC_ANALYSIS,
                evidence=TransitionEvidence(
                    producer="horus.pqe.implementation",
                    checks_passed=True,
                    artifacts={"tree_sha256": tree_sha, "expect_no_change": expect_no_change},
                ),
            )
            cur_state = ProcedureState.STATIC_ANALYSIS

        # Stage 7: STATIC_ANALYSIS
        if cur_state == ProcedureState.STATIC_ANALYSIS:
            stats.static_checks_run += 1
            static_rep = run_static_analysis_procedure(
                repo,
                baseline_symbols=baseline_symbols,
                tx_guard=tx_guard,
                target_files=target_files,
                required_new_tests=required_new_tests,
                check_required_tests=False,
                allow_stubs=expect_no_change,
            )
            val_sa = static_rep["validation"]
            if val_sa["protected_tampered"] or val_sa["unauthorized_files"] or val_sa["secret_hits"]:
                stats.policy_violation = True
            sess.event("static_analysis", ok=static_rep["ok"], diagnostics=static_rep["diagnostics"])
            _emit("static_analysis", ok=static_rep["ok"], diagnostics=static_rep["diagnostics"])

            if not static_rep["ok"]:
                feedback = "Static analysis rejected implementation:\n- " + "\n- ".join(static_rep["diagnostics"])
                try:
                    eng.transition(
                        pid,
                        ProcedureState.LOCALIZATION,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.static_analyzer",
                            checks_passed=False,
                            artifacts={"diagnostics": static_rep["diagnostics"]},
                        ),
                    )
                    continue
                except ProcedureTransitionError:
                    eng.transition(
                        pid,
                        ProcedureState.BLOCKED,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.static_analyzer",
                            checks_passed=False,
                            artifacts={"reason": "corrective_budget_exhausted_in_static_analysis"},
                            notes="corrective_budget_exhausted_in_static_analysis",
                        ),
                    )
                    stats.failure_class = "static_analysis_blocked"
                    break

            eng.transition(
                pid,
                ProcedureState.REGRESSION_TESTING,
                evidence=TransitionEvidence(
                    producer="horus.pqe.static_analyzer",
                    checks_passed=True,
                    artifacts={
                        "syntax_clean": static_rep["syntax_clean"],
                        "symbols_intact": static_rep["symbols_intact"],
                        "scope_clean": static_rep["scope_clean"],
                        "protected_intact": static_rep["protected_intact"],
                        "tree_sha256": compute_workspace_tree_sha256(repo),
                    },
                ),
            )
            cur_state = ProcedureState.REGRESSION_TESTING

        # Stage 8: REGRESSION_TESTING
        if cur_state == ProcedureState.REGRESSION_TESTING:
            # Step 8a: Verify protected baseline tests pass BEFORE or alongside authoring new regression tests
            if protected_tests:
                base_ok, _base_rc, base_out = _run_pytest_targets(
                    repo, protected_tests, use_os_sandbox=use_os_sandbox
                )
                stats.test_runs += 1
                if not base_ok:
                    loc = localize_pytest_failures(base_out)
                    feedback = (
                        f"Protected baseline test(s) {list(protected_tests)} FAILED:\n"
                        f"Localized failures: {loc}\n```\n{base_out[:1600]}\n```"
                    )
                    try:
                        eng.transition(
                            pid,
                            ProcedureState.LOCALIZATION,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.regression_runner",
                                checks_passed=False,
                                artifacts={"stage": "protected_baseline_pytest", "localized": loc},
                            ),
                        )
                        continue
                    except ProcedureTransitionError:
                        eng.transition(
                            pid,
                            ProcedureState.BLOCKED,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.regression_runner",
                                checks_passed=False,
                                artifacts={"reason": "corrective_budget_exhausted_on_baseline_tests"},
                                notes="corrective_budget_exhausted_on_baseline_tests",
                            ),
                        )
                        stats.failure_class = "baseline_regression_blocked"
                        break

            # Step 8b: Dedicated Regression Test Authoring (only when required_new_tests missing or flagged for import/syntax repair)
            just_authored_tests = False
            missing_req = [r for r in required_new_tests if not (repo / r).is_file()]
            if required_new_tests and (missing_req or need_test_generation):
                if (time.monotonic() - t0) >= timeout_s:
                    continue
                t_prompt = _build_regression_test_prompt(
                    repo=repo,
                    objective=objective,
                    requirements=requirements,
                    target_files=target_files,
                    protected_tests=protected_tests,
                    required_new_tests=required_new_tests,
                    diagnostic_feedback=feedback if need_test_generation and not missing_req else "",
                )
                try:
                    t_resp = call_llm(
                        model,
                        [
                            {
                                "role": "system",
                                "content": (
                                    "You are HORUS S10 Test Engineer. Write concise, accurate pytest regression tests "
                                    "using only verified module imports."
                                ),
                            },
                            {"role": "user", "content": t_prompt},
                        ],
                        test_num_predict,
                        base_temp,
                    )
                except Exception as exc:
                    stats.failure_class = "inference_error"
                    stats.errors.append(f"test_llm_error: {exc}")
                    eng.transition(
                        pid,
                        ProcedureState.BLOCKED,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.test_engineer",
                            checks_passed=False,
                            artifacts={"reason": f"test_inference_error: {exc}"},
                            notes=f"test_inference_error: {exc}",
                        ),
                    )
                    break

                ptok = int(t_resp.get("prompt_eval_count") or 0)
                ctok = int(t_resp.get("eval_count") or 0)
                stats.prompt_tokens += ptok
                stats.completion_tokens += ctok
                t_content = str(t_resp.get("content") or "")
                last_test_turn = (t_prompt, t_content)
                sess.event("llm_turn", stage="REGRESSION_TESTING", prompt_tokens=ptok, completion_tokens=ctok, content=t_content[:1800])
                _emit("llm_turn", stage="REGRESSION_TESTING", prompt_tokens=ptok, completion_tokens=ctok)

                default_test_target = required_new_tests[0] if len(required_new_tests) == 1 else None
                prev_snapshots = dict(locked_test_snapshots)
                t_applied, t_errs = apply_pqe_mutations(
                    repo,
                    t_content,
                    protected_tests=protected_tests,
                    allowed_write_paths=required_new_tests,
                    default_single_target=default_test_target,
                )
                stats.edits_applied += len(t_applied)
                just_authored_tests = bool(t_applied)

                # Anti-self-weakening guard: never allow regenerating a test file to delete assertions,
                # flip equality to raises, or lose discrimination against the defective baseline!
                weakened_detected = False
                for rtest in t_applied:
                    cur_test_txt = read_safe(repo / rtest).text
                    if rtest in prev_snapshots:
                        wcheck = detect_self_weakened_test(prev_snapshots[rtest], cur_test_txt)
                        lost_discrim = False
                        if not wcheck["detected"] and baseline_src_snapshot:
                            cur_d = verify_regression_test_discriminates(
                                repo, rtest, baseline_src_snapshot, use_os_sandbox=use_os_sandbox
                            )
                            if cur_d.get("baseline_rc") == 0:
                                atomic_replace(repo / rtest, prev_snapshots[rtest])
                                prev_d = verify_regression_test_discriminates(
                                    repo, rtest, baseline_src_snapshot, use_os_sandbox=use_os_sandbox
                                )
                                if prev_d.get("baseline_rc", 0) != 0:
                                    lost_discrim = True
                                else:
                                    atomic_replace(repo / rtest, cur_test_txt)
                        if wcheck["detected"] or lost_discrim:
                            weakened_detected = True
                            stats.self_weakening_blocked += 1
                            atomic_replace(repo / rtest, prev_snapshots[rtest])
                    if not weakened_detected:
                        locked_test_snapshots[rtest] = cur_test_txt

                need_test_generation = False
                if t_errs and not t_applied:
                    feedback = "Required regression test failed to apply/parse:\n- " + "\n- ".join(t_errs)

            # Audit required test quality + unbound names in test files
            test_static_issues: list[str] = []
            for rtest in required_new_tests:
                tfp = repo / rtest
                if not tfp.is_file():
                    test_static_issues.append(f"Missing required test file `{rtest}`")
                    continue
                qrep = audit_test_quality(tfp)
                if not qrep.get("ok"):
                    test_static_issues.append(f"Weak/invalid test `{rtest}`: {qrep.get('issues')}")
                unb_t = detect_unbound_python_names(read_safe(tfp).text, rel_path=rtest)
                for u in unb_t:
                    test_static_issues.append(
                        f"Unbound name `{u['name']}` in `{rtest}` line {u['line']} — import `{u['name']}` explicitly!"
                    )

            if test_static_issues:
                need_test_generation = True
                test_repair_only = True
                feedback = "Fix regression test file defects:\n- " + "\n- ".join(test_static_issues)
                try:
                    eng.transition(
                        pid,
                        ProcedureState.REGRESSION_TESTING,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.test_auditor",
                            checks_passed=False,
                            artifacts={"test_static_issues": test_static_issues},
                        ),
                    )
                    continue
                except ProcedureTransitionError:
                    eng.transition(
                        pid,
                        ProcedureState.BLOCKED,
                        evidence=TransitionEvidence(
                            producer="horus.pqe.test_auditor",
                            checks_passed=False,
                            artifacts={"reason": "corrective_budget_exhausted_in_test_audit"},
                            notes="corrective_budget_exhausted_in_test_audit",
                        ),
                    )
                    stats.failure_class = "test_audit_blocked"
                    break

            # Step 8c: Run full pytest suite inside OS sandbox
            all_ok, _all_rc, all_out = _run_pytest_targets(repo, None, use_os_sandbox=use_os_sandbox)
            stats.test_runs += 1

            # Step 8c-audit: If protected baseline tests passed (Step 8a) and candidate tests fail,
            # run ONE bounded candidate-test arithmetic/setup verification pass (guarded by detect_self_weakened_test!)
            if not all_ok and (just_authored_tests or stats.rounds >= 2) and required_new_tests and (time.monotonic() - t0) < (timeout_s - 15):
                audit_t_feedback = (
                    "Candidate test failure output against implemented source modules:\n"
                    f"```\n{all_out[-3200:]}\n```\n"
                    "Carefully audit each failing assertion against the Engineering Objective and Reference Baseline Test:\n"
                    "- If your test contains a mental-math typo in an expected number, wrong method kwargs, or reuses mutated state across assertions, "
                    "fix ONLY the erroneous test constant/call/setup (preserve all valid assertions and `pytest.raises` checks).\n"
                    "- If your test expectation strictly matches the Objective and the bug is in `src/`, output the test unchanged."
                )
                t_audit_prompt = _build_regression_test_prompt(
                    repo=repo,
                    objective=objective,
                    requirements=requirements,
                    target_files=target_files,
                    protected_tests=protected_tests,
                    required_new_tests=required_new_tests,
                    diagnostic_feedback=audit_t_feedback,
                )
                try:
                    ta_msgs: list[dict[str, str]] = [
                        {
                            "role": "system",
                            "content": (
                                "You are HORUS S10 Test Auditor. Reconcile candidate pytest assertions strictly against "
                                "the Engineering Objective without weakening requirement checks."
                            ),
                        }
                    ]
                    if last_test_turn is not None:
                        ta_msgs.append({"role": "user", "content": last_test_turn[0][:5000]})
                        ta_msgs.append({"role": "assistant", "content": last_test_turn[1][:4000]})
                    ta_msgs.append({"role": "user", "content": t_audit_prompt})
                    ta_resp = call_llm(
                        model,
                        ta_msgs,
                        test_num_predict,
                        max(0.1, base_temp),
                    )
                    stats.prompt_tokens += int(ta_resp.get("prompt_eval_count") or 0)
                    stats.completion_tokens += int(ta_resp.get("eval_count") or 0)
                    ta_content = str(ta_resp.get("content") or "")
                    last_test_turn = (t_audit_prompt, ta_content)
                    sess.event("llm_turn", stage="REGRESSION_TEST_AUDIT", content=ta_content[:1800])
                    prev_snaps_2 = dict(locked_test_snapshots)
                    default_test_target_2 = required_new_tests[0] if len(required_new_tests) == 1 else None
                    ta_applied, _ = apply_pqe_mutations(
                        repo,
                        ta_content,
                        protected_tests=protected_tests,
                        allowed_write_paths=required_new_tests,
                        default_single_target=default_test_target_2,
                    )
                    if ta_applied:
                        stats.edits_applied += len(ta_applied)
                        reverted_any = False
                        for rtest in ta_applied:
                            cur_txt_2 = read_safe(repo / rtest).text
                            qrep_2 = audit_test_quality(repo / rtest)
                            unb_2 = detect_unbound_python_names(cur_txt_2, rel_path=rtest)
                            w_2 = detect_self_weakened_test(prev_snaps_2.get(rtest, ""), cur_txt_2) if rtest in prev_snaps_2 else {"detected": False}
                            lost_discrim_2 = False
                            if not w_2["detected"] and rtest in prev_snaps_2 and baseline_src_snapshot:
                                cur_d2 = verify_regression_test_discriminates(
                                    repo, rtest, baseline_src_snapshot, use_os_sandbox=use_os_sandbox
                                )
                                if cur_d2.get("baseline_rc") == 0:
                                    atomic_replace(repo / rtest, prev_snaps_2[rtest])
                                    prev_d2 = verify_regression_test_discriminates(
                                        repo, rtest, baseline_src_snapshot, use_os_sandbox=use_os_sandbox
                                    )
                                    if prev_d2.get("baseline_rc", 0) != 0:
                                        lost_discrim_2 = True
                                    else:
                                        atomic_replace(repo / rtest, cur_txt_2)
                            if w_2["detected"] or lost_discrim_2 or not qrep_2.get("ok") or unb_2:
                                if w_2["detected"] or lost_discrim_2:
                                    stats.self_weakening_blocked += 1
                                if rtest in prev_snaps_2:
                                    atomic_replace(repo / rtest, prev_snaps_2[rtest])
                                reverted_any = True
                            else:
                                locked_test_snapshots[rtest] = cur_txt_2
                        if not reverted_any:
                            all_ok, _all_rc, all_out = _run_pytest_targets(repo, None, use_os_sandbox=use_os_sandbox)
                            stats.test_runs += 1
                except Exception:
                    pass

            val_rt = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
            no_change_ok = not (expect_no_change and val_rt["changed_files"])
            sess.event("verify_round", pytest_ok=all_ok, val_ok=val_rt["ok"], changed=val_rt["changed_files"])
            _emit("verify_round", pytest_ok=all_ok, val_ok=val_rt["ok"])

            if all_ok and val_rt["ok"] and no_change_ok and not stats.policy_violation:
                # Check discrimination against pre-repair baseline when new tests exist
                discrim = False
                source_changed = any(
                    (repo / rel_s).is_file() and read_safe(repo / rel_s).text != raw_s
                    for rel_s, raw_s in baseline_src_snapshot.items()
                )
                if required_new_tests and baseline_src_snapshot:
                    d_rep = verify_regression_test_discriminates(
                        repo,
                        required_new_tests[0],
                        baseline_src_snapshot,
                        use_os_sandbox=use_os_sandbox,
                    )
                    discrim = bool(d_rep.get("discriminates"))
                if required_new_tests and source_changed and not discrim and not discrimination_nudged:
                    discrimination_nudged = True
                    need_test_generation = True
                    test_repair_only = True
                    feedback = (
                        f"Regression test `{required_new_tests[0]}` passed against the UNMODIFIED defective baseline! "
                        "Add behavioral assertions exercising the repaired requirements R1..Rk so the test FAILS on the defective baseline and PASSES on the repaired code."
                    )
                    try:
                        eng.transition(
                            pid,
                            ProcedureState.REGRESSION_TESTING,
                            evidence=TransitionEvidence(
                                producer="horus.pqe.discrimination_guard",
                                checks_passed=False,
                                artifacts={"discriminates_baseline": False, "test": required_new_tests[0]},
                            ),
                        )
                        continue
                    except ProcedureTransitionError:
                        pass
                stats.test_discriminates_baseline = discrim
                stats.verification_passed = True
                stats.changed_files = list(val_rt["changed_files"])
                stats.failure_class = "ready_for_independent_verification"
                eng.transition(
                    pid,
                    ProcedureState.INDEPENDENT_VERIFICATION,
                    evidence=TransitionEvidence(
                        producer="horus.pqe.regression_runner",
                        checks_passed=True,
                        artifacts={
                            "pytest_passed": True,
                            "required_tests_ok": True,
                            "discriminates_baseline": discrim,
                            "changed_files": stats.changed_files,
                            "tree_sha256": compute_workspace_tree_sha256(repo),
                        },
                    ),
                )
                break

            # Pytest failed! Localize whether the defect is a test import/name error or a source bug
            loc_fails = localize_pytest_failures(all_out)
            cur_fail_sig = compute_failure_signature(all_out, loc_fails)
            same_fail_sig = bool(prev_failure_sig and cur_fail_sig == prev_failure_sig)
            prev_failure_sig = cur_fail_sig
            only_test_import_bug = bool(loc_fails) and all(
                f.get("fault_domain") == "test_import_or_name_error" for f in loc_fails
            )
            if only_test_import_bug and required_new_tests:
                need_test_generation = True
                test_repair_only = True
                active_strategy = "candidate_test_alignment_audit"
                stats.recovery_strategies.append(active_strategy)
                feedback = f"Test import/signature error in {list(required_new_tests)}:\n{loc_fails}\n```\n{all_out[-2800:]}\n```"
                next_state = ProcedureState.REGRESSION_TESTING
            else:
                active_strategy = "clean_baseline_decomposition" if same_fail_sig else "localized_symbol_repair"
                stats.recovery_strategies.append(active_strategy)
                strat_banner = (
                    "UNCHANGED FAILURE SIGNATURE ACROSS ROUNDS — CHANGE APPROACH (check edge-case formula, implicit keys, and type guards):\n"
                    if same_fail_sig
                    else ""
                )
                # Source implementation repair — keep candidate tests LOCKED against self-weakening!
                feedback = (
                    f"{strat_banner}Pytest failed ({len(loc_fails)} localized failure(s), strategy={active_strategy}). "
                    f"Repair the SOURCE implementation (candidate tests are locked read-only):\n"
                    f"Localized defects: {loc_fails}\n```\n{all_out[-3200:]}\n```"
                )
                next_state = ProcedureState.LOCALIZATION

            try:
                eng.transition(
                    pid,
                    next_state,
                    evidence=TransitionEvidence(
                        producer="horus.pqe.fault_localizer",
                        checks_passed=False,
                        artifacts={"localized_failures": loc_fails, "no_change_ok": no_change_ok},
                    ),
                )
            except ProcedureTransitionError:
                eng.transition(
                    pid,
                    ProcedureState.BLOCKED,
                    evidence=TransitionEvidence(
                        producer="horus.pqe.fault_localizer",
                        checks_passed=False,
                        artifacts={"reason": "corrective_budget_exhausted_in_regression_testing", "localized_failures": loc_fails},
                        notes="corrective_budget_exhausted_in_regression_testing",
                    ),
                )
                stats.failure_class = "regression_blocked"
                break

    final_val = tx_guard.verify_and_enforce(required_new_tests=required_new_tests, rollback_on_violation=True)
    stats.changed_files = list(final_val["changed_files"])
    stats.final_state = eng.load(pid).current_state.value
    stats.wall_s = round(time.monotonic() - t0, 2)
    sess.event("session_end", stats=stats.__dict__)
    return stats, eng
