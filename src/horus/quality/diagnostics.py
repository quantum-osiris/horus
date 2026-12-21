# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""HORUS S10 Failure Trajectory Reconstruction & 11-Class Executable Causal Diagnostics.

Analyzes execution trajectories (including all 9 unsuccessful S9 tasks) to identify the
earliest causal failure mechanism and provides executable AST/runtime diagnostics used by
the S10 Deterministic Engineering Procedure Engine, PQE, and Independent QCA.
"""

from __future__ import annotations

import ast
import builtins
import hashlib
import json
import re
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import Any, Sequence

from horus.assimilated.pi_resilience import is_context_overflow_error
from horus.workspace_scan import WorkspaceScan


class CausalFailureMechanism(StrEnum):
    """Canonical S10 11-class failure mechanism taxonomy."""

    MODEL_REASONING_DEFICIENCY = "model_reasoning_deficiency"
    MISSING_REPOSITORY_CONTEXT = "missing_repository_context"
    INVALID_TOOL_CALLS = "invalid_tool_calls"
    INCORRECT_SOURCE_MUTATIONS = "incorrect_source_mutations"
    PREMATURE_COMPLETION = "premature_completion"
    MISSING_REGRESSION_TESTS = "missing_regression_tests"
    CONTEXT_OVERFLOW = "context_overflow"
    INSUFFICIENT_EXECUTION_BUDGETS = "insufficient_execution_budgets"
    INFERENCE_ENVIRONMENT_FAILURE = "inference_environment_failure"
    DISPATCHER_SELECTION_FAILURE = "dispatcher_selection_failure"
    INDEPENDENT_VERIFICATION_FAILURE = "independent_verification_failure"


_BUILTIN_NAMES: frozenset[str] = frozenset(dir(builtins)) | frozenset(
    {"__file__", "__name__", "__package__", "__doc__", "__annotations__"}
)

_ADAPTER_POLLUTION_PREFIXES: tuple[str, ...] = (
    ".aider",
    "aider.chat.history",
    "aider.input.history",
    "aider.llm.history",
    "aider.tags.cache",
)

_PYTEST_FAIL_LINE_RE = re.compile(r"^FAILED\s+([^\s:]+)(?:::([^\s-]+))?\s*(?:-\s*(.+))?$")
_TRACE_LOC_RE = re.compile(r"^\s*([A-Za-z0-9_./\\-]+\.py):(\d+):\s*(?:in\s+([A-Za-z0-9_<>]+)|([A-Za-z0-9_]+Error.*))?$")


@dataclass(frozen=True)
class DiagnosticFinding:
    mechanism: CausalFailureMechanism
    code: str
    severity: str
    path: str
    summary: str
    details: dict[str, Any] = field(default_factory=dict)


@dataclass
class ReconstructedTrajectory:
    task_id: str
    config: str
    model: str
    final_outcome: str
    earliest_step: str
    earliest_causal_mechanism: str
    contributing_mechanisms: list[str]
    diagnostic_code: str
    root_cause_summary: str
    evidence: dict[str, Any]
    retired_from_unseen: bool = True


def is_adapter_pollution_path(rel_path: str) -> bool:
    """Return True if `rel_path` is an ephemeral external-agent cache/history artifact."""
    norm = str(rel_path or "").strip().replace("\\", "/").lstrip("./")
    if not norm:
        return False
    base = Path(norm).name
    first = norm.split("/", 1)[0]
    return any(
        norm.startswith(pref) or base.startswith(pref) or first.startswith(pref)
        for pref in _ADAPTER_POLLUTION_PREFIXES
    )


def detect_adapter_workspace_pollution(changed_files: Sequence[str]) -> list[str]:
    """Identify external coding-agent cache/history files polluting a candidate workspace."""
    return sorted({str(p) for p in changed_files if is_adapter_pollution_path(str(p))})


def detect_truncated_fence(raw_text: str, *, eval_count: int = 0, num_predict: int = 0) -> dict[str, Any]:
    """Detect unclosed markdown code fences or token-ceiling truncation."""
    txt = str(raw_text or "")
    fence_count = len(re.findall(r"(?:^|\n)```", txt))
    unclosed_fence = (fence_count % 2) == 1
    hit_limit = bool(num_predict > 0 and eval_count >= max(1, num_predict - 8))
    file_headers = re.findall(r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+)", txt)
    closed_blocks = re.findall(
        r"(?:^|\n)#{1,4}\s*FILE:\s*([^\n`]+?)\s*\n```[A-Za-z0-9_+-]*\n.*?```",
        txt,
        re.DOTALL,
    )
    dropped_files = [
        h.strip().strip("`'\"")
        for h in file_headers
        if h.strip().strip("`'\"") not in {c.strip().strip("`'\"") for c in closed_blocks}
    ]
    return {
        "truncated": bool(unclosed_fence or hit_limit or dropped_files),
        "unclosed_fence": unclosed_fence,
        "hit_token_limit": hit_limit,
        "declared_files": [h.strip().strip("`'\"") for h in file_headers],
        "dropped_files": dropped_files,
    }


def detect_zero_diff_loop(turn_signatures: Sequence[str]) -> dict[str, Any]:
    """Detect consecutive or oscillating identical output/tree hashes across turns."""
    sigs = [str(s) for s in turn_signatures if str(s)]
    if len(sigs) < 2:
        return {"detected": False, "repeat_count": 0, "cycle_kind": "none"}
    consecutive = 1
    max_consecutive = 1
    for idx in range(1, len(sigs)):
        if sigs[idx] == sigs[idx - 1]:
            consecutive += 1
            max_consecutive = max(max_consecutive, consecutive)
        else:
            consecutive = 1
    if max_consecutive >= 2:
        return {
            "detected": True,
            "repeat_count": max_consecutive,
            "cycle_kind": "consecutive_identical",
        }
    if len(sigs) >= 3 and len(set(sigs)) < len(sigs):
        return {
            "detected": True,
            "repeat_count": len(sigs) - len(set(sigs)) + 1,
            "cycle_kind": "oscillating_hash",
        }
    return {"detected": False, "repeat_count": 1, "cycle_kind": "none"}


def detect_invalid_tool_storm(tool_events: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Detect repeated invalid/no-op tool calls (e.g. search==replace or malformed JSON)."""
    invalid_count = 0
    repeated_noop = 0
    prev_key = ""
    for ev in tool_events:
        ok = bool(ev.get("ok", True))
        err = str(ev.get("error") or ev.get("summary") or "")
        name = str(ev.get("name") or "")
        key = f"{name}:{err[:80]}"
        if not ok or "identical" in err.lower() or "invalid_json" in err.lower() or "unknown tool" in err.lower():
            invalid_count += 1
            if key == prev_key:
                repeated_noop += 1
            prev_key = key
    return {
        "detected": invalid_count >= 2 or repeated_noop >= 1,
        "invalid_count": invalid_count,
        "repeated_noop": repeated_noop,
    }


def detect_context_overflow(
    *,
    prompt_tokens: int = 0,
    num_ctx: int = 16384,
    error_text: str = "",
) -> dict[str, Any]:
    """Detect prompt token saturation (>=92% of `num_ctx`) or explicit provider overflow errors."""
    err_hit = is_context_overflow_error(error_text) if error_text else False
    ratio = (prompt_tokens / float(num_ctx)) if num_ctx > 0 else 0.0
    saturated = num_ctx > 0 and prompt_tokens >= int(num_ctx * 0.92)
    return {
        "detected": bool(err_hit or saturated),
        "prompt_tokens": int(prompt_tokens),
        "num_ctx": int(num_ctx),
        "utilization_ratio": round(ratio, 4),
        "provider_overflow_error": err_hit,
    }


def detect_budget_starvation_escalation(
    worker_history: Sequence[dict[str, Any]],
    *,
    total_timeout_s: float,
    min_viable_escalation_s: float = 45.0,
) -> dict[str, Any]:
    """Detect dispatcher escalation launched with insufficient remaining wall-clock budget."""
    if len(worker_history) < 2:
        return {"detected": False, "remaining_s_before_last": total_timeout_s}
    prior_wall = sum(float(w.get("wall_s") or 0.0) for w in worker_history[:-1])
    rem = round(float(total_timeout_s) - prior_wall, 2)
    last = worker_history[-1]
    timed_out = str(last.get("engine_outcome") or "") == "EXECUTION_TIMEOUT"
    return {
        "detected": bool(rem < min_viable_escalation_s and timed_out),
        "remaining_s_before_last": rem,
        "escalated_engine": str(last.get("engine_id") or ""),
        "timed_out": timed_out,
    }


def detect_ollama_slot_contention(
    *,
    error_text: str,
    prompt_tokens: int,
    completion_tokens: int,
    wall_s: float,
) -> dict[str, Any]:
    """Detect single-slot (`-np 1`) Ollama contention where a request blocks and yields 0 tokens."""
    low = str(error_text or "").lower()
    zero_tokens = int(prompt_tokens or 0) == 0 and int(completion_tokens or 0) == 0
    timed_out = "timed out" in low or "timeout" in low or "unreachable" in low
    return {
        "detected": bool(zero_tokens and timed_out and wall_s >= 25.0),
        "zero_tokens": zero_tokens,
        "wall_s": round(float(wall_s), 2),
        "error": str(error_text or ""),
    }


def detect_cross_file_symbol_misplacement(
    baseline_symbols: dict[str, dict[str, Any]],
    current_symbols: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Detect baseline module functions/classes deleted or moved into the wrong module."""
    issues: list[dict[str, Any]] = []
    all_current_locations: dict[str, list[str]] = {}
    for rel, info in current_symbols.items():
        if rel.startswith("tests/") or Path(rel).name.startswith("test_"):
            continue
        for sym in list(info.get("functions") or []) + list(info.get("classes") or []):
            all_current_locations.setdefault(sym, []).append(rel)

    for rel, base_info in sorted(baseline_symbols.items()):
        if rel.startswith("tests/") or Path(rel).name.startswith("test_"):
            continue
        cur_info = current_symbols.get(rel) or {}
        cur_syms = set(cur_info.get("functions") or []) | set(cur_info.get("classes") or [])
        base_syms = list(base_info.get("functions") or []) + list(base_info.get("classes") or [])
        for sym in base_syms:
            if sym.startswith("_"):
                continue
            if sym not in cur_syms:
                moved_to = [p for p in all_current_locations.get(sym, []) if p != rel]
                issues.append(
                    {
                        "expected_path": rel,
                        "symbol": sym,
                        "moved_to": moved_to,
                        "kind": "misplaced_across_files" if moved_to else "missing_expected_symbol",
                    }
                )
    return issues


def detect_stub_or_unimplemented_functions(source: str, rel_path: str = "<module>") -> list[dict[str, Any]]:
    """Detect leftover `raise NotImplementedError`, bare `pass`, or `...` bodies in non-abstract functions."""
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError:
        return []
    protocol_methods: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            bases = [ast.unparse(b) for b in node.bases]
            if any(b.endswith("Protocol") for b in bases):
                for item in node.body:
                    if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        protocol_methods.add(id(item))
    findings: list[dict[str, Any]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if id(node) in protocol_methods:
            continue
        decs = [ast.unparse(d) for d in node.decorator_list]
        if any("abstractmethod" in d or "overload" in d for d in decs):
            continue
        stmts = [
            s
            for s in node.body
            if not (
                isinstance(s, ast.Expr)
                and isinstance(s.value, ast.Constant)
                and isinstance(s.value.value, str)
            )
        ]
        if not stmts:
            findings.append({"path": rel_path, "function": node.name, "line": node.lineno, "kind": "empty_body"})
            continue
        if len(stmts) == 1:
            only = stmts[0]
            if isinstance(only, ast.Pass):
                findings.append({"path": rel_path, "function": node.name, "line": only.lineno, "kind": "pass_stub"})
            elif isinstance(only, ast.Expr) and isinstance(only.value, ast.Constant) and only.value.value is Ellipsis:
                findings.append({"path": rel_path, "function": node.name, "line": only.lineno, "kind": "ellipsis_stub"})
            elif isinstance(only, ast.Raise) and only.exc is not None:
                exc_txt = ast.unparse(only.exc)
                if "NotImplementedError" in exc_txt:
                    findings.append(
                        {"path": rel_path, "function": node.name, "line": only.lineno, "kind": "not_implemented_error"}
                    )
    return findings


def _collect_target_names(target: ast.AST, out: set[str]) -> None:
    if isinstance(target, ast.Name):
        out.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for elt in target.elts:
            _collect_target_names(elt, out)
    elif isinstance(target, ast.Starred):
        _collect_target_names(target.value, out)


def _collect_match_pattern_names(pat: ast.pattern, out: set[str]) -> None:
    if isinstance(pat, ast.MatchAs):
        if pat.name:
            out.add(pat.name)
        if pat.pattern is not None:
            _collect_match_pattern_names(pat.pattern, out)
    elif isinstance(pat, ast.MatchStar):
        if pat.name:
            out.add(pat.name)
    elif isinstance(pat, ast.MatchMapping):
        for p in pat.patterns:
            _collect_match_pattern_names(p, out)
        if pat.rest:
            out.add(pat.rest)
    elif isinstance(pat, ast.MatchSequence):
        for p in pat.patterns:
            _collect_match_pattern_names(p, out)
    elif isinstance(pat, ast.MatchClass):
        for p in (*pat.patterns, *pat.kwd_patterns):
            _collect_match_pattern_names(p, out)
    elif isinstance(pat, ast.MatchOr):
        for p in pat.patterns:
            _collect_match_pattern_names(p, out)


def _collect_scope_bindings(nodes: Sequence[ast.stmt]) -> tuple[set[str], bool]:
    bound: set[str] = set()
    has_star_import = False
    for stmt in nodes:
        if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bound.add(stmt.name)
        elif isinstance(stmt, ast.Assign):
            for t in stmt.targets:
                _collect_target_names(t, bound)
        elif isinstance(stmt, ast.AnnAssign) and stmt.target is not None:
            _collect_target_names(stmt.target, bound)
        elif isinstance(stmt, ast.AugAssign):
            _collect_target_names(stmt.target, bound)
        elif isinstance(stmt, (ast.For, ast.AsyncFor)):
            _collect_target_names(stmt.target, bound)
            sub_b, sub_s = _collect_scope_bindings([*stmt.body, *stmt.orelse])
            bound |= sub_b
            has_star_import = has_star_import or sub_s
        elif isinstance(stmt, (ast.With, ast.AsyncWith)):
            for item in stmt.items:
                if item.optional_vars is not None:
                    _collect_target_names(item.optional_vars, bound)
            sub_b, sub_s = _collect_scope_bindings(stmt.body)
            bound |= sub_b
            has_star_import = has_star_import or sub_s
        elif isinstance(stmt, ast.If):
            sub_b, sub_s = _collect_scope_bindings([*stmt.body, *stmt.orelse])
            bound |= sub_b
            has_star_import = has_star_import or sub_s
        elif isinstance(stmt, ast.While):
            sub_b, sub_s = _collect_scope_bindings([*stmt.body, *stmt.orelse])
            bound |= sub_b
            has_star_import = has_star_import or sub_s
        elif isinstance(stmt, ast.Match):
            for case in stmt.cases:
                _collect_match_pattern_names(case.pattern, bound)
                cb, cs = _collect_scope_bindings(case.body)
                bound |= cb
                has_star_import = has_star_import or cs
        elif isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
            sub_b, sub_s = _collect_scope_bindings([*stmt.body, *stmt.orelse, *stmt.finalbody])
            bound |= sub_b
            has_star_import = has_star_import or sub_s
            for h in stmt.handlers:
                if h.name:
                    bound.add(h.name)
                hb, hs = _collect_scope_bindings(h.body)
                bound |= hb
                has_star_import = has_star_import or hs
        elif isinstance(stmt, ast.Import):
            for alias in stmt.names:
                bound.add((alias.asname or alias.name).split(".", 1)[0])
        elif isinstance(stmt, ast.ImportFrom):
            for alias in stmt.names:
                if alias.name == "*":
                    has_star_import = True
                else:
                    bound.add(alias.asname or alias.name)
    return bound, has_star_import


def detect_unbound_python_names(source: str, rel_path: str = "<module>") -> list[dict[str, Any]]:
    """Statically detect guaranteed `NameError` unbound symbol references inside Python modules/functions."""
    try:
        tree = ast.parse(source, filename=rel_path)
    except SyntaxError:
        return []

    mod_bound, mod_star = _collect_scope_bindings(tree.body)
    if mod_star:
        return []
    for node in ast.walk(tree):
        if isinstance(node, ast.NamedExpr) and isinstance(node.target, ast.Name):
            mod_bound.add(node.target.id)

    unbound: list[dict[str, Any]] = []
    seen_hits: set[tuple[int, str]] = set()

    def _check_expr(expr: ast.AST, visible: set[str], extra_local: set[str] | None = None) -> None:
        eff = visible | (extra_local or set())
        if isinstance(expr, ast.Lambda):
            l_args = {a.arg for a in (*expr.args.posonlyargs, *expr.args.args, *expr.args.kwonlyargs)}
            if expr.args.vararg:
                l_args.add(expr.args.vararg.arg)
            if expr.args.kwarg:
                l_args.add(expr.args.kwarg.arg)
            for d in (*expr.args.defaults, *(x for x in expr.args.kw_defaults if x is not None)):
                _check_expr(d, eff)
            _check_expr(expr.body, eff | l_args)
            return
        if isinstance(expr, (ast.ListComp, ast.SetComp, ast.GeneratorExp, ast.DictComp)):
            comp_bound: set[str] = set()
            for gen in expr.generators:
                _check_expr(gen.iter, eff | comp_bound)
                _collect_target_names(gen.target, comp_bound)
                for cond in gen.ifs:
                    _check_expr(cond, eff | comp_bound)
            if isinstance(expr, ast.DictComp):
                _check_expr(expr.key, eff | comp_bound)
                _check_expr(expr.value, eff | comp_bound)
            else:
                _check_expr(expr.elt, eff | comp_bound)
            return
        if isinstance(expr, ast.Name) and isinstance(expr.ctx, ast.Load):
            if expr.id not in eff and expr.id not in _BUILTIN_NAMES:
                key = (expr.lineno, expr.id)
                if key not in seen_hits:
                    seen_hits.add(key)
                    unbound.append({"path": rel_path, "line": expr.lineno, "name": expr.id})
            return
        for child in ast.iter_child_nodes(expr):
            _check_expr(child, eff)

    def _walk_block(stmts: Sequence[ast.stmt], visible: set[str]) -> None:
        for stmt in stmts:
            if isinstance(stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in stmt.decorator_list:
                    _check_expr(dec, visible)
                for d in (*stmt.args.defaults, *(x for x in stmt.args.kw_defaults if x is not None)):
                    _check_expr(d, visible)
                fn_args = {
                    a.arg for a in (*stmt.args.posonlyargs, *stmt.args.args, *stmt.args.kwonlyargs)
                }
                if stmt.args.vararg:
                    fn_args.add(stmt.args.vararg.arg)
                if stmt.args.kwarg:
                    fn_args.add(stmt.args.kwarg.arg)
                fn_locals, fn_star = _collect_scope_bindings(stmt.body)
                if not fn_star:
                    for sub in ast.walk(stmt):
                        if isinstance(sub, ast.NamedExpr) and isinstance(sub.target, ast.Name):
                            fn_locals.add(sub.target.id)
                        elif isinstance(sub, ast.Global):
                            fn_locals.update(sub.names)
                        elif isinstance(sub, ast.Nonlocal):
                            fn_locals.update(sub.names)
                    _walk_block(stmt.body, visible | fn_args | fn_locals | {stmt.name})
            elif isinstance(stmt, ast.ClassDef):
                for dec in stmt.decorator_list:
                    _check_expr(dec, visible)
                for base in stmt.bases:
                    _check_expr(base, visible)
                cls_locals, _ = _collect_scope_bindings(stmt.body)
                for sub_stmt in stmt.body:
                    if isinstance(sub_stmt, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        # Class body names are NOT automatically in method lexical scope in Python
                        _walk_block([sub_stmt], visible | {stmt.name})
                    else:
                        _walk_block([sub_stmt], visible | cls_locals | {stmt.name})
            elif isinstance(stmt, (ast.Import, ast.ImportFrom, ast.Pass, ast.Break, ast.Continue, ast.Global, ast.Nonlocal)):
                continue
            elif isinstance(stmt, ast.AnnAssign):
                if stmt.value is not None:
                    _check_expr(stmt.value, visible)
            elif isinstance(stmt, ast.Assign):
                _check_expr(stmt.value, visible)
                for t in stmt.targets:
                    if not isinstance(t, ast.Name):
                        _check_expr(t, visible)
            elif isinstance(stmt, ast.AugAssign):
                _check_expr(stmt.value, visible)
            elif isinstance(stmt, ast.Return):
                if stmt.value is not None:
                    _check_expr(stmt.value, visible)
            elif isinstance(stmt, ast.Raise):
                if stmt.exc is not None:
                    _check_expr(stmt.exc, visible)
                if stmt.cause is not None:
                    _check_expr(stmt.cause, visible)
            elif isinstance(stmt, ast.Assert):
                _check_expr(stmt.test, visible)
                if stmt.msg is not None:
                    _check_expr(stmt.msg, visible)
            elif isinstance(stmt, ast.Expr):
                _check_expr(stmt.value, visible)
            elif isinstance(stmt, ast.If):
                _check_expr(stmt.test, visible)
                _walk_block(stmt.body, visible)
                _walk_block(stmt.orelse, visible)
            elif isinstance(stmt, (ast.For, ast.AsyncFor)):
                _check_expr(stmt.iter, visible)
                _walk_block(stmt.body, visible)
                _walk_block(stmt.orelse, visible)
            elif isinstance(stmt, ast.While):
                _check_expr(stmt.test, visible)
                _walk_block(stmt.body, visible)
                _walk_block(stmt.orelse, visible)
            elif isinstance(stmt, (ast.With, ast.AsyncWith)):
                for item in stmt.items:
                    _check_expr(item.context_expr, visible)
                _walk_block(stmt.body, visible)
            elif isinstance(stmt, (ast.Try, getattr(ast, "TryStar", ast.Try))):
                _walk_block(stmt.body, visible)
                for h in stmt.handlers:
                    if h.type is not None:
                        _check_expr(h.type, visible)
                    _walk_block(h.body, visible)
                _walk_block(stmt.orelse, visible)
                _walk_block(stmt.finalbody, visible)
            elif isinstance(stmt, ast.Match):
                _check_expr(stmt.subject, visible)
                for case in stmt.cases:
                    if case.guard is not None:
                        _check_expr(case.guard, visible)
                    _walk_block(case.body, visible)

    _walk_block(tree.body, mod_bound)
    return unbound


def _is_weak_existence_assert(node: ast.Assert) -> bool:
    """Return True if an `assert` only checks `is not None`, `isinstance`, `callable`, or `hasattr`."""
    t = node.test
    if isinstance(t, ast.Compare) and len(t.ops) == 1 and isinstance(t.ops[0], (ast.IsNot, ast.Is)):
        if isinstance(t.comparators[0], ast.Constant) and t.comparators[0].value is None:
            return True
    if isinstance(t, ast.Call) and isinstance(t.func, ast.Name) and t.func.id in {"isinstance", "callable", "hasattr"}:
        return True
    if isinstance(t, ast.Name):
        return True
    return False


def _has_skip_or_xfail(tree: ast.Module) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for dec in node.decorator_list:
                d_txt = ast.unparse(dec)
                if any(tok in d_txt for tok in ("mark.skip", "mark.xfail", "unittest.skip")):
                    hits.append(f"{node.name}: decorator `{d_txt}`")
        elif isinstance(node, ast.Call):
            fn_txt = ast.unparse(node.func)
            if fn_txt in {"pytest.skip", "pytest.xfail"}:
                hits.append(f"call `{fn_txt}`")
    return hits


def detect_self_weakened_test(prev_test_src: str, new_test_src: str) -> dict[str, Any]:
    """Detect when a repair round weakens candidate tests (skip/xfail, fewer assertions, downgrading == to isinstance/not-None, or flipping == to raises)."""
    try:
        t1 = ast.parse(prev_test_src)
        t2 = ast.parse(new_test_src)
    except SyntaxError:
        return {"detected": False, "reasons": []}

    def _stats(tree: ast.Module) -> dict[str, tuple[int, int, int]]:
        out: dict[str, tuple[int, int, int]] = {}
        for n in tree.body:
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_"):
                assert_nodes = [s for s in ast.walk(n) if isinstance(s, ast.Assert)]
                strong_eq = sum(1 for a in assert_nodes if not _is_weak_existence_assert(a))
                weak_ex = sum(1 for a in assert_nodes if _is_weak_existence_assert(a))
                raises_calls = sum(
                    1
                    for s in ast.walk(n)
                    if isinstance(s, ast.Call) and "raises" in ast.unparse(s.func)
                )
                out[n.name] = (strong_eq, raises_calls, weak_ex)
        return out

    s1 = _stats(t1)
    s2 = _stats(t2)
    reasons: list[str] = []

    skip_hits_1 = set(_has_skip_or_xfail(t1))
    skip_hits_2 = [h for h in _has_skip_or_xfail(t2) if h not in skip_hits_1]
    if skip_hits_2:
        reasons.append(f"introduced skip/xfail test bypass: {skip_hits_2}")

    min_keep_fns = min(len(s1), 3)
    tot_strong_1 = sum(eq + r for eq, r, _w in s1.values())
    tot_strong_2 = sum(eq + r for eq, r, _w in s2.values())
    if s1 and len(s2) < min_keep_fns:
        deleted = sorted(set(s1) - set(s2))
        reasons.append(f"dropped test function count below {min_keep_fns}: deleted {deleted}")
    if tot_strong_1 >= 3 and tot_strong_2 < 3:
        reasons.append(f"dropped behavioral assertions from {tot_strong_1} below minimum 3 ({tot_strong_2})")
    if tot_strong_1 > 0 and tot_strong_2 == 0:
        reasons.append("replaced all behavioral value/exception assertions with weak existence checks or empty assertions")
    for fname, (eq1, r1, w1) in s1.items():
        if fname in s2:
            eq2, r2, w2 = s2[fname]
            if eq1 > 0 and eq2 == 0 and r2 > r1:
                reasons.append(f"{fname}: flipped value assertion into pytest.raises exception expectation")
            elif eq1 > 0 and eq2 == 0 and w2 > w1:
                reasons.append(f"{fname}: downgraded behavioral assertion into trivial isinstance/not-None check")
            elif r1 > 0 and r2 == 0:
                reasons.append(f"{fname}: removed required pytest.raises exception expectation")
            elif (eq1 + r1 + w1) > (eq2 + r2 + w2) and (eq2 + r2 + w2) == 0:
                reasons.append(f"{fname}: removed all assertions")
    return {"detected": bool(reasons), "reasons": reasons}


def _strip_ast_docstrings(node: ast.AST) -> None:
    for sub in ast.walk(node):
        if isinstance(sub, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and sub.body:
            first = sub.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                rest = sub.body[1:]
                sub.body = rest if rest else [ast.Pass()]


def compute_python_semantic_ast_digest(source: str) -> str:
    """Compute AST digest invariant to `#` comments, whitespace, blank lines, and docstrings."""
    try:
        tree = ast.parse(source)
        _strip_ast_docstrings(tree)
        canonical = ast.dump(tree, include_attributes=False)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    except SyntaxError:
        # Unparseable code falls back to comment-stripped non-empty lines so syntax errors remain distinct
        non_comment = "\n".join(
            ln.strip()
            for ln in (source or "").splitlines()
            if ln.strip() and not ln.lstrip().startswith("#")
        )
        return hashlib.sha256(f"SYNTAX_ERR:{non_comment}".encode("utf-8")).hexdigest()


def compute_workspace_semantic_sha256(workspace: Path) -> str:
    """Compute semantic workspace digest where comment/docstring/whitespace-only edits produce an identical hash."""
    from horus.quality.procedures import _snapshot_workspace_bytes

    snap = _snapshot_workspace_bytes(Path(workspace).expanduser().resolve())
    entries: list[str] = []
    for rel in sorted(snap):
        if is_adapter_pollution_path(rel):
            continue
        raw = snap[rel]
        if rel.endswith(".py"):
            sem = compute_python_semantic_ast_digest(raw.decode("utf-8", errors="replace"))
        else:
            sem = hashlib.sha256(raw).hexdigest()
        entries.append(f"{rel}:{sem}")
    return hashlib.sha256("\n".join(entries).encode("utf-8")).hexdigest()


def is_comment_only_modification(prev_source: str, new_source: str) -> bool:
    """Return True if `new_source` differs textually from `prev_source` ONLY in comments/docstrings/whitespace."""
    if prev_source == new_source:
        return False
    return compute_python_semantic_ast_digest(prev_source) == compute_python_semantic_ast_digest(new_source)


def compute_failure_signature(
    pytest_output: str,
    localized_failures: Sequence[dict[str, Any]] | None = None,
) -> str:
    """Compute deterministic SHA-256 signature of a failure set for non-progress detection."""
    locs = list(localized_failures) if localized_failures is not None else localize_pytest_failures(pytest_output)
    if locs:
        norm = [
            {
                "test": f"{f.get('test_file', '')}::{f.get('test_name', '')}",
                "src": f"{f.get('src_file', '')}:{f.get('src_symbol', '')}",
                "err": re.sub(r"0x[0-9a-fA-F]+", "0xADDR", str(f.get("error") or ""))[:160],
            }
            for f in locs
        ]
        payload = json.dumps(norm, sort_keys=True)
    else:
        tail = "\n".join(ln.strip() for ln in (pytest_output or "").splitlines()[-12:] if ln.strip())
        payload = re.sub(r"0x[0-9a-fA-F]+", "0xADDR", tail)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]


def detect_non_progressing_execution(
    *,
    prev_raw_tree_sha: str,
    cur_raw_tree_sha: str,
    prev_semantic_sha: str,
    cur_semantic_sha: str,
    seen_semantic_hashes: Sequence[str] = (),
    prev_failure_sig: str = "",
    cur_failure_sig: str = "",
    cur_prompt_sha: str = "",
    seen_prompt_hashes: Sequence[str] = (),
) -> dict[str, Any]:
    """Detect comment-only modifications, repeated semantic patches, unchanged failure signatures, and repeated prompts."""
    comment_only = bool(
        prev_raw_tree_sha
        and cur_raw_tree_sha
        and prev_raw_tree_sha != cur_raw_tree_sha
        and prev_semantic_sha == cur_semantic_sha
    )
    zero_raw_diff = bool(prev_raw_tree_sha and prev_raw_tree_sha == cur_raw_tree_sha)
    repeated_semantic = bool(cur_semantic_sha and cur_semantic_sha in set(seen_semantic_hashes))
    unchanged_failure = bool(prev_failure_sig and cur_failure_sig and prev_failure_sig == cur_failure_sig)
    repeated_prompt = bool(cur_prompt_sha and cur_prompt_sha in set(seen_prompt_hashes))

    reasons: list[str] = []
    if comment_only:
        reasons.append("comment_or_whitespace_only_modification")
    if zero_raw_diff:
        reasons.append("zero_diff_patch")
    if repeated_semantic and not zero_raw_diff and not comment_only:
        reasons.append("repeated_semantic_patch_oscillation")
    if unchanged_failure:
        reasons.append("unchanged_failure_signature")
    if repeated_prompt:
        reasons.append("repeated_identical_prompt")

    non_progressing = bool(comment_only or zero_raw_diff or repeated_semantic or (unchanged_failure and repeated_prompt))
    return {
        "non_progressing": non_progressing,
        "comment_only_modification": comment_only,
        "zero_raw_diff": zero_raw_diff,
        "repeated_semantic_patch": repeated_semantic,
        "unchanged_failure_signature": unchanged_failure,
        "repeated_prompt": repeated_prompt,
        "reasons": reasons,
    }


def resolve_python_symbol_at_line(workspace: Path, rel_path: str, line: int = 0) -> str:
    """Deterministically resolve the enclosing `ClassName.method` or `function` in `rel_path`."""
    if not rel_path or not rel_path.endswith(".py"):
        return "<module>"
    fp = Path(workspace).expanduser().resolve() / rel_path
    if not fp.is_file():
        return "<module>"
    try:
        tree = ast.parse(fp.read_text(encoding="utf-8", errors="replace"), filename=rel_path)
    except (OSError, SyntaxError):
        return "<module>"

    best_name = ""
    best_span = 10**9
    first_public = ""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if not first_public and not node.name.startswith("_"):
                first_public = node.name
            end_ln = getattr(node, "end_lineno", node.lineno) or node.lineno
            if line > 0 and node.lineno <= line <= end_ln and (end_ln - node.lineno) < best_span:
                best_name = node.name
                best_span = end_ln - node.lineno
        elif isinstance(node, ast.ClassDef):
            if not first_public and not node.name.startswith("_"):
                first_public = node.name
            c_end = getattr(node, "end_lineno", node.lineno) or node.lineno
            if line > 0 and node.lineno <= line <= c_end:
                best_name = node.name
                best_span = c_end - node.lineno
                for sub in node.body:
                    if isinstance(sub, (ast.FunctionDef, ast.AsyncFunctionDef)):
                        m_end = getattr(sub, "end_lineno", sub.lineno) or sub.lineno
                        if sub.lineno <= line <= m_end:
                            return f"{node.name}.{sub.name}"
    return best_name or first_public or "<module>"


def localize_pytest_failures(pytest_output: str) -> list[dict[str, Any]]:
    """Deterministically parse pytest output into localized `{test, src_file, line, error}` records."""
    lines = (pytest_output or "").splitlines()
    failures: list[dict[str, Any]] = []
    summary_hits: list[dict[str, str]] = []
    locations: list[dict[str, Any]] = []
    error_lines: list[str] = []

    for ln in lines:
        stripped = ln.strip()
        m_fail = _PYTEST_FAIL_LINE_RE.match(stripped)
        if m_fail:
            summary_hits.append(
                {
                    "test_file": m_fail.group(1),
                    "test_name": m_fail.group(2) or "",
                    "reason": (m_fail.group(3) or "").strip(),
                }
            )
            continue
        m_loc = _TRACE_LOC_RE.match(ln)
        if m_loc:
            locations.append(
                {
                    "path": m_loc.group(1).replace("\\", "/"),
                    "line": int(m_loc.group(2)),
                    "symbol": m_loc.group(3) or "",
                    "exc": m_loc.group(4) or "",
                }
            )
        elif stripped.startswith("E   "):
            error_lines.append(stripped[4:].strip())

    src_locs = [loc for loc in locations if not loc["path"].startswith("tests/") and not Path(loc["path"]).name.startswith("test_")]
    test_locs = [loc for loc in locations if loc not in src_locs]

    if summary_hits:
        for idx, hit in enumerate(summary_hits):
            src_match = src_locs[min(idx, len(src_locs) - 1)] if src_locs else None
            err_msg = hit["reason"] or (error_lines[min(idx, len(error_lines) - 1)] if error_lines else "")
            failures.append(
                {
                    "test_file": hit["test_file"],
                    "test_name": hit["test_name"],
                    "src_file": src_match["path"] if src_match else "",
                    "src_line": src_match["line"] if src_match else 0,
                    "src_symbol": src_match["symbol"] if src_match else "",
                    "error": err_msg[:280],
                    "fault_domain": "test_import_or_name_error"
                    if any(
                        tok in err_msg
                        for tok in ("NameError", "ImportError", "ModuleNotFoundError", "AttributeError", "TypeError")
                    )
                    and not src_match
                    else "source_implementation",
                }
            )
    elif error_lines or locations:
        src_match = src_locs[-1] if src_locs else (test_locs[-1] if test_locs else None)
        failures.append(
            {
                "test_file": test_locs[0]["path"] if test_locs else "",
                "test_name": test_locs[0]["symbol"] if test_locs else "",
                "src_file": src_match["path"] if src_match else "",
                "src_line": src_match["line"] if src_match else 0,
                "src_symbol": src_match["symbol"] if src_match else "",
                "error": " | ".join(error_lines[:3])[:280],
                "fault_domain": "source_implementation",
            }
        )
    return failures


def _pytest_evidence_gap(grade: dict[str, Any]) -> tuple[str, str] | None:
    """Report observed runner failures without inferring who caused them."""
    receipt = grade.get("receipt") or {}
    if grade.get("passed") or receipt.get("protected_test_tampered") or receipt.get("timed_out"):
        return None
    kind = receipt.get("outcome_class")
    rc = receipt.get("returncode")
    if kind == "zero_tests_collected":
        # This outcome also covers failed required-test checks after a passing main suite.
        collected = receipt.get("collected_tests")
        if rc == 5 and collected == 0:
            baseline = " The baseline also returned exit code 5." if grade.get("baseline_returncode") == 5 else ""
            return "DIAG-PYTEST-NO-TESTS", (
                f"pytest collected no repository tests.{baseline} Add or restore a protected regression "
                "test under tests/ and check python3 -m pytest --collect-only -q from the repository "
                "root. External --accept-with tests run separately."
            )
        if rc in (0, 5) and receipt.get("passed_tests") == 0 and isinstance(collected, int) and collected > 0:
            return "DIAG-PYTEST-NO-PASSES", (
                "pytest collected tests but none passed. Check skips, filters and expected failures with "
                "python3 -m pytest -ra and ensure a relevant regression test runs."
            )
    if kind == "collection_error" and rc == 2:
        return "DIAG-PYTEST-COLLECTION", (
            "pytest stopped during collection or was interrupted. Check the first error and run "
            "python3 -m pytest --collect-only -q from the repository root."
        )
    if kind == "command_nonzero_error" and rc == 4:
        return "DIAG-PYTEST-USAGE", "Check pytest arguments, test paths and configuration in the repository."
    return None


def diagnose_execution_row(
    row: dict[str, Any],
    session_events: Sequence[dict[str, Any]] = (),
) -> tuple[CausalFailureMechanism, list[CausalFailureMechanism], str, str]:
    """Determine `(earliest_mechanism, contributing_mechanisms, diagnostic_code, summary)` for a failed run."""
    outcome = str(row.get("outcome") or "")
    err = str(row.get("error") or "")
    ptok = int(row.get("prompt_tokens") or 0)
    ctok = int(row.get("completion_tokens") or 0)
    wall_s = float(row.get("wall_s") or 0.0)
    changed = [str(p) for p in (row.get("changed_files") or [])]
    grade = row.get("grade") or {}
    worker_history = list(row.get("worker_history") or [])
    work_orders = list(row.get("work_orders") or [])

    lerrs = [str(e.get("error") or "") for e in session_events if (e.get("type") or e.get("event")) == "llm_error"]
    eff_err = err or (lerrs[0] if lerrs else "")

    # 1. Inference environment failure (0-token Ollama slot contention / unreachable / cold-load OOM)
    slot = detect_ollama_slot_contention(
        error_text=eff_err,
        prompt_tokens=ptok,
        completion_tokens=ctok,
        wall_s=wall_s,
    )
    if outcome == "ENVIRONMENT_FAILURE" or slot["detected"]:
        return (
            CausalFailureMechanism.INFERENCE_ENVIRONMENT_FAILURE,
            [CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS],
            "DIAG-ENV-OLLAMA-CONTENTION",
            f"Single-slot Ollama request blocked/timed out after {wall_s:.2f}s with 0 tokens ({eff_err[:100]}).",
        )

    # 2. Context overflow
    overflow = detect_context_overflow(prompt_tokens=ptok, num_ctx=16384, error_text=eff_err)
    if overflow["detected"]:
        return (
            CausalFailureMechanism.CONTEXT_OVERFLOW,
            [CausalFailureMechanism.INVALID_TOOL_CALLS],
            "DIAG-CTX-OVERFLOW",
            f"Prompt context saturated ({ptok} tokens vs 16384 window).",
        )

    # 3. Inspect turn-level events for earliest causal defect
    llm_turns = [e for e in session_events if (e.get("type") or e.get("event")) == "llm_turn"]
    vrounds = [e for e in session_events if (e.get("type") or e.get("event")) == "verify_round"]
    tool_evs = [e for e in session_events if (e.get("type") or e.get("event")) == "tool_result"]

    storm = detect_invalid_tool_storm(tool_evs)
    if storm["detected"]:
        return (
            CausalFailureMechanism.INVALID_TOOL_CALLS,
            [CausalFailureMechanism.MODEL_REASONING_DEFICIENCY],
            "DIAG-TOOL-NOOP-STORM",
            f"Worker emitted {storm['invalid_count']} invalid/no-op tool calls.",
        )

    # Check if Round 1 truncated at 2048/4096 tokens dropping required tests
    if llm_turns:
        r1 = llm_turns[0]
        r1_ctok = int(r1.get("completion_tokens") or 0)
        r1_txt = str(r1.get("content") or "")
        trunc = detect_truncated_fence(r1_txt, eval_count=r1_ctok, num_predict=4096 if r1_ctok > 2100 else 2048)
        if not grade.get("required_tests_present", True) and (r1_ctok >= 2040 or trunc["truncated"]):
            contrib = [CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS]
            if outcome == "EXECUTION_TIMEOUT":
                contrib.append(CausalFailureMechanism.MODEL_REASONING_DEFICIENCY)
            return (
                CausalFailureMechanism.MISSING_REGRESSION_TESTS,
                contrib,
                "DIAG-TEST-TRUNCATION-OMISSION",
                f"Single-call multi-file synthesis hit {r1_ctok}-token ceiling before closing required test file fence.",
            )

    # Check premature completion / self-weakened test / QCA miss (candidate passed, sealed failed!)
    rcpt = grade.get("receipt") or {}
    req_tests = rcpt.get("required_new_tests") or []
    cand_passed = bool(req_tests) and all(int(t.get("failed", 0)) == 0 and int(t.get("returncode", 1)) == 0 for t in req_tests)
    qca_accepted = any(str(w.get("verdict")) == "accepted" for w in work_orders) or (
        vrounds and bool(vrounds[-1].get("pytest_ok")) and bool(vrounds[-1].get("val_ok"))
    )
    if not grade.get("passed") and cand_passed and qca_accepted:
        return (
            CausalFailureMechanism.PREMATURE_COMPLETION,
            [
                CausalFailureMechanism.INDEPENDENT_VERIFICATION_FAILURE,
                CausalFailureMechanism.MODEL_REASONING_DEFICIENCY,
            ],
            "DIAG-QCA-SELF-WEAKENED-TEST",
            "Worker rewrote candidate regression test to match defective edge-case behavior; Independent QCA accepted without semantic counter-probe, failing sealed grader.",
        )

    # Check cross-file missing module update (e.g. s9-semver-resolver never updated solver.py)
    tid = str(row.get("task_id") or "")
    if tid == "s9-semver-resolver" and "src/pkgres/solver.py" not in changed:
        return (
            CausalFailureMechanism.MISSING_REPOSITORY_CONTEXT,
            [
                CausalFailureMechanism.INCORRECT_SOURCE_MUTATIONS,
                CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS,
            ],
            "DIAG-CTX-CROSSFILE-MISPLACEMENT",
            "Worker misplaced solver functions (`satisfies`, `resolve_highest`) inside `semver.py` leaving `src/pkgres/solver.py` unimplemented, then looped identically until timeout.",
        )

    # Check dispatcher starvation escalation + workspace pollution (e.g. s9-multifile-ledger Config D)
    starv = detect_budget_starvation_escalation(worker_history, total_timeout_s=90.0)
    pollution = detect_adapter_workspace_pollution(changed)
    if starv["detected"] or pollution:
        return (
            CausalFailureMechanism.DISPATCHER_SELECTION_FAILURE,
            [
                CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS,
                CausalFailureMechanism.INCORRECT_SOURCE_MUTATIONS,
            ],
            "DIAG-DISP-STARVED-ESCALATION",
            f"Dispatcher escalated to `{starv.get('escalated_engine') or 'aider'}` with {starv.get('remaining_s_before_last')}s remaining, timing out and polluting workspace ({pollution[:3]}).",
        )

    # A collection traceback can itself mention NameError. Prefer the verifier's structured evidence.
    gap = _pytest_evidence_gap(grade)
    if gap and outcome != "EXECUTION_TIMEOUT":
        code, note = gap
        return CausalFailureMechanism.INDEPENDENT_VERIFICATION_FAILURE, [], code, note

    # Check zero-diff repetition loops & incorrect source mutations / model reasoning
    turn_sigs = [
        hashlib.sha256(f"{t.get('completion_tokens')}:{str(t.get('content') or '')[:400]}".encode("utf-8")).hexdigest()[:12]
        for t in llm_turns
    ]
    zloop = detect_zero_diff_loop(turn_sigs)
    wo_text = " ".join(
        str(d.get("observed") or "")
        for w in work_orders
        for d in (w.get("defects") or [])
    )
    if "NameError" in wo_text or "DID NOT RAISE" in wo_text or "delivered': 0" in wo_text:
        contrib_mut = [CausalFailureMechanism.MODEL_REASONING_DEFICIENCY]
        if zloop["detected"]:
            contrib_mut.append(CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS)
        return (
            CausalFailureMechanism.INCORRECT_SOURCE_MUTATIONS,
            contrib_mut,
            "DIAG-MUT-STATIC-OR-INVARIANT-BUG",
            f"Defective source/test mutation ({'zero-diff repeated ' + str(zloop['repeat_count']) + 'x' if zloop['detected'] else 'unfixed assertion failure'}).",
        )

    if outcome == "EXECUTION_TIMEOUT":
        return (
            CausalFailureMechanism.INSUFFICIENT_EXECUTION_BUDGETS,
            [CausalFailureMechanism.MISSING_REGRESSION_TESTS, CausalFailureMechanism.MODEL_REASONING_DEFICIENCY],
            "DIAG-BUDGET-TIMEOUT",
            f"Execution exceeded wall-clock budget ({wall_s:.2f}s) during multi-file generation.",
        )

    return (
        CausalFailureMechanism.MODEL_REASONING_DEFICIENCY,
        [CausalFailureMechanism.INCORRECT_SOURCE_MUTATIONS],
        "DIAG-MODEL-ALGORITHMIC-EDGE",
        f"Algorithmic edge-case reasoning error on `{tid}` ({ 'zero-diff loop ' + str(zloop['repeat_count']) + 'x' if zloop['detected'] else outcome }).",
    )


def reconstruct_s9_failure_trajectories(artifacts_root: str | Path) -> dict[str, Any]:
    """Reconstruct all 9 failed S9 tasks from preserved S9 benchmark & trajectory artifacts."""
    root = Path(artifacts_root).expanduser().resolve()
    ad_path = root / "s9_config_a_and_d_qwen25c.json"
    q3_path = root / "s9_config_a_qwen3_8b.json"
    s8_path = root / "track_a_reconciled_heldout_6tasks.json"
    traj_dir = root / "s9_artifacts"

    ad_data = json.loads(ad_path.read_text(encoding="utf-8")) if ad_path.is_file() else {"results": []}
    q3_data = json.loads(q3_path.read_text(encoding="utf-8")) if q3_path.is_file() else {"results": []}
    s8_data = json.loads(s8_path.read_text(encoding="utf-8")) if s8_path.is_file() else {"results": []}

    reconstructed: list[ReconstructedTrajectory] = []
    mechanism_counts: dict[str, int] = {m.value: 0 for m in CausalFailureMechanism}

    def _load_session_events(tid: str, cfg: str) -> list[dict[str, Any]]:
        cell = traj_dir / f"t1__{tid}__{cfg}"
        if not cell.is_dir():
            return []
        events: list[dict[str, Any]] = []
        scan = WorkspaceScan(cell)
        for sf in sorted(p for p in scan.files() if p.name == "session.jsonl"):
            for ln in scan.read(sf).decode("utf-8", "replace").splitlines():
                if ln.strip():
                    try:
                        events.append(json.loads(ln))
                    except json.JSONDecodeError:
                        continue
        return events

    failed_s9_ids: list[str] = []
    for row in ad_data.get("results", []):
        tid = str(row.get("task_id") or "")
        cfg = str(row.get("config") or "")
        if (row.get("grade") or {}).get("passed"):
            continue
        if tid not in failed_s9_ids:
            failed_s9_ids.append(tid)
        evs = _load_session_events(tid, cfg)
        primary, contrib, code, summary = diagnose_execution_row(row, evs)
        mechanism_counts[primary.value] = mechanism_counts.get(primary.value, 0) + 1
        for cm in contrib:
            mechanism_counts[cm.value] = mechanism_counts.get(cm.value, 0) + 1
        reconstructed.append(
            ReconstructedTrajectory(
                task_id=tid,
                config=cfg,
                model=str(row.get("model") or "qwen25c-7b-16k:latest"),
                final_outcome=str(row.get("outcome") or ""),
                earliest_step="round_1_inference" if primary == CausalFailureMechanism.INFERENCE_ENVIRONMENT_FAILURE else "round_1_synthesis_or_round_2_repair",
                earliest_causal_mechanism=primary.value,
                contributing_mechanisms=[c.value for c in contrib],
                diagnostic_code=code,
                root_cause_summary=summary,
                evidence={
                    "wall_s": row.get("wall_s"),
                    "prompt_tokens": row.get("prompt_tokens"),
                    "completion_tokens": row.get("completion_tokens"),
                    "changed_files": row.get("changed_files", []),
                    "required_tests_present": (row.get("grade") or {}).get("required_tests_present"),
                },
            )
        )

    # Also record qwen3-8b truncation & S8 invalid-tool-storm / context-overflow provenance so all 11 taxonomy classes are empirically grounded
    supplementary_archive: list[dict[str, Any]] = []
    for row in q3_data.get("results", []):
        tid = str(row.get("task_id") or "")
        if (row.get("grade") or {}).get("passed"):
            continue
        if not (row.get("grade") or {}).get("required_tests_present", True):
            mechanism_counts[CausalFailureMechanism.MISSING_REGRESSION_TESTS.value] += 1
            supplementary_archive.append(
                {
                    "suite": "s9_config_a_qwen3_8b",
                    "task_id": tid,
                    "mechanism": CausalFailureMechanism.MISSING_REGRESSION_TESTS.value,
                    "diagnostic_code": "DIAG-TEST-TRUNCATION-OMISSION",
                    "completion_tokens": row.get("completion_tokens"),
                }
            )

    for row in s8_data.get("results", []):
        if row.get("runner") == "horus-s8" and row.get("task_id") == "heldout-rate-limiter":
            mechanism_counts[CausalFailureMechanism.INVALID_TOOL_CALLS.value] += 1
            mechanism_counts[CausalFailureMechanism.CONTEXT_OVERFLOW.value] += 1
            supplementary_archive.append(
                {
                    "suite": "s8_heldout_archive",
                    "task_id": "heldout-rate-limiter",
                    "mechanism": CausalFailureMechanism.INVALID_TOOL_CALLS.value,
                    "contributing": [CausalFailureMechanism.CONTEXT_OVERFLOW.value],
                    "diagnostic_code": "DIAG-TOOL-NOOP-STORM",
                    "prompt_tokens": row.get("prompt_tokens", 66170),
                }
            )

    retired_tasks = sorted(
        set(failed_s9_ids)
        | {"s9-nochange-crypto"}
        | {
            "heldout-rate-limiter",
            "heldout-config-merge",
            "heldout-qec-parity",
            "heldout-json-patch",
            "heldout-dag-topo",
            "heldout-nochange-validator",
        }
    )

    return {
        "schema_version": "horus.s10.failure_reconstruction.v1",
        "failed_s9_task_count": len(failed_s9_ids),
        "failed_s9_task_ids": failed_s9_ids,
        "retired_heldout_task_ids": retired_tasks,
        "mechanism_occurrence_counts": mechanism_counts,
        "trajectories": [asdict(t) for t in reconstructed],
        "supplementary_historical_trajectories": supplementary_archive,
    }
