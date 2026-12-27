"""Bounded process execution and verifier timeout/output regressions."""

from __future__ import annotations

import io
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import Any

import pytest

from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.engine.tools import Toolbox, ToolError_
from horus.repository import TraversalLimits
from horus.sandbox_os import run_process_bounded
from horus.verifier import (
    _git_protected_modified,
    _required_test_argv,
    run_independent_verification,
)


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "tests" / "test_ok.py").write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    return repo


def test_process_runner_caps_flooded_output(tmp_path: Path) -> None:
    started = time.monotonic()
    rc, stdout, stderr, meta = run_process_bounded(
        [
            sys.executable,
            "-c",
            "import sys,time; sys.stdout.write('x'*2000000); sys.stdout.flush(); time.sleep(30)",
        ],
        tmp_path,
        timeout_s=10,
        max_output_bytes=4096,
    )
    elapsed = time.monotonic() - started
    assert elapsed < 5
    assert rc != 0
    assert meta["output_truncated"] is True
    assert meta["retained_output_bytes"] <= 4096
    assert len(stdout.encode("utf-8")) <= 4096
    assert "output cap reached" in stderr


def _process_alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):  # gone before open(), or between open() and read()
        return False
    state = stat.rsplit(")", 1)[1].split()[0]
    return state != "Z"


def test_process_timeout_kills_grandchild(tmp_path: Path) -> None:
    program = (
        "import subprocess,sys,time; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "print(child.pid,flush=True); time.sleep(60)"
    )
    started = time.monotonic()
    _rc, stdout, _stderr, meta = run_process_bounded(
        [sys.executable, "-c", program], tmp_path, timeout_s=0.2,
    )
    assert time.monotonic() - started < 5
    assert meta["timed_out"] is True
    child_pid = int(stdout.strip())
    deadline = time.monotonic() + 2
    while _process_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _process_alive(child_pid)


def test_direct_verifier_timeout_returns_receipt(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    started = time.monotonic()
    receipt = run_independent_verification(
        repo,
        task_id="direct-timeout",
        command_argv=[sys.executable, "-c", "import time; time.sleep(30)"],
        timeout_s=0.2,
        use_os_sandbox=False,
        expected_min_collected=0,
    )
    assert time.monotonic() - started < 5
    assert receipt.timed_out is True
    assert receipt.outcome_class == "timed_out"


def test_required_test_direct_timeout_is_recorded(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    (repo / "tests" / "test_slow.py").write_text(
        "import time\ndef test_slow():\n    time.sleep(30)\n", encoding="utf-8",
    )
    started = time.monotonic()
    receipt = run_independent_verification(
        repo,
        task_id="required-timeout",
        command_argv=[
            sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests/test_ok.py",
        ],
        required_new_tests=["tests/test_slow.py"],
        timeout_s=1.0,
        use_os_sandbox=False,
    )
    assert time.monotonic() - started < 6
    assert receipt.outcome_class == "timed_out"
    assert receipt.timed_out is True
    assert receipt.required_new_tests[0]["timed_out"] is True


def test_required_test_command_shape_is_validated_before_execution(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    with pytest.raises(ValueError, match="refusing to reinterpret"):
        run_independent_verification(
            repo,
            task_id="bad-shape",
            command_argv=["make", "check"],
            required_new_tests=["tests/test_ok.py"],
            use_os_sandbox=False,
        )
    assert _required_test_argv(["pytest", "-q"], "tests/test_ok.py") == [
        "pytest", "-p", "no:cacheprovider", "-v", "--tb=short", "tests/test_ok.py",
    ]
    with pytest.raises(ValueError, match="refusing to reinterpret"):
        _required_test_argv([sys.executable, "-m", "unittest", "-v"], "tests/test_ok.py")


def test_protected_git_status_uses_bounded_helper(monkeypatch: pytest.MonkeyPatch) -> None:
    captured: dict[str, Any] = {}

    def fake(workspace, args, *, max_bytes, timeout_s):
        captured.update(args=args, max_bytes=max_bytes, timeout_s=timeout_s)
        return 0, b""

    monkeypatch.setattr("horus.verifier._bounded_git_output", fake)
    assert _git_protected_modified(
        Path("/repo"), ["tests/test_ok.py"], timeout_s=1.25, max_bytes=2048,
    ) is False
    assert captured == {
        "args": ["status", "--porcelain", "--", "tests/test_ok.py"],
        "max_bytes": 2048,
        "timeout_s": 1.25,
    }


def test_toolbox_flood_output_is_explicit_error(tmp_path: Path) -> None:
    box = Toolbox(
        tmp_path,
        protect_tests=False,
        use_os_sandbox=False,
        cmd_timeout_s=5,
        cmd_max_output_bytes=2048,
    )
    command = (
        f'"{sys.executable}" -c "import sys,time; '
        "sys.stdout.write('x'*100000); sys.stdout.flush(); time.sleep(30)\""
    )
    started = time.monotonic()
    with pytest.raises(ToolError_, match="output exceeded 2048 bytes"):
        box.run_command(command)
    assert time.monotonic() - started < 5


def test_run_loop_verifier_timeout_still_writes_session_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "timeout.jsonl", task="timeout", model="fixture")
    import horus.engine.loop as loop_module
    import horus.verifier as verifier_module

    real_verify = verifier_module.run_independent_verification

    def quick_verify(*args, **kwargs):
        kwargs["timeout_s"] = 0.2
        return real_verify(*args, **kwargs)

    monkeypatch.setattr(loop_module, "run_independent_verification", quick_verify)
    _messages, stats = run_loop(
        repo=repo,
        objective="timeout",
        model="fixture",
        session=session,
        max_turns=1,
        chat_fn=lambda **kwargs: {"content": "done", "tool_calls": []},
        verify_command=[sys.executable, "-c", "import time; time.sleep(30)"],
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert stats.verifier_outcome_class == "timed_out"
    assert session.summary()["last_event"]["event"] == "session_end"


def test_run_loop_propagates_verifier_limits_and_sandbox_requirement(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = _repo(tmp_path)
    captured: dict[str, Any] = {}

    def fake_verify(*args, **kwargs):
        captured.update(kwargs)
        return SimpleNamespace(
            receipt_id="vrcpt_test",
            outcome_class="passed",
            source_diff_sha256="d" * 64,
            sandbox_mode="bwrap_isolated",
        )

    monkeypatch.setattr("horus.engine.loop.run_independent_verification", fake_verify)
    limits = TraversalLimits(max_files=7)
    run_loop(
        repo=repo,
        objective="limits",
        model="fixture",
        session=Session(tmp_path / "limits.jsonl", task="limits", model="fixture"),
        max_turns=1,
        chat_fn=lambda **kwargs: {"content": "done", "tool_calls": []},
        verify_command=[sys.executable, "-m", "pytest"],
        repository_limits=limits,
        use_os_sandbox=True,
        require_os_sandbox=True,
        enable_structured_tools=False,
    )
    assert captured["repository_limits"] is limits
    assert captured["require_os_sandbox"] is True


def test_run_loop_verifier_setup_error_is_terminal_and_journaled(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    session = Session(tmp_path / "verify-error.jsonl", task="verify-error", model="fixture")
    _messages, stats = run_loop(
        repo=repo,
        objective="verify-error",
        model="fixture",
        session=session,
        max_turns=1,
        chat_fn=lambda **kwargs: {"content": "done", "tool_calls": []},
        verify_command=["make", "check"],
        required_new_tests=["tests/test_ok.py"],
        use_os_sandbox=False,
        enable_structured_tools=False,
    )
    assert stats.verifier_outcome_class == "verification_error"
    assert stats.failure_class == "verification_error"
    assert session.summary()["last_event"]["event"] == "session_end"
    assert any(
        rec.get("event") == "verification_error" for rec in session._iter_records()
    )


def test_runner_bounded_when_leader_exits_but_descendant_holds_pipe(tmp_path: Path) -> None:
    program = (
        "import subprocess,sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)']); "
        "print(child.pid,flush=True)"
    )
    started = time.monotonic()
    _rc, stdout, _stderr, meta = run_process_bounded(
        [sys.executable, "-c", program], tmp_path, timeout_s=1.0,
    )
    assert time.monotonic() - started < 5
    assert meta["timed_out"] is True
    child_pid = int(stdout.strip())
    deadline = time.monotonic() + 2
    while _process_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _process_alive(child_pid)


def test_runner_reports_escaped_descendant_without_hanging(tmp_path: Path) -> None:
    program = (
        "import subprocess,sys; "
        "child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(60)'],start_new_session=True); "
        "print(child.pid,flush=True)"
    )
    child_pid = 0
    try:
        started = time.monotonic()
        _rc, stdout, _stderr, meta = run_process_bounded(
            [sys.executable, "-c", program], tmp_path, timeout_s=1.0,
        )
        assert time.monotonic() - started < 6
        child_pid = int(stdout.strip())
        assert meta["timed_out"] is True
        assert meta["pipe_cleanup_incomplete"] is True
    finally:
        if child_pid:
            try:
                os.kill(child_pid, signal.SIGKILL)
            except ProcessLookupError:
                pass


def test_run_check_rejects_truncated_output(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    box = Toolbox(tmp_path, protect_tests=False, cmd_max_output_bytes=1024)
    captured: dict[str, Any] = {}

    def truncated(*args, **kwargs):
        captured.update(kwargs)
        return 0, "exit=0", "", {
            "sandbox_mode": "bwrap_isolated", "output_truncated": True,
        }

    monkeypatch.setattr("horus.engine.tools.run_in_os_sandbox", truncated)
    with pytest.raises(ToolError_, match="truncated output is not behavioral evidence"):
        box.run_check("check-command", 1)
    assert captured["max_output_bytes"] == 1024


def test_main_output_truncation_metadata_is_receipted_and_persisted(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    receipt = run_independent_verification(
        repo,
        task_id="main-output-cap",
        command_argv=[
            sys.executable, "-c",
            "import sys,time; sys.stdout.write('x'*100000); sys.stdout.flush(); time.sleep(30)",
        ],
        timeout_s=5,
        max_output_bytes=2048,
        use_os_sandbox=False,
        expected_min_collected=0,
    )
    assert receipt.output_truncated is True
    assert receipt.observed_output_bytes > 2048
    assert 0 < receipt.retained_output_bytes <= 2048
    assert receipt.outcome_class == "command_nonzero_error"

    import horus.db as db_module

    db_path = tmp_path / "receipts.db"
    db_module.init_db(db_path)
    conn = db_module.connect(db_path)
    try:
        db_module.record_verification_receipt(conn, receipt)
        row = conn.execute(
            "SELECT output_truncated, observed_output_bytes, retained_output_bytes "
            "FROM verification_receipts WHERE receipt_id = ?",
            (receipt.receipt_id,),
        ).fetchone()
        assert row["output_truncated"] == 1
        assert row["observed_output_bytes"] == receipt.observed_output_bytes
        assert row["retained_output_bytes"] == receipt.retained_output_bytes
    finally:
        conn.close()


def test_receipt_metadata_migration_is_additive(tmp_path: Path) -> None:
    import sqlite3
    import horus.db as db_module

    old_schema = db_module.SCHEMA_SQL
    for line in (
        "    output_truncated INTEGER NOT NULL DEFAULT 0 CHECK (output_truncated IN (0,1)),\n",
        "    observed_output_bytes INTEGER NOT NULL DEFAULT 0 CHECK (observed_output_bytes >= 0),\n",
        "    retained_output_bytes INTEGER NOT NULL DEFAULT 0 CHECK (retained_output_bytes >= 0),\n",
        "    process_cleanup_incomplete INTEGER NOT NULL DEFAULT 0 CHECK (process_cleanup_incomplete IN (0,1)),\n",
    ):
        old_schema = old_schema.replace(line, "")
    conn = sqlite3.connect(str(tmp_path / "old.db"))
    conn.row_factory = sqlite3.Row
    try:
        conn.executescript(old_schema)
        db_module._ensure_schema_upgrades(conn)
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(verification_receipts)")
        }
        assert {
            "output_truncated", "observed_output_bytes", "retained_output_bytes",
            "process_cleanup_incomplete",
        } <= columns
    finally:
        conn.close()


def test_unreaped_process_does_not_fabricate_signal(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class UnreapedProcess:
        pid = 999_999
        returncode = None

        def __init__(self) -> None:
            self.stdout = io.BytesIO(b"")
            self.stderr = io.BytesIO(b"")

        def poll(self):
            return None

        def wait(self, timeout=None):
            raise subprocess.TimeoutExpired("unreaped", timeout)

    monkeypatch.setattr("horus.sandbox_os.subprocess.Popen", lambda *args, **kwargs: UnreapedProcess())
    monkeypatch.setattr("horus.sandbox_os._kill_process_group", lambda proc: True)
    rc, _stdout, _stderr, meta = run_process_bounded(
        [sys.executable, "-c", "pass"], tmp_path, timeout_s=0.01,
    )
    assert rc == -1
    assert meta["process_cleanup_incomplete"] is True
    assert meta["signal_num"] is None


def test_required_test_result_schema_is_uniform_for_missing_files(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    receipt = run_independent_verification(
        repo,
        task_id="uniform-required-schema",
        command_argv=[
            sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-q", "tests/test_ok.py",
        ],
        required_new_tests=["tests/test_ok.py", "tests/absent.py"],
        use_os_sandbox=False,
    )
    present, missing = receipt.required_new_tests
    assert set(present) == set(missing)
    assert missing["process_cleanup_incomplete"] is False
