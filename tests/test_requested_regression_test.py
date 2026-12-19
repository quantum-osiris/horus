# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""When the operator asks for a regression test, the result must contain one that detects the defect.

Reproduced on Beta (2026-12-19): asked to "add a regression test that would have caught this",
the worker repaired the code, added no test, and HORUS still reported VERIFIED_SUCCESS because the
hidden acceptance tests passed.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from horus.engines.native_horus import NativeHorusEngine
from horus.quality.acceptance import required_tests_detect_original
from horus.quality.orchestrator import orchestrate_engineering_task
from horus.quality.procedures import (
    extract_requirement_checklist,
    objective_requests_regression_test,
    requested_regression_tests,
)

OBJECTIVE = (
    "Fix clamp(v, lo, hi) in src/calc.py so the result is never below lo or above hi. "
    "Add a regression test that would have caught this."
)
ORIGINAL = "def clamp(v, lo, hi):\n    return min(v, hi)\n"
FIXED = "def clamp(v, lo, hi):\n    return max(lo, min(v, hi))\n"
DETECTS = "from calc import clamp\n\n\ndef test_lower_bound():\n    assert clamp(-1, 0, 5) == 0\n\n\ndef test_upper_bound():\n    assert clamp(9, 0, 5) == 5\n"
BLIND = "from calc import clamp\n\n\ndef test_inside():\n    assert clamp(3, 0, 5) == 3\n\n\ndef test_upper_bound():\n    assert clamp(9, 0, 5) == 5\n"
HIDDEN = "from calc import clamp\n\n\ndef test_hidden_lower():\n    assert clamp(-4, -2, 2) == -2\n"


@pytest.mark.parametrize(
    ("objective", "asks"),
    [
        (OBJECTIVE, True),
        ("Repair parse_date and write tests that would have caught the timezone bug.", True),
        ("Add a failing test first, then fix it.", True),
        ("Do not change the tests. Add a regression test for the overflow.", True),
        ("Fix the off-by-one in paginate().", False),
        ("Make sure the existing tests keep passing.", False),
        ("Do not add tests; just fix the import.", False),
        ("Fix it without writing new tests.", False),
        ("No new tests are needed.", False),
        ("Make it work with the tests in CI.", False),
    ],
)
def test_recognizes_when_a_test_is_asked_for(objective: str, asks: bool) -> None:
    assert objective_requests_regression_test(objective) is asks


def test_names_a_new_test_file_in_the_repositorys_test_folder(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    obj = "Removing too much must raise InsufficientStock. Add a regression test."
    assert requested_regression_tests(obj, tmp_path) == ["tests/test_insufficient_stock_regression.py"]
    (tmp_path / "tests" / "test_insufficient_stock_regression.py").write_text("", encoding="utf-8")
    assert requested_regression_tests(obj, tmp_path) == ["tests/test_insufficient_stock_regression_2.py"]
    named = "Fix the overflow and add tests in tests/test_overflow.py."
    assert requested_regression_tests(named, tmp_path) == ["tests/test_overflow.py"]
    assert requested_regression_tests("Fix the overflow.", tmp_path) == []


def _workspace(tmp_path: Path) -> tuple[Path, dict[str, bytes]]:
    ws = tmp_path / "ws"
    (ws / "tests").mkdir(parents=True)
    (ws / "calc.py").write_text(FIXED, encoding="utf-8")
    return ws, {"calc.py": ORIGINAL.encode()}


@pytest.mark.parametrize(
    ("body", "passed", "baseline_rc"),
    [
        (DETECTS, True, 1),  # fails on the original with a failing assertion, passes on the fix
        (BLIND, False, 0),  # passes on the original too: it cannot detect the defect
        ("from calc import clamp, helper\n\n\ndef test_x():\n    assert helper()\n", False, 2),  # import error
    ],
)
def test_a_required_test_must_fail_on_the_original_for_the_right_reason(
    tmp_path: Path, body: str, passed: bool, baseline_rc: int
) -> None:
    ws, original = _workspace(tmp_path)
    if baseline_rc == 2:
        (ws / "calc.py").write_text(FIXED + "\n\ndef helper():\n    return True\n", encoding="utf-8")
    (ws / "tests" / "test_clamp_regression.py").write_text(body, encoding="utf-8")
    (result,) = required_tests_detect_original(
        ws, ["tests/test_clamp_regression.py"], original, ["calc.py", "tests/test_clamp_regression.py"],
        use_os_sandbox=False,
    )
    assert (result["passed"], result["baseline_rc"]) == (passed, baseline_rc)
    assert result["repaired_rc"] == (0 if baseline_rc != 2 else 0)


def test_files_the_repair_created_are_absent_from_the_original_run(tmp_path: Path) -> None:
    ws, original = _workspace(tmp_path)
    (ws / "bounds.py").write_text("LOW = 0\n", encoding="utf-8")
    (ws / "tests" / "test_clamp_regression.py").write_text(
        "from bounds import LOW\nfrom calc import clamp\n\n\ndef test_lower():\n    assert clamp(-1, LOW, 5) == LOW\n",
        encoding="utf-8",
    )
    (result,) = required_tests_detect_original(
        ws, ["tests/test_clamp_regression.py"], original, ["calc.py", "bounds.py"], use_os_sandbox=False
    )
    assert result["baseline_rc"] == 2 and result["passed"] is False  # bounds.py did not exist before the task


# -- through the dispatcher, with a scripted worker and an approving reviewer


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "src" / "calc.py").write_text(ORIGINAL, encoding="utf-8")
    (root / "tests" / "test_calc.py").write_text(
        "from calc import clamp\n\n\ndef test_upper():\n    assert clamp(9, 0, 5) == 5\n", encoding="utf-8"
    )
    (root / "conftest.py").write_text("import sys, pathlib\nsys.path.insert(0, str(pathlib.Path(__file__).parent / 'src'))\n")
    for cmd in (["init", "-q"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "base"]):
        subprocess.run(["git", *cmd], cwd=root, check=True)
    return root


def _chat(test_body: str | None, seen: list[str]) -> Any:
    """Writes FIXED as the source, `test_body` when asked for the regression test, approves every review."""

    def chat(*args: Any, **kwargs: Any) -> dict[str, Any]:
        messages = kwargs.get("messages") or args[1]
        text = json.dumps(messages)
        seen.append(text)
        if "requirement_audit" in text:
            body = json.dumps({
                "verdict": "accepted",
                "requirement_audit": [
                    {"requirement_id": r["id"], "met": True, "path": "src/calc.py", "symbol": "clamp",
                     "observed": "clamp bounds v", "expected": ""}
                    for r in extract_requirement_checklist(OBJECTIVE)
                ],
                "findings": [],
            })
        elif "Emit ONLY the required pytest regression test file" in text:
            target = text.split("Emit ONLY the required pytest regression test file(s): ['", 1)[1].split("'", 1)[0]
            body = f"### FILE: {target}\n```python\n{test_body}```\n" if test_body else "I could not write a test."
        else:
            body = f"### FILE: src/calc.py\n```python\n{FIXED}```\n"
        return {"content": body, "prompt_eval_count": 1, "eval_count": 1}

    return chat


def _run(repo: Path, hidden: Path, test_body: str | None) -> dict[str, Any]:
    chat = _chat(test_body, [])
    return orchestrate_engineering_task(
        workspace=repo, task_id="clamp", objective=OBJECTIVE, preferred_engine="native_horus",
        preferred_model="fixture", available_models=["fixture"], policy="single", timeout_s=60,
        use_os_sandbox=False, engine_factory=lambda _eid: NativeHorusEngine(chat_fn=chat),
        reviewer_chat_fn=chat, acceptance_tests=[hidden], max_revisions=1,
    )


@pytest.fixture
def hidden(tmp_path: Path) -> Path:
    path = tmp_path / "graders" / "test_accept_clamp.py"
    path.parent.mkdir()
    path.write_text(HIDDEN, encoding="utf-8")
    return path


def _checks(res: dict[str, Any]) -> dict[str, Any]:
    receipt = res.get("acceptance_receipt") or {}
    return {c["check"]: c for c in receipt.get("individual_outcomes") or []}


def test_a_repair_without_the_requested_test_is_not_verified(repo: Path, hidden: Path) -> None:
    res = _run(repo, hidden, None)
    assert res["outcome"] != "VERIFIED_SUCCESS" and res["accepted"] is False
    (required,) = requested_regression_tests(OBJECTIVE, repo)
    defects = [d for wo in res["work_orders"] for d in wo.get("defects") or []]
    assert any(required in d["authorized_modification_scope"] and "regression test" in d["observed"].lower()
               for d in defects), defects
    assert (repo / "src" / "calc.py").read_text(encoding="utf-8") == FIXED  # the repair itself is kept for review


def test_a_test_that_cannot_detect_the_defect_is_not_verified(repo: Path, hidden: Path) -> None:
    res = _run(repo, hidden, BLIND)
    assert res["outcome"] != "VERIFIED_SUCCESS" and res["accepted"] is False
    defects = [d for wo in res["work_orders"] for d in wo.get("defects") or []]
    assert any("cannot detect the defect" in d["observed"] for d in defects), defects


def test_a_repair_with_a_test_that_detects_the_defect_is_verified(repo: Path, hidden: Path) -> None:
    res = _run(repo, hidden, DETECTS)
    assert res["outcome"] == "VERIFIED_SUCCESS", res.get("work_orders")
    check = _checks(res)["required_tests_detect_original_defect"]
    assert check["passed"] is True and check["tests"][0]["baseline_rc"] == 1
    assert any(p.name.startswith("test_clamp_calc_regression") for p in (repo / "tests").iterdir())


# -- found resuming a real run on Beta (2026-12-19)


@pytest.mark.parametrize(
    ("body", "ok"),
    [
        # Specific expected exception, then the state is asserted outside the try: a real check.
        ("def test_x():\n    s = S()\n    try:\n        s.remove(9)\n    except Insufficient:\n        pass\n    assert s.left() == 2\n", True),
        # Nothing checked after swallowing: it passes whether or not the code is right.
        ("def test_x():\n    s = S()\n    try:\n        s.remove(9)\n    except Insufficient:\n        pass\n", False),
        # Broad catches can swallow assertion failures, even with an assert after.
        ("def test_x():\n    try:\n        f()\n    except Exception:\n        pass\n    assert g() == 1\n", False),
        ("def test_x():\n    try:\n        assert f() == 1\n    except AssertionError:\n        pass\n    assert g() == 1\n", False),
        ("def test_x():\n    try:\n        f()\n    except:\n        pass\n    assert g() == 1\n", False),
        # An assert in the try's else branch runs only when nothing was raised: not enough.
        ("def test_x():\n    try:\n        f()\n    except KeyError:\n        pass\n    else:\n        assert g() == 1\n", False),
    ],
)
def test_swallowed_exception_rule(body: str, ok: bool) -> None:
    from horus.quality.test_engineer import audit_test_quality_source

    issues = [i for i in audit_test_quality_source(body)["issues"] if "swallowed" in i]
    assert (not issues) is ok, issues


def test_a_resumed_request_asks_for_the_same_test_file(tmp_path: Path) -> None:
    (tmp_path / "tests").mkdir()
    obj = "Removing too much must raise InsufficientStock. Add a regression test."
    first = requested_regression_tests(obj, tmp_path)
    (tmp_path / first[0]).write_text("def test_x():\n    assert 1 + 1 == 2\n", encoding="utf-8")  # the interrupted run wrote it
    original = {"src/stock.py": b""}  # as the files were when the request first started
    assert requested_regression_tests(obj, tmp_path, original=original) == first
    assert requested_regression_tests(obj, tmp_path) != first  # a new request would not reuse it
