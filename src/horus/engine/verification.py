# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Deterministic verification planning for the engine loop.

Why this exists (S11 ACT-02): in all 15 engine runs of the ACT-04 experiment the loop ordered
``python3 -m pytest tests -q`` in repositories that have no ``tests/`` directory. The command
could only ever return ``exit=4 ... file or directory not found``, so the model received no
information about its code, was told to repeat the command, and finished unverified.

Everything here is pure apart from reading files under the workspace root. Nothing in this
module grants authority: ``self_check_passed`` means the model's own assertions ran cleanly.
It is weaker than ``tests_passed`` and is never equivalent to independent verification.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from horus.repository import RepositoryFile, TraversalResult
from .repomap import scan_repo_files

TESTS_PASSED = "tests_passed"
TESTS_FAILED = "tests_failed"
NO_TESTS = "no_tests"
SELF_CHECK_PASSED = "self_check_passed"
SELF_CHECK_FAILED = "self_check_failed"
UNVERIFIED = "unverified"
OTHER = "other"

PASSING_STATES = frozenset({TESTS_PASSED, SELF_CHECK_PASSED})
FAILING_STATES = frozenset({TESTS_FAILED, SELF_CHECK_FAILED})

_JS_SUFFIXES = (".js", ".mjs", ".cjs", ".ts", ".mts")
_PY_TEST_RE = re.compile(r"^(test_.*|.*_test)\.py$")
_JS_TEST_RE = re.compile(r"^.*\.(test|spec)\.(js|mjs|cjs|ts|mts)$")
_TEST_CMD_RE = re.compile(r"\bpytest\b|\bunittest\b|\bnode\s+--test\b|\b(npm|pnpm|yarn)\s+(run\s+)?test\b")
_INTERPRETER_RE = re.compile(r"(^|[\s;&|/])(python3?|node)(\s|$)")
_SCRIPT_TOKEN_RE = re.compile(r"[\w./-]+\.(?:py|js|mjs|cjs|ts|mts)\b")
_ASSERTION_RE = re.compile(r"\bassert\b|\braise\s+\w*(Error|Exit)|\bthrow\s+new\b|\bsys\.exit\(")
_FAILED_COUNT_RE = re.compile(r"\b[1-9]\d*\s+(failed|errors?)\b|^# fail [1-9]|FAILED \(", re.MULTILINE)


@dataclass(frozen=True)
class VerificationPlan:
    """How this repository can be verified right now."""

    has_tests: bool
    command: str = ""

    def describe(self) -> str:
        return f"`{self.command}`" if self.has_tests else "a check script of your own"


def plan_verification(root: Path, *, scan: TraversalResult | None = None) -> VerificationPlan:
    """Find the repository's own test command, or report that there is none."""
    root = Path(root).resolve()
    result = scan or scan_repo_files(root)
    js_tests = False
    py_elsewhere = False
    for file in result.files:
        path = file.path
        parts = Path(file.relative_path).parts
        if _PY_TEST_RE.match(path.name):
            if parts[0] == "tests" and len(parts) > 1:
                return VerificationPlan(True, "python3 -m pytest tests -q")
            py_elsewhere = True
        elif _JS_TEST_RE.match(path.name):
            js_tests = True
    if py_elsewhere:
        return VerificationPlan(True, "python3 -m pytest -q")
    if js_tests:
        return VerificationPlan(True, "node --test")
    return VerificationPlan(False)


def is_test_command(command: str) -> bool:
    return bool(_TEST_CMD_RE.search(command or ""))


def _exit_code(output: str) -> int | None:
    m = re.match(r"exit=(-?\d+)", output or "")
    return int(m.group(1)) if m else None


def _referenced_script_text(command: str, root: Path) -> str:
    """Text of repo scripts named on the command line, so `python3 check.py` can be judged."""
    root = Path(root).resolve()
    chunks: list[str] = []
    for token in _SCRIPT_TOKEN_RE.findall(command or "")[:5]:
        try:
            path = (root / token).resolve()
            if path.is_relative_to(root) and path.is_file():
                chunks.append(path.read_text(encoding="utf-8", errors="replace")[:20000])
        except OSError:
            continue
    return "\n".join(chunks)


def classify_run(command: str, output: str, root: Path, edited_files: Iterable[str] = ()) -> str:
    """Classify one run_command result as evidence about the workspace."""
    rc = _exit_code(output)
    if rc is None:
        return OTHER
    if is_test_command(command):
        low = output.lower()
        if rc == 5 or "no tests ran" in low or "collected 0 items" in low or re.search(r"^# tests 0$", output, re.M):
            return NO_TESTS
        # A piped test run (`pytest | tail`) reports the exit status of `tail`.
        if rc != 0 or _FAILED_COUNT_RE.search(output):
            return TESTS_FAILED
        return TESTS_PASSED
    if not _INTERPRETER_RE.search(command or ""):
        return OTHER
    evidence = command + "\n" + _referenced_script_text(command, root)
    stems = {Path(f).stem for f in edited_files}
    if not any(re.search(rf"\b{re.escape(stem)}\b", evidence) for stem in stems):
        return OTHER
    if rc != 0:
        return SELF_CHECK_FAILED
    return SELF_CHECK_PASSED if _ASSERTION_RE.search(evidence) else OTHER


# --- structured behaviour check ------------------------------------------------------------

MAX_CHECK_CASES = 8
CHECK_TIMEOUT_S = 30
_REPORT_PREFIX = "HORUS_CHECK_REPORT "

CHECK_TOOL_SCHEMA = {
    "type": "function",
    "function": {
        "name": "check_behavior",
        "description": (
            "Run example cases against your code and report every case separately. Each case has an "
            "`expression` that calls your code and either `expected` (the value it must equal) or "
            "`raises` (the error it must raise). Send 3 to 8 short cases, no duplicates."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "path": {"type": "string", "description": "repo-relative source file under test"},
                "cases": {
                    "type": "array",
                    "maxItems": MAX_CHECK_CASES,
                    "items": {
                        "type": "object",
                        "properties": {
                            "expression": {"type": "string", "description": "e.g. add(1, 2)"},
                            "expected": {"type": "string", "description": "source text of the value, e.g. 3 or [1, 2] or 'abc'"},
                            "raises": {"type": "string", "description": "error class name, e.g. ValueError"},
                        },
                        "required": ["expression"],
                    },
                },
            },
            "required": ["path", "cases"],
        },
    },
}

_ERROR_NAME_RE = re.compile(r"^[A-Za-z_][\w.]*$")

_PY_RUNNER = """
import importlib, json, sys
sys.path[:0] = ["src", "."]
_m = importlib.import_module(MODULE)
globals().update({k: v for k, v in vars(_m).items() if not k.startswith("__")})
_report = []
def _case(n, text, call, expected, raw, raises):
    if raises:
        value, want = None, f"to raise {raises}"
    else:
        try:
            value = expected()
        except Exception:  # an unquoted string such as a3b2c1 is not a Python value
            value = raw
        want = repr(value)
    try:
        got = call()
        ok, seen = not raises and (got == value or (isinstance(got, str) and got == raw)), f"returned {got!r}"
    except (Exception, SystemExit) as exc:
        ok = bool(raises) and raises in [c.__name__ for c in type(exc).__mro__]
        seen = f"raised {type(exc).__name__}: {exc}"
    _report.append({"case": n, "passed": bool(ok), "expression": text[:300], "observed": seen[:300], "expected": want[:300]})
"""

_JS_RUNNER = """
import {isDeepStrictEqual, inspect} from 'node:util';
const _report = [];
async function _case(n, text, call, expected, raw, raises) {
  let ok = false, seen = '', value, want = `to throw ${raises}`;
  if (!raises) {
    try { value = expected(); } catch { value = raw; }
    want = inspect(value);
  }
  try {
    const got = await call();
    ok = !raises && (isDeepStrictEqual(got, value) || got === raw); seen = `returned ${inspect(got)}`;
  } catch (e) {
    const names = []; for (let p = e; p; p = Object.getPrototypeOf(p)) if (p.constructor) names.push(p.constructor.name);
    ok = Boolean(raises) && names.includes(raises); seen = `threw ${e?.name}: ${e?.message}`;
  }
  _report.push({case: n, passed: ok, expression: text.slice(0, 300), observed: seen.slice(0, 300), expected: want.slice(0, 300)});
}
"""


def build_check_command(path: str, cases: object, source: str) -> str:
    """Turn structured cases into one sandboxed shell command. Raises ValueError on bad input.

    This process only parses the cases; it never evaluates them. Expressions are placed in the
    script as lambdas, so each runs and reports on its own and a `raises` case can never pass
    silently. The script goes to the interpreter on stdin and ends with one JSON report line.
    """
    if not isinstance(cases, list) or not cases:
        raise ValueError("`cases` must be a non-empty list of {expression, expected | raises}")
    if len(cases) > 3 * MAX_CHECK_CASES:
        raise ValueError(f"too many cases ({len(cases)}); send at most {MAX_CHECK_CASES}")
    is_python = path.endswith(".py")
    if not is_python and not path.endswith(_JS_SUFFIXES):
        raise ValueError("check_behavior supports Python and JavaScript/TypeScript files")
    lines: list[str] = []
    for n, case in enumerate(cases, 1):
        if not isinstance(case, dict) or not str(case.get("expression") or "").strip():
            raise ValueError(f"case {n} needs an `expression`")
        expression = str(case["expression"]).strip().rstrip(";")
        raises = str(case.get("raises") or "").strip()
        if not raises and "expected" not in case:
            raise ValueError(f"case {n} needs `expected` or `raises`")
        if raises and not _ERROR_NAME_RE.match(raises):
            raise ValueError(f"case {n}: `raises` must be an error class name, got {raises!r}")
        raises = raises.rsplit(".", 1)[-1]
        value = case.get("expected")
        expected = value.strip() if isinstance(value, str) else (repr(value) if is_python else json.dumps(value))
        raw = expected
        if raises:
            expected = "None" if is_python else "null"
        if is_python:
            try:
                ast.parse(f"({expression}\n)", mode="eval")
            except SyntaxError as exc:
                raise ValueError(f"case {n}: `expression` is not a Python expression: {expression[:120]!r} ({exc.msg})") from exc
            try:
                ast.parse(f"({expected}\n)", mode="eval")
            except SyntaxError:
                expected = repr(raw)  # plain text, e.g. hello world
            lines.append(f"_case({n}, {expression!r}, lambda: ({expression}\n), lambda: ({expected}\n), {raw!r}, {raises or None!r})")
        else:
            lines.append(f"await _case({n}, {json.dumps(expression)}, () => ({expression}\n), () => ({expected}\n), {json.dumps(raw)}, {json.dumps(raises)});")
    if is_python:
        module = re.sub(r"^src\.", "", path[:-3].replace("/", "."))
        script = f"MODULE = {module!r}\n{_PY_RUNNER}" + "\n".join(lines) + f"\nprint({chr(10) + _REPORT_PREFIX!r} + json.dumps(_report), flush=True)\n"
        return f"python3 - <<'HORUS_CHECK'\n{script}HORUS_CHECK"
    names = re.findall(r"^export\s+(?:async\s+)?(?:function\*?|const|let|class|enum)\s+([A-Za-z_$][\w$]*)", source, re.M)
    if not names:
        raise ValueError(f"{path} has no named exports to check")
    script = f"import {{{', '.join(dict.fromkeys(names))}}} from './{path}';\n{_JS_RUNNER}" + "\n".join(lines) + f"\nconsole.log({json.dumps(chr(10) + _REPORT_PREFIX)} + JSON.stringify(_report));\n"
    return f"node --input-type=module - <<'HORUS_CHECK'\n{script}HORUS_CHECK"


def read_check_report(rc: int, output: str, expected_cases: int) -> tuple[str, list[dict[str, object]]]:
    """Turn raw check output into text for the model plus structured per-case results.

    Passing needs a report covering every case. Exit status alone is not enough: code under
    test that ends the process early would otherwise look like a clean run.
    """
    printed, marker, tail = output.rpartition("\n" + _REPORT_PREFIX)
    if not marker and output.startswith(_REPORT_PREFIX):
        printed, marker, tail = "", _REPORT_PREFIX, output[len(_REPORT_PREFIX):]
    cases: list[dict[str, object]] = []
    if marker:
        line, _, stderr = tail.partition("\n")
        try:
            cases = json.loads(line)
        except json.JSONDecodeError:
            cases = []
        printed = (printed + "\n" + stderr).strip()
    if len(cases) != expected_cases:
        why = "" if rc else "The code under test ended the process before every case had run.\n"
        return f"exit={rc or 1}\n{why}{output[-3000:]}", []
    lines = [
        f"{'PASS' if c['passed'] else 'FAIL'} {c['case']}. {c['expression']} {c['observed']}"
        + ("" if c["passed"] else f", expected {c['expected']}")
        for c in cases
    ]
    if printed:
        lines.append("[printed by the code under test]\n" + printed[-600:])
    return f"exit={0 if all(c['passed'] for c in cases) else 1}\n" + "\n".join(lines), cases


_REJECT_RE = re.compile(r"\b(?:reject|refuse)(?:s|d|ed|ing)?\b", re.I)
_RAISE_RE = re.compile(r"\b(?:rais|throw)(?:e|es|ed|s|n|ing)?\b", re.I)
_BAD_INPUT_RE = re.compile(r"\b(?:invalid|malformed|illegal|unknown|missing|empty|negative|non-\w+|inputs?|arguments?)\b", re.I)
_ERROR_WORD_RE = re.compile(r"(?:\berrors?\b|\bexceptions?\b|\b[A-Z][A-Za-z]*(?:Error|Exception)\b)")
_NEGATED_RE = re.compile(r"(?:\b(?:not|never|without|cannot|instead of)|n't)\s+(?:\w+\s+)?$", re.I)


def requires_rejection(objective: str) -> bool:
    """True when a sentence of the objective says some input must be rejected with an error."""
    for sentence in re.split(r"(?<=[.;!?])\s+|\n", objective or ""):
        for verb, context in ((_REJECT_RE, _BAD_INPUT_RE), (_RAISE_RE, _ERROR_WORD_RE)):
            m = verb.search(sentence)
            if m and context.search(sentence) and not _NEGATED_RE.search(sentence[: m.start()]):
                return True
    return False


MISSING_REJECTION_CASE = (
    "the objective says some input must be rejected, but no check has a `raises` case for it. "
    "Add at least one case with `raises` set to the error class"
)


def error_names(text: str) -> list[str]:
    """Error class names mentioned in `text`, in order, without duplicates."""
    return list(dict.fromkeys(re.findall(r"\b[A-Z][A-Za-z]*(?:Error|Exception)\b", text or "")))


def errors_in_script(command: str, root: Path) -> list[str]:
    """Error class names used by a check run through run_command, including a script it names."""
    return error_names(command + "\n" + _referenced_script_text(command, root))


def unchecked_errors(objective: str, checked: Iterable[str]) -> list[str]:
    """Error types the objective requires that no check has exercised yet."""
    seen = set(checked)
    return [name for name in error_names(objective) if name not in seen]


def can_self_check(edited_files: Iterable[str]) -> bool:
    """True when python3 or node can execute at least one edited file."""
    return any(f.endswith((".py", *_JS_SUFFIXES)) for f in edited_files)


def self_check_instruction(edited_files: Iterable[str] = ()) -> str:
    """Tell the model how to obtain evidence when the repository has no tests."""
    files = sorted(f for f in edited_files if f.endswith((".py", *_JS_SUFFIXES)))
    target = next((f for f in files if f.endswith(".py")), files[0] if files else "the file you changed")
    return (
        "This repository has no test suite, so nothing has checked your code yet. Call check_behavior on "
        f"{target} with 3 to {MAX_CHECK_CASES} short cases: the examples in the objective, its rules, and a "
        "`raises` case for input it says must be rejected. Only expect values the objective states or that "
        "you can work out from it."
    )


# --- incomplete-work detection -------------------------------------------------------------


def _is_stub_body(node: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]
    if not body:
        return True
    if len(body) != 1:
        return False
    stmt = body[0]
    if isinstance(stmt, ast.Pass):
        return True
    if isinstance(stmt, ast.Expr) and isinstance(stmt.value, ast.Constant) and stmt.value.value is Ellipsis:
        return True
    if isinstance(stmt, ast.Raise) and stmt.exc is not None:
        target = stmt.exc.func if isinstance(stmt.exc, ast.Call) else stmt.exc
        return isinstance(target, ast.Name) and target.id == "NotImplementedError"
    return False


def python_stubs(source: str) -> set[str]:
    """Names of functions whose body is only a placeholder. Abstract/overload stubs are exempt."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and _is_stub_body(node):
            decorators = " ".join(ast.dump(d) for d in node.decorator_list)
            if "abstractmethod" not in decorators and "overload" not in decorators:
                out.add(node.name)
    return out


def _named_in_objective(name: str, objective: str) -> bool:
    esc = re.escape(name)
    return bool(re.search(rf"`[^`\n]*\b{esc}\b[^`\n]*`|\b{esc}\s*\(", objective))


def files_named_in_objective(
    root: Path,
    objective: str,
    *,
    scan: TraversalResult | None = None,
) -> list[str]:
    """Existing source files the objective refers to by path or file name."""
    root = Path(root).resolve()
    result = scan or scan_repo_files(root)
    out: list[str] = []
    for file in result.files:
        path = file.path
        rel = file.relative_path
        if path.suffix in (".py", *_JS_SUFFIXES, ".kt") and re.search(rf"(?<![\w.-]){re.escape(path.name)}\b", objective):
            out.append(rel)
    return out


def incomplete_work(
    root: Path,
    objective: str,
    edited_files: Iterable[str],
    baseline_stubs: dict[str, set[str]],
    *,
    scan: TraversalResult | None = None,
) -> list[str]:
    """Reasons the workspace cannot be finished; truncated reads are never proof of completion."""
    root = Path(root).resolve()
    result = scan or scan_repo_files(root)
    problems: list[str] = []
    named = files_named_in_objective(root, objective, scan=result)
    for rel in sorted(set(edited_files) | set(named)):
        path = root / rel
        if not path.is_file():
            continue
        file = RepositoryFile(rel, path, path.stat().st_size)
        raw = result.read_bytes(file)
        if raw is None or len(raw) != file.size:
            problems.append(f"{rel} could not be read completely; completion is unverified")
            continue
        text = raw.decode("utf-8", errors="replace")
        if path.suffix == ".py":
            try:
                ast.parse(text, filename=rel)
            except SyntaxError as exc:
                problems.append(f"{rel} does not parse (line {exc.lineno}: {exc.msg})")
                continue
            for name in sorted(python_stubs(text)):
                if _named_in_objective(name, objective) or (
                    rel in baseline_stubs and name not in baseline_stubs[rel]
                ):
                    problems.append(f"`{name}` in {rel} is still a placeholder")
        elif path.suffix in (*_JS_SUFFIXES, ".kt"):
            if re.search(r"throw new Error\(\s*['\"`]not implemented|\bTODO\(", text, re.I):
                problems.append(f"{rel} still contains a not-implemented placeholder")
    return problems
