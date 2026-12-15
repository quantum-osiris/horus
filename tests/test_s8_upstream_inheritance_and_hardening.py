"""Deterministic compatibility, hardening, and adversarial tests for HORUS S8
(upstream source inheritances, AST/tx crash recovery, completion gate, mutation audit,
held-out Track A tasks, and trajectory artifact archival).
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
from typing import Any

import pytest

from horus.assimilated.aider_reasoning import (
    remove_reasoning_content,
    strip_all_reasoning_blocks,
)
from horus.assimilated.aider_udiff import (
    RelativeIndenter,
    apply_unified_diff_to_content,
    find_diffs,
)
from horus.assimilated.vibe_checkpoints import VibeWorkspaceCheckpointer
from horus.assimilated.vibe_compaction import drop_oldest_round, extract_summary
from horus.assimilated.vibe_io import atomic_replace, decode_safe, encode_safe
from horus.assimilated.vibe_shell_policy import analyze_shell_command_policy, path_candidates
from horus.benchmarks.competitive import (
    HELDOUT_TASKS,
    list_tasks,
    run_track_a_benchmark,
)
from horus.cli import main as cli_main
from horus.db import connect, init_db
from horus.engine.edits import parse_search_replace_blocks
from horus.engine.loop import run_loop
from horus.engine.ollama_chat import parse_text_tool_calls
from horus.engine.repl import run_interactive_repl
from horus.engine.session import Session
from horus.engine.structured_tools import (
    recover_incomplete_transactions,
    register_structured_tools,
)
from horus.engine.tools import ToolError_, Toolbox
from horus.memory.service import record_engineering_episode, search_memory
from horus.quality.test_engineer import (
    audit_test_quality_source,
    run_lightweight_mutation_check,
    verify_regression_test_discriminates,
)


def _init_git_repo(root: Path, files: dict[str, str]) -> Path:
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
    subprocess.run(["git", "config", "user.email", "s8@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "S8 Test"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_assimilated_vibe_io_and_checkpoints_non_git_repl(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "horus_home"))
    crlf_bom = "\ufeffline1\r\nline2\r\n".encode("utf-8")
    dec = decode_safe(crlf_bom)
    assert dec.encoding == "utf-8-sig"
    assert dec.newline == "\r\n"
    assert dec.text == "line1\nline2\n"
    assert encode_safe(dec.text, encoding=dec.encoding, newline=dec.newline) == crlf_bom

    # Non-git workspace: greenfield git checkpoints would fail, VibeWorkspaceCheckpointer succeeds!
    ws = tmp_path / "nongit"
    ws.mkdir()
    target = ws / "notes.txt"
    atomic_replace(target, "v1\r\n", encoding="utf-8", newline="")
    assert target.read_bytes() == b"v1\r\n"

    mgr = VibeWorkspaceCheckpointer(ws)
    ck = mgr.save_checkpoint("before-edit")
    assert ck["tracked_files"] == 1
    target.write_text("v2_mutated\r\n", encoding="utf-8")
    (ws / "extra.tmp").write_text("unwanted", encoding="utf-8")
    undone = mgr.undo_last()
    assert undone["errors"] == []
    assert target.read_bytes() == b"v1\r\n"
    assert not (ws / "extra.tmp").exists()

    # Verify REPL slash /checkpoint and /undo work cleanly on non-git workspace
    outs: list[str] = []
    res = run_interactive_repl(
        repo=ws,
        model="fake",
        use_os_sandbox=False,
        chat_fn=lambda **kw: (
            target.write_text("corrupted", encoding="utf-8")
            or {"content": "edited", "tool_calls": []}
        ),
        input_lines=["/checkpoint safe", "touch notes", "/undo", "/exit"],
        output_fn=outs.append,
    )
    assert res["commands_run"] == 4
    assert target.read_bytes() == b"v1\r\n"


def test_assimilated_vibe_shell_policy_and_compaction(tmp_path: Path) -> None:
    assert analyze_shell_command_policy(["sort", "-o", "out.txt", "in.txt"]).requires_approval is True
    assert analyze_shell_command_policy(["find", ".", "-delete"]).requires_approval is True
    assert analyze_shell_command_policy(["git", "diff", "--ext-diff"]).requires_approval is True
    assert path_candidates(["grep", "-f", ".env", "src"], inspect_positional_paths=False) == (".env",)

    repo = _init_git_repo(tmp_path / "shell_repo", {"src/a.py": "x = 1\n", ".env": "K=V\n", "tests/test_a.py": "def test_a(): assert True\n"})
    box = Toolbox(repo, protect_tests=True, use_os_sandbox=False)
    with pytest.raises(ToolError_, match="Vibe option policy"):
        box.run_command("find . -delete")
    with pytest.raises(ToolError_, match="Vibe path policy"):
        box.run_command("grep -f .env src/a.py")

    assert extract_summary("foo <summary>done step 1</summary> bar") == "done step 1"
    msgs = [
        {"role": "system", "content": "sys"},
        {"role": "user", "content": "u1"},
        {"role": "assistant", "content": "a1"},
        {"role": "tool", "content": "t1"},
        {"role": "user", "content": "u2"},
        {"role": "assistant", "content": "a2"},
    ]
    pruned = drop_oldest_round(msgs)
    assert pruned is not None
    assert [m["content"] for m in pruned] == ["sys", "u2", "a2"]


def test_assimilated_aider_reasoning_and_udiff(tmp_path: Path) -> None:
    noisy = (
        "<think>\nThinking about edit\n</think>\n"
        '<tool_call>{"name": "read_file", "arguments": {"path": "a.py"}}</tool_call>'
    )
    assert "<think>" not in strip_all_reasoning_blocks(noisy)
    calls = parse_text_tool_calls(noisy, {"read_file"})
    assert len(calls) == 1 and calls[0]["function"]["name"] == "read_file"

    dangling = "reasoning garbage</think>\nFile: x.py\n<<<<<<< SEARCH\nold\n=======\nnew\n>>>>>>> REPLACE\n"
    assert remove_reasoning_content(dangling, "think").startswith("File: x.py")
    assert len(parse_search_replace_blocks(dangling)) == 1

    ind = RelativeIndenter(["    a\n        b\n"])
    assert "b" in ind.make_relative("    a\n        b\n")

    udiff_msg = (
        "```diff\n"
        "--- a/mod.py\n"
        "+++ b/mod.py\n"
        "@@ -1,2 +1,2 @@\n"
        " def f():\n"
        "-    return 1\n"
        "+    return 2\n"
        "```\n"
    )
    diffs = find_diffs(udiff_msg)
    assert len(diffs) == 1 and diffs[0][0] == "mod.py"
    updated = apply_unified_diff_to_content("def f():\n    return 1\n", diffs[0][1])
    assert "return 2" in updated


def test_s8_ast_precondition_ambiguity_tx_recovery_and_allowlist(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "hard_repo",
        {
            "src/mod.py": (
                "class C:\n"
                "    async def run(self) -> int:\n"
                "        return 1\n\n"
                "def dup() -> int:\n"
                "    return 1\n\n"
                "def dup() -> int:\n"
                "    return 2\n"
            ),
            "src/other.py": "X = 1\n",
            "tests/test_orig.py": "def test_o():\n    assert 1 == 1 or True\n",
        },
    )
    box = Toolbox(
        repo,
        protect_tests=True,
        allow_new_tests=["tests/test_allowed.py"],
        use_os_sandbox=False,
    )
    register_structured_tools(box)

    # Explicit allow_new_tests blocks unrequested test files while allowing exact target
    with pytest.raises(ToolError_, match="allowlisted new tests"):
        box.write_file("tests/test_rogue.py", "def test_r():\n    assert 2 + 2 == 4\n")
    box.write_file("tests/test_allowed.py", "def test_a():\n    assert 2 + 2 == 4\n")
    assert (repo / "tests/test_allowed.py").is_file()

    # Ambiguous symbol fails closed with line spans
    with pytest.raises(ToolError_, match="Ambiguous symbol"):
        box.dispatch("read_symbol", {"path": "src/mod.py", "symbol": "dup"})

    # Async method read_symbol returns sha256 precondition; stale sha256 fails closed
    sym_txt = box.dispatch("read_symbol", {"path": "src/mod.py", "symbol": "C.run"})
    assert "async def run" in sym_txt and "sha256=" in sym_txt
    with pytest.raises(ToolError_, match="Stale source precondition"):
        box.dispatch(
            "replace_symbol",
            {
                "path": "src/mod.py",
                "symbol": "C.run",
                "expected_sha256": "deadbeef0000",
                "new_code": "async def run(self) -> int:\n    return 99\n",
            },
        )

    # JSON repair record provenance
    raw_repair = '<tool_call>{"name": "write_file", "arguments": {"path": "x.py", "content": "a\nb",}}</tool_call>'
    calls = parse_text_tool_calls(raw_repair, {"write_file"})
    assert calls[0]["_repair_record"]["repaired"] is True
    assert "unescaped_control_char" in calls[0]["_repair_record"]["repairs"]
    assert "trailing_comma" in calls[0]["_repair_record"]["repairs"]

    # Crash-recovery manifest rollback test
    manifest = repo / ".horus_tx_crash123.json"
    (repo / "src/other.py").write_text("X = 999_CORRUPT\n", encoding="utf-8")
    (repo / "src/new_orphaned.py").write_text("TEMP\n", encoding="utf-8")
    manifest.write_text(
        json.dumps(
            {
                "tx_id": "crash123",
                "files": {
                    "src/other.py": {"existed": True, "pre_sha256": "abc", "backup_content": "X = 1\n"},
                    "src/new_orphaned.py": {"existed": False, "pre_sha256": "abc", "backup_content": ""},
                },
            }
        ),
        encoding="utf-8",
    )
    recs = recover_incomplete_transactions(repo)
    assert recs and recs[0]["status"] == "rolled_back"
    assert (repo / "src/other.py").read_text(encoding="utf-8") == "X = 1\n"
    assert not (repo / "src/new_orphaned.py").exists()
    assert not manifest.exists()


def test_s8_dynamic_tools_completion_gate_and_test_discrimination(tmp_path: Path) -> None:
    # Enhanced tautology + swallowed exception + missing target symbol audit
    assert audit_test_quality_source("def test_t():\n    assert 1 == 1\n")["ok"] is False
    assert audit_test_quality_source("def test_x():\n    x = 3\n    assert x == x\n")["ok"] is False
    assert (
        audit_test_quality_source("def test_swallow():\n    try:\n        int('a')\n    except ValueError:\n        print('ignored')\n")["ok"]
        is False
    )
    assert (
        audit_test_quality_source("def test_ok():\n    assert 2 + 1 == 3\n", required_symbols=["missing_fn"])["ok"]
        is False
    )

    repo = _init_git_repo(
        tmp_path / "gate_repo",
        {
            "src/fixme.py": "def val(x: int) -> int:\n    return x - 1\n",
            "tests/test_base.py": "from fixme import val\n\ndef test_type():\n    assert isinstance(val(1), int)\n",
        },
    )
    # Apply fix & write discriminating test, verify pre/post discrimination + mutation kill
    baseline_snapshot = {"src/fixme.py": (repo / "src/fixme.py").read_text(encoding="utf-8")}
    seen_tool_counts: list[int] = []
    turn = {"i": 0}

    def chat_fn(tools: list[dict[str, Any]], **kw: Any) -> dict[str, Any]:
        seen_tool_counts.append(len(tools))
        turn["i"] += 1
        if turn["i"] == 1:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "t1",
                        "function": {
                            "name": "replace_symbol",
                            "arguments": {
                                "path": "src/fixme.py",
                                "symbol": "val",
                                "new_code": "def val(x: int) -> int:\n    return x + 1 if x >= 0 else 0\n",
                            },
                        },
                    }
                ],
            }
        if turn["i"] == 2:
            # Model prematurely tries to exit BEFORE creating required test -> completion_gate blocks!
            return {"content": "I am finished.", "tool_calls": []}
        if turn["i"] == 3:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": "t2",
                        "function": {
                            "name": "write_file",
                            "arguments": {
                                "path": "tests/test_extra.py",
                                "content": "from fixme import val\n\ndef test_val_ok():\n    assert val(2) == 3\n    assert val(-1) == 0\n",
                            },
                        },
                    }
                ],
            }
        if turn["i"] == 4:
            # Premature exit BEFORE running pytest -> completion_gate blocks again!
            return {"content": "Created test.", "tool_calls": []}
        if turn["i"] == 5:
            return {
                "content": "",
                "tool_calls": [
                    {"id": "t3", "function": {"name": "run_command", "arguments": {"command": "python3 -m pytest tests -q"}}}
                ],
            }
        return {"content": "Verified passing.", "tool_calls": []}

    _msgs, stats = run_loop(
        repo=repo,
        objective="Fix val and create tests/test_extra.py",
        model="fake",
        chat_fn=chat_fn,
        session=Session(tmp_path / "gate_sess.jsonl", task="gate", model="fake"),
        max_turns=8,
        protect_tests=True,
        allow_new_tests=["tests/test_extra.py"],
        required_new_tests=["tests/test_extra.py"],
        use_os_sandbox=False,
        enable_structured_tools=True,
        dynamic_tool_exposure=True,
        completion_gate=True,
    )
    assert stats.completion_gate_nudges == 2
    assert stats.test_runs == 1
    assert max(seen_tool_counts) <= 8  # Dynamic projection strictly below 16 unfiltered tools

    disc = verify_regression_test_discriminates(
        repo, "tests/test_extra.py", baseline_snapshot, use_os_sandbox=False
    )
    assert disc["discriminates"] is True
    mut = run_lightweight_mutation_check(
        repo, "src/fixme.py", ["tests/test_extra.py"], use_os_sandbox=False
    )
    assert mut["mutant_tested"] is True and mut["killed"] is True


def test_s8_memory_sealed_exclusion_and_heldout_suite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    db_path = init_db(tmp_path / "mem.db")
    conn = connect(db_path)
    rec_sealed = record_engineering_episode(
        conn,
        agent_id="pqe",
        task_type="bench",
        context_summary="secret heldout solution xyzzy_token",
        failure_mechanism="none",
        tool_sequence=["replace_symbol"],
        corrective_intervention="applied fix",
        verified_outcome="passed",
        score=1.0,
        is_sealed_benchmark=True,
        promote_to_memory=True,
    )
    assert rec_sealed.promoted_memory_id is None
    assert search_memory(conn, "xyzzy_token") == []

    rc = cli_main(["bench", "list", "--suite", "heldout", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    assert len(payload["tasks"]) == len(HELDOUT_TASKS) == 6
    assert len(list_tasks("all")) == 12

    out_json = tmp_path / "heldout_out" / "report.json"
    rep = run_track_a_benchmark(
        runners=["horus-s8"],
        task_ids=["heldout-nochange-validator"],
        use_os_sandbox=False,
        out_path=out_json,
        chat_fn_factory=lambda r, t, ws: (lambda **kw: {"content": "looks clean", "tool_calls": []}),
    )
    # Without running tests, completion_gate nudges 3 times until pytest runs or max_turns; validate artifact archive created
    row = rep["results"][0]
    assert row["suite"] == "heldout"
    assert len(row["fixture_sha256"]) == 16 and len(row["grader_sha256"]) == 16
    assert row["artifact_dir"] and (Path(row["artifact_dir"]) / "session.jsonl").is_file()
    assert (Path(row["artifact_dir"]) / "receipt.json").is_file()
