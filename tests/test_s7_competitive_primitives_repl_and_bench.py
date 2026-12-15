"""Deterministic regression tests for S7 structured tools, streaming/JSON repair,
test engineering, interactive REPL, and Track A competitive benchmarking.
"""

from __future__ import annotations

import io
import json
from pathlib import Path
import subprocess
import sys
from typing import Any

import pytest

from horus.benchmarks.competitive import (
    DIAGNOSTIC_TASKS,
    grade_benchmark_workspace,
    list_diagnostic_tasks,
    materialize_benchmark_workspace,
    run_track_a_benchmark,
)
from horus.cli import main as cli_main
from horus.engine.ollama_chat import OllamaChat, parse_text_tool_calls
from horus.engine.repl import run_interactive_repl
from horus.engine.repomap import build_repo_map, map_implementation_to_tests
from horus.engine.structured_tools import (
    check_dead_code,
    find_unreachable_in_source,
    register_structured_tools,
)
from horus.engine.tools import ToolError_, Toolbox
from horus.quality.service import run_deterministic_quality_checks
from horus.quality.test_engineer import (
    audit_test_quality,
    register_test_engineering_tools,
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
    subprocess.run(["git", "config", "user.email", "t@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "Test"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_structured_tools_ast_primitives_and_rollback(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "repo",
        {
            "src/calc.py": (
                "def add(a: int, b: int) -> int:\n"
                "    return a - b\n\n"
                "def caller() -> int:\n"
                "    return add(1, 2)\n"
            ),
            "src/helper.py": "VALUE = 1\n",
            "tests/test_calc.py": (
                "from calc import add\n\n"
                "def test_add() -> None:\n"
                "    assert add(2, 3) == 5\n"
            ),
        },
    )
    box = Toolbox(
        repo,
        protect_tests=True,
        allow_new_tests=["tests/test_calc_extra.py"],
        use_os_sandbox=False,
    )
    register_structured_tools(box)
    register_test_engineering_tools(box)

    sym_out = box.dispatch("read_symbol", {"path": "src/calc.py", "symbol": "add"})
    assert "return a - b" in sym_out

    loc_out = box.dispatch("locate_symbol", {"symbol": "add"})
    assert "src/calc.py" in loc_out and "DEF " in loc_out and "REF " in loc_out

    # Dead code after return must be refused cleanly without writing
    with pytest.raises(ToolError_, match="unreachable"):
        box.dispatch(
            "replace_symbol",
            {
                "path": "src/calc.py",
                "symbol": "add",
                "new_code": "def add(a: int, b: int) -> int:\n    return a + b\n    unreachable = 1\n",
            },
        )
    assert "return a - b" in (repo / "src/calc.py").read_text(encoding="utf-8")

    # Valid symbol replacement succeeds
    rep_out = box.dispatch(
        "replace_symbol",
        {
            "path": "src/calc.py",
            "symbol": "add",
            "new_code": "def add(a: int, b: int) -> int:\n    return a + b\n",
        },
    )
    assert "replaced symbol" in rep_out.lower()
    assert "return a + b" in (repo / "src/calc.py").read_text(encoding="utf-8")

    # insert_import inserts once and skips duplicate
    box.dispatch("insert_import", {"path": "src/calc.py", "import_stmt": "import math"})
    imp_dup = box.dispatch("insert_import", {"path": "src/calc.py", "import_stmt": "import math"})
    assert "already" in imp_dup.lower()
    assert (repo / "src/calc.py").read_text(encoding="utf-8").count("import math") == 1

    # add_symbol adds a new function
    box.dispatch(
        "add_symbol",
        {"path": "src/calc.py", "code": "def mul(a: int, b: int) -> int:\n    return a * b\n"},
    )
    assert "def mul" in (repo / "src/calc.py").read_text(encoding="utf-8")

    # Transactional rollback in apply_multi_edit: second edit fails -> first file stays unchanged!
    before_calc = (repo / "src/calc.py").read_text(encoding="utf-8")
    before_helper = (repo / "src/helper.py").read_text(encoding="utf-8")
    with pytest.raises(ToolError_, match="failed: SEARCH text not found"):
        box.dispatch(
            "apply_multi_edit",
            {
                "edits": [
                    {"path": "src/helper.py", "search": "VALUE = 1", "replace": "VALUE = 42"},
                    {"path": "src/calc.py", "search": "NONEXISTENT_TOKEN", "replace": "X"},
                ]
            },
        )
    assert (repo / "src/helper.py").read_text(encoding="utf-8") == before_helper
    assert (repo / "src/calc.py").read_text(encoding="utf-8") == before_calc

    # Diff baseline + test generation
    diff_out = box.dispatch("diff_baseline", {})
    assert "src/calc.py" in diff_out

    gen_out = box.dispatch(
        "generate_regression_tests",
        {
            "path": "tests/test_calc_extra.py",
            "module_import": "from calc import mul",
            "cases": [{"name": "mul_positive", "call": "mul(3, 4)", "expected": 12}],
        },
    )
    assert '"quality_ok": true' in gen_out
    audit = audit_test_quality(repo / "tests/test_calc_extra.py")
    assert audit["ok"] is True and audit["test_count"] == 1


def test_ollama_chat_json_repair_and_streaming() -> None:
    malformed = (
        '<tool_call>{"name": "write_file", "arguments": {"path": "a.py", '
        '"content": "def f():\n    return 1\n",}}</tool_call>'
    )
    calls = parse_text_tool_calls(malformed, {"write_file"})
    assert len(calls) == 1
    assert calls[0]["function"]["name"] == "write_file"
    assert "return 1" in calls[0]["function"]["arguments"]["content"]

    chunks = [
        json.dumps({"message": {"role": "assistant", "content": "Hello "}, "done": False}),
        json.dumps(
            {
                "message": {"role": "assistant", "content": "HORUS"},
                "done": True,
                "prompt_eval_count": 11,
                "eval_count": 4,
            }
        ),
    ]

    class _FakeTagsResp:
        headers = {"Content-Type": "application/json"}

        def __enter__(self) -> "_FakeTagsResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(
                {"models": [{"name": "qwen3-8b-16k:latest", "digest": "sha256:abc123"}]}
            ).encode("utf-8")

    class _FakeStreamResp:
        headers = {"Content-Type": "application/x-ndjson"}

        def __init__(self) -> None:
            self._buf = io.BytesIO(("\n".join(chunks) + "\n").encode("utf-8"))

        def __enter__(self) -> "_FakeStreamResp":
            return self

        def __exit__(self, *args: Any) -> None:
            return None

        def read(self) -> bytes:
            return self._buf.getvalue()

        def __iter__(self) -> io.BytesIO:
            return self._buf

    class _FakeOpener:
        def open(self, req: Any, timeout: Any = None) -> Any:
            url = getattr(req, "full_url", str(req))
            if "/api/tags" in url:
                return _FakeTagsResp()
            return _FakeStreamResp()

    client = OllamaChat(base_url="http://127.0.0.1:11434")
    client._opener = _FakeOpener()  # type: ignore[assignment]
    client._version_cache = ("0.6.0", {})
    tokens: list[str] = []
    res = client.chat("qwen3-8b-16k:latest", [{"role": "user", "content": "hi"}], on_token=tokens.append)
    assert "".join(tokens) == "Hello HORUS"
    assert res["content"] == "Hello HORUS"
    assert res["prompt_eval_count"] == 11
    assert res["eval_count"] == 4


def test_repomap_truncation_notice_and_test_mapping(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "repo",
        {
            "src/alpha.py": "def fn_a():\n    return 1\n",
            "src/beta.py": "def fn_b():\n    return 2\n",
            "src/gamma.py": "def fn_c():\n    return 3\n",
            "tests/test_alpha.py": "from alpha import fn_a\n\ndef test_a():\n    assert fn_a() == 1\n",
        },
    )
    rmap = build_repo_map(repo, "fn_a", max_files=2, max_chars=4000)
    assert "[truncated:" in rmap
    mapped = map_implementation_to_tests(repo, ["src/alpha.py"])
    assert "tests/test_alpha.py" in mapped


def test_test_quality_audit_and_deterministic_quality_checks(tmp_path: Path) -> None:
    bad_empty = tmp_path / "test_bad_empty.py"
    bad_empty.write_text("def test_stub():\n    pass\n", encoding="utf-8")
    assert audit_test_quality(bad_empty)["ok"] is False

    bad_taut = tmp_path / "test_taut.py"
    bad_taut.write_text("def test_taut():\n    assert True\n", encoding="utf-8")
    assert audit_test_quality(bad_taut)["ok"] is False

    repo = _init_git_repo(
        tmp_path / "qrepo",
        {
            "src/mod.py": "def f(x):\n    return x\n",
            "tests/test_ok.py": "from mod import f\n\ndef test_f():\n    assert f(1) == 1\n",
        },
    )
    # Introduce post-commit dead code + low-quality tautology test so git sees them as dirty
    (repo / "src/mod.py").write_text("def f(x):\n    return x\n    dead = 1\n", encoding="utf-8")
    (repo / "tests/test_mod.py").write_text("def test_stub():\n    assert True\n", encoding="utf-8")
    assert find_unreachable_in_source((repo / "src/mod.py").read_text(encoding="utf-8"), "src/mod.py")
    assert check_dead_code(repo, "src")["clean"] is False

    q = run_deterministic_quality_checks(
        repo,
        task_id="scoped-check",
        required_new_tests=["tests/test_mod.py"],
        verification_targets=["tests/test_mod.py"],
        run_optional_linters=False,
        use_os_sandbox=False,
    )
    assert q["test_quality_issues"]
    assert q["dead_code_warnings"]
    assert q["all_passed"] is False
    assert "tests/test_mod.py" in q["receipt"]["command_argv"]


def test_interactive_repl_at_file_checkpoint_undo_and_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "horus_home"))
    repo = _init_git_repo(
        tmp_path / "repl_repo",
        {
            "src/app.py": "VERSION = 1\n",
            ".env": "SECRET_TOKEN=do_not_expose\n",
            "tests/test_app.py": "from app import VERSION\n\ndef test_v():\n    assert VERSION == 1\n",
        },
    )
    seen_prompts: list[str] = []

    def fake_chat(
        messages: list[dict[str, Any]],
        tools: Any = None,
        on_token: Any = None,
        **kw: Any,
    ) -> dict[str, Any]:
        seen_prompts.append(str(messages[-1].get("content", "")))
        # Simulate accidental edit after checkpoint so /undo can revert it
        (repo / "src/app.py").write_text("VERSION = 999\n", encoding="utf-8")
        return {"content": "Acknowledged.", "tool_calls": [], "prompt_eval_count": 5, "eval_count": 2}

    outputs: list[str] = []
    res = run_interactive_repl(
        repo=repo,
        model="fake-model",
        use_os_sandbox=False,
        chat_fn=fake_chat,
        input_lines=[
            "/checkpoint baseline",
            "/status",
            "/tools",
            "Inspect @src/app.py and @.env",
            "/undo",
            "/compact",
            "/exit",
        ],
        output_fn=outputs.append,
    )
    assert res["commands_run"] == 7
    joined = "\n".join(outputs)
    assert "Checkpoint #1 saved" in joined
    assert "replace_symbol" in joined
    assert "Acknowledged." in joined
    assert "Restored checkpoint (pre-turn-" in joined
    assert "VERSION = 1" in (repo / "src/app.py").read_text(encoding="utf-8")
    # @src/app.py expanded, @.env blocked from leaking secret content
    assert len(seen_prompts) == 1
    assert "VERSION = 1" in seen_prompts[0]
    assert "do_not_expose" not in seen_prompts[0]

    # Verify --continue resumes latest repl_*.jsonl session
    outputs2: list[str] = []
    res2 = run_interactive_repl(
        repo=repo,
        model="fake-model",
        continue_last=True,
        use_os_sandbox=False,
        chat_fn=fake_chat,
        input_lines=["/session", "/exit"],
        output_fn=outputs2.append,
    )
    assert res2["session"] == res["session"]
    assert Path(res2["session"]).is_file()


def test_benchmark_suite_cli_and_deterministic_grading(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    rc = cli_main(["bench", "list", "--json"])
    assert rc == 0
    payload = json.loads(capsys.readouterr().out)
    ids = [t["task_id"] for t in payload["tasks"]]
    assert len(ids) == 6
    assert "diag-horus-sec" in ids and "diag-nochange-clean" in ids

    def scripted_factory(runner: str, task: Any, ws: Path) -> Any:
        state = {"step": 0}

        def chat_fn(**kw: Any) -> dict[str, Any]:
            state["step"] += 1
            if task.task_id == "diag-horus-sec":
                if state["step"] == 1:
                    new_src = (
                        "from pathlib import PurePosixPath\n\n\n"
                        "def is_sensitive_filename(name: str) -> bool:\n"
                        '    """Return True if *name* matches a sensitive credential filename."""\n'
                        "    base = PurePosixPath(name.replace('\\\\', '/')).name.lower()\n"
                        "    if base == '.env' or base.startswith('.env.') or base == '.netrc':\n"
                        "        return True\n"
                        "    if base.startswith(('id_rsa', 'id_ed25519')):\n"
                        "        return True\n"
                        "    return base.endswith(('.pem', '.key', '.age'))\n"
                    )
                    if runner == "horus-optimized":
                        return {
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "c1",
                                    "function": {
                                        "name": "replace_symbol",
                                        "arguments": {
                                            "path": "src/pkg/sec_guard.py",
                                            "symbol": "is_sensitive_filename",
                                            "new_code": new_src,
                                        },
                                    },
                                }
                            ],
                            "prompt_eval_count": 20,
                            "eval_count": 15,
                        }
                    return {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c1",
                                "function": {
                                    "name": "write_file",
                                    "arguments": {"path": "src/pkg/sec_guard.py", "content": new_src},
                                },
                            }
                        ],
                        "prompt_eval_count": 30,
                        "eval_count": 20,
                    }
                if state["step"] == 2:
                    return {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": "c2",
                                "function": {
                                    "name": "write_file",
                                    "arguments": {
                                        "path": "tests/test_sec_guard_extra.py",
                                        "content": (
                                            "from pkg.sec_guard import is_sensitive_filename\n\n"
                                            "def test_extra_patterns() -> None:\n"
                                            "    assert is_sensitive_filename('a.key') is True\n"
                                            "    assert is_sensitive_filename('id_ed25519') is True\n"
                                            "    assert is_sensitive_filename('monkey.py') is False\n"
                                        ),
                                    },
                                },
                            }
                        ],
                        "prompt_eval_count": 10,
                        "eval_count": 10,
                    }
            return {"content": "Verified complete.", "tool_calls": [], "prompt_eval_count": 5, "eval_count": 2}

        return chat_fn

    ckpt_file = tmp_path / "track_a_ckpt.json"
    report = run_track_a_benchmark(
        runners=["horus-baseline", "horus-optimized"],
        task_ids=["diag-horus-sec", "diag-nochange-clean"],
        use_os_sandbox=False,
        chat_fn_factory=scripted_factory,
        out_path=ckpt_file,
    )
    assert ckpt_file.is_file()
    by_pair = {(r["task_id"], r["runner"]): r for r in report["results"]}
    assert by_pair[("diag-horus-sec", "horus-baseline")]["grade"]["passed"] is True
    assert by_pair[("diag-horus-sec", "horus-optimized")]["grade"]["passed"] is True
    assert by_pair[("diag-nochange-clean", "horus-optimized")]["grade"]["no_change_ok"] is True

    # Verify --resume skips completed cells without calling chat_fn again
    called_on_resume = {"count": 0}

    def fail_if_called_factory(runner: str, task: Any, ws: Path) -> Any:
        def _cf(**kw: Any) -> dict[str, Any]:
            called_on_resume["count"] += 1
            return {"content": "unexpected", "tool_calls": []}

        return _cf

    resumed = run_track_a_benchmark(
        runners=["horus-baseline", "horus-optimized"],
        task_ids=["diag-horus-sec", "diag-nochange-clean"],
        use_os_sandbox=False,
        chat_fn_factory=fail_if_called_factory,
        out_path=ckpt_file,
        resume=True,
    )
    assert called_on_resume["count"] == 0
    assert len(resumed["results"]) == 4

    # Negative check: modifying a tracked file on diag-nochange-clean must FAIL grading
    task_nc = DIAGNOSTIC_TASKS["diag-nochange-clean"]
    ws_nc = tmp_path / "nc_bad"
    init_h = materialize_benchmark_workspace(task_nc, ws_nc)
    (ws_nc / "src/clean_mod/math_utils.py").write_text("# unwanted edit\n", encoding="utf-8")
    g_bad = grade_benchmark_workspace(task_nc, ws_nc, init_h, use_os_sandbox=False)
    assert g_bad["no_change_ok"] is False and g_bad["passed"] is False
