# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression suite for the 2026-12-20 P0 planning, approval-routing, edit-safety, and memory fixes."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pytest

from horus.engine.loop import run_loop
from horus.engine.ollama_chat import parse_text_tool_calls
from horus.engine.session import Session
from horus.engine.tools import ToolError_, Toolbox
from horus.tui.intent import is_planning_request
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.inline import run_interactive_session


def _call(name: str, **arguments: object) -> dict[str, object]:
    return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": arguments}}]}


def test_python_fenced_json_tool_call_is_parsed() -> None:
    raw = (
        "Let me inspect the configuration specification first.\n"
        "```python\n"
        '{"name": "read_file", "arguments": {"path": "docs/CFG-001-configuration-and-enforcement.md"}}\n'
        "```\n"
    )
    calls = parse_text_tool_calls(raw, {"read_file", "grep", "list_files"})
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "read_file"
    assert calls[0]["function"]["arguments"] == {
        "path": "docs/CFG-001-configuration-and-enforcement.md"
    }


def test_planning_intent_detection_distinguishes_plans_from_mutations() -> None:
    assert is_planning_request("develop deep understanding of the codebase, develop sprint plan")
    assert is_planning_request("Do not modify files. Generate a sprint plan.")
    assert is_planning_request("Inspect tracked source files.")
    assert not is_planning_request("Fix f in demo.py to return 2.")
    assert not is_planning_request("Develop a sprint plan and implement the fix in demo.py")
    assert not is_planning_request("Write plan.md with the sprint plan")


def test_pasted_and_indented_approvals_never_reach_chat_or_execute(tmp_path: Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "demo.py").write_text("def f():\n    return 1\n", encoding="utf-8")
    chat_seen: list[bool] = []

    def fail_chat(**_kw: object) -> dict[str, object]:
        chat_seen.append(True)
        return {"content": "unexpected chat call"}

    with patch("horus.tui.runtime.run_in_os_sandbox", return_value=(0, "ok", "", {})) as shell_mock:
        ctrl = HorusRuntimeController(
            repo=repo,
            db_path=tmp_path / "horus.db",
            chat_fn=fail_chat,
            use_os_sandbox=True,
        )
        try:
            res = ctrl.execute_governed_shell("mkdir scratch-dir")
            assert res["requires_authorization"]
            req = res["authorization_request"]
            token = f"/approve {req.authorization_id} once"

            run_interactive_session(
                ctrl,
                force_plain=True,
                scripted_inputs=[f"\x1b[200~{token}\x1b[201~", f" {token}"],
                output_fn=lambda _: None,
            )
            assert chat_seen == []
            assert shell_mock.call_count == 0
            assert req.status == "PENDING"
        finally:
            ctrl.close()


def test_short_file_overwrite_and_last_line_erasure_are_refused(tmp_path: Path) -> None:
    unit = tmp_path / "demo.py"
    unit.write_text("from demo import f\n", encoding="utf-8")
    box = Toolbox(tmp_path, use_os_sandbox=False)
    with pytest.raises(ToolError_):
        box.apply_edit("demo.py", "", "x = 1\n")
    with pytest.raises(ToolError_):
        box.apply_edit("demo.py", "from demo import f", "")
    assert unit.read_text(encoding="utf-8") == "from demo import f\n"


def test_identical_failed_edit_dispatches_once_while_corrected_search_succeeds(tmp_path: Path) -> None:
    unit = tmp_path / "demo.py"
    unit.write_text("def f():\n    return 1\n", encoding="utf-8")
    real_apply = Toolbox.apply_edit
    seen_calls: list[str] = []

    def spy(self: Toolbox, path: str, search: str, replace: str) -> str:
        seen_calls.append(search)
        return real_apply(self, path, search, replace)

    seq = iter([
        _call("read_file", path="demo.py"),
        _call("apply_edit", path="demo.py", search="return 999", replace="return 2"),
        _call("read_file", path="demo.py"),
        _call("apply_edit", path="demo.py", search="return 999", replace="return 2"),
        _call("apply_edit", path="demo.py", search="return 1", replace="return 2"),
        {"content": "Updated demo.py."},
    ])
    with patch.object(Toolbox, "apply_edit", spy):
        _, stats = run_loop(
            repo=tmp_path,
            objective="Fix f in demo.py to return 2.",
            model="fixture",
            client=object(),  # type: ignore[arg-type]
            session=Session(tmp_path / "sess.jsonl"),
            chat_fn=lambda **_kw: next(seq, {"content": "done"}),
            max_turns=8,
            read_only=False,
            use_os_sandbox=False,
        )
    assert seen_calls == ["return 999", "return 1"]
    assert stats.edits_applied == 1
    assert unit.read_text(encoding="utf-8") == "def f():\n    return 2\n"
