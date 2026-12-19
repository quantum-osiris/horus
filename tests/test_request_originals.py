# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""A resumed request is judged against the files as they were when it first started.

CLAUDE.md, section 1: "Interrupt the same job immediately after the second write. On restart,
HORUS should recognize both completed edits, create the missing test, prove it fails on the
original and passes on the repair."
"""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from horus.quality import originals
from horus.quality.acceptance import required_tests_detect_original
from horus.quality.originals import discard_request_original, load_request_original, record_request_original

BUGGY = "def clamp(v, lo, hi):\n    return min(v, hi)\n"
FIXED = "def clamp(v, lo, hi):\n    return max(lo, min(v, hi))\n"
TEST = "from calc import clamp\n\n\ndef test_lower():\n    assert clamp(-1, 0, 5) == 0\n"


def _git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@t", *args], cwd=root, check=True, capture_output=True)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    (root / "calc.py").write_text(BUGGY, encoding="utf-8")
    (root / "notes.txt").write_text("committed\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    return root


def test_git_record_keeps_only_what_differed_and_reads_the_rest_from_git(repo: Path) -> None:
    (repo / "notes.txt").write_text("operator's uncommitted edit\n", encoding="utf-8")
    (repo / "draft.py").write_text("X = 1\n", encoding="utf-8")
    (repo / ".env").write_text("TOKEN=never-copied\n", encoding="utf-8")
    path = record_request_original(repo, "req1")
    assert path is not None and oct(path.stat().st_mode & 0o777) == "0o600"
    stored = path.read_text(encoding="utf-8")
    assert "never-copied" not in stored and BUGGY not in stored  # committed files are read back from Git

    # The run changes things, then is killed.
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    (repo / "notes.txt").write_text("changed by the run\n", encoding="utf-8")
    (repo / "draft.py").unlink()
    (repo / "helper.py").write_text("Y = 2\n", encoding="utf-8")

    original = load_request_original("req1")
    assert original is not None and original.kind == "git"
    assert original["calc.py"] == BUGGY.encode()
    assert original["notes.txt"] == b"operator's uncommitted edit\n"
    assert original["draft.py"] == b"X = 1\n"
    assert "helper.py" not in original and ".env" not in original
    assert {"calc.py", "notes.txt", "draft.py", "helper.py"} <= set(original.changed_since(repo))
    # A second record for the same request keeps the first (a resume must not overwrite it).
    record_request_original(repo, "req1")
    assert load_request_original("req1")["calc.py"] == BUGGY.encode()


def test_outside_git_the_files_themselves_are_kept(tmp_path: Path) -> None:
    ws = tmp_path / "plain"
    ws.mkdir()
    (ws / "calc.py").write_text(BUGGY, encoding="utf-8")
    record_request_original(ws, "req2")
    (ws / "calc.py").write_text(FIXED, encoding="utf-8")
    original = load_request_original("req2")
    assert original is not None and original.kind == "files" and original["calc.py"] == BUGGY.encode()


def test_too_much_uncommitted_content_is_not_recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ws = tmp_path / "big"
    ws.mkdir()
    (ws / "data.bin").write_bytes(b"x" * 64)
    monkeypatch.setattr(originals, "MAX_STORED_BYTES", 32)
    assert record_request_original(ws, "req3") is None
    assert load_request_original("req3") is None


def test_unsafe_ids_and_discard(repo: Path) -> None:
    assert record_request_original(repo, "../escape") is None
    record_request_original(repo, "req4")
    discard_request_original("req4", "", "never-recorded")
    assert load_request_original("req4") is None


def test_a_resumed_repair_is_checked_against_the_original_code(repo: Path) -> None:
    record_request_original(repo, "req5")
    # The interrupted run already fixed the code and wrote the test; the resumed run changes nothing.
    (repo / "calc.py").write_text(FIXED, encoding="utf-8")
    (repo / "tests" / "test_clamp_regression.py").write_text(TEST, encoding="utf-8")
    (repo / "conftest.py").write_text("", encoding="utf-8")
    original = load_request_original("req5")
    assert original is not None
    (result,) = required_tests_detect_original(
        repo, ["tests/test_clamp_regression.py"], original, changed_files=[], use_os_sandbox=False
    )
    assert (result["passed"], result["baseline_rc"], result["repaired_rc"]) == (True, 1, 0)
    # Judged against the files the resumed run started from, the same test would look useless.
    resumed_start = {"calc.py": FIXED.encode(), "conftest.py": b""}
    assert required_tests_detect_original(
        repo, ["tests/test_clamp_regression.py"], resumed_start, changed_files=["calc.py"], use_os_sandbox=False
    ) == []


def test_the_runtime_records_on_start_reuses_on_resume_and_discards_on_success(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from horus.tui import runtime

    seen: list[Any] = []
    outcome = {"value": "REJECTED"}

    def fake_orchestrate(**kwargs: Any) -> dict[str, Any]:
        seen.append(kwargs.get("original_files"))
        (repo / "calc.py").write_text(FIXED, encoding="utf-8")  # the run's edit, made before it "ends"
        return {"outcome": outcome["value"], "accepted": outcome["value"] == "VERIFIED_SUCCESS", "changed_files": ["calc.py"]}

    monkeypatch.setattr(runtime, "orchestrate_engineering_task", fake_orchestrate)
    ctrl = runtime.HorusRuntimeController(repo=repo, model="fixture:latest", use_os_sandbox=False)
    try:
        ctrl.dispatch_procedure_work("Fix clamp.", request_id="first")
        assert seen[-1]["calc.py"] == BUGGY.encode()
        assert load_request_original("first") is not None  # not finished: kept for a resume

        outcome["value"] = "VERIFIED_SUCCESS"
        ctrl.dispatch_procedure_work("Fix clamp.", request_id="second", resumes="first")
        assert seen[-1]["calc.py"] == BUGGY.encode()  # the original, though the file is already fixed
        assert load_request_original("first") is None and load_request_original("second") is None
    finally:
        ctrl.close()
