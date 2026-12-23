# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regressions: workspace scan bounds, atomic /checkpoint rollback, and '?' read-only enforcement."""

from __future__ import annotations

import json
import sqlite3
import subprocess
from pathlib import Path

import pytest

from horus import workspace_scan as scan_mod
from horus.engine.repl import run_interactive_repl
from horus.engine.tools import READ_ONLY_REFUSAL, Toolbox, ToolError_
from horus.quality import procedures
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController


def _init_git_repo(root: Path, initial_files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, text in initial_files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.com"], cwd=root, check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=root, check=True)
    subprocess.run(["git", "add", "."], cwd=root, check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=root, check=True)
    return root


def test_snapshot_workspace_bytes_skips_git_and_venv_while_preserving_project_bounds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "src.py").write_text("VALUE = 1\n", encoding="utf-8")
    (repo / ".git" / "objects").mkdir(parents=True)
    (repo / ".venv" / "lib").mkdir(parents=True)
    for idx in range(6):
        (repo / ".git" / "objects" / f"obj{idx}").write_text("g", encoding="utf-8")
        (repo / ".venv" / "lib" / f"mod{idx}.py").write_text("v = 1\n", encoding="utf-8")

    monkeypatch.setattr(scan_mod, "MAX_FILES", 4)
    snap = procedures._snapshot_workspace_bytes(repo)
    assert set(snap) == {"src.py"}

    for idx in range(5):
        (repo / f"extra_{idx}.py").write_text("x = 1\n", encoding="utf-8")
    with pytest.raises(scan_mod.ScanLimit, match="file"):
        procedures._snapshot_workspace_bytes(repo)


def test_failed_checkpoint_leaves_checkpointer_and_sqlite_baseline_unchanged(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo", {"app.py": "X = 1\n"})
    db_path = tmp_path / "sessions.db"
    profile = detect_render_profile(force_plain=True)

    ctrl = HorusRuntimeController(
        repo=repo,
        mode="headless",
        db_path=db_path,
        session_id="sess_atomic",
        chat_fn=lambda **_: {"content": "ok"},
        use_os_sandbox=False,
    )
    try:
        ok_res = execute_slash_command("/checkpoint initial", ctrl, profile)
        assert ok_res.ok is True
        saved_baseline = ctrl.state.baseline_tree_sha256
        assert ctrl.checkpointer.count == 1
        events_before = len(ctrl.checkpointer.checkpointer._events)
        tracked_before = set(ctrl.checkpointer._tracked_paths)
        next_turn_before = ctrl.checkpointer._next_turn

        # External edit triggers reconcile_required, plus oversized archive fails _scan_files
        (repo / "app.py").write_text("X = 2\n", encoding="utf-8")
        (repo / "big.zip").write_bytes(b"Z" * 1024)
        ctrl.state.reconcile_required = True
        monkeypatch.setattr(scan_mod, "MAX_FILE_BYTES", 256)

        fail_res = execute_slash_command("/checkpoint should-fail", ctrl, profile)
        assert fail_res.ok is False
        assert ctrl.checkpointer.count == 1
        assert ctrl.checkpointer._next_turn == next_turn_before
        assert ctrl.checkpointer._tracked_paths == tracked_before
        assert len(ctrl.checkpointer.checkpointer._events) == events_before
        assert ctrl.state.baseline_tree_sha256 == saved_baseline
        assert ctrl.state.reconcile_required is True

        # Non-read-only chat objective returns structured CHECKPOINT_FAILED without partial state
        ctrl.state.reconcile_required = False
        mut_res = ctrl.run_conversational_objective("Update app.py to set X = 9.")
        assert mut_res["ok"] is False
        assert mut_res["code"] == "CHECKPOINT_FAILED"
        assert ctrl.checkpointer.count == 1
        assert ctrl.checkpointer._next_turn == next_turn_before

        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT baseline_tree_sha256 FROM tui_engineering_sessions WHERE session_id = ?",
            ("sess_atomic",),
        ).fetchone()
        conn.close()
        assert row is not None and row["baseline_tree_sha256"] == saved_baseline
    finally:
        ctrl.close()


def test_failed_baseline_reconcile_rolls_back_save_checkpoint_atomically(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo", {"app.py": "X = 1\n"})
    db_path = tmp_path / "sessions.db"
    profile = detect_render_profile(force_plain=True)

    # _SKIP_SCAN_DIRS skips `coverage/` during save_checkpoint, while project=True scans it during
    # reconcile_workspace_baseline() -> triggering a real post-save_checkpoint ScanError.
    (repo / "coverage").mkdir()
    (repo / "coverage" / "huge.bin").write_bytes(b"C" * 1024)
    monkeypatch.setattr(scan_mod, "MAX_FILE_BYTES", 256)

    ctrl = HorusRuntimeController(
        repo=repo,
        mode="headless",
        db_path=db_path,
        session_id="sess_reconcile_rollback",
        chat_fn=lambda **_: {"content": "ok"},
        use_os_sandbox=False,
    )
    try:
        assert ctrl.state.reconcile_required is True
        res = execute_slash_command("/checkpoint split-fail", ctrl, profile)
        assert res.ok is False
        assert ctrl.checkpointer.count == 0
        assert ctrl.checkpointer._next_turn == 1
        assert ctrl.checkpointer._tracked_paths == set()
        assert ctrl.checkpointer._baseline_paths is None
        assert ctrl.checkpointer.checkpointer._events == []
        assert ctrl.state.reconcile_required is True
    finally:
        ctrl.close()


def test_question_prefix_permits_inspection_and_refuses_all_mutations_and_external_actions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(
        tmp_path / "repo",
        {
            "app.py": "def value():\n    return 1\n",
            "tests/test_app.py": "from app import value\n\ndef test_value():\n    assert value() == 1\n",
        },
    )
    # Also verify dispatch_procedure_work refuses '?' before claiming/mutating
    db_path = tmp_path / "sessions.db"
    ctrl_proc = HorusRuntimeController(
        repo=repo,
        mode="headless",
        db_path=db_path,
        session_id="sess_ro_proc",
        chat_fn=lambda **_: {"content": "unused"},
        use_os_sandbox=False,
    )
    try:
        proc_res = ctrl_proc.dispatch_procedure_work("? inspect app.py")
        assert proc_res["ok"] is False
        assert proc_res["code"] == "READ_ONLY_OBJECTIVE"
    finally:
        ctrl_proc.close()

    # Force reconcile_required=True with oversized archive to simulate blocked workspace
    (repo / "oversized.zip").write_bytes(b"Z" * 1024)
    monkeypatch.setattr(scan_mod, "MAX_FILE_BYTES", 256)

    def _batch(*calls: tuple[str, dict[str, object]], idx_prefix: str) -> dict[str, object]:
        return {
            "content": "",
            "tool_calls": [
                {"id": f"{idx_prefix}_{i}_{name}", "function": {"name": name, "arguments": args}}
                for i, (name, args) in enumerate(calls)
            ],
        }

    tool_outputs: list[tuple[str, str]] = []
    seen_schemas: list[list[str]] = []
    sequence = iter([
        _batch(
            ("read_file", {"path": "app.py"}),
            ("grep", {"pattern": "def value"}),
            ("list_files", {}),
            ("read_symbol", {"path": "app.py", "symbol": "value"}),
            ("locate_symbol", {"symbol": "value"}),
            ("diff_baseline", {"path": "."}),
            ("run_command", {"command": "git status --short"}),
            idx_prefix="ro",
        ),
        _batch(
            ("write_file", {"path": "app.py", "content": "HACK = 1\n", "overwrite": True}),
            ("apply_edit", {"path": "app.py", "search": "return 1", "replace": "return 9"}),
            ("replace_symbol", {"path": "app.py", "symbol": "value", "new_code": "def value():\n    return 9\n"}),
            ("insert_import", {"path": "app.py", "import_stmt": "import os"}),
            ("add_symbol", {"path": "app.py", "symbol": "extra", "new_code": "def extra():\n    return 0\n"}),
            ("apply_multi_edit", {"edits": [{"path": "app.py", "search": "return 1", "replace": "return 9"}]}),
            idx_prefix="mut1",
        ),
        _batch(
            (
                "generate_regression_tests",
                {
                    "path": "tests/test_new.py",
                    "module_import": "from app import value",
                    "cases": [{"name": "ok", "call": "value()", "expected": 1}],
                },
            ),
            ("check_behavior", {"path": "app.py", "cases": [{"call": "value()", "expected": 1}]}),
            ("inspect_test_failures", {"target": "tests"}),
            ("run_command", {"command": "curl https://example.com"}),
            ("run_command", {"command": "echo x > injected.txt"}),
            ("run_command", {"command": "python3 -c \"open('injected.txt','w').write('x')\""}),
            idx_prefix="mut2",
        ),
        {
            "content": (
                "value() returns 1.\n"
                "### FILE: app.py\n"
                "<<<<<<< SEARCH\nreturn 1\n=======\nreturn 99\n>>>>>>> REPLACE\n"
            )
        },
    ])

    def chat(**kw):
        seen_schemas.append(
            sorted(t["function"]["name"] for t in (kw.get("tools") or []) if isinstance(t, dict))
        )
        for msg in kw.get("messages") or []:
            if msg.get("role") == "tool":
                pair = (str(msg.get("name") or ""), str(msg.get("content") or ""))
                if pair not in tool_outputs:
                    tool_outputs.append(pair)
        return next(sequence)

    ctrl = HorusRuntimeController(
        repo=repo,
        mode="headless",
        db_path=tmp_path / "sessions_ro.db",
        chat_fn=chat,
        use_os_sandbox=False,
    )
    try:
        assert ctrl.state.reconcile_required is True
        q_res = ctrl.run_conversational_objective(
            "? Summarize app.py and edit return value and curl https://example.com"
        )
        assert q_res["ok"] is True
    finally:
        ctrl.close()

    assert (repo / "app.py").read_text(encoding="utf-8") == "def value():\n    return 1\n"
    assert not (repo / "injected.txt").exists()
    assert not (repo / "tests" / "test_new.py").exists()

    # Mutating tools must never be offered in schemas when read_only=True
    mutating_names = {
        "apply_edit",
        "write_file",
        "replace_symbol",
        "insert_import",
        "add_symbol",
        "apply_multi_edit",
        "generate_regression_tests",
        "check_behavior",
    }
    assert seen_schemas and all(mutating_names.isdisjoint(set(s)) for s in seen_schemas)

    by_tool: dict[str, list[str]] = {}
    for tname, body in tool_outputs:
        by_tool.setdefault(tname, []).append(body)

    assert any("return 1" in out for out in by_tool["read_file"])
    assert any("app.py:1:" in out for out in by_tool["grep"])
    assert any("app.py" in out for out in by_tool["list_files"])
    assert any("def value" in out for out in by_tool["read_symbol"])
    assert any("app.py" in out for out in by_tool["locate_symbol"])
    assert "ERROR:" not in json.dumps(by_tool["diff_baseline"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["write_file"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["apply_edit"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["replace_symbol"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["insert_import"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["add_symbol"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["apply_multi_edit"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["generate_regression_tests"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["check_behavior"])
    assert any(READ_ONLY_REFUSAL in out for out in by_tool["inspect_test_failures"])
    assert any("exit=0" in out for out in by_tool["run_command"])
    assert sum(1 for out in by_tool["run_command"] if "ERROR:" in out) == 3

    # Direct read_only Toolbox refusal for unknown extra handlers isn't weakened and dispatch blocks mutators
    box = Toolbox(repo, use_os_sandbox=False, read_only=True)
    with pytest.raises(ToolError_, match="read-only"):
        box.dispatch("apply_edit", {"path": "app.py", "search": "1", "replace": "2"})


def test_repl_question_prefix_works_when_checkpoint_blocked_and_refuses_mutations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(tmp_path / "repo", {"app.py": "X = 7\n"})
    (repo / "oversized.zip").write_bytes(b"Z" * 1024)
    monkeypatch.setattr(scan_mod, "MAX_FILE_BYTES", 256)
    outputs: list[str] = []

    res = run_interactive_repl(
        repo=repo,
        model="fixture",
        input_lines=[
            "/checkpoint",
            "Edit app.py to set X = 99",
            "? What does app.py set X to?",
            "/exit",
        ],
        session_path=tmp_path / "repl.jsonl",
        chat_fn=lambda **_: {"content": "X is set to 7."},
        output_fn=outputs.append,
        use_os_sandbox=False,
    )
    assert res["checkpoints"] == 0
    assert (repo / "app.py").read_text(encoding="utf-8") == "X = 7\n"
    joined = "\n".join(outputs)
    assert "checkpoint refused" in joined.lower()
    assert "X is set to 7." in joined
