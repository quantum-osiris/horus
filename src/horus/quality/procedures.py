# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Deterministic S9 engineering procedures: indexing, test mapping, baseline repro, validation & rollback."""

from __future__ import annotations

import ast
import hashlib
import re
import subprocess
import sys
import time
import warnings
from collections.abc import Collection
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from horus.repository import Coverage, DEFAULT_SKIP_DIRS, TraversalLimits, TraversalResult, walk_repository
from horus.quality.test_engineer import audit_test_quality
from horus.quality.verifier import (
    _SECRET_PATTERNS,
    _is_path_permitted,
    _normalize_rel_posix,
)
from horus.sandbox_os import host_test_env, run_in_os_sandbox
from horus.security import is_forbidden_secret_name
from horus.workspace_scan import ScanError, ScanLimit, WorkspaceScan

_REQ_LINE_RE = re.compile(r"^\s*(?:[-*]|\d+[.)]|R\d+[:.)])\s+(.+?)\s*$")


class WorkspaceSnapshotError(RuntimeError):
    """A rollback snapshot is incomplete and must not be used as a baseline."""


def _bounded_precheck(
    ws: Path, *, project: bool = True, python_bytes: bool = False, skip_dirs: Collection[str] = (),
) -> tuple[list[tuple[str, Path]], ScanError | None]:
    """Enumerate with the shared W3 scanner before the coverage walker runs.

    The scanner enforces entry, file, directory, depth and byte budgets and stops
    reading a directory at the first excess entry. Return what it listed and the
    limit it hit, if any. With ``python_bytes`` charge indexed Python sources
    against the byte budget before anything is read.
    """
    scan = WorkspaceScan(ws)
    found: list[tuple[str, Path]] = []
    try:
        for path in scan.files(skip_dirs=skip_dirs, project=project):
            found.append((path.relative_to(ws).as_posix(), path))
        if python_bytes:
            budget = scan.remaining
            for _rel, path in found:
                size = scan.info[path].st_size
                if path.suffix == ".py" and size <= _INDEX_MAX_PY_BYTES:
                    budget -= size
                    if budget < 0:
                        raise ScanLimit("workspace byte budget exceeded")
    except ScanError as exc:
        return found, exc
    return found, None


def _snapshot_workspace_bytes(
    workspace: Path,
    *,
    limits: TraversalLimits | None = None,
) -> dict[str, bytes]:
    """Capture a complete bounded snapshot or fail closed; never return a partial baseline."""
    ws = Path(workspace).expanduser().resolve()
    _listed, limit = _bounded_precheck(ws, project=False, skip_dirs=DEFAULT_SKIP_DIRS)
    if limit is not None:
        raise limit
    result = walk_repository(ws, limits=limits or TraversalLimits())
    snap: dict[str, bytes] = {}
    expected = 0
    for file in result.files:
        rel = _normalize_rel_posix(file.relative_path)
        if not rel or Path(rel).name.startswith(".horus_"):
            continue
        expected += 1
        content = result.read_bytes(file)
        if content is None or len(content) != file.size:
            result.coverage.mark("snapshot_read")
            break
        snap[rel] = content
    if result.coverage.truncated or len(snap) != expected:
        raise WorkspaceSnapshotError(
            "workspace snapshot is incomplete; rollback is refused: " + result.notice()
        )
    return snap


def _snapshot_hashes(byte_map: dict[str, bytes]) -> dict[str, str]:
    return {k: hashlib.sha256(v).hexdigest() for k, v in byte_map.items()}


# Never project source: package caches, tool caches and key stores. The shared
# walker also treats any folder holding `pyvenv.cfg` as a virtualenv.
INDEX_MAX_FILES = 20_000
INDEX_MAX_PYTHON_FILES = 4_000
_INDEX_MAX_PY_BYTES = 1_000_000


def _python_outline(fpath: Path, rel: str, *, source: str | None = None) -> dict[str, Any]:
    """Top-level functions, classes and imports of one Python file."""
    try:
        if source is None:
            if fpath.stat().st_size > _INDEX_MAX_PY_BYTES:
                return {"functions": [], "classes": [], "imports": [], "too_large": True}
            source = fpath.read_text(encoding="utf-8", errors="replace")
        with warnings.catch_warnings():
            # Python warns about odd escapes in the files it parses; in a console that is noise.
            warnings.simplefilter("ignore")
            tree = ast.parse(source, filename=rel)
    except (OSError, SyntaxError, ValueError, RecursionError):
        return {"functions": [], "classes": [], "imports": [], "syntax_error": True}
    funcs: list[str] = []
    classes: list[str] = []
    imports: list[str] = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            funcs.append(node.name)
        elif isinstance(node, ast.ClassDef):
            classes.append(node.name)
        elif isinstance(node, ast.Import):
            imports.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.append(node.module)
    return {"functions": funcs, "classes": classes, "imports": sorted(set(imports)), "lines": len(source.splitlines())}


def not_a_project(workspace: str | Path) -> str:
    """Why `workspace` is too broad to index, or "" when it is a folder that can be.

    The home folder holds every project plus caches, SDKs and keys: indexing it is slow and
    reads far more than any request needs.
    """
    ws = Path(workspace).expanduser().resolve()
    if ws == Path.home().resolve():
        return f"{ws} is your home folder, not a project. Run it from the project's folder."
    if ws == Path(ws.anchor):
        return f"{ws} is the top of the filesystem, not a project."
    return ""


def list_project_files(
    workspace: str | Path,
    *,
    max_files: int = INDEX_MAX_FILES,
    limits: TraversalLimits | None = None,
    scan: TraversalResult | None = None,
) -> tuple[list[tuple[str, Path]], bool]:
    """Return bounded project files and whether coverage was cut off."""
    ws = Path(workspace).expanduser().resolve()
    if scan is None:
        listed, limit = _bounded_precheck(ws)
        if limit is not None:
            return [(rel, p) for rel, p in listed if _normalize_rel_posix(rel) == rel][:max_files], True
    effective = limits or TraversalLimits()
    if limits is None or max_files != INDEX_MAX_FILES:
        effective = effective.with_overrides(max_files=max_files)
    result = scan or walk_repository(ws, limits=effective)
    return [(file.relative_path, file.path) for file in result.files], result.coverage.truncated


def index_repository(
    workspace: str | Path,
    *,
    max_files: int = INDEX_MAX_FILES,
    max_python_files: int = INDEX_MAX_PYTHON_FILES,
    limits: TraversalLimits | None = None,
) -> dict[str, Any]:
    """Index files and Python symbols with explicit resource and coverage accounting."""
    ws = Path(workspace).expanduser().resolve()
    effective = limits or TraversalLimits()
    if limits is None or max_files != INDEX_MAX_FILES:
        effective = effective.with_overrides(max_files=max_files)
    _pre, limit = _bounded_precheck(ws, python_bytes=True)
    if limit is not None:
        # Fail closed without a second, unbounded walk: report no files and partial coverage.
        coverage = Coverage()
        coverage.mark("workspace_scan_limit")
        result = TraversalResult(ws, effective, coverage, time.monotonic, time.monotonic())
    else:
        result = walk_repository(ws, limits=effective)
    listed, _listed_truncated = list_project_files(
        ws, max_files=max_files, limits=effective, scan=result
    )
    files_by_path = {file.relative_path: file for file in result.files}
    files: list[str] = []
    languages: dict[str, int] = {}
    python_symbols: dict[str, dict[str, Any]] = {}

    for rel, fpath in listed:
        file = files_by_path[rel]
        files.append(rel)
        ext = fpath.suffix.lower()
        lang = {
            ".py": "python",
            ".ts": "typescript",
            ".tsx": "typescript",
            ".js": "javascript",
            ".jsx": "javascript",
            ".rs": "rust",
            ".toml": "toml",
            ".json": "json",
            ".md": "markdown",
        }.get(ext, "other")
        languages[lang] = languages.get(lang, 0) + 1
        if ext == ".py":
            if len(python_symbols) >= max_python_files:
                result.coverage.mark("python_files")
                continue
            if file.size > _INDEX_MAX_PY_BYTES:
                python_symbols[rel] = {"functions": [], "classes": [], "imports": [], "too_large": True}
                result.coverage.mark("python_bytes")
                continue
            source = result.read_text(file)
            if source is None:
                python_symbols[rel] = {"functions": [], "classes": [], "imports": [], "read_error": True}
                continue
            python_symbols[rel] = _python_outline(fpath, rel, source=source)

    primary_language = "python" if languages.get("python", 0) > 0 else (
        max((k for k in languages if k in {"typescript", "javascript", "rust"}), key=lambda k: languages[k], default="other")
    )
    coverage = result.as_dict()
    return {
        "workspace": str(ws),
        "file_count": len(files),
        "files": files,
        "languages": languages,
        "primary_language": primary_language,
        "python_symbols": python_symbols,
        "truncated": coverage["truncated"],
        "coverage": coverage,
    }


def discover_dependencies(workspace: str | Path, *, idx: dict[str, Any] | None = None) -> dict[str, Any]:
    """Discover declared dependencies and local Python module import graph.

    Pass `idx` from `index_repository` when you already have it, so the tree is read once.
    """
    ws = Path(workspace).expanduser().resolve()
    idx = idx if idx is not None else index_repository(ws)
    local_modules: set[str] = set()
    for rel in idx["files"]:
        if rel.endswith(".py"):
            mod = rel[:-3]
            if mod.startswith("src/"):
                mod = mod[4:]
            mod = mod.replace("/", ".")
            if mod.endswith(".__init__"):
                mod = mod[:-9]
            if mod:
                local_modules.add(mod)

    local_edges: dict[str, list[str]] = {}
    external_imports: set[str] = set()
    stdlib = set(getattr(sys, "stdlib_module_names", ()))
    for rel, sym in idx["python_symbols"].items():
        edges: list[str] = []
        for imp in sym.get("imports", []):
            top = imp.split(".", 1)[0]
            if any(imp == lm or imp.startswith(lm + ".") or top == lm.split(".", 1)[0] for lm in local_modules):
                edges.append(imp)
            elif top not in stdlib:
                external_imports.add(top)
        if edges:
            local_edges[rel] = sorted(set(edges))

    return {
        "local_modules": sorted(local_modules),
        "local_edges": local_edges,
        "external_imports": sorted(external_imports),
        "has_pyproject": (ws / "pyproject.toml").is_file(),
        "has_package_json": (ws / "package.json").is_file(),
    }


def select_relevant_tests(
    workspace: str | Path,
    target_files: Sequence[str] | None = None,
) -> list[str]:
    """Deterministically select visible pytest files matching target source files."""
    ws = Path(workspace).expanduser().resolve()
    idx = index_repository(ws)
    test_files = [
        f for f in idx["files"]
        if f.endswith(".py") and (f.startswith("tests/") or Path(f).name.startswith("test_"))
    ]
    if not target_files:
        return sorted(test_files)

    target_stems = {Path(t).stem.lower() for t in target_files if t}
    target_mods: set[str] = set()
    for t in target_files:
        norm = _normalize_rel_posix(str(t))
        if norm.endswith(".py"):
            m = norm[:-3]
            if m.startswith("src/"):
                m = m[4:]
            target_mods.add(m.replace("/", "."))

    matched: list[str] = []
    for tf in test_files:
        sym = idx["python_symbols"].get(tf, {})
        imps = set(sym.get("imports", []))
        if any(imp in target_mods or any(imp.startswith(tm + ".") for tm in target_mods) for imp in imps):
            matched.append(tf)
            continue
        tf_stem = Path(tf).stem.lower()
        if any(st and st in tf_stem for st in target_stems):
            matched.append(tf)
    return sorted(set(matched) or set(test_files))


def run_baseline_reproduction(
    workspace: str | Path,
    test_targets: Sequence[str] | None = None,
    *,
    use_os_sandbox: bool = True,
    timeout_s: int = 30,
) -> dict[str, Any]:
    """Run pytest deterministically BEFORE agent execution to capture baseline truth."""
    ws = Path(workspace).expanduser().resolve()
    argv = [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q"]
    targets = [str(t) for t in (test_targets or ()) if (ws / str(t)).exists()]
    if targets:
        argv.extend(targets)
    from horus.verifier import governed_verification

    guarded = governed_verification(argv, ws, use_os_sandbox=use_os_sandbox, timeout_s=timeout_s)
    if guarded is not None:
        rc, out, err, meta = guarded
        sandbox_mode = str(meta["sandbox_mode"])
    elif use_os_sandbox:
        rc, out, err, meta = run_in_os_sandbox(argv, ws, shell=False, timeout_s=timeout_s)
        sandbox_mode = str(meta.get("sandbox_mode") or "bwrap_isolated")
    else:
        proc = subprocess.run(argv, cwd=str(ws), env=host_test_env(), capture_output=True, text=True, timeout=timeout_s, check=False)
        rc, out, err = proc.returncode, proc.stdout or "", proc.stderr or ""
        sandbox_mode = "unsandboxed"
    combined = (out + ("\n" + err if err else "")).strip()
    return {
        "passed": rc == 0,
        "returncode": rc,
        "sandbox_mode": sandbox_mode,
        "output": combined[-4000:],
    }


def extract_requirement_checklist(objective: str) -> list[dict[str, str]]:
    """Deterministically extract mandatory requirements `R1..Rk` from the objective."""
    reqs: list[dict[str, str]] = []
    for line in (objective or "").splitlines():
        m = _REQ_LINE_RE.match(line)
        if m:
            txt = m.group(1).strip()
            if txt:
                reqs.append({"id": f"R{len(reqs) + 1}", "text": txt})
    if not reqs and (objective or "").strip():
        reqs.append({"id": "R1", "text": (objective or "").strip().splitlines()[0]})
    return reqs


# "Add a regression test", "write tests that would have caught this", "add a failing test" ...
_TEST_REQUEST_RE = re.compile(
    r"\bregression[- ]tests?\b"
    r"|\b(?:add|write|create|author|include|provide|supply)\s+(?:(?:a|an|new|one|some|the|unit|pytest|failing|behavioral)\s+)*tests?\b"
    r"|\btests?\s+that\s+(?:would\s+have\s+)?(?:caught|catch|catches|detect|detects|expose|exposes|reproduce|reproduces)\b",
    re.IGNORECASE,
)
# ... unless the request is negated: "do not add tests", "without writing tests", "no new tests".
_TEST_REFUSAL_RE = re.compile(
    r"\b(?:do\s+not|don't|never|without)\s+(?:add|adding|write|writing|create|creating)\b[^.;\n]{0,30}?\btests?\b"
    r"|\bno\s+(?:new\s+)?(?:regression\s+)?tests?\b",
    re.IGNORECASE,
)
_TEST_FILE_RE = re.compile(r"(?<![\w/.-])((?:[\w.-]+/)*(?:test_[\w-]+|[\w-]+_test)\.py)\b")
_IDENT_CAMEL_RE = re.compile(r"\b[A-Z][a-z0-9]+(?:[A-Z][a-z0-9]*)+\b")
_IDENT_SNAKE_RE = re.compile(r"`([A-Za-z_][A-Za-z0-9_]*)`|\b([a-z][a-z0-9]*(?:_[a-z0-9]+)+)\b")
_SLUG_STOPWORDS = frozenset(
    "a an and any are as be been but by can each every for from has have in into is it its must "
    "never no not of on only or should so such than that the their then there these this those to "
    "was were what when where which while who will with would add write create test tests regression "
    "make sure ensure fix repair caught catch being wrong bug bugs issue problem behavior behaviour "
    "properly correctly correct work works again first then also just please".split()
)


def objective_requests_regression_test(objective: str) -> bool:
    """True when the objective asks for a new test, and does not say not to add one."""
    text = objective or ""
    refused = [m.span() for m in _TEST_REFUSAL_RE.finditer(text)]
    return any(
        not any(a <= m.start() < b or a < m.end() <= b for a, b in refused) for m in _TEST_REQUEST_RE.finditer(text)
    )


def requested_regression_tests(
    objective: str, workspace: str | Path, *, original: Any = None
) -> list[str]:
    """Test files a repair must add because the objective asks for a regression test.

    Uses the test file the objective names; otherwise picks a new file in the repository's test
    folder, named after the first code identifier in the objective. Returns [] when no test was asked for.
    `original` (path -> bytes, as the files were when the request first started) makes the name
    stable across a resume: a test file the interrupted run already wrote is the same requirement.
    """
    if not objective_requests_regression_test(objective):
        return []
    ws = Path(workspace).expanduser().resolve()
    named: list[str] = []
    for m in _TEST_FILE_RE.finditer(objective):
        rel = _normalize_rel_posix(m.group(1))
        if rel and not rel.startswith("../") and (ws / rel).resolve().is_relative_to(ws) and rel not in named:
            named.append(rel)
    if named:
        return named
    folder = next((d for d in ("tests", "test") if (ws / d).is_dir()), "tests")
    camel = _IDENT_CAMEL_RE.search(objective)
    snake = _IDENT_SNAKE_RE.search(objective)
    if camel:
        slug = re.sub(r"(?<!^)(?=[A-Z])", "_", camel.group(0)).lower()
    elif snake:
        slug = (snake.group(1) or snake.group(2)).lower()
    else:
        words = [w for w in re.findall(r"[a-z]{4,}", objective.lower()) if w not in _SLUG_STOPWORDS]
        slug = "_".join(words[:2]) or "change"
    slug = re.sub(r"[^a-z0-9_]+", "_", slug).strip("_")[:40] or "change"
    def exists(rel: str) -> bool:
        return rel in original if original is not None else (ws / rel).exists()

    rel = f"{folder}/test_{slug}_regression.py"
    n = 2
    while exists(rel):
        rel = f"{folder}/test_{slug}_regression_{n}.py"
        n += 1
    return [rel]


def find_duplicate_top_level_imports(source: str) -> list[str]:
    """Return any module/symbol names imported redundantly across multiple top-level import lines."""
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    seen: dict[str, int] = {}
    dups: list[str] = []
    for node in tree.body:
        if isinstance(node, ast.Import):
            for alias in node.names:
                key = f"import:{alias.asname or alias.name}"
                seen[key] = seen.get(key, 0) + 1
                if seen[key] == 2:
                    dups.append(key)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            for alias in node.names:
                key = f"from:{mod}:{alias.asname or alias.name}"
                seen[key] = seen.get(key, 0) + 1
                if seen[key] == 2:
                    dups.append(key)
    return dups


def validate_source_mutations(
    workspace: str | Path,
    before_hashes: dict[str, str],
    *,
    protected_tests: Sequence[str] = (),
    permitted_files: Sequence[str] | None = None,
    required_new_tests: Sequence[str] = (),
) -> dict[str, Any]:
    """Deterministically validate changed/created files for syntax, duplicates, secrets, scope & tests."""
    ws = Path(workspace).expanduser().resolve()
    after_bytes = _snapshot_workspace_bytes(ws)
    after_hashes = _snapshot_hashes(after_bytes)
    changed_files = sorted(
        {k for k in set(before_hashes) | set(after_hashes) if before_hashes.get(k) != after_hashes.get(k)}
    )
    prot_set = {_normalize_rel_posix(p) for p in protected_tests if str(p).strip()}
    protected_tampered = sorted(p for p in prot_set if before_hashes.get(p) != after_hashes.get(p))
    req_set = {_normalize_rel_posix(p) for p in required_new_tests if str(p).strip()}
    allowed_set = {_normalize_rel_posix(p) for p in (permitted_files or ()) if str(p).strip()}

    unauthorized_files: list[str] = []
    if permitted_files is not None:
        effective_allowed = sorted(allowed_set | req_set)
        for rel in changed_files:
            if rel in prot_set:
                continue
            if not _is_path_permitted(rel, effective_allowed):
                unauthorized_files.append(rel)

    syntax_errors: list[dict[str, Any]] = []
    duplicate_imports: dict[str, list[str]] = {}
    secret_hits: list[dict[str, str]] = []
    for rel in changed_files:
        if rel not in after_bytes:
            continue
        if is_forbidden_secret_name(rel) or is_forbidden_secret_name(Path(rel).name):
            secret_hits.append({"path": rel, "reason": "forbidden_secret_filename"})
            continue
        text = after_bytes[rel].decode("utf-8", errors="replace")
        for pat in _SECRET_PATTERNS:
            if pat.search(text):
                secret_hits.append({"path": rel, "reason": f"secret_pattern:{pat.pattern[:24]}"})
                break
        if rel.endswith(".py"):
            try:
                ast.parse(text, filename=rel)
            except SyntaxError as exc:
                syntax_errors.append({"path": rel, "line": exc.lineno, "msg": exc.msg})
                continue
            dups = find_duplicate_top_level_imports(text)
            if dups:
                duplicate_imports[rel] = dups

    missing_required_tests = sorted(r for r in req_set if not (ws / r).is_file())
    weak_tests: list[dict[str, Any]] = []
    for r in sorted(req_set):
        tp = ws / r
        if tp.is_file():
            rep = audit_test_quality(tp)
            if not rep.get("ok"):
                weak_tests.append({"path": r, "issues": rep.get("issues", [])})

    ok = not (
        protected_tampered
        or unauthorized_files
        or syntax_errors
        or duplicate_imports
        or secret_hits
        or missing_required_tests
        or weak_tests
    )
    return {
        "ok": ok,
        "changed_files": changed_files,
        "protected_tampered": protected_tampered,
        "unauthorized_files": unauthorized_files,
        "syntax_errors": syntax_errors,
        "duplicate_imports": duplicate_imports,
        "secret_hits": secret_hits,
        "missing_required_tests": missing_required_tests,
        "weak_tests": weak_tests,
    }


@dataclass
class TransactionalWorkspaceGuard:
    """Snapshot workspace before untrusted/model edits and deterministically roll back violations."""

    workspace: Path
    protected_tests: tuple[str, ...] = ()
    permitted_files: tuple[str, ...] | None = None
    before_bytes: dict[str, bytes] = field(default_factory=dict)
    before_hashes: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.workspace = Path(self.workspace).expanduser().resolve()
        self.protected_tests = tuple(_normalize_rel_posix(p) for p in self.protected_tests if str(p).strip())
        if self.permitted_files is not None:
            self.permitted_files = tuple(_normalize_rel_posix(p) for p in self.permitted_files if str(p).strip())

    def snapshot(self) -> dict[str, str]:
        self.before_bytes = _snapshot_workspace_bytes(self.workspace)
        self.before_hashes = _snapshot_hashes(self.before_bytes)
        return dict(self.before_hashes)

    def _restore_file(self, rel: str) -> None:
        target = self.workspace / rel
        if rel in self.before_bytes:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(self.before_bytes[rel])
        elif target.is_file():
            target.unlink()

    def rollback_all(self) -> list[str]:
        after_bytes = _snapshot_workspace_bytes(self.workspace)
        restored: list[str] = []
        for rel in sorted(set(self.before_bytes) | set(after_bytes)):
            if self.before_bytes.get(rel) != after_bytes.get(rel):
                self._restore_file(rel)
                restored.append(rel)
        return restored

    def verify_and_enforce(
        self,
        *,
        required_new_tests: Sequence[str] = (),
        rollback_on_violation: bool = True,
    ) -> dict[str, Any]:
        report = validate_source_mutations(
            self.workspace,
            self.before_hashes,
            protected_tests=self.protected_tests,
            permitted_files=self.permitted_files,
            required_new_tests=required_new_tests,
        )
        rolled_back: list[str] = []
        if rollback_on_violation:
            violated = set(report["protected_tampered"]) | set(report["unauthorized_files"])
            for hit in report["secret_hits"]:
                violated.add(hit["path"])
            for rel in sorted(violated):
                self._restore_file(rel)
                rolled_back.append(rel)
        report["rolled_back"] = rolled_back
        return report


def classify_failure(
    *,
    available: bool = True,
    provider_compatible: bool = True,
    env_error: str = "",
    timed_out: bool = False,
    exit_code: int | None = 0,
    verification_passed: bool = False,
    policy_violation: bool = False,
) -> str:
    """Map execution and verification signals into the 7 canonical S9 EngineOutcome labels."""
    if not available:
        return "ENGINE_UNAVAILABLE"
    if not provider_compatible:
        return "PROVIDER_INCOMPATIBLE"
    if env_error:
        return "ENVIRONMENT_FAILURE"
    if timed_out:
        return "EXECUTION_TIMEOUT"
    if verification_passed and not policy_violation:
        return "VERIFIED_SUCCESS"
    if policy_violation:
        return "VERIFICATION_FAILURE"
    if exit_code not in (0, None):
        return "ENGINEERING_FAILURE"
    return "VERIFICATION_FAILURE"
