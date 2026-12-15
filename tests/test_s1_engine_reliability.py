# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Sprint S1 unit & reliability tests: shared tool registry, python3 pre-resolution,
crash-safe idempotent resume, compaction, no-op blocking, and integrated verifier."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

import pytest

from horus.engine.loop import run_loop
from horus.engine.session import Session
from horus.engine.tools import Toolbox, ToolError_


def _make_git_project(tmp_path: Path) -> Path:
    ws = tmp_path / "proj"
    ws.mkdir(parents=True, exist_ok=True)
    (ws / "calc.py").write_text("def mul(a: int, b: int) -> int:\n    return a + b\n", encoding="utf-8")
    (ws / "tests").mkdir()
    (ws / "tests" / "test_calc.py").write_text(
        "from calc import mul\n\ndef test_mul():\n    assert mul(3, 4) == 12\n",
        encoding="utf-8",
    )
    return ws


def test_s11_register_tool_shared_registry_and_python_preresolution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = _make_git_project(tmp_path)
    box = Toolbox(ws)
    seen: list[dict[str, Any]] = []
    box.register_tool(
        {
            "type": "function",
            "function": {
                "name": "custom_ping",
                "description": "Custom ping tool",
                "parameters": {
                    "type": "object",
                    "properties": {"tag": {"type": "string"}},
                    "required": ["tag"],
                },
            },
        },
        lambda args: (seen.append(args) or f"pong:{args['tag']}"),
    )
    names = [s["function"]["name"] for s in box.schemas()]
    assert "custom_ping" in names
    assert box.dispatch("custom_ping", {"tag": "s1"}) == "pong:s1"
    assert seen == [{"tag": "s1"}]

    # Malformed .py edit either auto-aligns cleanly or is refused before writing corrupt syntax.
    aligned_out = box.apply_edit("calc.py", "def mul(a: int, b: int) -> int:", "    def mul(a: int, b: int) -> int:")
    assert "applied edit to calc.py" in aligned_out
    assert (ws / "calc.py").read_text(encoding="utf-8").startswith("def mul(")
    with pytest.raises(ToolError_, match="refused edit to 'calc.py'"):
        box.apply_edit("calc.py", "    return a + b", "    def broken(:\n        pass")
    assert "return a + b" in (ws / "calc.py").read_text(encoding="utf-8")

    # Force sanitized PATH to exclude `.venv/bin` so bare `python` is absent on PATH
    # and verify bare `python` is pre-resolved to `python3` BEFORE execution (runs exactly once).
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("VIRTUAL_ENV", "")
    marker = ws / "side_effect.log"
    out = box.run_command("python -c \"open('side_effect.log', 'a').write('X')\"")
    assert "exit=0" in out
    assert marker.read_text(encoding="utf-8") == "X"


def test_s12_crash_safe_session_resume_idempotent_replay(tmp_path: Path) -> None:
    ws = _make_git_project(tmp_path)
    sess_path = tmp_path / "sess.jsonl"

    # Turn 1 applies edit, then process crashes leaving a truncated trailing JSON line.
    s1 = Session(sess_path, task="fix-mul", model="fixture")
    calls_1 = {"n": 0}

    def chat_before_crash(messages, tools, temperature, num_ctx, num_predict):
        calls_1["n"] += 1
        if calls_1["n"] == 1:
            return {
                "content": "applying fix",
                "tool_calls": [
                    {
                        "id": "call-fix",
                        "function": {
                            "name": "apply_edit",
                            "arguments": {
                                "path": "calc.py",
                                "search": "return a + b",
                                "replace": "return a * b",
                            },
                        },
                    }
                ],
            }
        return {"content": "done", "tool_calls": []}

    run_loop(repo=ws, objective="fix mul", model="fixture", session=s1, max_turns=4, chat_fn=chat_before_crash)
    # Simulate abrupt crash mid-write on trailing JSON line.
    with sess_path.open("a", encoding="utf-8") as fh:
        fh.write('{"event": "llm_turn", "truncated": ')

    s2 = Session(sess_path, task="fix-mul", model="fixture")
    recovered_msgs = s2.messages()
    assert len(recovered_msgs) >= 3
    assert len(s2.applied_action_keys()) == 1

    # Resumed session re-emits the already-applied edit and adds a new regression test.
    calls_2 = {"n": 0}

    def chat_resumed(messages, tools, temperature, num_ctx, num_predict):
        calls_2["n"] += 1
        if calls_2["n"] == 1:
            return {
                "content": "re-emitting prior edit + writing new test",
                "tool_calls": [
                    {
                        "id": "call-fix-dup",
                        "function": {
                            "name": "apply_edit",
                            "arguments": {
                                "path": "calc.py",
                                "search": "return a + b",
                                "replace": "return a * b",
                            },
                        },
                    },
                    {
                        "id": "call-new-test",
                        "function": {
                            "name": "write_file",
                            "arguments": {
                                "path": "tests/test_mul_regression.py",
                                "content": "from calc import mul\n\ndef test_neg():\n    assert mul(-2, 5) == -10\n",
                            },
                        },
                    },
                ],
            }
        return {"content": "verified complete", "tool_calls": []}

    _, stats2 = run_loop(
        repo=ws,
        objective="fix mul",
        model="fixture",
        session=s2,
        max_turns=6,
        allow_new_tests=True,
        chat_fn=chat_resumed,
        verify_command=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        protected_tests=["tests/test_calc.py"],
        required_new_tests=["tests/test_mul_regression.py"],
    )
    assert stats2.replayed_actions_skipped == 1
    assert stats2.verifier_receipt_id.startswith("vrcpt_")
    assert stats2.verifier_outcome_class == "passed"
    assert (ws / "calc.py").read_text(encoding="utf-8") == "def mul(a: int, b: int) -> int:\n    return a * b\n"


def test_s12_compaction_and_noop_read_blocking(tmp_path: Path) -> None:
    ws = _make_git_project(tmp_path)
    (ws / "big.txt").write_text("\n".join(f"line_{i:04d}=" + ("A" * 40) for i in range(40)), encoding="utf-8")

    turn = {"n": 0}
    saw_compacted_msg = {"yes": False}

    def chat_loop(messages, tools, temperature, num_ctx, num_predict):
        turn["n"] += 1
        if any("[compacted tool output:" in str(m.get("content") or "") for m in messages):
            saw_compacted_msg["yes"] = True
        if turn["n"] == 1:
            return {
                "content": "reading big.txt first time",
                "tool_calls": [{"id": "r1", "function": {"name": "read_file", "arguments": {"path": "big.txt"}}}],
            }
        if turn["n"] == 2:
            # Immediate duplicate read must be blocked as no-op!
            return {
                "content": "reading big.txt again",
                "tool_calls": [{"id": "r2", "function": {"name": "read_file", "arguments": {"path": "big.txt"}}}],
            }
        if turn["n"] in (3, 4, 5, 6):
            return {
                "content": "reading another chunk",
                "tool_calls": [
                    {
                        "id": f"c_{turn['n']}",
                        "function": {"name": "read_file", "arguments": {"path": "calc.py", "offset": turn["n"] - 3}},
                    }
                ],
            }
        return {"content": "finished", "tool_calls": []}

    sess = Session(tmp_path / "compact.jsonl", task="compact-noop", model="fixture")
    _, stats = run_loop(
        repo=ws,
        objective="inspect repo",
        model="fixture",
        session=sess,
        max_turns=10,
        compact_max_chars=1800,
        chat_fn=chat_loop,
    )
    assert stats.noop_calls_blocked == 1
    assert stats.compactions >= 1
    assert saw_compacted_msg["yes"] is True


def test_s13_unified_cli_chat_profiles_and_registrars(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, mock_ollama_factory
) -> None:
    from horus.cli import build_parser, main as horus_cli_main
    from horus.engine.profiles import get_profile

    prof = get_profile("qwen3-8b-16k:latest")
    assert prof["profile_key"] == "qwen3-8b-16k"
    assert prof["num_ctx"] == 16384
    assert prof["temperature"] == 0.1

    parser = build_parser()
    chat_args = parser.parse_args(
        ["chat", "--task", "check status", "--with-github", "--with-self-tools", "--profile"]
    )
    assert chat_args.task == "check status"
    assert chat_args.with_github is True
    assert chat_args.with_self_tools is True
    assert chat_args.profile is True

    ws = _make_git_project(tmp_path)
    seen_tools: list[str] = []

    def fake_run_loop(**kwargs: Any) -> tuple[list[dict[str, Any]], Any]:
        from horus.engine.loop import LoopStats

        box = Toolbox(kwargs["repo"])
        for fn in kwargs.get("tool_registrars") or ():
            fn(box)
        seen_tools.extend(s["function"]["name"] for s in box.schemas())
        return [], LoopStats(failure_class="completed", turns=1)

    monkeypatch.setattr("horus.engine.cli.run_loop", fake_run_loop)
    with mock_ollama_factory(generate_text="ok") as srv:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv.base_url)
        rc = horus_cli_main(
            [
                "chat",
                "--repo",
                str(ws),
                "--task",
                "inspect everything",
                "--model",
                "qwen3-8b-16k:latest",
                "--session",
                str(tmp_path / "chat_sess.jsonl"),
                "--with-github",
                "--with-self-tools",
                "--profile",
            ]
        )
    assert rc == 0
    assert {"github_inspect_repo", "github_list_workflows", "self_status", "resources_discover", "inspect_capabilities", "gaps_scan"}.issubset(
        set(seen_tools)
    )
    out = json.loads(capsys.readouterr().out)
    assert out["failure_class"] == "completed"
