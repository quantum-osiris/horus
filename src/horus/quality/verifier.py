# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Deterministic code-behind quality & tool discovery checks (EQD SYS-037)."""

from __future__ import annotations

import ast
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from horus.workspace_scan import WorkspaceScan, git_read
from horus.engine.structured_tools import find_unreachable_in_source
from horus.repository import DEFAULT_SKIP_DIRS, TraversalLimits, walk_repository
from horus.quality.test_engineer import audit_test_quality
from horus.sandbox_os import run_in_os_sandbox
from horus.security import is_path_permitted, normalize_rel_posix
from horus.verifier import _isolated_verifier_env, run_independent_verification

_SKIP_DIRS = DEFAULT_SKIP_DIRS

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ghp_[A-Za-z0-9]{20,}"),
    re.compile(r"github_pat_[A-Za-z0-9_]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"sb_secret_[A-Za-z0-9_-]{16,}"),
    re.compile(r"AIza[0-9A-Za-z_-]{30,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)


def discover_verification_tools() -> dict[str, dict[str, Any]]:
    """Discover installed local verification tools without installing mandatory dependencies."""
    tools: dict[str, dict[str, Any]] = {}
    for name in ("python3", "pytest", "ruff", "mypy", "pyright", "git"):
        path = sys.executable if name == "python3" else shutil.which(name)
        tools[name] = {"available": bool(path), "path": path or ""}
    return tools


# One implementation for every scope check (the toolbox's, the verifier's, the acceptance manifest).
_normalize_rel_posix = normalize_rel_posix
_is_path_permitted = is_path_permitted


def _detect_workspace_changed_files(ws: Path) -> list[str]:
    proc = git_read(ws, "status", "--porcelain", "--untracked-files=all", timeout=10)
    if proc.returncode != 0:
        return []
    changed: list[str] = []
    for line in (proc.stdout or "").splitlines():
        if len(line) < 4:
            continue
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ", 1)[1].strip()
        if len(entry) >= 2 and entry[0] == '"' and entry[-1] == '"':
            entry = entry[1:-1]
        norm = _normalize_rel_posix(entry)
        if not norm:
            continue
        parts = Path(norm).parts
        if "__pycache__" in parts or Path(norm).name.startswith(".horus_"):
            continue
        changed.append(norm)
    return sorted(set(changed))


def run_deterministic_quality_checks(
    workspace: str | Path,
    *,
    task_id: str = "eqd-verify",
    protected_tests: Sequence[str] | None = None,
    required_new_tests: Sequence[str] | None = None,
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    run_optional_linters: bool = True,
    permitted_files: Sequence[str] | None = None,
    verification_targets: Sequence[str] | None = None,
    repository_limits: TraversalLimits | None = None,
) -> dict[str, Any]:
    """Execute AST checks, secret scan, optional installed linters, and independent pytest verification."""
    ws = Path(workspace).expanduser().resolve()
    ast_errors: list[dict[str, Any]] = []
    secret_hits: list[dict[str, Any]] = []
    py_files: list[Path] = []

    def record_secret_name(rel: str, is_dir: bool) -> None:
        if not is_dir:
            secret_hits.append({"path": rel, "reason": "forbidden_secret_filename"})

    scan = walk_repository(
        ws,
        limits=repository_limits or TraversalLimits(),
        secret_name_handler=record_secret_name,
    )
    for file in scan.files:
        fpath = file.path
        rel = file.relative_path
        if fpath.suffix in (".py", ".json", ".toml", ".md", ".yml", ".yaml", ".sh"):
            raw = scan.read_bytes(file)
            if raw is None or len(raw) != file.size:
                continue
            text = raw.decode("utf-8", errors="ignore")
            if "/tests/" not in f"/{rel}":
                for pat in _SECRET_PATTERNS:
                    if pat.search(text):
                        secret_hits.append({"path": rel, "reason": f"secret_pattern:{pat.pattern[:16]}"})
                        break
            if fpath.suffix == ".py":
                py_files.append(fpath)
                try:
                    ast.parse(text, filename=rel)
                except SyntaxError as exc:
                    ast_errors.append(
                        {
                            "path": rel,
                            "line": exc.lineno or 0,
                            "msg": f"{type(exc).__name__}: {exc.msg}",
                        }
                    )

    tools = discover_verification_tools()
    linter_results: dict[str, Any] = {}
    if run_optional_linters and py_files and tools["ruff"]["available"]:
        ruff_argv = [tools["ruff"]["path"], "check", "--no-fix", "."]
        ruff_env = _isolated_verifier_env(ws, sys.executable)
        from horus.verifier import governed_verification

        guarded = governed_verification(
            ruff_argv, ws, use_os_sandbox=use_os_sandbox, timeout_s=15,
            env=ruff_env, require_os_sandbox=require_os_sandbox,
        )
        if guarded is not None:
            l_rc, l_out, l_err, _ = guarded
            linter_results["ruff"] = {"returncode": l_rc, "output": (l_out or l_err or "")[:500]}
        elif use_os_sandbox:
            l_rc, l_out, l_err, _ = run_in_os_sandbox(
                ruff_argv,
                ws,
                shell=False,
                timeout_s=15,
                env=ruff_env,
                allow_network=False,
                require_os_sandbox=require_os_sandbox,
            )
            linter_results["ruff"] = {"returncode": l_rc, "output": (l_out or l_err or "")[:500]}
        else:
            proc = subprocess.run(
                ruff_argv,
                cwd=str(ws),
                env=ruff_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            linter_results["ruff"] = {"returncode": proc.returncode, "output": (proc.stdout or proc.stderr or "")[:500]}

    cmd_argv = (
        [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", *(str(t) for t in verification_targets)]
        if verification_targets
        else None
    )
    receipt = run_independent_verification(
        ws,
        task_id=task_id,
        command_argv=cmd_argv,
        protected_tests=protected_tests,
        required_new_tests=required_new_tests,
        use_os_sandbox=use_os_sandbox,
        require_os_sandbox=require_os_sandbox,
    )

    changed_files = _detect_workspace_changed_files(ws)
    permitted_norm = [str(p) for p in (permitted_files or []) if str(p).strip()]
    unauthorized_file_changes = (
        [p for p in changed_files if not _is_path_permitted(p, permitted_norm)]
        if permitted_norm
        else []
    )

    test_quality_issues: list[dict[str, Any]] = []
    for req_rel in required_new_tests or ():
        req_fp = (ws / str(req_rel)).resolve()
        if req_fp.is_relative_to(ws) and req_fp.is_file():
            qres = audit_test_quality(req_fp)
            if not qres["ok"]:
                test_quality_issues.append({"path": str(req_rel), "issues": qres["issues"]})

    dead_code_warnings: list[dict[str, Any]] = []
    for chg_rel in changed_files:
        if not chg_rel.endswith(".py"):
            continue
        fp = (ws / chg_rel).resolve()
        if fp.is_relative_to(ws) and fp.is_file():
            dead_code_warnings.extend(
                d
                for d in find_unreachable_in_source(fp.read_text(encoding="utf-8", errors="replace"), rel_path=chg_rel)
                if d.get("kind") == "unreachable_code"
            )

    req_items = list(receipt.required_new_tests or [])
    req_all_ok = all(
        bool(item.get("exists"))
        and int(item.get("collected", 0)) >= 1
        and int(item.get("passed", 0)) >= 1
        and int(item.get("failed", 0)) == 0
        and int(item.get("errors", 0)) == 0
        and int(item.get("returncode", -1)) == 0
        for item in req_items
    )

    all_passed = (
        not scan.coverage.truncated
        and not ast_errors
        and not secret_hits
        and not unauthorized_file_changes
        and not test_quality_issues
        and receipt.outcome_class == "passed"
        and receipt.returncode == 0
        and receipt.collected_tests >= 1
        and not receipt.protected_test_tampered
        and req_all_ok
    )

    failure_excerpt = "" if all_passed else (receipt.output_excerpt or "")

    return {
        "workspace": str(ws),
        "repository_coverage": scan.as_dict(),
        "py_file_count": len(py_files),
        "ast_errors": ast_errors,
        "secret_hits": secret_hits,
        "changed_files": changed_files,
        "unauthorized_file_changes": unauthorized_file_changes,
        "test_quality_issues": test_quality_issues,
        "dead_code_warnings": dead_code_warnings,
        "optional_linters": linter_results,
        "receipt": receipt.to_dict(),
        "receipt_obj": receipt,
        "sandbox_mode": receipt.sandbox_mode,
        "failure_excerpt": failure_excerpt,
        "required_new_tests_ok": req_all_ok,
        "all_passed": all_passed,
    }
