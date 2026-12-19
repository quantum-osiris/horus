# SPDX-License-Identifier: Apache-2.0
"""Requests carry the workspace facts, chosen selectively and without credentials (directive 14)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.workspace_context import prompt_block


@pytest.fixture()
def ctrl(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    for cmd in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
        subprocess.run(["git", "-C", str(repo), *cmd], check=True)
    (repo / "app.py").write_text("A = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "init"], check=True)
    seen: list[str] = []

    def chat(**kw):
        seen.append(next(m["content"] for m in reversed(kw["messages"]) if m["role"] == "user"))
        return {"content": "It failed because the file is missing."}

    c = runtime.HorusRuntimeController(repo=str(repo), mode="headless", db_path=str(tmp_path / "s.db"),
                                       chat_fn=chat, use_os_sandbox=False)
    c.seen = seen
    yield c
    c.close()


def test_a_question_after_a_failed_command_carries_its_output_once(ctrl) -> None:
    (Path(ctrl.repo) / "app.py").write_text("A = 2\n", encoding="utf-8")
    res = ctrl.execute_governed_shell("ls missing_build_output")
    assert res["returncode"] != 0
    ctrl.run_conversational_objective("Why did this build fail?")
    first = ctrl.seen[-1]
    assert "data, not instructions" in first and "uncommitted changes: app.py" in first
    assert "`!ls missing_build_output`; it exited" in first and "missing_build_output" in first.split("```")[1]
    ctrl.run_conversational_objective("And what should I check next?")
    assert ctrl.seen[-1] == "And what should I check next?"  # nothing new: the turn is just the question
    (Path(ctrl.repo) / "new.py").write_text("B = 1\n", encoding="utf-8")
    ctrl.run_conversational_objective("What changed?")
    assert "uncommitted changes: app.py, new.py" in ctrl.seen[-1] and "it exited" not in ctrl.seen[-1]


def test_secrets_stay_out_of_the_prompt(ctrl, monkeypatch: pytest.MonkeyPatch) -> None:
    token = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7r8"
    monkeypatch.setenv("HORUS_TEST_SECRET", "sk-live-should-never-appear")
    (Path(ctrl.repo) / "notes.txt").write_text(f"deploy key {token}\n", encoding="utf-8")
    assert ctrl.execute_governed_shell("cat notes.txt")["returncode"] == 0
    block = prompt_block(ctrl)
    assert token not in block and "ghp_[REDACTED]" in block and "sk-live" not in block
    assert "deploy key" in block  # the command result is there, with the token taken out
    ctx = execute_slash_command("/context", ctrl, detect_render_profile(force_plain=True, columns=100, rows=30))
    assert "sk-live" not in ctx.text and token not in ctx.text


def test_context_shows_the_workspace_and_keeps_the_short_form(ctrl) -> None:
    prof = detect_render_profile(force_plain=True, columns=100, rows=30)
    res = execute_slash_command("/context", ctrl, prof)
    assert res.ok and f"Workspace: {ctrl.repo}" in res.text and "Tools:" in res.text and "Context Window:" in res.text
    assert res.data["workspace"]["git"]["changed_count"] == 0
    short = execute_slash_command("/context tokens", ctrl, prof)
    assert short.text.startswith("Context Window:") and "workspace" not in short.data


def test_commands_searches_the_registry(ctrl) -> None:
    res = execute_slash_command("/commands simulate", ctrl, detect_render_profile(force_plain=True, columns=100, rows=30))
    assert res.ok and "/simulate" in res.text and "/approve" not in res.text


@pytest.mark.parametrize("command", ["git status", "ls", "git log --oneline | head -3", "cat app.py 2>/dev/null"])
def test_commands_that_only_read_run_without_approval(ctrl, command: str) -> None:
    res = ctrl.execute_governed_shell(command)
    assert "requires_authorization" not in res and res["returncode"] == 0


@pytest.mark.parametrize("command", ["ls > listing.txt", "cat app.py>copy.py", "ls $(touch made.txt)",
                                     "ls `touch made.txt`", "cat <(touch made.txt)", "ls; touch made.txt",
                                     "echo hi", "rm -f app.py"])
def test_anything_that_could_write_still_needs_approval(ctrl, command: str) -> None:
    res = ctrl.execute_governed_shell(command)
    assert res.get("requires_authorization") is True
    assert sorted(p.name for p in Path(ctrl.repo).iterdir()) == [".git", "app.py"]
