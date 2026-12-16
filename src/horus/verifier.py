# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Authoritative independent test/diff verifier with tamper-evident receipts (S0.2)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus.sandbox_os import SOURCE_ONLY_PYTHON_ENV, run_in_os_sandbox

VERIFIER_VERSION = "horus-verifier/1.0"

_PASSED_RE = re.compile(r"(\d+)\s+passed\b")
_FAILED_RE = re.compile(r"(\d+)\s+failed\b")
_ERROR_RE = re.compile(r"(\d+)\s+errors?\b")
_SKIPPED_RE = re.compile(r"(\d+)\s+skipped\b")
_COLLECTED_RE = re.compile(r"collected\s+(\d+)\s+items?")


@dataclass(frozen=True)
class VerificationReceipt:
    receipt_id: str
    task_id: str
    workspace_path: str
    command_argv: list[str]
    returncode: int
    signal_num: int | None
    timed_out: bool
    collected_tests: int
    passed_tests: int
    failed_tests: int
    error_tests: int
    required_new_tests: list[dict[str, Any]]
    protected_tests_before: dict[str, str]
    protected_tests_after: dict[str, str]
    protected_test_tampered: bool
    source_diff_sha256: str
    sandbox_mode: str
    outcome_class: str
    stdout_sha256: str
    stderr_sha256: str
    verifier_version: str
    created_at: str
    receipt_sha256: str
    output_excerpt: str = field(default="", repr=False)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("output_excerpt", None)
        return data


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    if not path.is_file():
        return "MISSING"
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _parse_pytest_counts(stdout: str, stderr: str) -> tuple[int, int, int, int]:
    combined = f"{stdout}\n{stderr}"
    passed = sum(int(m) for m in _PASSED_RE.findall(combined))
    failed = sum(int(m) for m in _FAILED_RE.findall(combined))
    errors = sum(int(m) for m in _ERROR_RE.findall(combined))
    skipped = sum(int(m) for m in _SKIPPED_RE.findall(combined))
    coll_matches = [int(m) for m in _COLLECTED_RE.findall(combined)]
    if coll_matches:
        collected = coll_matches[-1]
    else:
        collected = passed + failed + errors + skipped
    return collected, passed, failed, errors


def _git_source_diff_digest(workspace: Path) -> tuple[str, bool]:
    """Compute SHA-256 of workspace changes vs HEAD (or file tree if non-git) + test-mod flag."""
    rc_git = subprocess.run(
        ["git", "-C", str(workspace), "rev-parse", "--is-inside-work-tree"],
        capture_output=True,
        text=True,
        check=False,
    )
    if rc_git.returncode == 0:
        diff_proc = subprocess.run(
            ["git", "-C", str(workspace), "diff", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        stat_proc = subprocess.run(
            ["git", "-C", str(workspace), "status", "--porcelain", "--untracked-files=all"],
            capture_output=True,
            text=True,
            check=False,
        )
        payload = f"{diff_proc.stdout}\n===UNTRACKED===\n{stat_proc.stdout}"
        return _sha256_bytes(payload.encode("utf-8")), True

    chunks: list[str] = []
    for p in sorted(workspace.rglob("*")):
        if p.is_file() and "__pycache__" not in p.parts:
            chunks.append(f"{p.relative_to(workspace).as_posix()}:{_sha256_file(p)}")
    return _sha256_bytes("\n".join(chunks).encode("utf-8")), False


def _git_protected_modified(workspace: Path, protected_tests: list[str]) -> bool:
    for rel in protected_tests:
        proc = subprocess.run(
            ["git", "-C", str(workspace), "status", "--porcelain", "--", rel],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return True
    return False


def _isolated_verifier_env(workspace: Path, python_exe: str) -> dict[str, str]:
    env: dict[str, str] = {
        "PATH": f"{Path(python_exe).resolve().parent}:/usr/local/bin:/usr/bin:/bin",
        **SOURCE_ONLY_PYTHON_ENV,
        "PYTHONNOUSERSITE": "1",
        "LANG": "C.UTF-8",
    }
    src_dir = workspace / "src"
    if src_dir.is_dir():
        env["PYTHONPATH"] = str(src_dir.resolve())
    return env


def run_independent_verification(
    workspace: str | Path,
    *,
    task_id: str,
    command_argv: list[str] | None = None,
    protected_tests: list[str] | None = None,
    required_new_tests: list[str] | None = None,
    expected_min_collected: int = 1,
    timeout_s: int = 120,
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
) -> VerificationReceipt:
    """Execute independent direct-argv verification without shell pipeline masking."""
    if not isinstance(task_id, str) or not task_id.strip():
        raise ValueError("task_id must be a non-empty string")
    if isinstance(command_argv, str):
        raise ValueError(
            "command_argv must be an explicit list[str] (shell strings/pipelines such as `pytest | tee` are forbidden)"
        )

    ws = Path(workspace).expanduser().resolve()
    if not ws.is_dir():
        raise FileNotFoundError(f"Workspace does not exist: {ws}")

    argv = [str(x) for x in (command_argv or [sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short"])]
    if any(tok in ("|", "||", "&&", ";", ">", ">>") for tok in argv):
        raise ValueError(f"Shell pipeline/chaining tokens forbidden in direct argv: {argv!r}")

    prot_list = sorted({Path(p).as_posix() for p in (protected_tests or [])})
    prot_before = {rel: _sha256_file((ws / rel).resolve()) for rel in prot_list}

    diff_sha, is_git = _git_source_diff_digest(ws)
    tampered = is_git and _git_protected_modified(ws, prot_list)

    env = _isolated_verifier_env(ws, argv[0] if Path(argv[0]).is_file() else sys.executable)
    if use_os_sandbox:
        rc, stdout, stderr, sbx_meta = run_in_os_sandbox(
            argv,
            ws,
            shell=False,
            timeout_s=timeout_s,
            env=env,
            allow_network=False,
            require_os_sandbox=require_os_sandbox,
        )
    else:
        proc = subprocess.run(
            argv,
            cwd=str(ws),
            env=env,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            check=False,
        )
        rc = proc.returncode
        stdout = proc.stdout or ""
        stderr = proc.stderr or ""
        sbx_meta = {
            "sandbox_mode": "direct_host_subprocess",
            "timed_out": False,
            "signal_num": -rc if rc < 0 else None,
        }

    prot_after = {rel: _sha256_file((ws / rel).resolve()) for rel in prot_list}
    if prot_before != prot_after or (is_git and _git_protected_modified(ws, prot_list)):
        tampered = True

    collected, passed, failed, errors = _parse_pytest_counts(stdout, stderr)
    excerpt_parts: list[str] = []
    if rc != 0 or failed > 0 or errors > 0:
        combined_main = f"{stdout}\n{stderr}".strip()
        if combined_main:
            excerpt_parts.append(combined_main)

    req_results: list[dict[str, Any]] = []
    req_all_ok = True
    for req_rel in required_new_tests or []:
        req_path = (ws / req_rel).resolve()
        if not req_path.is_relative_to(ws) or not req_path.is_file():
            req_results.append(
                {
                    "path": req_rel,
                    "exists": False,
                    "collected": 0,
                    "passed": 0,
                    "failed": 0,
                    "errors": 0,
                    "returncode": -1,
                }
            )
            req_all_ok = False
            continue
        req_argv = [argv[0], "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", req_rel]
        if use_os_sandbox:
            r_rc, r_out, r_err, _ = run_in_os_sandbox(
                req_argv,
                ws,
                shell=False,
                timeout_s=timeout_s,
                env=env,
                allow_network=False,
                require_os_sandbox=require_os_sandbox,
            )
        else:
            r_proc = subprocess.run(req_argv, cwd=str(ws), env=env, capture_output=True, text=True, check=False)
            r_rc, r_out, r_err = r_proc.returncode, r_proc.stdout or "", r_proc.stderr or ""
        rc_c, rc_p, rc_f, rc_e = _parse_pytest_counts(r_out, r_err)
        ok_item = (r_rc == 0 and rc_c >= 1 and rc_p >= 1 and rc_f == 0 and rc_e == 0)
        if not ok_item:
            req_all_ok = False
            combined_req = f"{r_out}\n{r_err}".strip()
            if combined_req:
                excerpt_parts.append(combined_req)
        req_results.append(
            {
                "path": req_rel,
                "exists": True,
                "collected": rc_c,
                "passed": rc_p,
                "failed": rc_f,
                "errors": rc_e,
                "returncode": r_rc,
            }
        )

    if sbx_meta.get("timed_out"):
        outcome_class = "timed_out"
    elif tampered:
        outcome_class = "protected_test_tampered"
    elif errors > 0 or rc == 2:
        outcome_class = "collection_error"
    elif rc == 5:
        outcome_class = "zero_tests_collected"
    elif failed > 0:
        outcome_class = "test_failed"
    elif rc != 0:
        outcome_class = "command_nonzero_error"
    elif not req_all_ok:
        # Preserve distinguishing whether a required new test failed vs collected 0.
        if any(not item["exists"] or item["collected"] < 1 for item in req_results):
            outcome_class = "zero_tests_collected"
        else:
            outcome_class = "test_failed"
    elif collected < expected_min_collected or passed < 1:
        outcome_class = "zero_tests_collected"
    else:
        outcome_class = "passed"

    created_at = datetime.now(timezone.utc).isoformat()
    rid = f"vrcpt_{uuid.uuid4().hex[:14]}"
    stdout_sha = _sha256_bytes(stdout.encode("utf-8"))
    stderr_sha = _sha256_bytes(stderr.encode("utf-8"))

    body = {
        "receipt_id": rid,
        "task_id": task_id.strip(),
        "workspace_path": str(ws),
        "command_argv": argv,
        "returncode": int(rc),
        "signal_num": sbx_meta.get("signal_num"),
        "timed_out": bool(sbx_meta.get("timed_out")),
        "collected_tests": collected,
        "passed_tests": passed,
        "failed_tests": failed,
        "error_tests": errors,
        "required_new_tests": req_results,
        "protected_tests_before": prot_before,
        "protected_tests_after": prot_after,
        "protected_test_tampered": tampered,
        "source_diff_sha256": diff_sha,
        "sandbox_mode": str(sbx_meta.get("sandbox_mode") or "unknown"),
        "outcome_class": outcome_class,
        "stdout_sha256": stdout_sha,
        "stderr_sha256": stderr_sha,
        "verifier_version": VERIFIER_VERSION,
        "created_at": created_at,
    }
    receipt_sha = _sha256_bytes(json.dumps(body, sort_keys=True).encode("utf-8"))
    output_excerpt = "\n\n".join(part for part in excerpt_parts if part).strip()[:2000]

    return VerificationReceipt(
        **body,
        receipt_sha256=receipt_sha,
        output_excerpt=output_excerpt,
    )
