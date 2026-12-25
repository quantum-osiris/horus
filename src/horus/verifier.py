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
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus.repository import TraversalLimits, walk_repository
from horus.sandbox_os import (
    DEFAULT_MAX_OUTPUT_BYTES,
    SOURCE_ONLY_PYTHON_ENV,
    run_in_os_sandbox,
    run_process_bounded,
)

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
    output_truncated: bool = False
    observed_output_bytes: int = 0
    retained_output_bytes: int = 0
    process_cleanup_incomplete: bool = False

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


def _bounded_git_output(
    workspace: Path, args: list[str], *, max_bytes: int, timeout_s: float,
) -> tuple[int, bytes]:
    """Stream one git result with hard byte/time limits and bounded memory."""
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            ["git", "-C", str(workspace), *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
    except OSError as exc:
        raise ValueError(
            f"repository coverage is partial: git could not start ({exc}); "
            "independent verification refused"
        ) from exc
    timed_out = False

    def kill_for_timeout() -> None:
        nonlocal timed_out
        timed_out = True
        proc.kill()

    timer = threading.Timer(max(0.001, timeout_s), kill_for_timeout)
    timer.start()
    data = bytearray()
    try:
        assert proc.stdout is not None
        while True:
            remaining = max_bytes - len(data)
            chunk = proc.stdout.read(min(65_536, max(1, remaining + 1)))
            if not chunk:
                break
            data.extend(chunk)
            if len(data) > max_bytes:
                proc.kill()
                proc.wait()
                raise ValueError(
                    f"repository coverage is partial: git output exceeded {max_bytes} bytes; "
                    "independent verification refused"
                )
        try:
            remaining_timeout = max(0.001, timeout_s - (time.monotonic() - started))
            rc = proc.wait(timeout=remaining_timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            rc = proc.wait()
    finally:
        timer.cancel()
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        if proc.stdout is not None:
            proc.stdout.close()
    if timed_out:
        raise ValueError(
            f"repository coverage is partial: git output exceeded {timeout_s:.3f}s; "
            "independent verification refused"
        )
    return rc, bytes(data)


def _git_source_diff_digest(
    workspace: Path, *, limits: TraversalLimits | None = None,
) -> tuple[str, bool]:
    """Compute a bounded source digest, refusing incomplete coverage.

    Git mode intentionally preserves the legacy receipt meaning: tracked diff
    plus untracked *paths*.  Untracked file contents are not bound by that
    digest; non-Git mode hashes every included file's complete contents.
    """
    limits = limits or TraversalLimits()
    deadline = time.monotonic() + limits.max_seconds
    remaining_bytes = limits.max_bytes

    def run_git(args: list[str], *, cap: int | None = None) -> tuple[int, bytes]:
        nonlocal remaining_bytes
        allowed = remaining_bytes if cap is None else min(remaining_bytes, cap)
        rc, data = _bounded_git_output(
            workspace,
            args,
            max_bytes=allowed,
            timeout_s=max(0.0, deadline - time.monotonic()),
        )
        remaining_bytes -= len(data)
        return rc, data

    rc_git, _ = run_git(["rev-parse", "--is-inside-work-tree"], cap=4096)
    if rc_git == 0:
        diff_rc, diff = run_git(["diff", "HEAD"])
        stat_rc, status = run_git(["status", "--porcelain", "--untracked-files=all"])
        if diff_rc != 0 or stat_rc != 0:
            raise ValueError(
                "repository coverage is partial: git diff/status failed; "
                "independent verification refused"
            )
        digest = hashlib.sha256()
        digest.update(diff)
        digest.update(b"\n===UNTRACKED===\n")
        digest.update(status)
        return digest.hexdigest(), True

    remaining_time = max(0.0, deadline - time.monotonic())
    result = walk_repository(
        workspace,
        limits=replace(
            limits, max_bytes=remaining_bytes, max_seconds=remaining_time,
        ),
    )
    if result.coverage.truncated:
        raise ValueError(
            "repository coverage is partial; independent verification refused: " + result.notice()
        )
    chunks: list[str] = []
    for file in result.files:
        data = result.read_bytes(file)
        if data is None or len(data) != file.size:
            raise ValueError(
                f"repository coverage is partial: could not read {file.relative_path} completely; "
                "independent verification refused"
            )
        chunks.append(f"{file.relative_path}:{_sha256_bytes(data)}")
    if result.coverage.truncated:
        raise ValueError(
            "repository coverage is partial; independent verification refused: " + result.notice()
        )
    return _sha256_bytes("\n".join(chunks).encode("utf-8")), False


def _git_protected_modified(
    workspace: Path, protected_tests: list[str], *, timeout_s: float, max_bytes: int,
) -> bool:
    for rel in protected_tests:
        rc, output = _bounded_git_output(
            workspace,
            ["status", "--porcelain", "--", rel],
            max_bytes=max_bytes,
            timeout_s=timeout_s,
        )
        if rc != 0:
            raise ValueError(
                f"repository coverage is partial: git status failed for {rel}; "
                "independent verification refused"
            )
        if output.strip():
            return True
    return False


def _isolated_verifier_env(workspace: Path, python_exe: str) -> dict[str, str]:
    env: dict[str, str] = {
        "PATH": f"{Path(python_exe).resolve().parent}:/usr/local/bin:/usr/bin:/bin",
        **SOURCE_ONLY_PYTHON_ENV,
        "PYTHONNOUSERSITE": "1",
        "LANG": "C.UTF-8",
    }
    py_paths: list[str] = []
    src_dir = workspace / "src"
    if src_dir.is_dir():
        py_paths.append(str(src_dir.resolve()))
    py_paths.append(str(workspace.resolve()))
    env["PYTHONPATH"] = os.pathsep.join(py_paths)
    return env


def _required_test_argv(argv: list[str], relative_path: str) -> list[str]:
    """Build a required-test command only for supported pytest shapes."""
    executable = Path(argv[0]).name.lower()
    if executable.startswith("python"):
        if len(argv) >= 3 and argv[1] == "-m" and argv[2] == "pytest":
            return [argv[0], "-m", "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", relative_path]
        if len(argv) >= 2 and Path(argv[1]).name.lower().startswith("pytest"):
            return [argv[0], argv[1], "-p", "no:cacheprovider", "-v", "--tb=short", relative_path]
        raise ValueError(
            "required_new_tests needs a Python pytest command; "
            f"refusing to reinterpret {argv!r} as pytest"
        )
    if executable.startswith("pytest"):
        return [argv[0], "-p", "no:cacheprovider", "-v", "--tb=short", relative_path]
    raise ValueError(
        "required_new_tests needs a Python pytest or pytest-executable command; "
        f"refusing to reinterpret {argv[0]!r} as pytest"
    )


def governed_verification(
    argv: list[str], workspace: Path, *, use_os_sandbox: bool, timeout_s: float,
    env: dict[str, str] | None = None, max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
    require_os_sandbox: bool = False,
) -> tuple[int, str, str, dict[str, Any]] | None:
    """Return None only for an ordinary ungoverned run. A refusal is a failed check."""
    from horus.engine.tools import Toolbox, ToolError_
    from horus.sandbox_os import SandboxUnavailableError

    box = Toolbox(workspace, use_os_sandbox=use_os_sandbox, cmd_max_output_bytes=max_output_bytes)
    if not box.governed:
        # Preserve the verifier's exception contract for mandatory isolation.
        if require_os_sandbox and not use_os_sandbox:
            raise SandboxUnavailableError("Required verification sandbox is disabled")
        return None
    try:
        return box.run_verification_argv(argv, timeout_s=timeout_s, env=env)
    except (ToolError_, SandboxUnavailableError) as exc:
        if require_os_sandbox and isinstance(exc, SandboxUnavailableError):
            raise
        return 126, "", str(exc), {"sandbox_mode": "blocked", "network_isolated": False}


def run_independent_verification(
    workspace: str | Path,
    *,
    task_id: str,
    command_argv: list[str] | None = None,
    protected_tests: list[str] | None = None,
    required_new_tests: list[str] | None = None,
    expected_min_collected: int = 1,
    timeout_s: float = 120,
    use_os_sandbox: bool = True,
    require_os_sandbox: bool = False,
    repository_limits: TraversalLimits | None = None,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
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
    required_commands = [
        (rel, _required_test_argv(argv, rel)) for rel in (required_new_tests or [])
    ]

    prot_list = sorted({Path(p).as_posix() for p in (protected_tests or [])})
    prot_before = {rel: _sha256_file((ws / rel).resolve()) for rel in prot_list}

    diff_sha, is_git = _git_source_diff_digest(ws, limits=repository_limits)
    probe_limits = repository_limits or TraversalLimits()
    protected_timeout = max(0.001, probe_limits.max_seconds)
    protected_max_bytes = min(1_000_000, probe_limits.max_bytes)
    tampered = is_git and _git_protected_modified(
        ws, prot_list, timeout_s=protected_timeout, max_bytes=protected_max_bytes,
    )

    env = _isolated_verifier_env(ws, argv[0] if Path(argv[0]).is_file() else sys.executable)
    guarded = governed_verification(
        argv, ws, use_os_sandbox=use_os_sandbox, timeout_s=timeout_s, env=env,
        max_output_bytes=max_output_bytes, require_os_sandbox=require_os_sandbox,
    )
    if guarded is not None:
        rc, stdout, stderr, sbx_meta = guarded
    elif use_os_sandbox:
        rc, stdout, stderr, sbx_meta = run_in_os_sandbox(
            argv,
            ws,
            shell=False,
            timeout_s=timeout_s,
            env=env,
            max_output_bytes=max_output_bytes,
            allow_network=False,
            require_os_sandbox=require_os_sandbox,
        )
    else:
        rc, stdout, stderr, process_meta = run_process_bounded(
            argv,
            ws,
            shell=False,
            timeout_s=timeout_s,
            env=env,
            max_output_bytes=max_output_bytes,
        )
        sbx_meta = {"sandbox_mode": "direct_host_subprocess", **process_meta}

    prot_after = {rel: _sha256_file((ws / rel).resolve()) for rel in prot_list}
    protected_modified_after = is_git and _git_protected_modified(
        ws, prot_list, timeout_s=protected_timeout, max_bytes=protected_max_bytes,
    )
    if prot_before != prot_after or protected_modified_after:
        tampered = True

    collected, passed, failed, errors = _parse_pytest_counts(stdout, stderr)
    excerpt_parts: list[str] = []
    if rc != 0 or failed > 0 or errors > 0:
        combined_main = f"{stdout}\n{stderr}".strip()
        if combined_main:
            excerpt_parts.append(combined_main)

    req_results: list[dict[str, Any]] = []
    req_all_ok = True
    required_timed_out = False
    required_output_truncated = False
    required_cleanup_incomplete = False
    for req_rel, req_argv in required_commands:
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
                    "timed_out": False,
                    "output_truncated": False,
                    "process_cleanup_incomplete": False,
                }
            )
            req_all_ok = False
            continue
        guarded = governed_verification(
            req_argv, ws, use_os_sandbox=use_os_sandbox, timeout_s=timeout_s, env=env,
            max_output_bytes=max_output_bytes, require_os_sandbox=require_os_sandbox,
        )
        if guarded is not None:
            r_rc, r_out, r_err, r_meta = guarded
        elif use_os_sandbox:
            r_rc, r_out, r_err, r_meta = run_in_os_sandbox(
                req_argv,
                ws,
                shell=False,
                timeout_s=timeout_s,
                env=env,
                max_output_bytes=max_output_bytes,
                allow_network=False,
                require_os_sandbox=require_os_sandbox,
            )
        else:
            r_rc, r_out, r_err, process_meta = run_process_bounded(
                req_argv,
                ws,
                shell=False,
                timeout_s=timeout_s,
                env=env,
                max_output_bytes=max_output_bytes,
            )
            r_meta = {"sandbox_mode": "direct_host_subprocess", **process_meta}
        required_timed_out = required_timed_out or bool(r_meta.get("timed_out"))
        required_output_truncated = required_output_truncated or bool(r_meta.get("output_truncated"))
        required_cleanup_incomplete = required_cleanup_incomplete or bool(
            r_meta.get("pipe_cleanup_incomplete") or r_meta.get("process_cleanup_incomplete")
        )
        rc_c, rc_p, rc_f, rc_e = _parse_pytest_counts(r_out, r_err)
        ok_item = (
            r_rc == 0 and rc_c >= 1 and rc_p >= 1 and rc_f == 0 and rc_e == 0
            and not r_meta.get("timed_out") and not r_meta.get("output_truncated")
            and not r_meta.get("pipe_cleanup_incomplete") and not r_meta.get("process_cleanup_incomplete")
        )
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
                "timed_out": bool(r_meta.get("timed_out")),
                "output_truncated": bool(r_meta.get("output_truncated")),
                "process_cleanup_incomplete": bool(
                    r_meta.get("pipe_cleanup_incomplete") or r_meta.get("process_cleanup_incomplete")
                ),
            }
        )

    if sbx_meta.get("timed_out") or required_timed_out:
        outcome_class = "timed_out"
    elif (
        sbx_meta.get("pipe_cleanup_incomplete") or sbx_meta.get("process_cleanup_incomplete")
        or required_cleanup_incomplete
    ):
        outcome_class = "command_nonzero_error"
    elif sbx_meta.get("output_truncated") or required_output_truncated:
        outcome_class = "command_nonzero_error"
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
        "timed_out": bool(sbx_meta.get("timed_out") or required_timed_out),
        "output_truncated": bool(sbx_meta.get("output_truncated") or required_output_truncated),
        "observed_output_bytes": int(sbx_meta.get("observed_output_bytes") or 0),
        "retained_output_bytes": int(sbx_meta.get("retained_output_bytes") or 0),
        "process_cleanup_incomplete": bool(
            sbx_meta.get("pipe_cleanup_incomplete") or sbx_meta.get("process_cleanup_incomplete")
            or required_cleanup_incomplete
        ),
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
