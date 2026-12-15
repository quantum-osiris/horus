# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Deterministic code-behind quality & tool discovery checks (EQD SYS-037)."""

from __future__ import annotations

import ast
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from horus.security import is_forbidden_secret_name
from horus.verifier import run_independent_verification

_SKIP_DIRS = frozenset({".git", ".venv", "venv", "__pycache__", ".pytest_cache", ".horus", "node_modules", "build", "dist"})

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


def run_deterministic_quality_checks(
    workspace: str | Path,
    *,
    task_id: str = "eqd-verify",
    protected_tests: Sequence[str] | None = None,
    required_new_tests: Sequence[str] | None = None,
    use_os_sandbox: bool = True,
    run_optional_linters: bool = True,
) -> dict[str, Any]:
    """Execute AST checks, secret scan, optional installed linters, and independent pytest verification."""
    ws = Path(workspace).expanduser().resolve()
    ast_errors: list[dict[str, Any]] = []
    secret_hits: list[dict[str, Any]] = []
    py_files: list[Path] = []

    for cur_root, dirs, files in os.walk(ws, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(cur_root) / d).is_symlink())
        for fname in sorted(files):
            fpath = Path(cur_root) / fname
            if fpath.is_symlink():
                continue
            rel = fpath.relative_to(ws).as_posix()
            if is_forbidden_secret_name(fname) or is_forbidden_secret_name(rel):
                secret_hits.append({"path": rel, "reason": "forbidden_secret_filename"})
                continue
            if fpath.suffix in (".py", ".json", ".toml", ".md", ".yml", ".yaml", ".sh"):
                text = fpath.read_text(encoding="utf-8", errors="ignore")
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
        proc = subprocess.run(
            [tools["ruff"]["path"], "check", "--no-fix", "."],
            cwd=str(ws),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        linter_results["ruff"] = {"returncode": proc.returncode, "output": (proc.stdout or proc.stderr or "")[:500]}

    receipt = run_independent_verification(
        ws,
        task_id=task_id,
        protected_tests=protected_tests,
        required_new_tests=required_new_tests,
        use_os_sandbox=use_os_sandbox,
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
        not ast_errors
        and not secret_hits
        and receipt.outcome_class == "passed"
        and receipt.returncode == 0
        and receipt.collected_tests >= 1
        and not receipt.protected_test_tampered
        and req_all_ok
    )

    failure_excerpt = ""
    if not all_passed and py_files:
        try:
            diag_env = dict(os.environ)
            diag_env["PYTHONDONTWRITEBYTECODE"] = "1"
            diag = subprocess.run(
                [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "--tb=short"],
                cwd=str(ws),
                env=diag_env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            failure_excerpt = ((diag.stdout or "") + ("\n" + diag.stderr if diag.stderr else "")).strip()[:2000]
        except (OSError, subprocess.TimeoutExpired):
            failure_excerpt = ""

    return {
        "workspace": str(ws),
        "py_file_count": len(py_files),
        "ast_errors": ast_errors,
        "secret_hits": secret_hits,
        "optional_linters": linter_results,
        "receipt": receipt.to_dict(),
        "receipt_obj": receipt,
        "sandbox_mode": receipt.sandbox_mode,
        "failure_excerpt": failure_excerpt,
        "required_new_tests_ok": req_all_ok,
        "all_passed": all_passed,
    }
