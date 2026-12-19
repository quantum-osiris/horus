# SPDX-License-Identifier: Apache-2.0
"""S11 ACT-02/03: deterministic reproductions of the ACT-04 engine failures.

Each fixture is synthetic. The model turns are modelled on the recorded ACT-04 transcripts;
no held-out verifier content is used here.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from horus.engine.loop import SYSTEM_PROMPT, build_system_prompt, run_loop
from horus.engine.session import Session
from horus.engine.tools import Toolbox
from horus.sandbox_os import probe_bwrap_sandbox
from horus.engine.verification import (
    NO_TESTS,
    OTHER,
    SELF_CHECK_FAILED,
    SELF_CHECK_PASSED,
    TESTS_FAILED,
    TESTS_PASSED,
    VerificationPlan,
    build_check_command,
    classify_run,
    incomplete_work,
    plan_verification,
    read_check_report,
    requires_rejection,
)

# check_behavior refuses to run without the OS sandbox, so these tests need one.
needs_bwrap = pytest.mark.skipif(not probe_bwrap_sandbox().get("available"), reason="bwrap sandbox unavailable")

OBJECTIVE = "Implement `double(n)` in solution.py: return n * 2. Raise ValueError if n is not an int."
STUB = 'def double(n):\n    """Double n."""\n    pass\n'
WRONG = 'def double(n):\n    """Double n."""\n    return n * 2\n'
RIGHT = (
    'def double(n):\n    """Double n."""\n    if not isinstance(n, int):\n'
    '        raise ValueError("int required")\n    return n * 2\n'
)
CHECK = (
    "python3 - <<'PY'\nfrom solution import double\nassert double(2) == 4\ntry:\n    double('a')\n"
    "except ValueError:\n    pass\nelse:\n    raise AssertionError('must reject str')\nprint('OK')\nPY"
)


def _call(name: str, **args: Any) -> dict[str, Any]:
    return {"content": "", "tool_calls": [{"id": "c", "function": {"name": name, "arguments": args}}]}


def _say(text: str) -> dict[str, Any]:
    return {"content": text, "tool_calls": []}


def _run(repo: Path, script: list[dict[str, Any]], **kw: Any) -> tuple[list[dict[str, Any]], Any]:
    turns = iter(script)
    session = Session(repo.parent / "session.jsonl", task=OBJECTIVE, model="fixture")
    return run_loop(
        repo=repo, objective=kw.pop("objective", OBJECTIVE), model="fixture", session=session,
        chat_fn=lambda **_: next(turns, _say("Nothing further.")), completion_gate=kw.pop("gate", True),
        use_os_sandbox=False, **kw,
    )


def _nudges(messages: list[dict[str, Any]]) -> list[str]:
    return [m["content"] for m in messages if m["role"] == "user"][1:]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "solution.py").write_text(STUB)
    return root


def test_no_test_suite_is_never_reported_as_a_failing_test(repo: Path) -> None:
    """ACT-04, 15/15 engine runs: `pytest tests` ordered where no tests/ directory exists."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=WRONG),
        _call("run_command", command="python3 -m pytest tests -q"),
        _call("run_command", command=CHECK),
        _call("write_file", path="solution.py", content=RIGHT),
        _call("run_command", command=CHECK),
        _say("Done."),
    ])
    assert not any("latest test command failed" in n for n in _nudges(messages))
    assert stats.test_runs == 0
    assert stats.verification_state == SELF_CHECK_PASSED
    assert stats.failure_class == "completed"
    assert (repo / "solution.py").read_text() == RIGHT


def test_prompt_matches_what_the_repository_can_run(repo: Path) -> None:
    without = build_system_prompt(plan_verification(repo))
    assert "do not call pytest" in without and "python3 -m pytest" not in without
    (repo / "tests").mkdir()
    (repo / "tests" / "test_solution.py").write_text("def test_x():\n    assert True\n")
    assert plan_verification(repo) == VerificationPlan(True, "python3 -m pytest tests -q")
    assert build_system_prompt(plan_verification(repo)) == SYSTEM_PROMPT


def test_unchecked_edit_is_gated_and_labelled(repo: Path) -> None:
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=WRONG),
        _say("There are no tests to run, so the implementation is complete."),
    ])
    assert stats.completion_gate_nudges == 3
    assert "Call check_behavior on solution.py" in _nudges(messages)[0]
    assert stats.verification_state == "unverified"


def test_gate_is_opt_in(repo: Path) -> None:
    _, stats = _run(repo, [_call("write_file", path="solution.py", content=WRONG), _say("Updated.")], gate=False)
    assert stats.completion_gate_nudges == 0 and stats.turns == 2
    assert stats.verification_state == "unverified"


def test_placeholder_is_not_completed_work(repo: Path) -> None:
    """ACT-04 C/luhn-validate: the model submitted the stub and summarized it as done."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=STUB + "# placeholder\n"),
        _say("Implemented double with a placeholder."),
    ])
    assert stats.failure_class == "incomplete_work"
    assert "`double` in solution.py is still a placeholder" in _nudges(messages)[0]


def test_verified_answer_is_accepted_whatever_its_wording(repo: Path) -> None:
    """ACT-04 C/D: "I will conclude" was read as a promise and cost up to four extra turns."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=RIGHT),
        _call("run_command", command=CHECK),
        _say("The check passes, so I will conclude the process here."),
    ])
    assert stats.turns == 3 and _nudges(messages) == []


def test_rerunning_tests_after_edits_is_progress(repo: Path) -> None:
    """Five identical test commands used to end the run even with an edit between each one."""
    (repo / "tests").mkdir()
    (repo / "tests" / "test_solution.py").write_text(
        "from solution import double\n\ndef test_double():\n    assert double(2) == 4\n")
    test = _call("run_command", command="PYTHONPATH=. python3 -m pytest tests -q")
    script: list[dict[str, Any]] = []
    for i in (0, 1, 2, 3, 5, 4):  # only the last one is right
        script += [_call("write_file", path="solution.py", content=f"def double(n):\n    return {i}\n"), test]
    _, stats = _run(repo, script + [_say("Done.")], max_turns=20)
    assert stats.failure_class == "completed"
    assert stats.test_runs == 6 and stats.verification_state == TESTS_PASSED


def test_invalid_python_never_replaces_valid_python(repo: Path) -> None:
    """ACT-04 B+C/paren-balance: an unterminated string was accepted and collected zero tests."""
    box = Toolbox(repo)
    bad = 'def double(n):\n    return "\n'
    with pytest.raises(Exception, match="Nothing was written"):
        box.write_file("solution.py", bad, overwrite=True)
    with pytest.raises(Exception, match="Nothing was written"):
        box.write_file("new.py", bad)
    assert (repo / "solution.py").read_text() == STUB and not (repo / "new.py").exists()
    assert [p.name for p in repo.iterdir()] == ["solution.py"]  # no temp files left behind


def test_already_broken_file_can_still_be_rewritten(repo: Path) -> None:
    (repo / "solution.py").write_text("def broken(:\n")
    assert "WARNING" in Toolbox(repo).write_file("solution.py", "def still(:\n", overwrite=True)


def test_missing_search_cannot_truncate_a_file(repo: Path) -> None:
    (repo / "solution.py").write_text(RIGHT * 5)
    with pytest.raises(Exception, match="likely truncated"):
        Toolbox(repo).apply_edit("solution.py", "", "x = 1\n")
    assert (repo / "solution.py").read_text() == RIGHT * 5


def test_overwrite_guard_allows_concise_code_and_stops_lost_definitions(repo: Path) -> None:
    box, target = Toolbox(repo), repo / "solution.py"
    verbose = 'def double(n):\n    """' + "Explain at length. " * 22 + '"""\n    pass\n'
    concise = "def double(n):\n    return n * 2\n"
    assert 400 < len(verbose) < 500
    target.write_text(verbose)
    box.write_file("solution.py", concise)  # under 500 characters: never blocked
    assert target.read_text() == concise

    two = "def keep(n):\n" + "    n += 1\n" * 30 + "    return n\n\n\ndef lost(n):\n" + "    n -= 1\n" * 30 + "    return n\n"
    target.write_text(two)  # changed outside the toolbox: a write now needs a fresh read first
    with pytest.raises(Exception, match="changed since you last read it"):
        box.write_file("solution.py", concise)
    box.read_file("solution.py")
    with pytest.raises(Exception, match="drops top-level lost — likely truncated"):
        box.write_file("solution.py", two.split("\n\n\n")[0] + "\n" + "# pad\n" * 60)  # long, but a function is gone
    shorter = "def keep(n):\n" + "    n += 1\n" * 22 + "    return n\n\n\ndef lost(n):\n    return n - 30\n"
    assert 0.35 < len(shorter) / len(two) < 0.5
    box.write_file("solution.py", shorter)  # blocked by the old 50% rule, allowed now
    target.write_text(two)
    box.read_file("solution.py")
    with pytest.raises(Exception, match="much shorter"):
        box.write_file("solution.py", "def keep(n): ...\ndef lost(n): ...\n")
    assert target.read_text() == two


def test_writes_keep_the_file_mode(repo: Path) -> None:
    (repo / "solution.py").chmod(0o755)
    Toolbox(repo).write_file("solution.py", RIGHT, overwrite=True)
    assert (repo / "solution.py").stat().st_mode & 0o777 == 0o755


@pytest.mark.parametrize(("command", "output", "expected"), [
    ("python3 -m pytest tests -q", "exit=4\nno tests ran in 0.00s\nERROR: file or directory not found: tests", NO_TESTS),
    ("python3 -m pytest -q", "exit=5\nno tests ran in 0.01s", NO_TESTS),
    ("python3 -m pytest -q | tail -3", "exit=0\n1 failed, 2 passed in 0.02s", TESTS_FAILED),
    ("python3 -m pytest -q", "exit=0\n3 passed in 0.02s", TESTS_PASSED),
    ("python3 -c 'import solution; assert solution.double(1) == 2'", "exit=0", SELF_CHECK_PASSED),
    ("python3 -c 'import solution; assert solution.double(1) == 3'", "exit=1\nAssertionError", SELF_CHECK_FAILED),
    ("python3 -c 'import solution'", "exit=0", OTHER),  # importing is not checking
    ("python3 -c 'assert True'", "exit=0", OTHER),  # does not touch the edited file
    ("ls solution.py", "exit=0\nsolution.py", OTHER),
])
def test_classify_run(repo: Path, command: str, output: str, expected: str) -> None:
    assert classify_run(command, output, repo, {"solution.py"}) == expected


def test_check_script_in_a_file_is_recognized(repo: Path) -> None:
    (repo / "check.py").write_text("from solution import double\nassert double(1) == 2\n")
    assert classify_run("python3 check.py", "exit=0", repo, {"solution.py"}) == SELF_CHECK_PASSED


def test_unrelated_existing_stubs_are_left_alone(repo: Path) -> None:
    (repo / "other.py").write_text("def hook():\n    pass\n\ndef used():\n    return 1\n")
    assert incomplete_work(repo, "Fix used() in other.py", {"other.py"}, {"other.py": {"hook"}}) == []
    assert incomplete_work(repo, "Fix used() in other.py", {"other.py"}, {"other.py": set()}) != []


CASES = [
    {"expression": "double(2)", "expected": "4"},
    {"expression": "double('a')", "raises": "ValueError"},
]


@needs_bwrap
def test_check_behavior_names_the_failing_case(repo: Path) -> None:
    """S11 dev run, luhn-validate: 15 asserts on one `python -c` line hid which one failed."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=WRONG),
        _call("check_behavior", path="solution.py", cases=CASES),
        _call("write_file", path="solution.py", content=RIGHT),
        _call("check_behavior", path="solution.py", cases=CASES),
        _say("Done."),
    ])
    first, second = [m["content"] for m in messages if m.get("name") == "check_behavior"]
    assert "PASS 1. double(2) returned 4" in first
    assert "FAIL 2. double('a') returned 'aa', expected to raise ValueError" in first
    assert first.startswith("exit=1") and second.startswith("exit=0")
    assert stats.verification_state == SELF_CHECK_PASSED and stats.failure_class == "completed"


@needs_bwrap
def test_check_behavior_supports_typescript(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "m.ts").write_text("export function pair(a: number): number[] { if (a < 0) throw new RangeError('neg'); return [a, a]; }\n")
    messages, stats = _run(root, [_call("check_behavior", path="m.ts", cases=[
        {"expression": "pair(1)", "expected": "[1, 1]"}, {"expression": "pair(-1)", "raises": "RangeError"},
        {"expression": "pair(2)", "expected": "[2, 3]"}])], objective="Check pair in m.ts")
    output = next(m["content"] for m in messages if m.get("name") == "check_behavior")
    assert "PASS 1." in output and "PASS 2." in output and "FAIL 3. pair(2) returned [ 2, 2 ], expected [ 2, 3 ]" in output
    assert stats.verification_state == SELF_CHECK_FAILED


@pytest.mark.parametrize("cases", [
    [], "x", [{"expected": "1"}], [{"expression": "f(1)"}], [{"expression": "x = 1", "expected": "1"}],
    [{"expression": "f(1)", "raises": "ValueError or None"}], [{"expression": "f(1)", "expected": "1"}] * 41,
])
def test_check_behavior_rejects_malformed_cases(cases: Any) -> None:
    with pytest.raises(ValueError):
        build_check_command("solution.py", cases, "")


@needs_bwrap
def test_check_behavior_runs_in_the_sandbox_and_reports_structured_cases(repo: Path) -> None:
    """Cases are data in the engine process: they are only evaluated inside bwrap, without network."""
    outside = repo.parent / "escaped"
    probe = (
        f"[open({str(outside)!r}, 'w').close(), __import__('socket').create_connection(('127.0.0.1', 11434), 1)]"
    )
    _, stats = _run(repo, [
        _call("write_file", path="solution.py", content=RIGHT),
        _call("check_behavior", path="solution.py", cases=[{"expression": probe, "expected": "0"}, *CASES]),
    ], max_turns=2)
    events = [json.loads(line) for line in (repo.parent / "session.jsonl").read_text().splitlines()]
    report = next(e for e in events if e["event"] == "check_report")
    assert report["sandbox_mode"] == "bwrap_isolated" and not outside.exists()
    assert [c["passed"] for c in report["cases"]] == [False, True, True]
    assert set(report["cases"][0]) == {"case", "passed", "expression", "observed", "expected"}
    assert stats.verification_state == SELF_CHECK_FAILED


def test_check_behavior_never_falls_back_to_the_host(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("horus.sandbox_os.probe_bwrap_sandbox", lambda: {"available": False, "reason": "absent"})
    command = build_check_command("solution.py", CASES, "")
    with pytest.raises(Exception, match="OS sandbox required but unavailable"):
        Toolbox(repo, use_os_sandbox=False).run_check(command, 30)


@needs_bwrap
@pytest.mark.parametrize(("name", "source", "expression"), [
    ("m.py", "import os\ndef f(n):\n    os._exit(0)\n", "f(1)"),
    ("m.py", "import sys\nsys.exit(0)\n", "f(1)"),
    ("m.ts", "export function f(n: number) { process.exit(0); }\n", "f(1)"),
])
def test_ending_the_process_early_is_not_a_pass(tmp_path: Path, name: str, source: str, expression: str) -> None:
    (tmp_path / name).write_text(source)
    command = build_check_command(name, [{"expression": expression, "expected": "1"}], source)
    text, cases = read_check_report(*Toolbox(tmp_path).run_check(command, 30), 1)
    assert text.startswith("exit=1") and "ended the process" in text and cases == []


@needs_bwrap
def test_sys_exit_in_a_case_is_reported_and_the_rest_still_run(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("import sys\ndef f(n):\n    print('noise')\n    return sys.exit(0) if n else 7\n")
    command = build_check_command("m.py", [{"expression": "f(1)", "expected": "1"}, {"expression": "f(0)", "expected": "7"}], "")
    text, cases = read_check_report(*Toolbox(tmp_path).run_check(command, 30), 2)
    assert "FAIL 1. f(1) raised SystemExit" in text and "PASS 2. f(0) returned 7" in text
    assert "[printed by the code under test]" in text and len(cases) == 2


@needs_bwrap
def test_check_timeout_is_per_check(tmp_path: Path) -> None:
    (tmp_path / "m.py").write_text("def f(n):\n    while True:\n        pass\n")
    with pytest.raises(Exception, match="check timed out after 1s"):
        Toolbox(tmp_path).run_check(build_check_command("m.py", [{"expression": "f(1)", "expected": "1"}], ""), 1)


@pytest.mark.parametrize(("objective", "expected"), [
    ("Reject negative sizes.", True),
    ("Return the sum. Malformed lines must be rejected.", True),
    ("Raise an error when the list is empty.", True),
    ("Throws a RangeError for n < 0.", True),
    ("Raise x to the power n.", False),
    ("Reject the null hypothesis when p < alpha.", False),
    ("It must not raise an error for empty input.", False),
    ("Skip invalid rows and don't raise any exception.", False),
    ("Sort the values.", False),
])
def test_requires_rejection(objective: str, expected: bool) -> None:
    assert requires_rejection(objective) is expected


@needs_bwrap
def test_rejection_without_a_named_error_still_needs_a_raises_case(repo: Path) -> None:
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=RIGHT),
        _call("check_behavior", path="solution.py", cases=CASES[:1]),
        _say("Done."),
        _call("check_behavior", path="solution.py", cases=CASES),
        _say("Done."),
    ], objective="Implement `double(n)` in solution.py: return n * 2. Invalid input must be rejected.")
    first, second = [m["content"] for m in messages if m.get("name") == "check_behavior"]
    assert "Incomplete check" in first and "Incomplete check" not in second
    assert "`raises` case" in _nudges(messages)[0]
    assert stats.completion_gate_nudges == 1 and stats.failure_class == "completed"


def test_check_tool_is_only_offered_without_a_test_suite(repo: Path) -> None:
    seen: list[set[str]] = []

    def chat(tools: list[dict[str, Any]], **_: Any) -> dict[str, Any]:
        seen.append({t["function"]["name"] for t in tools})
        return _say("ok")

    run_loop(repo=repo, objective="t", model="fixture", chat_fn=chat, max_turns=1,
             session=Session(repo.parent / "a.jsonl", task="t", model="fixture"))
    (repo / "test_solution.py").write_text("def test_x():\n    assert True\n")
    run_loop(repo=repo, objective="t", model="fixture", chat_fn=chat, max_turns=1,
             session=Session(repo.parent / "b.jsonl", task="t", model="fixture"))
    assert "check_behavior" in seen[0] and "check_behavior" not in seen[1]


def test_identical_rewrite_is_not_an_edit(repo: Path) -> None:
    """S11 dev run: `applied edit (733 -> 733 chars)` counted as progress and reset loop detection."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=WRONG),
        _call("write_file", path="solution.py", content=WRONG),
    ])
    assert stats.edits_applied == 1 and stats.invalid_tool_calls == 1
    assert any("no change: 'solution.py'" in m["content"] for m in messages if m["role"] == "tool")


def test_no_change_edit_is_not_blamed_on_search_text(repo: Path) -> None:
    same = _call("apply_edit", path="solution.py", search="return n * 2", replace="return n * 2")
    messages, stats = _run(repo, [_call("write_file", path="solution.py", content=WRONG), same, same])
    assert stats.edits_failed == 0
    assert not any("SEARCH text did not match" in n for n in _nudges(messages))


@needs_bwrap
def test_truncated_turn_is_explained_and_bounded(repo: Path) -> None:
    """S11 dev run: an endless `cases` array hit num_predict and looked like an empty reply."""
    cut = {"content": "", "tool_calls": [], "done_reason": "length", "eval_count": 4096}
    messages, stats = _run(repo, [_call("write_file", path="solution.py", content=RIGHT), cut,
                                  _call("check_behavior", path="solution.py", cases=CASES), _say("Done.")])
    assert "hit the length limit" in _nudges(messages)[0]
    assert stats.truncated_turns == 1 and stats.verification_state == SELF_CHECK_PASSED


def test_endless_truncation_stops(repo: Path) -> None:
    cut = {"content": "", "tool_calls": [], "done_reason": "length"}
    _, stats = _run(repo, [cut] * 9)
    assert stats.failure_class == "output_truncated" and stats.turns == 3


@needs_bwrap
def test_same_failing_check_three_times_stops(repo: Path) -> None:
    bad = [{"expression": "double(2)", "expected": "5"}]
    script = [_call("write_file", path="solution.py", content=RIGHT)]
    for i in range(6):
        script += [_call("check_behavior", path="solution.py", cases=bad),
                   _call("read_file", path="solution.py", limit=100 + i)]
    _, stats = _run(repo, script)
    assert stats.failure_class == "no_progress" and stats.verification_state == SELF_CHECK_FAILED
    assert stats.turns == 6


@needs_bwrap
def test_unquoted_expected_text_is_compared_not_crashed(tmp_path: Path) -> None:
    """S11 dev run, rle-codec: `expected: a3b2c1` raised NameError inside the checker itself."""
    (tmp_path / "m.py").write_text("def up(s):\n    return s.upper()\n")
    command = build_check_command("m.py", [
        {"expression": "up('a3b')", "expected": "A3B"}, {"expression": "up('hello you')", "expected": "HELLO YOU"},
        {"expression": "up('12')", "expected": "12"}, {"expression": "up('x')", "expected": "nope"}], "")
    output, _ = read_check_report(*Toolbox(tmp_path).run_check(command, 30), 4)
    assert output.count("PASS") == 3 and "FAIL 4. up('x') returned 'X', expected 'nope'" in output


@needs_bwrap
def test_required_error_must_be_exercised(repo: Path) -> None:
    """S11 dev run, merge-intervals: a passing check never tried the input the objective rejects."""
    messages, stats = _run(repo, [
        _call("write_file", path="solution.py", content=WRONG),
        _call("check_behavior", path="solution.py", cases=CASES[:1]),
        _say("All checks pass."),
        _call("check_behavior", path="solution.py", cases=CASES[1:]),
        _call("write_file", path="solution.py", content=RIGHT),
        _call("check_behavior", path="solution.py", cases=CASES),
        _say("Done."),
    ])
    assert "requires ValueError" in _nudges(messages)[0]
    assert (repo / "solution.py").read_text() == RIGHT
    assert stats.verification_state == SELF_CHECK_PASSED and stats.completion_gate_nudges == 1


def test_reference_context_is_not_a_requirement(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Lessons that mention KeyError or rejection must not add work the objective never asked for."""
    from horus.engine import cli

    lesson = "Lesson: malformed records must be rejected; raise KeyError for a missing field."
    objective = "Implement `double(n)` in solution.py: return n * 2."
    (repo.parent / "context.md").write_text(lesson)
    captured: dict[str, Any] = {}

    def fake_loop(**kw: Any) -> Any:
        captured.update(kw)
        return _run(repo, [
            _call("write_file", path="solution.py", content=WRONG),
            _call("check_behavior", path="solution.py", cases=CASES[:1]),
            _say("Done."),
        ], objective=kw["objective"], memory_context=kw["memory_context"])

    monkeypatch.setattr(cli, "run_loop", fake_loop)
    cli.main(["run", "--repo", str(repo), "--task", objective, "--model", "fixture",
              "--session", str(repo.parent / "cli.jsonl"), "--context-file", str(repo.parent / "context.md")])
    assert captured["objective"] == objective and captured["memory_context"] == lesson
    events = [json.loads(line) for line in (repo.parent / "session.jsonl").read_text().splitlines()]
    users = [e["content"] for e in events if e["event"] == "user_message"]
    assert len(users) == 1 and lesson in users[0]  # shown to the model, and no gate nudge followed


def test_different_long_calls_are_not_a_repeat(repo: Path) -> None:
    """S11 dev run, luhn-validate: edits that differ after 200 characters counted as one repeated call."""
    pad = "# " + "x" * 300 + "\n"
    messages, _ = _run(repo, [
        _call("write_file", path="solution.py", content=pad + f"def double(n):\n    return {i}\n") for i in range(4)
    ], max_turns=4)
    assert not any("repeated the same tool call" in n for n in _nudges(messages))


def test_session_records_why_the_gate_fired(repo: Path) -> None:
    _run(repo, [_call("write_file", path="solution.py", content=WRONG), _say("Done.")])
    events = [json.loads(x) for x in (repo.parent / "session.jsonl").read_text().splitlines()]
    assert sum(e["event"] == "completion_gate" for e in events) == 3


def test_gate_does_not_demand_a_check_nothing_can_run(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    root.mkdir()
    (root / "Money.kt").write_text("object Money\n")
    _, stats = _run(root, [
        _call("write_file", path="Money.kt", content="object Money { val zero = 0 }\n"),
        _say("Added zero."),
    ], objective="Add a `zero` property to Money.kt.")
    assert stats.turns == 2 and stats.completion_gate_nudges == 0
    assert stats.verification_state == "unverified"


def test_irrelevant_lessons_are_not_retrieved(tmp_path: Path) -> None:
    """ACT-04 C/D: one fixed query injected the same seven QEC lessons into every task."""
    from horus.db import connect, init_db
    from horus.memory.experience import (
        LESSON_SCHEMA, failure_signature, render_experience_for_prompt, retrieve_qualified_experience, store_lesson,
    )

    def lesson(lesson_id: str, principle: str) -> dict[str, Any]:
        return {
            "schema": LESSON_SCHEMA, "lesson_id": lesson_id,
            "source_provenance": {"ref": "fixture", "attempt_id": "a", "receipt_ids": [], "repo_head": "h", "evidence_path": "p"},
            "task_family": "fixture-family", "failure_signature": failure_signature(lesson_id),
            "corrected_engineering_principle": principle,
            "reproducible_validation": {"kind": "pytest_nodeids", "nodeids": ["tests/x.py::test_x"]},
            "applicable_constraints": ["requires:python3"], "evidence_digest": "a" * 64,
        }

    conn = connect(init_db(tmp_path / "exp.db"))
    try:
        store_lesson(conn, lesson("empty-guard", "Reject empty input with ValueError before computing."))
        store_lesson(conn, lesson("jcs", "Canonicalize receipts with RFC 8785 before hashing."))
        hits = retrieve_qualified_experience(
            conn, task_requirements="Compute a mean. Raise ValueError when the list is empty.", constraints=["python3"],
            min_shared_terms=2)
        assert [h["lesson_id"] for h in hits] == ["empty-guard"]
        text = render_experience_for_prompt(hits, principles_only=True)
        assert "Reject empty input" in text and "Provenance" not in text
        signature = [failure_signature("jcs")]
        by_signature = retrieve_qualified_experience(
            conn, task_requirements="Canonicalize something.", failure_signatures=signature, constraints=["python3"],
            min_shared_terms=2)
        assert "jcs" in [h["lesson_id"] for h in by_signature]
    finally:
        conn.close()
    assert render_experience_for_prompt([], principles_only=True) == ""
