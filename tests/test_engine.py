# SPDX-License-Identifier: Apache-2.0
"""Engine unit tests — no GPU required (loop tested with an injected fixture chat_fn)."""

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from horus.engine.edits import apply_edit_to_content, parse_search_replace_blocks
from horus.engine.loop import run_loop
from horus.engine.repomap import build_repo_map
from horus.engine.session import Session
from horus.engine.tools import Toolbox


def test_parse_blocks_with_file_header():
    text = (
        "Here is the fix:\n"
        "File: a.py\n"
        "<<<<<<< SEARCH\nold\n=======\nnew\n>>>>>>> REPLACE\n"
    )
    edits = parse_search_replace_blocks(text)
    assert edits == [("a.py", "old", "new")]


def test_apply_edit_exact_and_fuzzy():
    content = "def f():\n    return 1\n"
    assert apply_edit_to_content(content, "return 1", "return 2") == "def f():\n    return 2\n"
    # whitespace-tolerant (uniform extra indent, as aider's algorithm handles)
    assert apply_edit_to_content(content, "  def f():\n      return 1", "  def f():\n      return 2") == "def f():\n    return 2\n"
    with pytest.raises(ValueError):
        apply_edit_to_content(content, "not present at all", "x")


def test_apply_edit_create_new_file():
    assert apply_edit_to_content("", "", "hello\n") == "hello\n"


def test_toolbox_confinement(tmp_path):
    box = Toolbox(tmp_path)
    (tmp_path / "ok.py").write_text("x = 1\n")
    with pytest.raises(Exception):
        box._resolve("../escape.py")
    with pytest.raises(Exception):
        box.apply_edit("tests/test_x.py", "a", "b")
    out = box.apply_edit("ok.py", "x = 1", "x = 2")
    assert "applied" in out
    assert (tmp_path / "ok.py").read_text() == "x = 2\n"


def test_toolbox_dangerous_command_rejected(tmp_path):
    box = Toolbox(tmp_path)
    with pytest.raises(Exception):
        box.run_command("rm -rf /")
    with pytest.raises(Exception):
        box.run_command("git push origin main")
    out = box.run_command("echo hello")
    assert "hello" in out and "exit=0" in out


def test_repomap_ranks_relevant(tmp_path):
    (tmp_path / "mathx.py").write_text("def weighted_mean():\n    pass\n")
    (tmp_path / "unrelated.py").write_text("def nothing():\n    pass\n")
    rmap = build_repo_map(tmp_path, "fix weighted_mean computation")
    assert "mathx.py" in rmap.splitlines()[0]


def test_session_roundtrip(tmp_path):
    s = Session(tmp_path / "s.jsonl", task="t", model="m")
    s.event("system_message", content="sys")
    s.event("user_message", content="do it")
    s.event("llm_turn", content="hi", tool_calls=[])
    msgs = s.messages()
    assert [m["role"] for m in msgs] == ["system", "user", "assistant"]


def _fixture_repo(tmp_path):
    tmp_path.mkdir(parents=True, exist_ok=True)
    (tmp_path / "calc.py").write_text("def add(a, b):\n    return a - b\n")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "test_calc.py").write_text(
        "from calc import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    )
    return tmp_path


def test_loop_with_fixture_chat(tmp_path):
    """The loop must apply a model-emitted edit and record the session, no GPU needed."""
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "sess.jsonl", task="fix add", model="fixture")
    calls = {"n": 0}

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        calls["n"] += 1
        if calls["n"] == 1:
            return {
                "content": "I will fix add.",
                "tool_calls": [{
                    "id": "c1",
                    "function": {"name": "apply_edit",
                                 "arguments": {"path": "calc.py", "search": "return a - b",
                                               "replace": "return a + b"}},
                }],
            }
        if calls["n"] == 2:
            return {
                "content": "done",
                "tool_calls": [{
                    "id": "c2",
                    "function": {"name": "run_command", "arguments": {"command": "python -m pytest tests -q"}},
                }],
            }
        return {"content": "All tests pass now.", "tool_calls": []}

    messages, stats = run_loop(repo=repo, objective="make add() correct", model="fixture",
                               session=session, max_turns=6, chat_fn=fake_chat)
    assert stats.edits_applied == 1
    assert stats.failure_class == "completed"
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"
    assert len(session.messages()) >= 4


def test_loop_text_fallback_edits(tmp_path):
    """If the model emits no tool calls but SEARCH/REPLACE text, the loop applies it."""
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s2.jsonl", task="fix add", model="fixture")

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        if len(messages) < 4:
            return {"content": "File: calc.py\n<<<<<<< SEARCH\nreturn a - b\n=======\nreturn a + b\n>>>>>>> REPLACE\n",
                    "tool_calls": []}
        return {"content": "fixed", "tool_calls": []}

    messages, stats = run_loop(repo=repo, objective="fix add", model="fixture",
                               session=session, max_turns=4, chat_fn=fake_chat)
    assert stats.edits_applied == 1
    assert (repo / "calc.py").read_text() == "def add(a, b):\n    return a + b\n"


def test_engine_secret_confidentiality_and_symlink_escape(tmp_path: Path) -> None:
    from horus.engine.repomap import iter_repo_files

    repo = _fixture_repo(tmp_path / "repo")
    (repo / ".env").write_text("SECRET_KEY=topsecret\n")
    (repo / "id_ed25519").write_text("PRIVATE KEY\n")
    (repo / "apikey_prod.json").write_text('{"key":"abc"}\n')
    outside = tmp_path / "outside.txt"
    outside.write_text("outside_secret\n")
    (repo / "escape_link.txt").symlink_to(outside)

    box = Toolbox(repo)
    listed = box.list_files()
    assert ".env" not in listed
    assert "id_ed25519" not in listed
    assert "apikey_prod.json" not in listed
    assert "escape_link.txt" not in listed
    assert all(p.name not in (".env", "id_ed25519", "apikey_prod.json") for p in iter_repo_files(repo))

    for secret in (".env", "id_ed25519", "apikey_prod.json", "escape_link.txt"):
        with pytest.raises(Exception):
            box.read_file(secret)
    assert "topsecret" not in box.grep("topsecret")


def test_engine_env_sanitization_network_denylist_and_test_protection(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _fixture_repo(tmp_path)
    monkeypatch.setenv("GH_TOKEN", "ghp_must_not_leak")
    monkeypatch.setenv("OPENAI_API_KEY", "sk_must_not_leak")
    monkeypatch.setenv("SUPABASE_SECRET_KEY", "sb_must_not_leak")

    box = Toolbox(repo, protect_tests=True, allow_new_tests=True)
    out = box.run_command('python3 -c "import os; print(os.environ.get(\'GH_TOKEN\', \'STRIPPED\'), os.environ.get(\'http_proxy\'))"')
    assert "STRIPPED" in out
    assert "ghp_must_not_leak" not in out
    assert "http://127.0.0.1:9" in out

    for blocked_cmd in (
        "curl https://example.com",
        "wget https://example.com",
        "ssh user@host",
        "pip install foo",
        "git push origin main",
    ):
        with pytest.raises(Exception):
            box.run_command(blocked_cmd)

    # ./tests/... bypass attempt on existing test file must fail.
    with pytest.raises(Exception):
        box.apply_edit("./tests/test_calc.py", "assert add(2, 3) == 5", "assert True")
    with pytest.raises(Exception):
        box.write_file("tests/test_calc.py", "assert True\n", overwrite=True)

    # New test file under tests/ can be created and subsequently edited when allow_new_tests=True,
    # while pre-existing tests remain strictly protected.
    msg = box.write_file("tests/test_calc_extra.py", "from calc import add\n\ndef test_zero():\n    assert add(0, 0) == 0\n")
    assert "wrote tests/test_calc_extra.py" in msg
    edit_msg = box.apply_edit("tests/test_calc_extra.py", "assert add(0, 0) == 0", "assert add(1, 2) == 3")
    assert "applied edit to tests/test_calc_extra.py" in edit_msg


def test_horus_engine_cli_with_verified_memory_and_resume(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, mock_ollama_factory
) -> None:
    from horus.cli import main as horus_cli_main
    from horus.db import connect, init_db
    from horus.memory import add_memory

    repo = _fixture_repo(tmp_path / "proj")
    db_path = init_db(tmp_path / "eng.db")
    conn = connect(db_path)
    try:
        add_memory(
            conn,
            category="successful_solutions",
            title="Adder verified fix",
            content="In calc.py add(a, b) must return a + b (verified_mem_token_77).",
            capability_class="live_inference",
            is_fixture=False,
        )
        add_memory(
            conn,
            category="successful_solutions",
            title="Fixture decoy",
            content="In calc.py add(a, b) returns a * b (fixture_mem_token_88).",
            capability_class="fixture_driven",
            is_fixture=True,
        )
    finally:
        conn.close()

    sess_path = tmp_path / "sess.jsonl"
    json_out = tmp_path / "res.json"
    with mock_ollama_factory(generate_text="Checked calc.py and no further edits needed.") as srv:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv.base_url)
        rc = horus_cli_main(
            [
                "engine",
                "run",
                "--repo",
                str(repo),
                "--task",
                "Fix calc.py add implementation",
                "--model",
                "gemma3:1b",
                "--session",
                str(sess_path),
                "--db",
                str(db_path),
                "--with-memory",
                "--json-out",
                str(json_out),
            ]
        )
    assert rc == 0
    capsys.readouterr()
    res = json.loads(json_out.read_text(encoding="utf-8"))
    assert len(res["pre_work_memory_ids"]) == 1
    assert res["receipt_id"]
    # Verify only the non-fixture memory was injected into the session prompt!
    sess_text = sess_path.read_text(encoding="utf-8")
    assert "verified_mem_token_77" in sess_text
    assert "fixture_mem_token_88" not in sess_text

    # Resume works on the recorded session.
    with mock_ollama_factory(generate_text="Resumed check complete.") as srv2:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv2.base_url)
        rc2 = horus_cli_main(
            [
                "engine",
                "resume",
                "--session",
                str(sess_path),
                "--repo",
                str(repo),
                "--model",
                "gemma3:1b",
            ]
        )
    assert rc2 == 0
    capsys.readouterr()


def test_parse_text_tool_calls_fenced_json_and_allowlist(tmp_path: Path) -> None:
    from horus.engine.ollama_chat import parse_text_tool_calls

    allowed = {"read_file", "apply_edit", "run_command"}
    content = (
        "Step 1:\n```json\n"
        '{"name": "read_file", "arguments": {"path": "calc.py"}}\n'
        "```\n"
        "Ignored unknown and non-tool JSON:\n```json\n"
        '{"name": "rm_rf_root", "arguments": {"path": "/"}}\n'
        "```\n```json\n"
        '{"status": "ok", "count": 3}\n'
        "```\n"
        '<tool_call>\n{"name": "apply_edit", "arguments": {"path": "calc.py", '
        '"search": "return a - b", "replace": "return a + b"}}\n</tool_call>\n'
    )
    calls = parse_text_tool_calls(content, allowed)
    assert [c["function"]["name"] for c in calls] == ["read_file", "apply_edit"]
    assert calls[0]["function"]["arguments"] == {"path": "calc.py"}
    assert calls[1]["function"]["arguments"]["replace"] == "return a + b"

    bad_content = (
        '```json\n{"name": "write_file", "arguments": {"path": "t.py", "content": "x = \'{"ok": true}\'"}}\n```\n'
        '```json\n{"name": "unknown_tool", "arguments": {"bad": unquoted}}\n```\n'
    )
    bad_calls = parse_text_tool_calls(bad_content, allowed | {"write_file"})
    assert len(bad_calls) == 1
    assert bad_calls[0]["function"]["name"] == "write_file"
    assert isinstance(bad_calls[0]["function"]["arguments"], dict)
    assert "INVALID_JSON" in bad_calls[0]["function"]["arguments"]["_raw"]

    repo = _fixture_repo(tmp_path / "fenced_loop")
    session = Session(tmp_path / "fenced_sess.jsonl", task="fix add", model="fixture")
    turns = {"n": 0}

    def fake_fenced_chat(messages, tools, temperature, num_ctx, num_predict):
        turns["n"] += 1
        if turns["n"] == 1:
            return {
                "content": (
                    "Fixing bug now:\n```json\n"
                    '{"name": "apply_edit", "arguments": {"path": "calc.py", '
                    '"search": "return a - b", "replace": "return a + b"}}\n```'
                ),
                "tool_calls": [],
                "prompt_eval_count": 50,
                "eval_count": 20,
                "latency_ms": 5,
            }
        return {"content": "Applied edit via fallback.", "tool_calls": [], "prompt_eval_count": 30, "eval_count": 10, "latency_ms": 3}

    _, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=session,
        max_turns=6,
        chat_fn=fake_fenced_chat,
        protect_tests=True,
    )
    assert stats.edits_applied == 1
    assert stats.tool_calls == 1
    assert "return a + b" in (repo / "calc.py").read_text(encoding="utf-8")


def test_toolbox_preresolves_python_without_double_exec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "/usr/bin:/bin")
    monkeypatch.setenv("VIRTUAL_ENV", "")
    box = Toolbox(tmp_path)
    out = box.run_command("python -c \"import sys; print(sys.version_info.major)\"")
    assert "exit=0" in out
    assert "3" in out


def test_loop_repeated_identical_calls_stops(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s_rep.jsonl", task="loop", model="fixture")
    calls = {"n": 0}

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        calls["n"] += 1
        return {
            "content": "",
            "tool_calls": [
                {
                    "id": f"c{calls['n']}",
                    "function": {
                        "name": "apply_edit",
                        "arguments": {
                            "path": "calc.py",
                            "search": "ZZZ not in file",
                            "replace": "x",
                        },
                    },
                }
            ],
        }

    _, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=session,
        max_turns=12,
        chat_fn=fake_chat,
    )
    assert stats.failure_class == "repeated_identical_calls"
    assert stats.repeated_errors >= 1


def test_context_compaction_bounds_growth_via_mistral_seed(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s_cmp.jsonl", task="compact", model="fixture")
    big = "z" * 9000
    for i in range(12):
        session.event("tool_result", name="read_file", call_id=f"old{i}", ok=True, content=big)

    state = {"n": 0}

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        state["n"] += 1
        if state["n"] <= 4:
            return {
                "content": "",
                "tool_calls": [
                    {
                        "id": f"c{state['n']}",
                        "function": {"name": "read_file", "arguments": {"path": "calc.py", "offset": state["n"] - 1}},
                    }
                ],
            }
        return {"content": "done", "tool_calls": []}

    msgs, stats = run_loop(
        repo=repo,
        objective="t",
        model="fixture",
        session=session,
        max_turns=8,
        chat_fn=fake_chat,
    )
    total = sum(len(str(m.get("content", ""))) for m in msgs)
    assert stats.compactions >= 1
    assert total < 12 * 9000


def test_canonicalize_in_root_absolute_prefix(tmp_path: Path) -> None:
    from horus.engine.tools import Toolbox

    box = Toolbox(tmp_path)
    # absolute in-root prefix must normalize to repo-relative
    assert box.canonicalize_path(str(tmp_path / "src/horus/engine/edits.py")) == "src/horus/engine/edits.py"
    assert box.canonicalize_path("./src/horus/x.py") == "src/horus/x.py"
    # read/write through canonicalized absolute path lands on the right file
    (tmp_path / "src").mkdir(parents=True)
    (tmp_path / "src" / "a.py").write_text("x = 1\n")
    out = box.apply_edit(str(tmp_path / "src" / "a.py"), "x = 1", "x = 2")
    assert "applied" in out and (tmp_path / "src" / "a.py").read_text() == "x = 2\n"


def test_canonicalize_rejects_escape(tmp_path: Path) -> None:
    from horus.engine.tools import Toolbox

    root = tmp_path / "ws"
    root.mkdir()
    box = Toolbox(root)
    outside = tmp_path / "outside.txt"
    outside.write_text("secret\n")
    # .. escape must still fail closed
    with pytest.raises(Exception):
        box.read_file("../outside.txt")
    # absolute out-of-root must fail closed
    with pytest.raises(Exception):
        box.read_file(str(outside))
    # external symlink must fail closed
    (root / "link.txt").symlink_to(outside)
    with pytest.raises(Exception):
        box.read_file("link.txt")


def test_loop_dead_inference_socket_is_not_completed(tmp_path: Path) -> None:
    """All LLM calls failing (timeouts) with zero tool turns must not be 'completed'/attested."""
    from horus.engine.loop import run_loop
    from horus.engine.session import Session

    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s_dead.jsonl", task="t", model="fixture")

    def dead_chat(messages, tools, temperature, num_ctx, num_predict):
        raise RuntimeError("Ollama unreachable at http://127.0.0.1:11434/api/chat: timed out")

    _, stats = run_loop(repo=repo, objective="t", model="fixture", session=session,
                         max_turns=5, chat_fn=dead_chat)
    assert stats.failure_class == "provider_timeout"
    assert stats.attested is False
    assert stats.tool_calls == 0


def test_loop_refusal_treated_as_stall_and_nudged(tmp_path: Path) -> None:
    repo = _fixture_repo(tmp_path)
    session = Session(tmp_path / "s_refuse.jsonl", task="fix add", model="fixture")
    state = {"n": 0}

    def fake_chat(messages, tools, temperature, num_ctx, num_predict):
        state["n"] += 1
        if state["n"] == 1:
            return {"content": "I'm sorry, but I cannot assist with that request.", "tool_calls": []}
        assert "no policy refusal applies" in messages[-1]["content"]
        return {"content": "Completed check.", "tool_calls": []}

    msgs, stats = run_loop(
        repo=repo,
        objective="fix add",
        model="fixture",
        session=session,
        max_turns=5,
        chat_fn=fake_chat,
    )
    assert stats.turns == 2
    assert any("no policy refusal applies" in str(m.get("content", "")) for m in msgs)
