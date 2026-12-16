"""Deterministic compatibility, security, and bug-fix tests for HORUS upstream reconciliation."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from horus.assimilated.aider_linter import lint_python_compile
from horus.assimilated.aider_patch import ActionType, apply_update_action, parse_patch_blocks
from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.aider_udiff import (
    RelativeIndenter,
    apply_unified_diff_to_content,
    cleanup_pure_whitespace_lines,
    find_diffs,
)
from horus.assimilated.gemini_guards import LoopDetector, detect_omission_placeholders
from horus.assimilated.opencode_edit_hints import miss_hint, normalize_for_match
from horus.assimilated.pi_resilience import is_context_overflow_error, is_truncated_turn
from horus.assimilated.vibe_checkpoints import VibeWorkspaceCheckpointer
from horus.assimilated.vibe_compaction import (
    approx_token_count,
    drop_oldest_intermediate_round,
    reorder_for_tool_adjacency,
    truncate_middle_to_tokens,
)
from horus.assimilated.vibe_io import (
    atomic_replace,
    ensure_private_dir,
    read_lines_safe,
    read_safe,
)
from horus.assimilated.vibe_python_ro import is_read_only_python
from horus.assimilated.vibe_shell_policy import (
    analyze_shell_command_policy,
    git_repository_requires_approval,
    is_read_only_command,
)
from horus.benchmarks.competitive import _run_opencode_runner, DIAGNOSTIC_TASKS
from horus.cli import main as cli_main
from horus.db import connect, init_db
from horus.engine.edits import apply_edit_to_content, parse_search_replace_blocks
from horus.engine.loop import _compact_messages, _is_test_command, run_loop
from horus.engine.ollama_chat import parse_text_tool_calls
from horus.engine.repl import run_interactive_repl
from horus.engine.session import Session
from horus.engine.structured_tools import register_structured_tools
from horus.engine.tools import ToolError_, Toolbox
from horus.memory.service import add_memory, record_engineering_episode, update_memory
from horus.quality.test_engineer import (
    audit_test_quality_source,
    generate_regression_tests_source,
)
from horus.sandbox_os import probe_bwrap_sandbox, run_in_os_sandbox


def _init_git_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for rel, content in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8", newline="\n")
    (root / "pyproject.toml").write_text(
        '[tool.pytest.ini_options]\npythonpath = ["src"]\ntestpaths = ["tests"]\n',
        encoding="utf-8",
        newline="\n",
    )
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "rec@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "Reconcile Test"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_vibe_io_v3_read_lines_long_name_and_crlf_preservation(tmp_path: Path) -> None:
    priv = tmp_path / "priv_dir"
    ensure_private_dir(priv)
    assert (priv.stat().st_mode & 0o077) == 0

    long_name = "a" * 240 + ".py"
    target = tmp_path / long_name
    atomic_replace(target, "x = 1\r\n", encoding="utf-8", newline="\r\n")
    assert target.read_bytes() == b"x = 1\r\n"

    big = tmp_path / "big.txt"
    big.write_text("\n".join(f"line-{i}" for i in range(1, 51)) + "\n", encoding="utf-8")
    bounded = read_lines_safe(big, start_line=10, limit=5, max_bytes=1024)
    assert bounded.lines == ["line-10", "line-11", "line-12", "line-13", "line-14"]
    assert bounded.was_truncated is True

    # CRLF + UTF-8 BOM preserved across Toolbox.apply_edit
    repo = _init_git_repo(tmp_path / "crlf_repo", {})
    crlf_file = repo / "src" / "win.py"
    crlf_file.parent.mkdir(parents=True, exist_ok=True)
    crlf_file.write_bytes("\ufeffdef f():\r\n    return 1\r\n".encode("utf-8"))
    box = Toolbox(repo, use_os_sandbox=False)
    box.apply_edit("src/win.py", "    return 1", "    return 2")
    raw_after = crlf_file.read_bytes()
    assert raw_after.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" in raw_after
    assert read_safe(crlf_file).text == "def f():\n    return 2\n"


def test_vibe_shell_policy_v3_python_ro_and_sandbox_ro_subpaths(tmp_path: Path) -> None:
    assert analyze_shell_command_policy(["sed", "-i", "s/a/b/", "f.py"]).requires_approval is True
    assert analyze_shell_command_policy(["sed", "s/a/b/e", "f.py"]).requires_approval is True
    assert analyze_shell_command_policy(["sed", "s/a/b/", "f.py"]).requires_approval is False
    assert is_read_only_command(["cat", "src/a.py"]) is True
    assert is_read_only_command(["sed", "-i", "s/a/b/", "src/a.py"]) is False

    assert is_read_only_python("import pathlib; print(pathlib.Path('src/a.py').read_text())") is True
    assert is_read_only_python("open('tests/test_a.py', 'w').write('x')") is False

    repo = _init_git_repo(
        tmp_path / "sec_repo",
        {
            "src/a.py": "x = 1\n",
            ".env": "SECRET=1\n",
            "tests/test_a.py": "def test_ok():\n    assert True\n",
        },
    )
    box = Toolbox(repo, protect_tests=True, allow_new_tests=["tests/test_new.py"], use_os_sandbox=False)

    # Quoted semicolons inside python -c must not break segment splitting
    out = box.run_command("python3 -c 'import math; print(int(math.sqrt(9)))'")
    assert "exit=0" in out and "3" in out

    # Secret positional access & test modification commands blocked
    with pytest.raises(ToolError_, match="Vibe path policy"):
        box.run_command("cat .env")
    with pytest.raises(ToolError_, match="modifying test files"):
        box.run_command("rm tests/test_a.py")
    with pytest.raises(ToolError_, match="modifying test files"):
        box.run_command("echo 'x' > tests/test_a.py")
    with pytest.raises(ToolError_, match="python read-only guard"):
        box.run_command("python3 -c \"open('tests/test_a.py','w').write('x')\"")
    # Reading tests/ via read-only command is allowed
    assert "def test_ok" in box.run_command("cat tests/test_a.py")

    # Malicious .git/config hook detected
    (repo / ".git" / "config").write_text("[core]\n\tfsmonitor = /tmp/evil.sh\n", encoding="utf-8")
    assert git_repository_requires_approval(["git", "status"], cwd=repo) is True
    with pytest.raises(ToolError_, match="git config policy"):
        box.run_command("git status")

    # bwrap --ro-bind enforces OS-level read-only protection on existing test files
    probe = probe_bwrap_sandbox()
    if probe.get("available"):
        rc, _out, err, meta = run_in_os_sandbox(
            "echo hacked > tests/test_a.py",
            repo,
            shell=True,
            ro_subpaths=[repo / "tests" / "test_a.py"],
        )
        assert meta["sandbox_mode"] == "bwrap_isolated"
        assert rc != 0
        assert "def test_ok" in (repo / "tests" / "test_a.py").read_text(encoding="utf-8")


def test_vibe_checkpoints_uses_history_restore_plan(tmp_path: Path) -> None:
    ws = tmp_path / "ckpt_ws"
    ws.mkdir()
    f1 = ws / "app.py"
    f1.write_text("v = 1\n", encoding="utf-8")

    mgr = VibeWorkspaceCheckpointer(ws)
    c1 = mgr.save_checkpoint("turn-1")
    assert c1["tracked_files"] == 1
    f1.write_text("v = 2\n", encoding="utf-8")
    c2 = mgr.save_checkpoint("turn-2")
    assert c2["tracked_files"] == 1
    assert mgr.checkpointer.view().has_edits(str(f1.resolve())) is True

    f1.write_text("v = 3\n", encoding="utf-8")
    (ws / "extra.py").write_text("extra = 1\n", encoding="utf-8")
    u2 = mgr.undo_last()
    assert u2["errors"] == []
    assert f1.read_text(encoding="utf-8") == "v = 2\n"
    assert not (ws / "extra.py").exists()

    u1 = mgr.undo_last()
    assert u1["errors"] == []
    assert f1.read_text(encoding="utf-8") == "v = 1\n"


def test_compaction_preserves_objective_and_tool_adjacency() -> None:
    assert approx_token_count("abcd" * 10) == 10
    assert "[... truncated ...]" in truncate_middle_to_tokens("A" * 200, 10)

    msgs = [
        {"role": "system", "content": "SYS"},
        {"role": "user", "content": "# Objective\nFix bug\n"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c1", "function": {"name": "read_file", "arguments": {}}}]},
        {"role": "tool", "name": "read_file", "tool_call_id": "c1", "content": "x" * 2000},
        {"role": "user", "content": "nudge 1"},
        {"role": "assistant", "content": "", "tool_calls": [{"id": "c2", "function": {"name": "run_command", "arguments": {}}}]},
        {"role": "tool", "name": "run_command", "tool_call_id": "c2", "content": "log" * 1000},
        {"role": "user", "content": "nudge 2"},
        {"role": "assistant", "content": "latest"},
    ]
    _compact_messages(msgs, max_chars=2200)
    assert msgs[0]["content"] == "SYS"
    assert "# Objective\nFix bug" in msgs[1]["content"]

    displaced = [
        {"role": "assistant", "content": "", "tool_calls": [{"id": "id1", "function": {"name": "a"}}]},
        {"role": "user", "content": "interleaved"},
        {"role": "tool", "name": "a", "tool_call_id": "id1", "content": "ok"},
    ]
    ordered = reorder_for_tool_adjacency(displaced)
    assert [m["role"] for m in ordered] == ["assistant", "tool", "user"]
    assert drop_oldest_intermediate_round(
        [
            {"role": "system", "content": "s"},
            {"role": "user", "content": "obj"},
            {"role": "assistant", "content": "a1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a2"},
        ]
    ) == [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "obj"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
    ]


def test_aider_udiff_patch_reasoning_linter_and_opencode_hints(tmp_path: Path) -> None:
    # Unclosed <think> and case-insensitive reasoning tags
    assert strip_all_reasoning_blocks("ok\n<THINK>truncated reasoning") == "ok"
    assert parse_search_replace_blocks("File: a.py\n<<<<<<< SEARCH\nx\n=======\ny\n  >>>>>>> REPLACE\n") == [
        ("a.py", "x", "y")
    ]

    # Empty replacement should succeed in edits.py
    assert apply_edit_to_content("a\nb\nc\n", "b\n", "") == "a\nc\n"

    # cleanup_pure_whitespace_lines slice fix + RelativeIndenter round-trip
    assert cleanup_pure_whitespace_lines(["   \r\n", "   ", "code\n"]) == ["\r\n", "", "code\n"]
    sample = "def f():\n    if True:\n        return 1\n    return 0\n"
    ri = RelativeIndenter([sample])
    rel = ri.make_relative(sample)
    assert ri.make_absolute(rel) == sample

    # Unclosed diff fence should not drop last line, and <think> diff is ignored
    diff_msg = (
        "<think>\n```diff\n--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-bad\n+worse\n```\n</think>\n"
        "```diff\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n def f():\n-    return 1\n+    return 2"
    )
    diffs = find_diffs(diff_msg)
    assert len(diffs) == 1 and diffs[0][0] == "x.py"
    assert "return 2" in apply_unified_diff_to_content("def f():\n    return 1\n", diffs[0][1])

    # OpenAI/Codex *** Begin Patch
    patch_txt = (
        "*** Begin Patch\n"
        "*** Update File: mod.py\n"
        "@@ def f():\n"
        "-    return 1\n"
        "+    return 42\n"
        "*** Add File: new_mod.py\n"
        "+Z = 9\n"
        "*** End Patch\n"
    )
    actions = parse_patch_blocks(patch_txt, lambda p: "def f():\n    return 1\n")
    assert len(actions) == 2
    assert actions[0].type is ActionType.UPDATE
    assert "return 42" in apply_update_action("def f():\n    return 1\n", actions[0])

    # Linter compile check
    assert lint_python_compile("ok.py", "x = 1\n") is None
    assert lint_python_compile("bad.py", "def f(:\n    pass\n") is not None

    # OpenCode Unicode normalization + already-applied + line-voting missHint
    src_uni = "def greet():\n    return \u201chello\u201d \u2014 'world'\n"
    assert "hello" in normalize_for_match(src_uni)
    assert "return 'bye'" in apply_edit_to_content("def g():\n    return ‘hi’\n", "    return 'hi'", "    return 'bye'")
    assert "already be applied" in (miss_hint("x = 'already_here_and_long_enough'\n", "x = 'old'", "x = 'already_here_and_long_enough'") or "")
    hint = miss_hint("a = 1\nb = 2\nc = 3\nd = 4\n", "b = 2\nc = 999\nd = 4\n", "")
    assert hint and "2: b = 2" in hint and "3: c = 3" in hint


def test_gemini_guards_pi_resilience_and_json_repair(tmp_path: Path) -> None:
    ld = LoopDetector(k1_threshold=3, cycle_threshold=3, max_period=4)
    for _ in range(2):
        assert ld.record_tool_call("apply_edit", {"p": 1}).detected is False
        assert ld.record_tool_call("run_command", {"c": "pytest"}).detected is False
    assert ld.record_tool_call("apply_edit", {"p": 1}).detected is False
    res_cyc = ld.record_tool_call("run_command", {"c": "pytest"})
    assert res_cyc.detected is True and res_cyc.period == 2

    ld_txt = LoopDetector()
    chunk = "I will now inspect the remaining module implementation carefully. "
    triggered = False
    for _ in range(12):
        if ld_txt.check_content(chunk).detected:
            triggered = True
            break
    assert triggered is True

    assert detect_omission_placeholders("def f():\n    # rest of code ...\n") == ["rest of code ..."]
    assert is_context_overflow_error("prompt too long; exceeded max context length by 120 tokens") is True
    assert is_context_overflow_error("ThrottlingException: Too many tokens, rate limit") is False
    assert is_truncated_turn({"done_reason": "length"}) is True

    # String-literal comma inside code must survive JSON repair
    raw = '<tool_call>{"name": "write_file", "arguments": {"path": "a.py", "content": "arr = [1, 2,]\n",}}</tool_call>'
    calls = parse_text_tool_calls(raw, {"write_file"})
    assert calls[0]["function"]["arguments"]["content"] == "arr = [1, 2,]\n"

    # echo pytest must not count as test run
    assert _is_test_command("echo pytest") is False
    assert _is_test_command("python3 -m pytest tests -q") is True


def test_quality_memory_structured_tools_physics_cli_and_opencode_probe(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # test_engineer assert-prefix deduplication & class Test* support
    src = generate_regression_tests_source(
        "from mod import f",
        [{"name": "c1", "assertions": ["assert f(1) == 1", "f(2) == 2"]}],
    )
    assert "assert assert" not in src
    cls_src = "class TestSuite:\n    def test_one(self):\n        assert 1 + 1 == 2\n"
    assert audit_test_quality_source(cls_src)["ok"] is True

    # structured_tools: locate_symbol collects DEFs even after 60 REFs; add_symbol allows pre-existing dead code
    repo = _init_git_repo(
        tmp_path / "st_repo",
        {
            "src/a_refs.py": "\n".join("target_fn()" for _ in range(70)) + "\n",
            "src/z_def.py": "def target_fn():\n    return 1\n    dead = 2\n",
        },
    )
    box = Toolbox(repo, use_os_sandbox=False)
    register_structured_tools(box)
    loc = box.dispatch("locate_symbol", {"symbol": "target_fn"})
    assert "DEF src/z_def.py:" in loc
    add_res = box.dispatch("add_symbol", {"path": "src/z_def.py", "code": "def helper():\n    return 9\n"})
    assert "added symbol" in add_res

    # memory: update_memory blocks promoting fixture -> professional_experience; sealed benchmark tagged
    db_path = init_db(tmp_path / "mem.db")
    conn = connect(db_path)
    try:
        fix = add_memory(
            conn,
            category="successful_solutions",
            title="Fix",
            content="Fixture text",
            capability_class="fixture_driven",
            is_fixture=True,
        )
        with pytest.raises(ValueError, match="Fixture-derived"):
            update_memory(conn, fix.id, category="professional_experience")
        ep = record_engineering_episode(
            conn,
            agent_id="pqe",
            task_type="bench",
            context_summary="sealed",
            is_sealed_benchmark=True,
            promote_to_memory=True,
        )
        row = conn.execute(
            "SELECT action_summary, lesson_learned, capability_class, promoted_memory_id FROM experience_records WHERE id = ?",
            (ep.id,),
        ).fetchone()
        assert "sealed_benchmark=true" in row["action_summary"]
        assert "sealed_benchmark:true" in row["lesson_learned"]
        assert row["capability_class"] == "unverified"
        assert row["promoted_memory_id"] is None
    finally:
        conn.close()

    # Physics CLI check
    rc = cli_main(["physics", "verify", "--fast", "--json"])
    assert rc == 0
    phys = json.loads(capsys.readouterr().out)
    assert phys["ok"] is True and phys["execution_mode"] == "CLASSICAL_SIMULATION"

    # OpenCode Windows shim probe reports unavailable honestly on WSL2
    oc = _run_opencode_runner(
        DIAGNOSTIC_TASKS["diag-nochange-clean"],
        repo,
        model="qwen3-8b-16k:latest",
        opencode_bin="/mnt/c/Users/osiri/AppData/Roaming/npm/opencode",
    )
    assert oc["status"] == "unavailable"


def test_loop_repl_multi_turn_and_truncated_turn_guard(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "horus_home"))
    repo = _init_git_repo(tmp_path / "repl2", {"src/a.py": "X = 1\n"})
    seen_users: list[str] = []
    call_idx = {"n": 0}

    def chat_fn(messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        call_idx["n"] += 1
        seen_users.append(str(messages[-1].get("content", "")))
        if call_idx["n"] == 1:
            return {
                "content": "",
                "done_reason": "length",
                "tool_calls": [{"id": "t1", "function": {"name": "write_file", "arguments": {"path": "src/a.py", "content": "X = 999"}}}],
            }
        return {"content": "handled", "tool_calls": []}

    run_interactive_repl(
        repo=repo,
        model="fake",
        use_os_sandbox=False,
        chat_fn=chat_fn,
        input_lines=["first request", "second request", "/compact", "/exit"],
        output_fn=lambda _: None,
    )
    # Truncated tool call must NOT overwrite src/a.py
    assert (repo / "src/a.py").read_text(encoding="utf-8") == "X = 1\n"
    assert any("second request" in u for u in seen_users)

    # Direct run_loop deadline_s timeout test
    sess = Session(tmp_path / "to.jsonl", task="t", model="fake")
    _m, st = run_loop(
        repo=repo,
        objective="t",
        model="fake",
        session=sess,
        use_os_sandbox=False,
        deadline_s=-0.1,
        chat_fn=lambda **kw: {"content": "never", "tool_calls": []},
    )
    assert st.failure_class == "timeout"


def test_noop_edit_rejection_live_replay_isolation_and_test_nudge_gating(tmp_path: Path) -> None:
    repo = _init_git_repo(tmp_path / "traj_fix", {"src/a.py": "X = 1\n", "tests/test_a.py": "def test_fail():\n    assert False\n"})
    box = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match="no-op edit"):
        box.apply_edit("src/a.py", "X = 1", "X = 1")

    sess_path = tmp_path / "live.jsonl"
    sess = Session(sess_path, task="fix", model="fake")
    turn_idx = {"n": 0}
    seen_msgs: list[list[dict[str, Any]]] = []

    def chat_fn(messages: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        turn_idx["n"] += 1
        seen_msgs.append([dict(m) for m in messages])
        if turn_idx["n"] == 1:
            return {
                "content": "",
                "tool_calls": [{"id": "c1", "function": {"name": "apply_edit", "arguments": {"path": "src/a.py", "search": "X = 1", "replace": "X = 2"}}}],
            }
        if turn_idx["n"] == 2:
            return {
                "content": "",
                "tool_calls": [{"id": "c2", "function": {"name": "run_command", "arguments": {"command": "python3 -m pytest tests -q"}}}],
            }
        if turn_idx["n"] == 3:
            # Revert X = 2 -> X = 1, wait: no! After a failed command, edit X = 2 -> X = 1 then re-apply X = 1 -> X = 2 in live session
            return {
                "content": "",
                "tool_calls": [{"id": "c3", "function": {"name": "apply_edit", "arguments": {"path": "src/a.py", "search": "X = 2", "replace": "X = 1"}}}],
            }
        if turn_idx["n"] == 4:
            return {
                "content": "",
                "tool_calls": [{"id": "c4", "function": {"name": "apply_edit", "arguments": {"path": "src/a.py", "search": "X = 1", "replace": "X = 2"}}}],
            }
        return {"content": "done", "tool_calls": []}

    msgs, st = run_loop(
        repo=repo,
        objective="fix",
        model="fake",
        session=sess,
        use_os_sandbox=False,
        max_turns=6,
        chat_fn=chat_fn,
    )
    # Turn 4 re-applying an earlier live edit must NOT be skipped as resumed-session replay
    assert st.replayed_actions_skipped == 0
    assert (repo / "src/a.py").read_text(encoding="utf-8") == "X = 2\n"
    # Test failure nudge must be emitted right after turn 2 (failed command), NOT after turn 3 (apply_edit)
    nudge_text = "The latest test command failed."
    nudge_count = sum(1 for m in msgs if m.get("role") == "user" and nudge_text in str(m.get("content", "")))
    assert nudge_count == 1
