# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Wrong code must never be reported as VERIFIED_SUCCESS.

The reproduced case: the model writes wrong code, the repository's only test is too weak to notice,
and the model reviewer says every requirement is met. Everything HORUS can see agrees, and an
independent grader still fails the result.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from horus.cli import main
from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.engines.native_horus import NativeHorusEngine
from horus.protocol.events import AcceptanceState
from horus.quality.acceptance import (
    AcceptanceContractError,
    OperatorAcceptanceTests,
    compute_live_workspace_digest,
    finalize_repository_acceptance,
    independent_evidence_gap,
    run_operator_acceptance_tests,
)
from horus.quality.orchestrator import orchestrate_engineering_task
from horus.quality.procedures import extract_requirement_checklist
from horus.tui.input.composer import ComposerEvent, ComposerState
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.inline import _read_interactive_events, run_interactive_session

OBJECTIVE = "Fix clamp(v, lo, hi) in src/calc.py so the result is never below lo or above hi."
WRONG = "def clamp(v, lo, hi):\n    return min(v, hi)\n"
RIGHT = "def clamp(v, lo, hi):\n    return max(lo, min(v, hi))\n"
WEAK_TEST = "from calc import clamp\n\n\ndef test_upper():\n    assert clamp(9, 0, 5) == 5\n"
ACCEPTANCE = (
    "from calc import clamp\n\n\ndef test_hidden_lower():\n    assert clamp(-1, 0, 5) == 0\n\n\n"
    "def test_hidden_upper():\n    assert clamp(9, 0, 5) == 5\n"
)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "calc.py").write_text("def clamp(v, lo, hi):\n    return v\n", encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(WEAK_TEST, encoding="utf-8")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    return root


@pytest.fixture
def acceptance_file(tmp_path: Path) -> Path:
    path = tmp_path / "graders" / "test_accept_clamp.py"
    path.parent.mkdir()
    path.write_text(ACCEPTANCE, encoding="utf-8")
    return path


def _model(code: str, seen: list[str]) -> Any:
    """A worker that writes `code`, and a reviewer that approves whatever it is shown."""

    def chat(*args: Any, **kwargs: Any) -> dict[str, Any]:
        messages = kwargs.get("messages") or args[1]
        seen.append(json.dumps(messages))
        if "requirement_audit" in seen[-1]:
            body = json.dumps(
                {
                    "verdict": "accepted",
                    "requirement_audit": [
                        {"requirement_id": r["id"], "met": True, "path": "src/calc.py", "symbol": "clamp",
                         "observed": "clamp bounds v", "expected": ""}
                        for r in extract_requirement_checklist(OBJECTIVE)
                    ],
                    "findings": [],
                }
            )
        else:
            body = f"### FILE: src/calc.py\n```python\n{code}```\n"
        return {"content": body, "prompt_eval_count": 1, "eval_count": 1}

    return chat


def _run(repo: Path, code: str, seen: list[str], **kwargs: Any) -> dict[str, Any]:
    chat = _model(code, seen)
    return orchestrate_engineering_task(
        workspace=repo, task_id="clamp", objective=OBJECTIVE, preferred_engine="native_horus",
        preferred_model="fixture", available_models=["fixture"], policy="single", timeout_s=60,
        use_os_sandbox=False, engine_factory=lambda _eid: NativeHorusEngine(chat_fn=chat),
        reviewer_chat_fn=chat, **kwargs,
    )


def test_wrong_code_that_fools_every_internal_check_is_not_verified(repo: Path) -> None:
    res = _run(repo, WRONG, [])
    # The internal checks really were fooled; otherwise this test proves nothing.
    assert res["worker_history"][-1]["det_all_passed"] is True
    assert res["work_orders"][-1]["verdict"] == "accepted"
    assert res["outcome"] == "INDEPENDENT_VERIFICATION_PENDING"
    assert res["accepted"] is False and res["acceptance_receipt"] is None
    assert "no acceptance tests were named" in res["verification_note"]


@pytest.mark.parametrize(
    "body",
    [
        "return min(v, hi)",  # half the fix
        "return 5 if v == 9 else v",  # the test's answer, hard-coded
        "return hi if v > hi else abs(v)",  # right for the first value anyone tries below lo
        "return max(lo, min(v, hi)) if v else v",  # fails only for zero
    ],
)
def test_wrong_code_with_plausible_tests_is_rejected(repo: Path, tmp_path: Path, body: str) -> None:
    graders = tmp_path / "graders"
    graders.mkdir()
    grader = graders / "test_accept_clamp.py"
    grader.write_text(ACCEPTANCE + "\n\ndef test_hidden_zero():\n    assert clamp(0, 1, 5) == 1\n", encoding="utf-8")
    code = f"def clamp(v, lo, hi):\n    {body}\n"
    fooled = _run(repo, code, [])
    assert fooled["worker_history"][-1]["det_all_passed"] is True and fooled["accepted"] is False
    subprocess.run(["git", "checkout", "-q", "--", "."], cwd=repo, check=True)
    res = _run(repo, code, [], acceptance_tests=[grader])
    assert res["outcome"] == "VERIFICATION_FAILURE" and res["accepted"] is False


def test_failing_acceptance_tests_reject_the_work_without_a_second_guess(repo: Path, acceptance_file: Path) -> None:
    seen: list[str] = []
    res = _run(repo, WRONG, seen, acceptance_tests=[acceptance_file])
    assert res["outcome"] == "VERIFICATION_FAILURE" and res["accepted"] is False
    assert res["lifecycle_state"] == "REJECTED"
    assert res["verification_note"].startswith("1 of 2 acceptance tests passed")
    assert "test_hidden_lower" in res["acceptance_failure"]
    assert len(res["worker_history"]) == 1
    assert not any("hidden_lower" in text for text in seen)
    assert not list(repo.rglob("*accept*"))


def test_right_code_is_verified_by_the_acceptance_tests(repo: Path, acceptance_file: Path) -> None:
    seen: list[str] = []
    res = _run(repo, RIGHT, seen, acceptance_tests=[acceptance_file])
    assert res["outcome"] == "VERIFIED_SUCCESS" and res["accepted"] is True
    checks = {c["check"]: c for c in res["acceptance_receipt"]["individual_outcomes"]}
    assert checks["operator_acceptance_tests"]["passed_tests"] == 2
    assert not any("hidden_lower" in text for text in seen)


def test_acceptance_tests_changed_during_the_run_do_not_count(repo: Path, acceptance_file: Path) -> None:
    tests = OperatorAcceptanceTests.read([acceptance_file], repo)
    acceptance_file.write_text("def test_nothing():\n    pass\n", encoding="utf-8")
    res = run_operator_acceptance_tests(repo, tests, task_id="t", use_os_sandbox=False)
    assert res["passed"] is False and res["collected_tests"] == 2


@pytest.mark.parametrize(
    "body",
    [
        "import pytest\n\n\n@pytest.mark.skip\ndef test_a():\n    assert True\n",
        "def helper():\n    pass\n",
        "from calc import not_there\n\n\ndef test_a():\n    assert True\n",
    ],
    ids=["skipped", "no tests", "does not import"],
)
def test_acceptance_tests_that_did_not_run_are_not_a_pass(repo: Path, tmp_path: Path, body: str) -> None:
    path = tmp_path / "test_accept.py"
    path.write_text(body, encoding="utf-8")
    tests = OperatorAcceptanceTests.read([path], repo)
    assert run_operator_acceptance_tests(repo, tests, task_id="t", use_os_sandbox=False)["passed"] is False


def test_acceptance_tests_must_be_out_of_the_models_reach(repo: Path, tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="inside the repository"):
        OperatorAcceptanceTests.read([repo / "tests" / "test_calc.py"], repo)
    with pytest.raises(ValueError, match="not found"):
        OperatorAcceptanceTests.read([tmp_path / "missing.py"], repo)


@pytest.mark.parametrize("name", ["conftest.py", "tests/conftest.py", "pyproject.toml", "pytest.ini"])
def test_changes_to_the_test_setup_are_not_verified(name: str) -> None:
    gap = independent_evidence_gap(protected_tests=["tests/test_a.py"], operator_tests=None, changed_files=["src/a.py", name])
    assert name in gap
    assert not independent_evidence_gap(protected_tests=["tests/test_a.py"], operator_tests=None, changed_files=["src/a.py"])


def test_no_caller_can_mint_a_receipt_without_independent_evidence(repo: Path) -> None:
    digest, _ = compute_live_workspace_digest(repo)
    with pytest.raises(AcceptanceContractError) as exc:
        finalize_repository_acceptance(
            repo, task_id="t", objective=OBJECTIVE, initial_workspace_sha256=digest, use_os_sandbox=False
        )
    assert exc.value.code == "no_independent_evidence"


@pytest.fixture
def controller(repo: Path, tmp_path: Path) -> Any:
    ctrl = HorusRuntimeController(repo=repo, mode="headless", db_path=tmp_path / "h.db", use_os_sandbox=False)
    yield ctrl
    ctrl.close()


def test_verify_command_reports_checks_not_success(repo: Path, controller: HorusRuntimeController) -> None:
    (repo / "src" / "calc.py").write_text(WRONG, encoding="utf-8")
    assert controller.run_independent_verify()["accepted"] is True  # the weak test passes
    assert controller.state.acceptance_state == AcceptanceState.INTERNAL_CHECKS_PASSED


def test_console_shows_pending_work_as_pending(controller: HorusRuntimeController, monkeypatch: pytest.MonkeyPatch) -> None:
    result = {"outcome": "INDEPENDENT_VERIFICATION_PENDING", "accepted": False, "work_orders": []}
    monkeypatch.setattr("horus.tui.runtime.orchestrate_engineering_task", lambda **_kw: dict(result))
    controller.dispatch_procedure_work(OBJECTIVE)
    assert controller.state.acceptance_state == AcceptanceState.INDEPENDENT_VERIFICATION_PENDING


def test_command_refuses_unusable_acceptance_tests(repo: Path, capsys: pytest.CaptureFixture[str]) -> None:
    inside = str(repo / "tests" / "test_calc.py")
    assert main(["run", "--procedure", "--repo", str(repo), "--accept-with", inside, OBJECTIVE]) == 2
    assert "inside the repository" in capsys.readouterr().err
    assert main(["run", "--repo", str(repo), "--accept-with", inside, OBJECTIVE]) == 2
    assert "needs --procedure" in capsys.readouterr().err


def _loop(repo: Path, tmp_path: Path, reply: Any) -> Any:
    turns = iter(range(100))
    _, stats = run_loop(
        repo=repo, objective=OBJECTIVE, model="fixture", session=Session(tmp_path / "s.jsonl", task="t", model="fixture"),
        max_turns=30, chat_fn=lambda *_a, **_k: reply(next(turns)),
    )
    return stats


def test_loop_stops_when_tool_calls_go_in_circles(repo: Path, tmp_path: Path) -> None:
    paths = ("src/calc.py", "tests/test_calc.py")

    def reply(turn: int) -> dict[str, Any]:
        call = {"function": {"name": "read_file", "arguments": {"path": paths[turn % 2]}}}
        return {"content": "", "tool_calls": [call]}

    stats = _loop(repo, tmp_path, reply)
    assert stats.failure_class in {"periodic_tool_cycle", "repeated_identical_calls"}
    assert stats.turns <= 10


def test_loop_stops_when_the_model_repeats_itself(repo: Path, tmp_path: Path) -> None:
    line = "I am going to look at the clamp function in the calc module now. "
    stats = _loop(repo, tmp_path, lambda _turn: {"content": line * 40, "tool_calls": []})
    assert stats.failure_class and "chant" in stats.failure_class
    assert stats.turns == 1


@pytest.mark.parametrize("sandbox", [False, True])
@pytest.mark.parametrize("runner", ["procedure", "baseline", "engine", "reviewer", "verifier"])
def test_tests_judge_the_code_on_disk_not_a_cached_copy(
    repo: Path, monkeypatch: pytest.MonkeyPatch, runner: str, sandbox: bool
) -> None:
    from horus.engine.s9_native import _run_pytest
    from horus.quality.pqe import _run_pytest_targets
    from horus.quality.procedures import run_baseline_reproduction
    from horus.quality.test_engineer import _run_pytest_isolated
    from horus.verifier import run_independent_verification

    run = {
        "procedure": lambda: _run_pytest_targets(repo, use_os_sandbox=sandbox)[0],
        "baseline": lambda: run_baseline_reproduction(repo, use_os_sandbox=sandbox)["passed"],
        "engine": lambda: _run_pytest(repo, use_os_sandbox=sandbox)[0],
        "reviewer": lambda: _run_pytest_isolated(repo, ["tests/test_calc.py"], use_os_sandbox=sandbox)[0] == 0,
        "verifier": lambda: run_independent_verification(repo, task_id="t", use_os_sandbox=sandbox).outcome_class == "passed",
    }[runner]
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.delenv("PYTHONPYCACHEPREFIX", raising=False)
    monkeypatch.setenv("PYTHONPATH", str(repo / "src"))
    source = repo / "src" / "calc.py"
    source.write_text("def clamp(v, lo, hi):\n    return 5\n", encoding="utf-8")
    os.utime(source, (1_700_000_000, 1_700_000_000))
    # The operator ran this code before HORUS started, so a compiled copy is already there.
    subprocess.run([sys.executable, "-c", "import calc"], check=True)
    assert list((repo / "src" / "__pycache__").glob("calc*.pyc"))
    assert run() is True
    source.write_text("def clamp(v, lo, hi):\n    return 6\n", encoding="utf-8")  # same size, same second
    os.utime(source, (1_700_000_000, 1_700_000_000))
    assert run() is False


def test_ctrl_c_as_a_signal_clears_the_typed_text(controller: HorusRuntimeController, monkeypatch: pytest.MonkeyPatch) -> None:
    left_over: list[str] = []

    def read(composer: Any, **_kw: Any) -> list[ComposerEvent]:
        left_over.append(composer.current_text())
        if len(left_over) == 1:
            composer.insert_text("/ver")
            raise KeyboardInterrupt
        return [ComposerEvent(kind="eof")]

    monkeypatch.setattr("horus.tui.views.inline._read_interactive_events", read)
    run_interactive_session(controller, force_plain=True, output_fn=lambda _text: None)
    assert left_over == ["", ""]


def test_ctrl_c_during_a_running_job_keeps_the_session(controller: HorusRuntimeController, monkeypatch: pytest.MonkeyPatch) -> None:
    def interrupted(*_a: Any, **_kw: Any) -> dict[str, Any]:
        raise KeyboardInterrupt

    monkeypatch.setattr(controller, "run_conversational_objective", interrupted)
    shown: list[str] = []
    run_interactive_session(
        controller, force_plain=True, scripted_inputs=["fix the bug", "/model other:latest"], output_fn=shown.append
    )
    text = "\n".join(shown)
    assert "Interrupted" in text
    assert controller.model == "other:latest"


def test_ctrl_c_pressed_between_two_reads_is_kept_as_a_key(monkeypatch: pytest.MonkeyPatch) -> None:
    termios = pytest.importorskip("termios")
    master, slave = os.openpty()
    with os.fdopen(slave, "r", encoding="utf-8") as terminal:
        monkeypatch.setattr("sys.stdin", terminal)
        normal = termios.tcgetattr(slave)
        composer = ComposerState()

        def read(keys: bytes) -> list[str]:
            os.write(master, keys)
            events = _read_interactive_events(
                composer, prompt_str="", emit_fn=lambda _t: None, use_raw_tty=True, normal_mode=normal
            )
            return [ev.kind for ev in events]

        assert read(b"/ver\t") == ["complete"]
        between = termios.tcgetattr(slave)
        assert not between[3] & termios.ISIG
        assert between[1] == normal[1]
        assert read(b"\x03") == ["interrupt"]
        composer.clear()
        assert read(b"hello\r") == ["submit"]
        assert termios.tcgetattr(slave)[3] & termios.ISIG  # a running job can be stopped
    os.close(master)
