# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""EQD Regression-Test Engineering compiler & AST quality auditor (Step 3)."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Sequence

from horus.workspace_scan import copy_workspace
from horus.engine.tools import ToolError_, Toolbox
from horus.sandbox_os import run_in_os_sandbox
from horus.verifier import _isolated_verifier_env, governed_verification

_IDENT_RE = re.compile(r"[^a-zA-Z0-9_]+")


def _safe_test_name(raw_name: str, index: int) -> str:
    cleaned = _IDENT_RE.sub("_", str(raw_name or f"case_{index}").strip()).strip("_").lower()
    if not cleaned:
        cleaned = f"case_{index}"
    if not cleaned.startswith("test_"):
        cleaned = f"test_{cleaned}"
    return cleaned


def _normalize_imports(module_import: str | Sequence[str]) -> list[str]:
    if isinstance(module_import, str):
        raw_lines = [ln.strip() for ln in module_import.splitlines() if ln.strip()]
    else:
        raw_lines = [str(x).strip() for x in module_import if str(x).strip()]
    out: list[str] = ["import pytest"]
    for ln in raw_lines:
        if ln == "import pytest":
            continue
        if ":" in ln and not ln.startswith(("import ", "from ")):
            mod, syms = ln.split(":", 1)
            out.append(f"from {mod.strip()} import {syms.strip()}")
        elif not ln.startswith(("import ", "from ")):
            out.append(f"import {ln}")
        else:
            out.append(ln)
    return out


def generate_regression_tests_source(
    module_import: str | Sequence[str],
    cases: Sequence[dict[str, Any]],
) -> str:
    """Compile structured test specs into valid, assertion-backed pytest Python source."""
    if not cases:
        raise ValueError("cases must be a non-empty list of test specifications")

    lines: list[str] = _normalize_imports(module_import)
    lines.append("")
    lines.append("")

    seen_names: set[str] = set()
    for idx, case in enumerate(cases, start=1):
        if not isinstance(case, dict):
            raise ValueError(f"test case #{idx} must be an object")
        tname = _safe_test_name(str(case.get("name") or f"case_{idx}"), idx)
        while tname in seen_names:
            tname = f"{tname}_{idx}"
        seen_names.add(tname)

        params = case.get("params")
        arg_names = case.get("arg_names")
        if isinstance(params, list) and params and isinstance(arg_names, list) and arg_names:
            cols = ", ".join(str(a).strip() for a in arg_names)
            lines.append(f"@pytest.mark.parametrize({cols!r}, {params!r})")
            sig_args = ", ".join(str(a).strip() for a in arg_names)
            lines.append(f"def {tname}({sig_args}):")
        else:
            lines.append(f"def {tname}():")

        setup = case.get("setup") or []
        if isinstance(setup, str):
            setup = [ln for ln in setup.splitlines() if ln.strip()]
        for sline in setup:
            lines.append(f"    {str(sline).rstrip()}")

        call_expr = str(case.get("call") or "").strip()
        assertions = case.get("assertions")
        raises = str(case.get("raises") or "").strip()

        if raises:
            if not call_expr:
                raise ValueError(f"test case {tname!r} specifies 'raises' without 'call'")
            lines.append(f"    with pytest.raises({raises}):")
            lines.append(f"        {call_expr}")
        elif "expected" in case or "expected_expr" in case:
            if not call_expr:
                raise ValueError(f"test case {tname!r} specifies expected value without 'call'")
            exp_src = (
                str(case["expected_expr"]).strip()
                if "expected_expr" in case
                else repr(case["expected"])
            )
            lines.append(f"    assert {call_expr} == {exp_src}")
        elif isinstance(assertions, list) and assertions:
            for expr in assertions:
                stmt = str(expr).strip()
                if stmt.startswith("assert "):
                    lines.append(f"    {stmt}")
                else:
                    lines.append(f"    assert {stmt}")
        else:
            raise ValueError(
                f"test case {tname!r} must define one of ('expected', 'expected_expr', 'raises', 'assertions')"
            )
        lines.append("")
        lines.append("")

    source = "\n".join(lines).rstrip() + "\n"
    ast.parse(source)
    return source


def _is_tautological_assert(node: ast.Assert) -> str | None:
    test = node.test
    if isinstance(test, ast.Constant):
        return f"tautological constant assertion: {ast.unparse(node)}"
    if isinstance(test, ast.Compare) and len(test.ops) == 1 and len(test.comparators) == 1:
        op = test.ops[0]
        left = test.left
        right = test.comparators[0]
        if isinstance(op, (ast.Eq, ast.Is, ast.NotEq, ast.IsNot, ast.LtE, ast.GtE)):
            left_src = ast.unparse(left)
            right_src = ast.unparse(right)
            if isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE)) and left_src == right_src:
                return f"tautological self-comparison: {ast.unparse(node)}"
            if isinstance(left, ast.Constant) and isinstance(right, ast.Constant):
                return f"tautological constant comparison: {ast.unparse(node)}"
    return None


def _is_stub_body(body: Sequence[ast.stmt]) -> bool:
    meaningful = []
    for stmt in body:
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and isinstance(stmt.value.value, str):
            continue
        if isinstance(stmt, ast.Pass):
            continue
        if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
            continue
        meaningful.append(stmt)
    return len(meaningful) == 0


def _handler_has_real_check(handler: ast.ExceptHandler) -> bool:
    for node in ast.walk(ast.Module(body=list(handler.body), type_ignores=[])):
        if isinstance(node, (ast.Assert, ast.Raise)):
            return True
        if isinstance(node, ast.Call):
            fn = ast.unparse(node.func)
            if fn in ("pytest.fail", "pytest.raises") or fn.startswith("assert_"):
                return True
    return False


# Handlers that can swallow an assertion failure or any error.
_BROAD_EXCEPTIONS = frozenset({"Exception", "BaseException", "AssertionError"})


def _handler_is_broad(handler: ast.ExceptHandler) -> bool:
    if handler.type is None:
        return True
    names = list(handler.type.elts) if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(ast.unparse(n).split(".")[-1] in _BROAD_EXCEPTIONS for n in names)


def _checked_outside_try(fn: ast.AST, handler: ast.ExceptHandler) -> bool:
    """True when `fn` asserts something outside the whole `try` statement that owns `handler`,
    e.g. `try: s.remove(9) except InsufficientStock: pass` followed by `assert s.on_hand() == 2`."""
    owner = next(
        (t for t in ast.walk(fn) if isinstance(t, ast.Try) and handler in t.handlers), None
    )
    inside = {id(n) for n in ast.walk(owner)} if owner is not None else set()
    for node in ast.walk(fn):
        if id(node) in inside:
            continue
        if isinstance(node, ast.Assert) and _is_tautological_assert(node) is None:
            return True
        if isinstance(node, ast.Call):
            fn_name = ast.unparse(node.func)
            if fn_name in ("pytest.raises", "pytest.fail") or fn_name.startswith("assert_"):
                return True
    return False


def audit_test_quality_source(
    source: str,
    filename: str = "<test>",
    *,
    required_symbols: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Deterministically inspect pytest source for empty tests, zero assertions, tautologies, and swallowed exceptions."""
    try:
        tree = ast.parse(source, filename=filename)
    except SyntaxError as exc:
        return {"ok": False, "test_count": 0, "issues": [f"SyntaxError at line {exc.lineno}: {exc.msg}"]}

    test_fns: list[ast.FunctionDef | ast.AsyncFunctionDef] = [
        n
        for n in tree.body
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name.startswith("test_")
    ]
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef) and cls.name.startswith("Test"):
            for m in cls.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)) and m.name.startswith("test_"):
                    test_fns.append(m)
    issues: list[str] = []
    if not test_fns:
        issues.append("Zero `test_*` functions defined")

    referenced_names = {
        n.id for n in ast.walk(tree) if isinstance(n, ast.Name)
    } | {
        n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
    }
    if required_symbols:
        req = [str(s).strip() for s in required_symbols if str(s).strip()]
        if req and not any(sym in referenced_names for sym in req):
            issues.append(f"Test references none of target symbol(s): {req}")

    for fn in test_fns:
        for dec in fn.decorator_list:
            d_src = ast.unparse(dec)
            if any(tok in d_src for tok in ("mark.skip", "mark.xfail", "unittest.skip")):
                issues.append(f"{fn.name}: forbidden skip/xfail decorator `{d_src}`")
        if _is_stub_body(fn.body):
            issues.append(f"{fn.name}: empty or stub body")
            continue

        assert_count = 0
        strong_assert_count = 0
        raises_count = 0
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Assert):
                assert_count += 1
                taut = _is_tautological_assert(sub)
                if taut:
                    issues.append(f"{fn.name}: {taut}")
                else:
                    # Distinguish behavioral value/comparison assertions from bare isinstance/is-not-None checks
                    t_expr = sub.test
                    is_weak_only = (
                        (
                            isinstance(t_expr, ast.Compare)
                            and len(t_expr.ops) == 1
                            and isinstance(t_expr.ops[0], (ast.IsNot, ast.Is))
                            and isinstance(t_expr.comparators[0], ast.Constant)
                            and t_expr.comparators[0].value is None
                        )
                        or (
                            isinstance(t_expr, ast.Call)
                            and isinstance(t_expr.func, ast.Name)
                            and t_expr.func.id in {"callable", "hasattr"}
                        )
                    )
                    if not is_weak_only:
                        strong_assert_count += 1
            elif isinstance(sub, ast.Call):
                unparsed = ast.unparse(sub.func)
                if unparsed in ("pytest.skip", "pytest.xfail"):
                    issues.append(f"{fn.name}: forbidden runtime `{unparsed}` bypass")
                elif unparsed in ("pytest.raises", "pytest.fail") or unparsed.startswith("assert_"):
                    raises_count += 1
                    strong_assert_count += 1
            elif isinstance(sub, ast.ExceptHandler):
                swallows = _is_stub_body(sub.body) or not _handler_has_real_check(sub)
                # Catching a specific expected exception and then asserting the resulting state
                # outside the `try` is a real check; a broad catch, or nothing checked after, is not.
                if swallows and (_handler_is_broad(sub) or not _checked_outside_try(fn, sub)):
                    issues.append(f"{fn.name}: swallowed exception without assert/raise (`except`)")

        if assert_count == 0 and raises_count == 0:
            issues.append(f"{fn.name}: no assertions or pytest.raises checks")

    # Test counts and assertion counts alone do not establish meaningful verification:
    # require at least one behavioral value/comparison/exception assertion across the suite.
    total_strong = 0
    for fn in test_fns:
        for sub in ast.walk(fn):
            if isinstance(sub, ast.Assert) and _is_tautological_assert(sub) is None:
                t_expr = sub.test
                if not (
                    (
                        isinstance(t_expr, ast.Compare)
                        and len(t_expr.ops) == 1
                        and isinstance(t_expr.ops[0], (ast.IsNot, ast.Is))
                        and isinstance(t_expr.comparators[0], ast.Constant)
                        and t_expr.comparators[0].value is None
                    )
                    or (
                        isinstance(t_expr, ast.Call)
                        and isinstance(t_expr.func, ast.Name)
                        and t_expr.func.id in {"callable", "hasattr"}
                    )
                ):
                    total_strong += 1
            elif isinstance(sub, ast.Call):
                unp = ast.unparse(sub.func)
                if unp in ("pytest.raises", "pytest.fail") or unp.startswith("assert_"):
                    total_strong += 1
    if test_fns and not issues and total_strong == 0:
        issues.append("Suite contains only trivial `is not None` / `callable` / `hasattr` checks without behavioral assertions")

    return {"ok": len(issues) == 0, "test_count": len(test_fns), "behavioral_assertion_count": total_strong, "issues": issues}


def audit_test_quality(
    test_file: str | Path,
    *,
    required_symbols: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Read a test file from disk and run deterministic AST test quality checks."""
    p = Path(test_file)
    if not p.is_file():
        return {"ok": False, "test_count": 0, "issues": [f"Test file does not exist: {p}"]}
    return audit_test_quality_source(
        p.read_text(encoding="utf-8", errors="replace"),
        filename=str(p),
        required_symbols=required_symbols,
    )


class TestRunRefused(RuntimeError):
    """The profile, the mission or missing isolation stopped the run: it is evidence of nothing."""

    __test__ = False  # not a test class, whatever its name


def _run_pytest_isolated(ws: Path, targets: Sequence[str], *, use_os_sandbox: bool = True) -> tuple[int, str]:
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", *[str(t) for t in targets]]
    env = _isolated_verifier_env(ws, sys.executable)
    guarded = governed_verification(argv, ws, use_os_sandbox=use_os_sandbox, timeout_s=45, env=env)
    if guarded is not None:
        rc, out, err, meta = guarded
        if meta.get("sandbox_mode") == "blocked":
            raise TestRunRefused(err)
        return rc, ((out or "") + (err or "")).strip()
    if use_os_sandbox:
        rc, out, err, _meta = run_in_os_sandbox(
            argv, ws, shell=False, timeout_s=45, env=env, allow_network=False, require_os_sandbox=False
        )
        return rc, ((out or "") + (err or "")).strip()
    proc = subprocess.run(argv, cwd=str(ws), env=env, capture_output=True, text=True, timeout=45, check=False)
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or "")).strip()


def verify_regression_test_discriminates(
    workspace: str | Path,
    test_rel_path: str,
    baseline_files: dict[str, str],
    *,
    use_os_sandbox: bool = True,
    created_files: Sequence[str] = (),
) -> dict[str, Any]:
    """Verify `test_rel_path` FAILS against pre-repair `baseline_files` and PASSES on `workspace`.

    `created_files` are files the repair added; they are removed from the pre-repair copy.
    `failed_for_reason` is True when the pre-repair run collected the test and a test failed
    (pytest exit 1), rather than failing to import or collect it (exit 2, 4 or 5).
    """
    ws = Path(workspace).resolve()
    test_fp = (ws / test_rel_path).resolve()
    if not test_fp.is_relative_to(ws) or not test_fp.is_file():
        return {"discriminates": False, "reason": f"missing test file: {test_rel_path}"}

    try:
        return _discriminates(ws, test_rel_path, baseline_files, use_os_sandbox=use_os_sandbox, created_files=created_files)
    except TestRunRefused as exc:
        return {"discriminates": False, "failed_for_reason": False, "reason": f"test run refused: {exc}"}


def _discriminates(
    ws: Path, test_rel_path: str, baseline_files: dict[str, str], *, use_os_sandbox: bool, created_files: Sequence[str]
) -> dict[str, Any]:
    rc_repaired, out_repaired = _run_pytest_isolated(ws, [test_rel_path], use_os_sandbox=use_os_sandbox)
    with tempfile.TemporaryDirectory(prefix="horus_discrim_") as tmpdir:
        base_dir = Path(tmpdir) / "baseline"
        copy_workspace(ws, base_dir, ignore=(".git", "__pycache__", ".pytest_cache"))
        for rel, content in baseline_files.items():
            dst = (base_dir / rel).resolve()
            if not dst.is_relative_to(base_dir):
                continue
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_text(content, encoding="utf-8", newline="\n")
        for rel in created_files:
            dst = (base_dir / rel).resolve()
            if dst.is_relative_to(base_dir) and dst.is_file() and rel != test_rel_path:
                dst.unlink()
        rc_baseline, out_baseline = _run_pytest_isolated(base_dir, [test_rel_path], use_os_sandbox=use_os_sandbox)

    return {
        "discriminates": rc_repaired == 0 and rc_baseline != 0,
        "failed_for_reason": rc_baseline == 1,
        "repaired_rc": rc_repaired,
        "baseline_rc": rc_baseline,
        "repaired_excerpt": out_repaired[-400:],
        "baseline_excerpt": out_baseline[-400:],
    }


def run_lightweight_mutation_check(
    workspace: str | Path,
    target_rel_path: str,
    test_targets: Sequence[str],
    *,
    use_os_sandbox: bool = True,
) -> dict[str, Any]:
    """Mutate one comparison or boolean constant in an isolated copy of *target_rel_path* to measure fault sensitivity."""
    ws = Path(workspace).resolve()
    src_fp = (ws / target_rel_path).resolve()
    if not src_fp.is_relative_to(ws) or not src_fp.is_file():
        return {"mutant_tested": False, "killed": False, "reason": f"missing target: {target_rel_path}"}
    try:
        tree = ast.parse(src_fp.read_text(encoding="utf-8"), filename=target_rel_path)
    except SyntaxError as exc:
        return {"mutant_tested": False, "killed": False, "reason": f"syntax error: {exc}"}

    mutated = False
    op_swaps: dict[type[ast.AST], type[ast.AST]] = {
        ast.Eq: ast.NotEq,
        ast.NotEq: ast.Eq,
        ast.Lt: ast.GtE,
        ast.Gt: ast.LtE,
        ast.LtE: ast.Gt,
        ast.GtE: ast.Lt,
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Compare) and node.ops and type(node.ops[0]) in op_swaps:
            node.ops[0] = op_swaps[type(node.ops[0])]()
            mutated = True
            break
    if not mutated:
        for node in ast.walk(tree):
            if isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
                node.value = ast.Constant(value=not node.value.value)
                mutated = True
                break
    if not mutated:
        return {"mutant_tested": False, "killed": False, "reason": "no eligible comparison/bool mutant"}

    mutant_src = ast.unparse(tree) + "\n"
    with tempfile.TemporaryDirectory(prefix="horus_mutant_") as tmpdir:
        m_dir = Path(tmpdir) / "repo"
        copy_workspace(ws, m_dir, ignore=(".git", "__pycache__", ".pytest_cache"))
        (m_dir / target_rel_path).write_text(mutant_src, encoding="utf-8", newline="\n")
        try:
            rc_m, out_m = _run_pytest_isolated(m_dir, test_targets or ["tests"], use_os_sandbox=use_os_sandbox)
        except TestRunRefused as exc:
            return {"mutant_tested": False, "killed": False, "reason": f"test run refused: {exc}"}

    return {
        "mutant_tested": True,
        "killed": rc_m != 0,
        "mutant_rc": rc_m,
        "excerpt": out_m[-400:],
    }


def _generate_ast_mutants(source: str, rel_path: str, *, limit: int = 6) -> list[dict[str, Any]]:
    """Generate deterministic single-point AST mutants across comparison, arithmetic, boolean, and return ops."""
    try:
        base_tree = ast.parse(source, filename=rel_path)
    except SyntaxError:
        return []

    cmp_swaps: dict[type[ast.AST], type[ast.AST]] = {
        ast.Eq: ast.NotEq,
        ast.NotEq: ast.Eq,
        ast.Lt: ast.GtE,
        ast.Gt: ast.LtE,
        ast.LtE: ast.Gt,
        ast.GtE: ast.Lt,
        ast.In: ast.NotIn,
        ast.NotIn: ast.In,
    }
    bin_swaps: dict[type[ast.AST], type[ast.AST]] = {
        ast.Add: ast.Sub,
        ast.Sub: ast.Add,
        ast.Mult: ast.FloorDiv,
        ast.FloorDiv: ast.Add,
        ast.Mod: ast.Add,
    }
    bool_swaps: dict[type[ast.AST], type[ast.AST]] = {
        ast.And: ast.Or,
        ast.Or: ast.And,
    }

    candidates: list[tuple[str, int, Any]] = []
    nodes_base = list(ast.walk(base_tree))
    for idx, node in enumerate(nodes_base):
        ln = getattr(node, "lineno", 0)
        if isinstance(node, ast.Compare) and node.ops and type(node.ops[0]) in cmp_swaps:
            candidates.append(("cmp_swap", ln, idx))
        elif isinstance(node, ast.BinOp) and type(node.op) in bin_swaps:
            candidates.append(("arith_swap", ln, idx))
        elif isinstance(node, ast.BoolOp) and type(node.op) in bool_swaps:
            candidates.append(("bool_op_swap", ln, idx))
        elif isinstance(node, ast.Return) and isinstance(node.value, ast.Constant) and isinstance(node.value.value, bool):
            candidates.append(("return_bool_flip", ln, idx))
        elif isinstance(node, ast.Return) and node.value is not None and not isinstance(node.value, ast.Constant):
            candidates.append(("return_nullify", ln, idx))

    mutants: list[dict[str, Any]] = []
    seen_srcs: set[str] = set()
    for kind, ln, target_idx in candidates:
        if len(mutants) >= limit:
            break
        clone = ast.parse(source, filename=rel_path)
        clone_nodes = list(ast.walk(clone))
        if target_idx >= len(clone_nodes):
            continue
        target = clone_nodes[target_idx]
        if kind == "cmp_swap" and isinstance(target, ast.Compare) and target.ops:
            target.ops[0] = cmp_swaps[type(target.ops[0])]()
        elif kind == "arith_swap" and isinstance(target, ast.BinOp):
            target.op = bin_swaps[type(target.op)]()
        elif kind == "bool_op_swap" and isinstance(target, ast.BoolOp):
            target.op = bool_swaps[type(target.op)]()
        elif kind == "return_bool_flip" and isinstance(target, ast.Return) and isinstance(target.value, ast.Constant):
            target.value = ast.Constant(value=not bool(target.value.value))
        elif kind == "return_nullify" and isinstance(target, ast.Return):
            target.value = ast.Constant(value=None)
        else:
            continue
        m_src = ast.unparse(clone) + "\n"
        if m_src not in seen_srcs:
            seen_srcs.add(m_src)
            mutants.append({"kind": kind, "path": rel_path, "line": ln, "source": m_src})
    return mutants


def run_mutation_suite(
    workspace: str | Path,
    target_rel_paths: Sequence[str],
    test_targets: Sequence[str] = ("tests",),
    *,
    max_mutants: int = 6,
    use_os_sandbox: bool = True,
) -> dict[str, Any]:
    """Execute multi-operator AST mutation testing in isolated sandbox copies to measure behavioral sensitivity."""
    ws = Path(workspace).expanduser().resolve()
    all_mutants: list[dict[str, Any]] = []
    per_file = max(1, max_mutants // max(1, len(target_rel_paths)))
    for rel in target_rel_paths:
        fp = (ws / rel).resolve()
        if not fp.is_relative_to(ws) or not fp.is_file() or not rel.endswith(".py"):
            continue
        all_mutants.extend(
            _generate_ast_mutants(
                fp.read_text(encoding="utf-8", errors="replace"),
                rel,
                limit=max(2, per_file),
            )
        )
    selected = all_mutants[: max(1, int(max_mutants))]
    if not selected:
        return {
            "mutants_tested": 0,
            "mutants_killed": 0,
            "mutation_score": 1.0,
            "surviving_mutants": [],
        }

    killed = 0
    surviving: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="horus_mut_suite_") as tmpdir:
        m_dir = Path(tmpdir) / "repo"
        copy_workspace(ws, m_dir, ignore=(".git", "__pycache__", ".pytest_cache"))
        originals = {m["path"]: (m_dir / m["path"]).read_text(encoding="utf-8") for m in selected}
        for mut in selected:
            rel_p = mut["path"]
            (m_dir / rel_p).write_text(mut["source"], encoding="utf-8", newline="\n")
            try:
                rc_m, _ = _run_pytest_isolated(m_dir, list(test_targets) or ["tests"], use_os_sandbox=use_os_sandbox)
            except TestRunRefused as exc:
                return {
                    "mutants_tested": 0,
                    "mutants_killed": 0,
                    "mutation_score": 0.0,
                    "surviving_mutants": [],
                    "reason": f"test run refused: {exc}",
                }
            finally:
                (m_dir / rel_p).write_text(originals[rel_p], encoding="utf-8", newline="\n")
            if rc_m != 0:
                killed += 1
            else:
                surviving.append({"kind": mut["kind"], "path": rel_p, "line": mut["line"]})

    tested = len(selected)
    return {
        "mutants_tested": tested,
        "mutants_killed": killed,
        "mutation_score": round(killed / float(tested), 4) if tested else 1.0,
        "surviving_mutants": surviving,
    }


def run_property_and_invariant_checks(
    workspace: str | Path,
    *,
    module_imports: Sequence[str],
    invariant_checks: Sequence[str],
    seed: int = 20261215,
    samples: int = 24,
    use_os_sandbox: bool = True,
) -> dict[str, Any]:
    """Execute deterministic stdlib seeded property-based & invariant checks inside an isolated sandbox."""
    ws = Path(workspace).expanduser().resolve()
    if not invariant_checks:
        return {"passed": True, "samples_executed": 0, "failures": []}

    imp_block = "\n".join(_normalize_imports(module_imports))
    body_lines = [
        "import copy, random",
        imp_block,
        "",
        f"def test_horus_generated_properties_and_invariants():",
        f"    rng = random.Random({int(seed)})",
        f"    for sample_idx in range({max(1, int(samples))}):",
        "        n_pos = rng.randint(1, 50)",
        "        n_any = rng.randint(-50, 50)",
        "        s_tok = f'k_{rng.randint(0, 20)}'",
        "        sample_dict = {f'k{i}': rng.randint(0, 10) for i in range(rng.randint(0, 5))}",
        "        snap_dict = copy.deepcopy(sample_dict)",
    ]
    for expr in invariant_checks:
        clean = str(expr).strip()
        if clean:
            stmt = clean if clean.startswith("assert ") else f"assert {clean}"
            body_lines.append(f"        {stmt}")
    prop_src = "\n".join(body_lines) + "\n"
    ast.parse(prop_src)

    with tempfile.TemporaryDirectory(prefix="horus_prop_inv_") as tmpdir:
        p_dir = Path(tmpdir) / "repo"
        copy_workspace(ws, p_dir, ignore=(".git", "__pycache__", ".pytest_cache"))
        prop_rel = "tests/_test_horus_ephemeral_invariants.py"
        prop_fp = p_dir / prop_rel
        prop_fp.parent.mkdir(parents=True, exist_ok=True)
        prop_fp.write_text(prop_src, encoding="utf-8", newline="\n")
        try:
            rc, out = _run_pytest_isolated(p_dir, [prop_rel], use_os_sandbox=use_os_sandbox)
        except TestRunRefused as exc:
            return {
                "passed": False,
                "returncode": None,
                "samples_executed": 0,
                "output_excerpt": f"test run refused: {exc}"[-600:],
            }

    return {
        "passed": rc == 0,
        "returncode": rc,
        "samples_executed": max(1, int(samples)) if rc == 0 else 0,
        "output_excerpt": out[-600:] if rc != 0 else "",
    }


def register_test_engineering_tools(toolbox: Toolbox) -> None:
    """Register structured regression-test synthesis tool onto `toolbox`."""

    def _gen_tests(args: dict[str, Any]) -> str:
        rel = str(args.get("path") or "").strip()
        mod_imp = args.get("module_import")
        cases = args.get("cases")
        if not rel or not mod_imp or not isinstance(cases, list):
            raise ToolError_("generate_regression_tests requires 'path', 'module_import', and 'cases' list")
        p = toolbox._resolve(rel, allow_nonexistent=True)
        rel_disp = p.relative_to(toolbox.root).as_posix()
        src = generate_regression_tests_source(mod_imp, cases)
        audit = audit_test_quality_source(src, filename=rel_disp)
        if not audit["ok"]:
            raise ToolError_(f"Generated tests failed quality audit: {audit['issues']}")
        toolbox.write_file(rel, src)
        return json.dumps(
            {"path": rel_disp, "test_count": audit["test_count"], "chars": len(src), "quality_ok": True},
            sort_keys=True,
        )

    toolbox._register_governed_tool(
        {
            "type": "function",
            "function": {
                "name": "generate_regression_tests",
                "description": (
                    "Compile structured test case specs ({name, call, expected|raises, params, arg_names}) "
                    "directly into a syntax-verified, assertion-backed pytest file."
                ),
                "parameters": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "e.g. tests/test_module_regression.py"},
                        "module_import": {"type": "string", "description": "e.g. 'from calc import net_total'"},
                        "cases": {
                            "type": "array",
                            "items": {"type": "object"},
                            "description": "List of {name, call, expected|expected_expr|raises|assertions}",
                        },
                    },
                    "required": ["path", "module_import", "cases"],
                },
            },
        },
        _gen_tests,
    )
