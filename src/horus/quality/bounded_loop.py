# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase C bounded improvement controller with strict freeze and regression gates."""

from __future__ import annotations

import hashlib
import json
import shlex
import subprocess
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Callable

from horus.engine.bridge_receipts import jcs_dumps

MAX_ITERATIONS_HARD = 15
MAX_FAILED_ATTEMPTS_PER_DEFECT_HARD = 2


class StopReason(StrEnum):
    """Explicit bounded-controller termination states."""

    CRITERIA_MET = "CRITERIA_MET"
    NO_JUSTIFIED_IMPROVEMENT = "NO_JUSTIFIED_IMPROVEMENT"
    APPROVAL_NEEDED = "APPROVAL_NEEDED"
    MAX_ITERATIONS_REACHED = "MAX_ITERATIONS_REACHED"
    DEFECT_ATTEMPT_LIMIT_REACHED = "DEFECT_ATTEMPT_LIMIT_REACHED"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    FROZEN_VIOLATION = "FROZEN_VIOLATION"
    MISSING_ACCESS = "MISSING_ACCESS"


class ControllerError(RuntimeError):
    """Raised when controller bounds, budgets, or frozen contracts are invalid."""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _snapshot_file(path: Path) -> bytes | None:
    return path.read_bytes() if path.exists() else None


def _restore_file(path: Path, content: bytes | None) -> None:
    if content is None:
        if path.exists():
            path.unlink()
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)


def _format_metric(value: float | int) -> int | float:
    if isinstance(value, bool):
        raise ControllerError("metric value must be numeric, not bool")
    return value if isinstance(value, int) else round(float(value), 9)


@dataclass
class IterationRecord:
    """Single logged bounded-controller experiment record."""

    iteration: int
    defect_id: str
    hypothesis: str
    metric_name: str
    higher_is_better: bool
    before: int | float
    after: int | float
    diff_sha256: str
    targeted_rc: int
    regression_rc: int
    kept: bool
    elapsed_s: float
    tokens_used_delta: int
    stop_reason: str | None
    timestamp: str
    prev_sha256: str
    entry_sha256: str = ""


@dataclass
class BoundedImprovementController:
    """Bounded Inspect -> Hypothesize -> Minimal Change -> Verify -> Keep/Revert loop."""

    repo_root: Path
    log_path: Path
    frozen_paths: list[Path]
    frozen_regression_cmd: list[str]
    wall_clock_budget_s: float = 600.0
    token_budget: int = 100_000
    max_iterations: int = MAX_ITERATIONS_HARD
    max_failed_attempts_per_defect: int = MAX_FAILED_ATTEMPTS_PER_DEFECT_HARD
    command_timeout_s: float = 300.0
    _started_monotonic: float = field(init=False, repr=False)
    _frozen_snapshots: dict[Path, bytes] = field(init=False, repr=False)
    _frozen_hashes: dict[Path, str] = field(init=False, repr=False)
    iterations_run: int = field(default=0, init=False)
    tokens_used: int = field(default=0, init=False)
    failed_attempts: dict[str, int] = field(default_factory=dict, init=False)
    stopped: bool = field(default=False, init=False)
    stop_reason: StopReason | None = field(default=None, init=False)

    def __post_init__(self) -> None:
        self.repo_root = Path(self.repo_root).resolve()
        self.log_path = Path(self.log_path).resolve()
        if self.max_iterations < 1 or self.max_iterations > MAX_ITERATIONS_HARD:
            raise ControllerError(f"max_iterations must be in [1, {MAX_ITERATIONS_HARD}]")
        if (
            self.max_failed_attempts_per_defect < 1
            or self.max_failed_attempts_per_defect > MAX_FAILED_ATTEMPTS_PER_DEFECT_HARD
        ):
            raise ControllerError(
                f"max_failed_attempts_per_defect must be in [1, {MAX_FAILED_ATTEMPTS_PER_DEFECT_HARD}]"
            )
        if self.wall_clock_budget_s <= 0 or self.token_budget <= 0:
            raise ControllerError("wall_clock_budget_s and token_budget must be positive")
        if not self.frozen_regression_cmd:
            raise ControllerError("frozen_regression_cmd must not be empty")

        self._started_monotonic = time.monotonic()
        self_path = Path(__file__).resolve()
        deduped = {self_path} | {Path(p).resolve() for p in self.frozen_paths}
        self._frozen_snapshots = {}
        self._frozen_hashes = {}
        for fpath in sorted(deduped):
            if not fpath.is_file():
                raise ControllerError(f"frozen path does not exist: {fpath}")
            raw = fpath.read_bytes()
            self._frozen_snapshots[fpath] = raw
            self._frozen_hashes[fpath] = _sha256_bytes(raw)
        self.frozen_paths = sorted(deduped)

    def _prev_entry_sha256(self) -> str:
        if not self.log_path.is_file():
            return "0" * 64
        lines = [ln.strip() for ln in self.log_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        if not lines:
            return "0" * 64
        last = json.loads(lines[-1])
        return str(last["entry_sha256"])

    def _verify_frozen_intact(self) -> bool:
        for fpath, expected in self._frozen_hashes.items():
            if not fpath.is_file() or _sha256_bytes(fpath.read_bytes()) != expected:
                return False
        return True

    def _restore_frozen(self) -> None:
        for fpath, raw in self._frozen_snapshots.items():
            _restore_file(fpath, raw)

    def _run_cmd(self, argv: list[str]) -> tuple[int, str]:
        from horus.verifier import governed_verification

        # Under a profile or a mission the command is authorized and contained; a refusal is exit 126.
        guarded = governed_verification(argv, self.repo_root, use_os_sandbox=True, timeout_s=self.command_timeout_s)
        if guarded is not None:
            rc, stdout, stderr, _meta = guarded
            return rc, ((stdout or "") + ("\n" + stderr if stderr else "")).strip()
        proc = subprocess.run(
            argv,
            cwd=str(self.repo_root),
            capture_output=True,
            text=True,
            timeout=self.command_timeout_s,
            check=False,
        )
        out = ((proc.stdout or "") + ("\n" + proc.stderr if proc.stderr else "")).strip()
        return proc.returncode, out

    def _preflight(self, defect_id: str, estimated_tokens: int) -> StopReason | None:
        if self.stopped:
            return self.stop_reason or StopReason.NO_JUSTIFIED_IMPROVEMENT
        if self.iterations_run >= self.max_iterations:
            return StopReason.MAX_ITERATIONS_REACHED
        if self.failed_attempts.get(defect_id, 0) >= self.max_failed_attempts_per_defect:
            return StopReason.DEFECT_ATTEMPT_LIMIT_REACHED
        if (time.monotonic() - self._started_monotonic) > self.wall_clock_budget_s:
            return StopReason.BUDGET_EXCEEDED
        if estimated_tokens < 0 or (self.tokens_used + estimated_tokens) > self.token_budget:
            return StopReason.BUDGET_EXCEEDED
        if not self._verify_frozen_intact():
            self._restore_frozen()
            return StopReason.FROZEN_VIOLATION
        return None

    def stop(self, reason: StopReason) -> None:
        """Record an explicit stop state (e.g. CRITERIA_MET or APPROVAL_NEEDED)."""
        self.stopped = True
        self.stop_reason = reason

    def run_iteration(
        self,
        *,
        defect_id: str,
        hypothesis: str,
        metric_name: str,
        higher_is_better: bool,
        target_files: list[Path],
        apply_fn: Callable[[], None],
        targeted_test_cmd: list[str],
        measure_fn: Callable[[], int | float],
        estimated_tokens: int = 1_000,
    ) -> IterationRecord:
        """Execute one bounded controller step and keep/revert strictly by gate & metric."""
        blocked = self._preflight(defect_id, estimated_tokens)
        if blocked is not None:
            self.stop(blocked)
            raise ControllerError(f"controller stopped: {blocked.value}")
        if not hypothesis.strip() or not metric_name.strip() or not defect_id.strip():
            raise ControllerError("defect_id, hypothesis, and metric_name must be non-empty")
        if not targeted_test_cmd:
            raise ControllerError("targeted_test_cmd must not be empty")

        resolved_targets = [Path(p).resolve() for p in target_files]
        frozen_set = set(self._frozen_hashes)
        if any(t in frozen_set for t in resolved_targets):
            self.stop(StopReason.FROZEN_VIOLATION)
            raise ControllerError(f"refusing to target frozen file under {StopReason.FROZEN_VIOLATION.value}")

        t0 = time.monotonic()
        before_val = _format_metric(measure_fn())
        snapshots = {t: _snapshot_file(t) for t in resolved_targets}

        try:
            apply_fn()
        except Exception:
            for t, raw in snapshots.items():
                _restore_file(t, raw)
            raise

        diff_payload = {
            str(t.relative_to(self.repo_root) if t.is_relative_to(self.repo_root) else t): {
                "before_sha256": _sha256_bytes(snapshots[t]) if snapshots[t] is not None else None,
                "after_sha256": _sha256_bytes(t.read_bytes()) if t.is_file() else None,
            }
            for t in resolved_targets
        }
        diff_sha256 = hashlib.sha256(jcs_dumps(diff_payload)).hexdigest()

        if not self._verify_frozen_intact():
            self._restore_frozen()
            for t, raw in snapshots.items():
                _restore_file(t, raw)
            self.stop(StopReason.FROZEN_VIOLATION)
            raise ControllerError("candidate mutation altered a frozen file; rolled back")

        targeted_rc, _ = self._run_cmd(targeted_test_cmd)
        regression_rc, _ = self._run_cmd(self.frozen_regression_cmd)
        after_val = _format_metric(measure_fn())

        if not self._verify_frozen_intact():
            self._restore_frozen()
            for t, raw in snapshots.items():
                _restore_file(t, raw)
            self.stop(StopReason.FROZEN_VIOLATION)
            raise ControllerError("verification step altered a frozen file; rolled back")

        improved = (after_val > before_val) if higher_is_better else (after_val < before_val)
        kept = bool(targeted_rc == 0 and regression_rc == 0 and improved)

        if not kept:
            for t, raw in snapshots.items():
                _restore_file(t, raw)
            self.failed_attempts[defect_id] = self.failed_attempts.get(defect_id, 0) + 1

        self.iterations_run += 1
        self.tokens_used += estimated_tokens
        elapsed_s = round(time.monotonic() - t0, 4)

        stop_after: StopReason | None = None
        if not kept and self.failed_attempts.get(defect_id, 0) >= self.max_failed_attempts_per_defect:
            stop_after = StopReason.DEFECT_ATTEMPT_LIMIT_REACHED
            self.stop(stop_after)
        elif self.iterations_run >= self.max_iterations:
            stop_after = StopReason.MAX_ITERATIONS_REACHED
            self.stop(stop_after)

        prev_sha = self._prev_entry_sha256()
        body = {
            "iteration": self.iterations_run,
            "defect_id": defect_id,
            "hypothesis": hypothesis,
            "metric_name": metric_name,
            "higher_is_better": higher_is_better,
            "before": before_val,
            "after": after_val,
            "diff_sha256": diff_sha256,
            "targeted_cmd": shlex.join(targeted_test_cmd),
            "targeted_rc": targeted_rc,
            "regression_rc": regression_rc,
            "kept": kept,
            "elapsed_s": elapsed_s,
            "tokens_used_delta": estimated_tokens,
            "stop_reason": stop_after.value if stop_after else None,
            "timestamp": datetime.now(UTC).isoformat(),
            "prev_sha256": prev_sha,
        }
        entry_sha = hashlib.sha256(jcs_dumps(body)).hexdigest()
        body["entry_sha256"] = entry_sha
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(body, sort_keys=True) + "\n")

        return IterationRecord(
            iteration=self.iterations_run,
            defect_id=defect_id,
            hypothesis=hypothesis,
            metric_name=metric_name,
            higher_is_better=higher_is_better,
            before=before_val,
            after=after_val,
            diff_sha256=diff_sha256,
            targeted_rc=targeted_rc,
            regression_rc=regression_rc,
            kept=kept,
            elapsed_s=elapsed_s,
            tokens_used_delta=estimated_tokens,
            stop_reason=stop_after.value if stop_after else None,
            timestamp=body["timestamp"],
            prev_sha256=prev_sha,
            entry_sha256=entry_sha,
        )


def verify_loop_log(log_path: Path) -> int:
    """Verify hash-chain integrity of a reports/loop_log.jsonl file."""
    if not log_path.is_file():
        return 0
    prev = "0" * 64
    count = 0
    for lineno, line in enumerate(log_path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("prev_sha256") != prev:
            raise ControllerError(f"broken prev_sha256 chain at line {lineno}")
        recorded = obj.pop("entry_sha256", None)
        expected = hashlib.sha256(jcs_dumps(obj)).hexdigest()
        if recorded != expected:
            raise ControllerError(f"entry digest mismatch at line {lineno}")
        prev = expected
        count += 1
    return count
