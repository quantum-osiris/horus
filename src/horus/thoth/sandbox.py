# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Isolated CPU sandbox for executing untrusted THOTH lab and exam submissions."""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from horus.assimilated.harbor_verifier import (
    TaskDirectory,
    VerifierError,
    normalized_reward,
    parse_verifier_rewards,
)
from horus.assimilated.inspect_scorer import Score, functional_unittest_scorer
from horus.security import ASTFirewall

_VALID_MODULE_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

DEFAULT_SANDBOX_TIMEOUT_S = 10


class SandboxRefused(RuntimeError):
    """The submission may not run here; it has not been graded."""


_RUNNER_SCRIPT = """\
import io
import json
import pathlib
import sys
import unittest

module_test_name = sys.argv[1]
buf = io.StringIO()
loader = unittest.TestLoader()
suite = loader.loadTestsFromName(module_test_name)
runner = unittest.TextTestRunner(stream=buf, verbosity=2)
result = runner.run(suite)

skipped = len(getattr(result, "skipped", []))
tests_total = max(0, int(result.testsRun) - skipped)
failed = len(result.failures) + len(result.errors)
tests_passed = max(0, tests_total - failed)
score = (tests_passed / tests_total) if tests_total > 0 else 0.0

verifier_dir = pathlib.Path("verifier")
verifier_dir.mkdir(parents=True, exist_ok=True)
(verifier_dir / "reward.json").write_text(
    json.dumps({"reward": score, "passed": tests_passed, "total": tests_total}),
    encoding="utf-8",
)
(verifier_dir / "reward.txt").write_text(f"{score:.6f}\\n", encoding="utf-8")
pathlib.Path("_horus_summary.json").write_text(
    json.dumps(
        {
            "tests_run": int(result.testsRun),
            "tests_total": tests_total,
            "tests_passed": tests_passed,
            "failures": len(result.failures),
            "errors": len(result.errors),
            "skipped": skipped,
            "runner_output": buf.getvalue(),
        }
    ),
    encoding="utf-8",
)
"""


@dataclass(frozen=True)
class SandboxExecutionResult:
    """Result of executing a candidate Python submission inside the isolated sandbox."""

    passed: bool
    tests_passed: int
    tests_total: int
    score: float
    stdout: str
    stderr: str
    duration_ms: int
    timed_out: bool = False
    ast_violations: list[str] = field(default_factory=list)
    reward: float = 0.0
    reward_source: str = ""
    inspect_score: Score | None = None
    metadata: dict[str, Any] = field(default_factory=dict)


def build_scrubbed_env(workdir: str | Path) -> dict[str, str]:
    """Return minimal scrubbed environment with zero inherited host variables."""
    return {
        "PATH": "/usr/bin:/bin",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONNOUSERSITE": "1",
        "HOME": str(workdir),
    }


def _validate_module_name(module_name: str) -> str:
    cleaned = (module_name or "").strip()
    if not _VALID_MODULE_NAME_RE.match(cleaned) or cleaned.startswith("_"):
        raise ValueError(f"Invalid sandbox Python module name: {module_name!r}")
    return cleaned


def run_in_sandbox(
    submission_code: str,
    test_code: str,
    *,
    module_name: str,
    timeout_s: int = DEFAULT_SANDBOX_TIMEOUT_S,
) -> SandboxExecutionResult:
    """Pre-check submission with strict ASTFirewall and execute unittest in an isolated temp dir."""
    safe_mod = _validate_module_name(module_name)
    start = time.monotonic()

    if not (submission_code or "").strip():
        return SandboxExecutionResult(
            passed=False,
            tests_passed=0,
            tests_total=0,
            score=0.0,
            stdout="",
            stderr="Empty submission code rejected",
            duration_ms=max(0, int((time.monotonic() - start) * 1000)),
            ast_violations=["empty submission"],
            inspect_score=functional_unittest_scorer(0, 0, explanation="Empty submission"),
        )

    firewall = ASTFirewall(mode="strict_sandbox")
    scan_res = firewall.scan(submission_code)
    if not scan_res.allowed:
        duration_ms = max(0, int((time.monotonic() - start) * 1000))
        msg = "ASTFirewall rejected submission: " + "; ".join(scan_res.violations)
        return SandboxExecutionResult(
            passed=False,
            tests_passed=0,
            tests_total=0,
            score=0.0,
            stdout="",
            stderr=msg,
            duration_ms=duration_ms,
            ast_violations=list(scan_res.violations),
            inspect_score=functional_unittest_scorer(0, 0, explanation=msg),
        )

    from horus.configuration.enforcement import governed

    if governed():
        # This runner is a separate process, not containment. A restricted or mission-bound session
        # never runs submitted code on the host, and a refusal is not a failing grade.
        raise SandboxRefused(
            "refused [CONTAINMENT_REQUIRED]: THOTH runs submissions without the OS sandbox, which a "
            "restrictions profile or a mission does not allow. Nothing was run or graded."
        )

    test_module = f"test_{safe_mod}"
    with tempfile.TemporaryDirectory(prefix="horus_thoth_sbx_") as tmpdir:
        work_path = Path(tmpdir).resolve()
        (work_path / f"{safe_mod}.py").write_text(submission_code, encoding="utf-8")
        (work_path / f"{test_module}.py").write_text(test_code, encoding="utf-8")
        runner_path = work_path / "_horus_runner.py"
        runner_path.write_text(_RUNNER_SCRIPT, encoding="utf-8")

        scrubbed_env = build_scrubbed_env(work_path)
        try:
            proc = subprocess.run(
                [sys.executable, str(runner_path), test_module],
                cwd=str(work_path),
                env=scrubbed_env,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            duration_ms = max(0, int((time.monotonic() - start) * 1000))
            out_txt = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
            err_txt = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
            timeout_msg = f"Sandbox execution timed out after {timeout_s}s"
            combined_err = f"{err_txt}\n{timeout_msg}".strip() if err_txt else timeout_msg
            return SandboxExecutionResult(
                passed=False,
                tests_passed=0,
                tests_total=0,
                score=0.0,
                stdout=out_txt,
                stderr=combined_err,
                duration_ms=duration_ms,
                timed_out=True,
                inspect_score=functional_unittest_scorer(0, 0, explanation=timeout_msg),
            )

        duration_ms = max(0, int((time.monotonic() - start) * 1000))
        summary_path = work_path / "_horus_summary.json"
        if not summary_path.is_file():
            err_msg = proc.stderr.strip() or "Sandbox runner did not produce verification summary"
            return SandboxExecutionResult(
                passed=False,
                tests_passed=0,
                tests_total=0,
                score=0.0,
                stdout=proc.stdout,
                stderr=err_msg,
                duration_ms=duration_ms,
                inspect_score=functional_unittest_scorer(0, 0, explanation=err_msg),
            )

        summary = json.loads(summary_path.read_text(encoding="utf-8"))
        tests_passed = int(summary.get("tests_passed", 0))
        tests_total = int(summary.get("tests_total", 0))
        runner_out = str(summary.get("runner_output", ""))
        combined_stdout = "\n".join(part for part in (proc.stdout.strip(), runner_out.strip()) if part)

        td = TaskDirectory(work_path)
        try:
            ver_result = parse_verifier_rewards(td.verifier_dir)
            reward_val = normalized_reward(ver_result)
            reward_src = ver_result.metadata.get("source", "")
        except VerifierError as exc:
            return SandboxExecutionResult(
                passed=False,
                tests_passed=tests_passed,
                tests_total=tests_total,
                score=0.0,
                stdout=combined_stdout,
                stderr=f"{proc.stderr}\nHarbor reward parsing failed: {exc}".strip(),
                duration_ms=duration_ms,
                inspect_score=functional_unittest_scorer(0, tests_total, explanation=str(exc)),
            )

        score_obj = functional_unittest_scorer(
            tests_passed,
            tests_total,
            answer=f"{tests_passed}/{tests_total}",
            metadata={"reward_source": reward_src, "harbor_reward": reward_val},
        )
        passed = tests_total > 0 and tests_passed == tests_total and proc.returncode == 0
        return SandboxExecutionResult(
            passed=passed,
            tests_passed=tests_passed,
            tests_total=tests_total,
            score=score_obj.value,
            stdout=combined_stdout,
            stderr=proc.stderr,
            duration_ms=duration_ms,
            timed_out=False,
            ast_violations=[],
            reward=reward_val,
            reward_source=reward_src,
            inspect_score=score_obj,
            metadata={
                "tests_run": int(summary.get("tests_run", 0)),
                "failures": int(summary.get("failures", 0)),
                "errors": int(summary.get("errors", 0)),
                "skipped": int(summary.get("skipped", 0)),
            },
        )
