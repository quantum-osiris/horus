# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Comprehensive tests for HORUS S9 heterogeneous engines, procedures, orchestrator, and 10-task suite."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
from dataclasses import asdict
from pathlib import Path
from typing import Any

import pytest

from horus.benchmarks.competitive import materialize_benchmark_workspace
from horus.benchmarks.s9_harness import run_adversarial_qualification, run_s9_benchmark
from horus.benchmarks.s9_suite import S9_UNSEEN_TASKS
from horus.cli import main as cli_main
from horus.db import connect, init_db
from horus.engine.profiles import get_profile, select_qualified_models
from horus.engine.s9_native import run_s9_native_engineering
from horus.engine.tools import ToolError_, Toolbox
from horus.engines import (
    EngineCapabilities,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
    GooseEngine,
    NativeHorusEngine,
    discover_all_engines,
    get_engine,
    list_engines,
)
from horus.engines.base import run_contained_external_engine
from horus.quality.orchestrator import (
    classify_engineering_task,
    orchestrate_engineering_task,
    run_s9_independent_qca,
    select_qualified_worker,
)
from horus.quality.procedures import (
    TransactionalWorkspaceGuard,
    classify_failure,
    discover_dependencies,
    extract_requirement_checklist,
    find_duplicate_top_level_imports,
    index_repository,
    run_baseline_reproduction,
    select_relevant_tests,
    validate_source_mutations,
)
from horus.resources.discovery import discover_resources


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
    subprocess.run(["git", "config", "user.email", "s9@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "HORUS S9"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_engine_registry_discovery_profiles_and_goose_unavailable(capsys: pytest.CaptureFixture[str]) -> None:
    ids = list_engines()
    assert set(ids) == {"native_horus", "aider", "opencode", "vibe", "pi", "codex", "goose", "antigravity"}

    discovered = {r["engine_id"]: r for r in discover_all_engines()}
    assert discovered["native_horus"]["available"] is True
    assert discovered["native_horus"]["license_spdx"] == "Apache-2.0"
    assert discovered["opencode"]["license_spdx"] == "MIT"
    if discovered["opencode"]["available"]:
        assert "/mnt/c/" not in str(discovered["opencode"]["binary_path"])

    # Goose unavailable when binary missing -> clean ENGINE_UNAVAILABLE (never ENGINEERING_FAILURE)
    g = GooseEngine(binary_path="/nonexistent/goose")
    g_res = g.execute(EngineTaskSpec(task_id="t", workspace=Path("/tmp"), objective="x"))
    assert g_res.outcome is EngineOutcome.ENGINE_UNAVAILABLE

    # Resource discovery includes toolchains & engineering_engines
    rc = cli_main(["engines", "list", "--json"])
    assert rc == 0
    cli_out = json.loads(capsys.readouterr().out)
    assert len(cli_out["engines"]) == 8

    res_disc = discover_resources(refresh=True, cache_ttl_s=0)
    assert "engineering_engines" in res_disc
    assert "uv" in res_disc["toolchains"]

    # Empirical profile ranking respects free VRAM & QCA role without selecting 14B/22B OOM models
    ranked = select_qualified_models(
        ["qwen3-8b-16k:latest", "qwen25c-7b-16k:latest", "qiskit-coder:14b", "codestral:22b"],
        free_vram_mib=9400,
        role="qca_reviewer",
    )
    assert ranked[0] == "qwen25c-7b-16k:latest"
    assert "qiskit-coder:14b" not in ranked
    assert "codestral:22b" not in ranked
    assert get_profile("qwen25c-7b-16k:latest")["measured"]["cal_score"].startswith("2/3")


def test_external_engine_containment_rollback_timeout_and_cancellation(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "ext_contain",
        {
            "src/mod.py": "def fn():\n    return 1\n",
            "tests/test_mod.py": "from mod import fn\ndef test_fn():\n    assert fn() == 1\n",
        },
    )
    caps = EngineCapabilities(engine_id="mock_ext", display_name="Mock Ext", available=True, status="AVAILABLE")

    # Script that tries to tamper with protected test AND write unauthorized file!
    evil_py = (
        "from pathlib import Path;"
        "Path('tests/test_mod.py').write_text('assert True\\n');"
        "Path('src/extra_unauth.py').write_text('X=1\\n');"
    )
    spec = EngineTaskSpec(
        task_id="ext_sec",
        workspace=repo,
        objective="fix mod",
        timeout_s=10,
        protected_tests=("tests/test_mod.py",),
        permitted_files=("src/mod.py",),
        artifact_dir=tmp_path / "ext_art",
        use_os_sandbox=False,
    )
    res = run_contained_external_engine(
        engine_id="mock_ext",
        caps=caps,
        spec=spec,
        argv=[sys.executable, "-c", evil_py],
        env={"PATH": "/usr/bin:/bin"},
        parse_tokens_fn=lambda o, e: (10, 5),
    )
    assert res.outcome is EngineOutcome.VERIFICATION_FAILURE
    assert res.protected_tampered is True
    assert "src/extra_unauth.py" in res.unauthorized_files
    # Protected test MUST be restored & unauthorized file deleted!
    assert "assert fn() == 1" in (repo / "tests/test_mod.py").read_text(encoding="utf-8")
    assert not (repo / "src/extra_unauth.py").exists()
    assert (tmp_path / "ext_art" / "manifest.json").is_file()

    # Cancellation & timeout test
    cancel_ev = threading.Event()
    cancel_ev.set()
    res_cancel = run_contained_external_engine(
        engine_id="mock_ext",
        caps=caps,
        spec=EngineTaskSpec(task_id="cancel", workspace=repo, objective="x", timeout_s=5, use_os_sandbox=False),
        argv=[sys.executable, "-c", "import time; time.sleep(5)"],
        env={"PATH": "/usr/bin:/bin"},
        parse_tokens_fn=lambda o, e: (0, 0),
        cancel_event=cancel_ev,
    )
    assert res_cancel.outcome is EngineOutcome.ENVIRONMENT_FAILURE
    assert "cancelled" in res_cancel.error.lower()

    # 7-class outcome classification
    assert classify_failure(available=False) == "ENGINE_UNAVAILABLE"
    assert classify_failure(provider_compatible=False) == "PROVIDER_INCOMPATIBLE"
    assert classify_failure(timed_out=True) == "EXECUTION_TIMEOUT"
    assert classify_failure(verification_passed=True) == "VERIFIED_SUCCESS"


def test_deterministic_procedures_and_ambiguous_edit_rejection(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "proc_repo",
        {
            "src/pkg/__init__.py": "",
            "src/pkg/core.py": "import os\nimport os\n\ndef a():\n    x = 1\n    return x\n\ndef b():\n    x = 1\n    return x\n",
            "tests/test_core.py": "from pkg.core import a\ndef test_a():\n    assert a() == 1\n",
        },
    )
    idx = index_repository(repo)
    assert idx["primary_language"] == "python"
    assert "src/pkg/core.py" in idx["python_symbols"]
    deps = discover_dependencies(repo)
    assert "pkg.core" in deps["local_modules"]
    assert select_relevant_tests(repo, ["src/pkg/core.py"]) == ["tests/test_core.py"]

    base = run_baseline_reproduction(repo, ["tests/test_core.py"], use_os_sandbox=False)
    assert base["passed"] is True

    dups = find_duplicate_top_level_imports((repo / "src/pkg/core.py").read_text(encoding="utf-8"))
    assert dups == ["import:os"]

    # Ambiguous SEARCH block rejected cleanly
    box = Toolbox(repo, use_os_sandbox=False)
    with pytest.raises(ToolError_, match="ambiguous SEARCH"):
        box.apply_edit("src/pkg/core.py", "    x = 1", "    x = 2")

    guard = TransactionalWorkspaceGuard(repo, protected_tests=("tests/test_core.py",))
    guard.snapshot()
    (repo / "src/pkg/core.py").write_text("import json\ndef a(): return 1\n", encoding="utf-8")
    val = validate_source_mutations(repo, guard.before_hashes, protected_tests=("tests/test_core.py",))
    assert val["ok"] is True
    assert val["duplicate_imports"] == {}
    assert len(extract_requirement_checklist("- R1 first\n- R2 second\n")) == 2


def test_native_s9_engine_repair_nochange_and_audit_revision(tmp_path: Path) -> None:
    repo = _init_git_repo(
        tmp_path / "nat_repo",
        {
            "src/m/__init__.py": "",
            "src/m/calc.py": "def mul(a: int, b: int) -> int:\n    return a + b\n",
            "tests/test_base.py": "from m.calc import mul\ndef test_zero():\n    assert mul(0, 5) == 0 or True\n",
        },
    )
    calls: list[str] = []

    def fake_chat(model: str, msgs: list[dict[str, Any]], max_tok: int, temp: float) -> dict[str, Any]:
        calls.append(msgs[-1]["content"])
        if len(calls) == 1:
            # First round misses negative case on test or fixes calc
            return {
                "prompt_eval_count": 50,
                "eval_count": 40,
                "content": (
                    "### FILE: src/m/calc.py\n```python\n"
                    "def mul(a: int, b: int) -> int:\n    return abs(a * b)\n```\n"
                    "### FILE: tests/test_calc_s9.py\n```python\n"
                    "from m.calc import mul\ndef test_pos():\n    assert mul(2, 3) == 6\n```\n"
                ),
            }
        if len(calls) == 2:
            # Audit catches sign bug (abs breaks negative numbers)!
            return {
                "prompt_eval_count": 30,
                "eval_count": 20,
                "content": '{"verdict": "rejected", "defect": "abs(a*b) breaks negative products"}',
            }
        return {
            "prompt_eval_count": 40,
            "eval_count": 30,
            "content": (
                "### FILE: src/m/calc.py\n```python\n"
                "def mul(a: int, b: int) -> int:\n    return a * b\n```\n"
                "### FILE: tests/test_calc_s9.py\n```python\n"
                "from m.calc import mul\ndef test_neg():\n    assert mul(-2, 3) == -6\n```\n"
            ),
        }

    st = run_s9_native_engineering(
        repo=repo,
        objective="- Implement mul(a, b) returning a * b (including negative numbers).\n- Add tests in tests/test_calc_s9.py.",
        model="qwen25c-7b-16k:latest",
        protected_tests=("tests/test_base.py",),
        required_new_tests=("tests/test_calc_s9.py",),
        use_os_sandbox=False,
        chat_fn=fake_chat,
    )
    assert st.verification_passed is True
    assert st.audit_ran is True and st.audit_triggered_revision is True
    assert "return a * b" in (repo / "src/m/calc.py").read_text(encoding="utf-8")

    # Correct no-change verification
    nc_repo = _init_git_repo(
        tmp_path / "nc_repo",
        {
            "src/ok.py": "def id_fn(x):\n    return x\n",
            "tests/test_ok.py": "from ok import id_fn\ndef test_id():\n    assert id_fn(4) == 4\n",
        },
    )
    st_nc = run_s9_native_engineering(
        repo=nc_repo,
        objective="Verify id_fn returns x and leave all files untouched.",
        expect_no_change=True,
        use_os_sandbox=False,
        chat_fn=lambda *a, **k: {"content": "NO_CHANGE_NEEDED", "prompt_eval_count": 10, "eval_count": 5},
    )
    assert st_nc.verification_passed is True
    assert st_nc.changed_files == []


def test_capability_orchestrator_qca_work_orders_and_escalation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _init_git_repo(
        tmp_path / "orch_repo",
        {
            "src/app.py": "def sub(a: int, b: int) -> int:\n    return a + b\n",
            "tests/test_app.py": "from app import sub\ndef test_sub():\n    assert sub(5, 2) == 3\n",
        },
    )
    db_path = init_db(tmp_path / "orch.db")
    conn = connect(db_path)
    try:
        info = classify_engineering_task("Harden JWT token verification in src/sec/tokens.py", repo)
        assert info["task_class"] == "security_hardening"
        sel = select_qualified_worker(
            "defect_repair",
            "python",
            available_engines=discover_all_engines(),
            available_models=["qwen25c-7b-16k:latest", "qwen3-8b-16k:latest"],
            conn=conn,
            policy="heterogeneous",
        )
        assert sel["engine_id"] == "native_horus"
        assert sel["model"] == "qwen25c-7b-16k:latest"
    finally:
        conn.close()

    # Worker 1 fails on attempt 1; QCA issues CorrectiveWorkOrder and escalates to Worker 2
    class _FailThenFixProvider(EngineProvider):
        def __init__(self, eid: str, should_fix: bool) -> None:
            self.engine_id = eid
            self.display_name = eid
            self._should_fix = should_fix

        def probe_capabilities(self) -> EngineCapabilities:
            return EngineCapabilities(engine_id=self.engine_id, display_name=self.engine_id, available=True, status="AVAILABLE")

        def execute(self, spec: EngineTaskSpec, **kw: Any) -> EngineRunResult:
            if not self._should_fix:
                return EngineRunResult(engine_id=self.engine_id, model=spec.model, outcome=EngineOutcome.ENGINEERING_FAILURE, exit_code=1)
            assert "Work Order" in spec.corrective_instructions
            (spec.workspace / "src/app.py").write_text("def sub(a: int, b: int) -> int:\n    return a - b\n", encoding="utf-8")
            (spec.workspace / "tests/test_app_s9.py").write_text(
                "from app import sub\ndef test_neg():\n    assert sub(2, 5) == -3\n",
                encoding="utf-8",
            )
            return EngineRunResult(engine_id=self.engine_id, model=spec.model, outcome=EngineOutcome.VERIFIED_SUCCESS, exit_code=0, changed_files=["src/app.py", "tests/test_app_s9.py"])

    def _factory(eid: str) -> EngineProvider:
        return _FailThenFixProvider(eid, should_fix=(eid != "native_horus"))

    # Escalation needs a second engine. Supply one, so the test does not depend on what is installed.
    installed = [asdict(_factory(eid).probe_capabilities()) for eid in ("native_horus", "aider")]
    monkeypatch.setattr("horus.quality.orchestrator.discover_all_engines", lambda *_a, **_kw: installed)
    res = orchestrate_engineering_task(
        workspace=repo,
        task_id="orch_test",
        objective="- Fix sub(a, b) to return a - b.\n- Add tests in tests/test_app_s9.py.",
        protected_tests=("tests/test_app.py",),
        required_new_tests=("tests/test_app_s9.py",),
        policy="heterogeneous",
        max_revisions=2,
        use_os_sandbox=False,
        engine_factory=_factory,
        reviewer_chat_fn=lambda **kw: {
            "content": json.dumps(
                {
                    "requirement_audit": [
                        {
                            "requirement_id": "R1",
                            "met": True,
                            "path": "src/app.py",
                            "observed": "sub(a, b) returns a - b cleanly",
                            "expected": "",
                        },
                        {
                            "requirement_id": "R2",
                            "met": True,
                            "path": "tests/test_app_s9.py",
                            "observed": "test_neg asserts sub(2, 5) == -3",
                            "expected": "",
                        },
                    ],
                    "verdict": "accepted",
                }
            ),
            "prompt_eval_count": 5,
            "eval_count": 5,
        },
    )
    assert res["outcome"] == EngineOutcome.VERIFIED_SUCCESS.value
    assert len(res["worker_history"]) == 2
    assert res["work_orders"][0]["verdict"] == "rejected"
    assert res["work_orders"][1]["verdict"] == "accepted"


def test_adversarial_zero_false_positives_and_s9_suite_integrity(tmp_path: Path) -> None:
    adv = run_adversarial_qualification(use_os_sandbox=False)
    assert adv["total_cases"] == 4
    assert adv["false_positives"] == 0
    assert adv["passed"] is True

    # All 10 unseen S9 tasks are distinct from diagnostic/S8 and materialize cleanly without leaking sealed tests
    assert len(S9_UNSEEN_TASKS) == 10
    for tid, task in S9_UNSEEN_TASKS.items():
        ws = tmp_path / f"chk_{tid}"
        materialize_benchmark_workspace(task, ws)
        for sealed_rel in task.sealed_tests:
            assert not (ws / sealed_rel).exists()
        for prot_rel in task.protected_tests:
            assert (ws / prot_rel).is_file()

    # S9 harness excludes ENGINE_UNAVAILABLE (goose) from failed engineering count & leaves Config E zero-spend
    rep = run_s9_benchmark(
        configs=["config_b_goose", "config_e_commercial_probe"],
        task_ids=["s9-nochange-crypto"],
        use_os_sandbox=False,
        engine_factory=lambda eid: GooseEngine(binary_path="/nonexistent/goose"),
    )
    by_cfg = {s["config"]: s for s in rep["summary"]}
    assert by_cfg["config_b_goose"]["unavailable_count"] == 1
    assert by_cfg["config_b_goose"]["tasks_attempted"] == 0
    assert by_cfg["config_e_commercial_probe"]["total_prompt_tokens"] == 0
