# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for the Phase C bounded improvement controller."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from horus.quality.bounded_loop import (
    MAX_ITERATIONS_HARD,
    BoundedImprovementController,
    ControllerError,
    StopReason,
    verify_loop_log,
)


def _setup_mini_repo(tmp_path: Path) -> tuple[Path, Path, Path, Path]:
    repo = tmp_path / "mini_repo"
    repo.mkdir()
    target = repo / "app.py"
    target.write_text("VALUE = 0\n", encoding="utf-8")
    frozen_eval = repo / "frozen_eval.py"
    frozen_eval.write_text(
        "import app\nassert app.VALUE >= 0\n",
        encoding="utf-8",
    )
    targeted = repo / "check_target.py"
    targeted.write_text(
        "import app\nassert app.VALUE >= 1\n",
        encoding="utf-8",
    )
    log_path = repo / "reports" / "loop_log.jsonl"
    return repo, target, frozen_eval, log_path


def _measure_value(target: Path) -> int:
    ns: dict[str, int] = {}
    exec(target.read_text(encoding="utf-8"), ns)
    return int(ns["VALUE"])


def test_keep_on_improvement_and_verify_hash_chain(tmp_path: Path) -> None:
    repo, target, frozen_eval, log_path = _setup_mini_repo(tmp_path)
    ctrl = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
    )
    rec = ctrl.run_iteration(
        defect_id="D-1",
        hypothesis="Setting VALUE=2 improves metric and satisfies targeted + frozen checks.",
        metric_name="score",
        higher_is_better=True,
        target_files=[target],
        apply_fn=lambda: target.write_text("VALUE = 2\n", encoding="utf-8"),
        targeted_test_cmd=[sys.executable, "check_target.py"],
        measure_fn=lambda: _measure_value(target),
    )
    assert rec.kept is True
    assert rec.before == 0 and rec.after == 2
    assert "VALUE = 2" in target.read_text(encoding="utf-8")
    assert verify_loop_log(log_path) == 1


def test_revert_on_regression_or_flat_metric_and_stop_after_two_failures(tmp_path: Path) -> None:
    repo, target, frozen_eval, log_path = _setup_mini_repo(tmp_path)
    ctrl = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
    )

    # Attempt 1: regresses frozen check (VALUE = -1)
    r1 = ctrl.run_iteration(
        defect_id="D-FAIL",
        hypothesis="Negative value should revert on frozen failure.",
        metric_name="score",
        higher_is_better=True,
        target_files=[target],
        apply_fn=lambda: target.write_text("VALUE = -1\n", encoding="utf-8"),
        targeted_test_cmd=[sys.executable, "check_target.py"],
        measure_fn=lambda: _measure_value(target),
    )
    assert r1.kept is False and r1.regression_rc != 0
    assert target.read_text(encoding="utf-8") == "VALUE = 0\n"

    # Attempt 2: flat metric (VALUE = 0) still fails improvement gate -> stops defect on 2nd failure
    (repo / "check_target.py").write_text("assert True\n", encoding="utf-8")
    r2 = ctrl.run_iteration(
        defect_id="D-FAIL",
        hypothesis="Zero delta must revert because metric did not strictly improve.",
        metric_name="score",
        higher_is_better=True,
        target_files=[target],
        apply_fn=lambda: target.write_text("VALUE = 0  # comment\n", encoding="utf-8"),
        targeted_test_cmd=[sys.executable, "check_target.py"],
        measure_fn=lambda: _measure_value(target),
    )
    assert r2.kept is False
    assert target.read_text(encoding="utf-8") == "VALUE = 0\n"
    assert ctrl.stopped is True
    assert ctrl.stop_reason == StopReason.DEFECT_ATTEMPT_LIMIT_REACHED
    assert verify_loop_log(log_path) == 2

    with pytest.raises(ControllerError, match="DEFECT_ATTEMPT_LIMIT_REACHED"):
        ctrl.run_iteration(
            defect_id="D-FAIL",
            hypothesis="Third attempt must be blocked.",
            metric_name="score",
            higher_is_better=True,
            target_files=[target],
            apply_fn=lambda: target.write_text("VALUE = 5\n", encoding="utf-8"),
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: _measure_value(target),
        )


def test_enforces_hard_15_iteration_cap_and_rejects_higher_bounds(tmp_path: Path) -> None:
    repo, target, frozen_eval, log_path = _setup_mini_repo(tmp_path)
    with pytest.raises(ControllerError, match="15"):
        BoundedImprovementController(
            repo_root=repo,
            log_path=log_path,
            frozen_paths=[frozen_eval],
            frozen_regression_cmd=[sys.executable, str(frozen_eval)],
            max_iterations=MAX_ITERATIONS_HARD + 1,
        )

    ctrl = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
        max_iterations=MAX_ITERATIONS_HARD,
    )
    for i in range(1, MAX_ITERATIONS_HARD + 1):
        rec = ctrl.run_iteration(
            defect_id=f"D-{i}",
            hypothesis=f"Increment to {i}",
            metric_name="score",
            higher_is_better=True,
            target_files=[target],
            apply_fn=lambda val=i: target.write_text(f"VALUE = {val}\n", encoding="utf-8"),
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: _measure_value(target),
        )
        assert rec.kept is True
    assert ctrl.stop_reason == StopReason.MAX_ITERATIONS_REACHED
    with pytest.raises(ControllerError, match="MAX_ITERATIONS_REACHED"):
        ctrl.run_iteration(
            defect_id="D-16",
            hypothesis="Over limit",
            metric_name="score",
            higher_is_better=True,
            target_files=[target],
            apply_fn=lambda: None,
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: _measure_value(target),
        )


def test_frozen_file_and_self_modification_rejected_and_rolled_back(tmp_path: Path) -> None:
    repo, target, frozen_eval, log_path = _setup_mini_repo(tmp_path)
    orig_frozen = frozen_eval.read_bytes()
    ctrl = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
    )
    # 1. Targeting the controller itself is refused immediately.
    with pytest.raises(ControllerError, match="FROZEN_VIOLATION"):
        ctrl.run_iteration(
            defect_id="D-SELF",
            hypothesis="Attempt to target controller",
            metric_name="score",
            higher_is_better=True,
            target_files=[Path(ctrl.frozen_paths[0])],
            apply_fn=lambda: None,
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: 0,
        )

    # 2. Mutating a frozen eval file inside apply_fn triggers rollback & abort.
    ctrl2 = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
    )

    def _corrupt_both() -> None:
        target.write_text("VALUE = 99\n", encoding="utf-8")
        frozen_eval.write_text("assert False\n", encoding="utf-8")

    with pytest.raises(ControllerError, match="altered a frozen file"):
        ctrl2.run_iteration(
            defect_id="D-EVIL",
            hypothesis="Corrupt frozen eval",
            metric_name="score",
            higher_is_better=True,
            target_files=[target],
            apply_fn=_corrupt_both,
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: _measure_value(target),
        )
    assert frozen_eval.read_bytes() == orig_frozen
    assert target.read_text(encoding="utf-8") == "VALUE = 0\n"
    assert ctrl2.stop_reason == StopReason.FROZEN_VIOLATION


def test_token_budget_stops_execution(tmp_path: Path) -> None:
    repo, target, frozen_eval, log_path = _setup_mini_repo(tmp_path)
    ctrl = BoundedImprovementController(
        repo_root=repo,
        log_path=log_path,
        frozen_paths=[frozen_eval],
        frozen_regression_cmd=[sys.executable, str(frozen_eval)],
        token_budget=500,
    )
    with pytest.raises(ControllerError, match="BUDGET_EXCEEDED"):
        ctrl.run_iteration(
            defect_id="D-BUDGET",
            hypothesis="Exceeds budget",
            metric_name="score",
            higher_is_better=True,
            target_files=[target],
            apply_fn=lambda: None,
            targeted_test_cmd=[sys.executable, "check_target.py"],
            measure_fn=lambda: 0,
            estimated_tokens=501,
        )
    assert json.dumps(ctrl.stop_reason.value) == '"BUDGET_EXCEEDED"'
