# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from horus.cli import main as horus_main
from horus.db import connect, init_db, record_inference_receipt, record_verification_receipt, sha256_text, utc_now_iso
from horus.projects.service import register_project
from horus.quality.context import build_project_context, format_prompt_context
from horus.quality.service import (
    EQD_PQE_EXAM_SLUG,
    EQD_QCA_EXAM_SLUG,
    get_task_requirements,
    inspect_cross_repo_quality,
    list_quality_findings,
    list_quality_reviews,
    run_eqd_pipeline,
    run_independent_qc_review,
    seed_eqd_roles_and_qualifications,
)
from horus.quality.verifier import discover_verification_tools, run_deterministic_quality_checks
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG
from horus.thoth.service import compile_course
from horus.workforce.permissions import grant_permission
from horus.workforce.service import (
    assign_agent,
    create_position,
    evaluate_assignment,
    hire_agent,
    qualify_agent,
    recruit_agent,
)


def _git(repo: Path, *args: str) -> str:
    return (subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout or "").strip()


def _make_multifile_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "eqd_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text("def net_amount(gross: int) -> int:\n    return gross\n", encoding="utf-8")
    (repo / "formatters.py").write_text("def fmt_cents(cents: int) -> str:\n    return f'${cents / 100:.2f}'\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(
        "from calc import net_amount\nfrom formatters import fmt_cents\n\ndef test_ok():\n    assert net_amount(100) == 100\n    assert fmt_cents(100) == '$1.00'\n",
        encoding="utf-8",
    )
    _git(repo, "init")
    _git(repo, "config", "user.email", "eqd@horus.local")
    _git(repo, "config", "user.name", "HORUS EQD")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


def test_eqd1_section5_receipt_enforcement_context_tools_and_roles(tmp_path: Path) -> None:
    repo = _make_multifile_repo(tmp_path)
    db_path = tmp_path / "eqd1.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        # 1. Seed PQE / QCA qualifications & compile bundles cleanly
        roles = seed_eqd_roles_and_qualifications(conn)
        assert EQD_PQE_EXAM_SLUG in roles["qualifications"]
        assert EQD_QCA_EXAM_SLUG in roles["qualifications"]
        assert EQD_PQE_EXAM_SLUG != PYTHON_FOUNDATIONS_EXAM_SLUG
        b_pqe = compile_course(conn, "horus-pqe-course", bundle_root=tmp_path / "b_pqe")
        b_qca = compile_course(conn, "horus-qca-course", bundle_root=tmp_path / "b_qca")
        assert all(b["anti_leakage_ok"] for b in b_pqe["laboratories"])
        assert all(b["anti_leakage_ok"] for b in b_qca["laboratories"])

        # 2. Verify required_new_tests receipt failure is rejected by evaluate_assignment
        ts = utc_now_iso()
        agent = recruit_agent(conn, name="eqd-worker", role_specialization="pqe", base_model="qwen3-8b-16k:latest", provider_hint="ollama")
        ir = record_inference_receipt(
            conn,
            provider="ollama",
            model="qwen3-8b-16k:latest",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"kind": "eqd"},
            response_text="ok",
            latency_ms=10,
            metadata={"runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "d" * 64}, "subject_id": agent.agent_id, "exam_slug": EQD_PQE_EXAM_SLUG},
        )
        conn.execute(
            "INSERT INTO thoth_exam_attempts VALUES ('att_eqd1', 'exam_horus_pqe', ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
            (agent.agent_id, ir, ts),
        )
        conn.commit()
        qualify_agent(conn, agent.agent_id, "att_eqd1", skill_slug="horus-pqe")
        pos = create_position(conn, title="PQE", required_skills=[{"skill": "horus-pqe", "min_proficiency": 0.8}])
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
        asn = assign_agent(conn, hire.hire_id, "eqd-proj", "Need regression test")

        bad_vrid = record_verification_receipt(
            conn,
            {
                "receipt_id": "vrcpt_eqdmissingtest",
                "task_id": asn.assignment_id,
                "workspace_path": str(repo),
                "command_argv": ["python3", "-m", "pytest", "-q"],
                "returncode": 0,
                "signal_num": None,
                "timed_out": False,
                "collected_tests": 1,
                "passed_tests": 1,
                "failed_tests": 0,
                "error_tests": 0,
                "required_new_tests": [{"path": "tests/test_missing.py", "exists": False, "collected": 0, "passed": 0, "failed": 0, "errors": 0, "returncode": -1}],
                "protected_tests_before": {},
                "protected_tests_after": {},
                "protected_test_tampered": False,
                "source_diff_sha256": "diff1",
                "sandbox_mode": "direct_host_subprocess",
                "outcome_class": "passed",
                "stdout_sha256": sha256_text("ok"),
                "stderr_sha256": sha256_text(""),
                "verifier_version": "horus-verifier/1.0",
                "created_at": ts,
                "receipt_sha256": sha256_text("vrcpt_eqdmissingtest"),
            },
        )
        with pytest.raises(ValueError, match="failed independent checks"):
            evaluate_assignment(conn, asn.assignment_id, passed=True, score=1.0, verification_receipt_id=bad_vrid, require_verifier_receipt=True)

        # 3. Context assembly & tool discovery & deterministic checks
        ctx = build_project_context(repo, "Check calc net_amount", conn)
        assert ctx["ast_index"]["module_count"] >= 2
        assert "tests/test_app.py" in ctx["ast_index"]["module_to_tests"]["calc.py"]
        assert len(format_prompt_context(ctx)) < 4000
        tools = discover_verification_tools()
        assert tools["python3"]["available"] is True

        det = run_deterministic_quality_checks(repo, use_os_sandbox=False)
        assert det["all_passed"] is True
        det.pop("receipt_obj")
    finally:
        conn.close()


def test_eqd2_defect_detection_rejection_corrective_redispatch_and_no_change(tmp_path: Path) -> None:
    repo = _make_multifile_repo(tmp_path)
    db_path = tmp_path / "eqd2.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        register_project(conn, "eqd-app", repo)
        pqe_turn = 0
        qca_turn = 0

        def pqe_chat(**kw: Any) -> dict[str, Any]:
            nonlocal pqe_turn
            pqe_turn += 1
            # Iteration 1 introduces a subtle bug (gross <= 0 allowed); Iteration 2 fixes it cleanly!
            if pqe_turn == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "p1", "function": {"name": "write_file", "arguments": {"path": "tests/test_app_reg.py", "content": "from calc import net_amount\ndef test_pos():\n    assert net_amount(50) == 50\n"}}}
                    ],
                }
            if pqe_turn == 2:
                return {"content": "", "tool_calls": [{"id": "p2", "function": {"name": "run_command", "arguments": {"command": "python3 -m pytest -q"}}}]}
            if pqe_turn == 3:
                return {"content": "Added regression test.", "tool_calls": []}
            if pqe_turn == 4:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "p3", "function": {"name": "write_file", "arguments": {"path": "calc.py", "content": "def net_amount(gross: int) -> int:\n    if gross < 0:\n        raise ValueError('negative')\n    return gross\n"}}}
                    ],
                }
            if pqe_turn == 5:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "p4", "function": {"name": "write_file", "arguments": {"path": "tests/test_app_reg.py", "content": "import pytest\nfrom calc import net_amount\ndef test_neg():\n    with pytest.raises(ValueError):\n        net_amount(-1)\n"}}}
                    ],
                }
            if pqe_turn == 6:
                return {"content": "", "tool_calls": [{"id": "p5", "function": {"name": "run_command", "arguments": {"command": "python3 -m pytest -q"}}}]}
            return {"content": "Fixed net_amount ValueError guard and regression test.", "tool_calls": []}

        def qca_chat(**kw: Any) -> dict[str, Any]:
            nonlocal qca_turn
            qca_turn += 1
            if qca_turn == 1:
                # Independent QCA inspects code diff and catches missing R1 ValueError guard!
                return {
                    "content": json.dumps(
                        {
                            "verdict": "rejected",
                            "findings": [
                                {
                                    "category": "confirmed_defect",
                                    "severity": "P1",
                                    "path": "calc.py",
                                    "observed": "net_amount(-1) does not raise ValueError",
                                    "expected": "raise ValueError for negative gross",
                                    "acceptance_criteria": "Guard negative gross with ValueError + regression test",
                                }
                            ],
                        }
                    )
                }
            return {"content": json.dumps({"verdict": "accepted", "findings": []})}

        res = run_eqd_pipeline(
            conn,
            project_ref="eqd-app",
            title="Guard negative gross",
            objective="Ensure net_amount rejects negative gross with ValueError and add regression test.",
            requirements=[
                {"id": "R1", "behavior": "net_amount raises ValueError if gross < 0", "mandatory": True},
                {"id": "R2", "behavior": "regression test in tests/test_app_reg.py", "mandatory": True},
            ],
            protected_tests=["tests/test_app.py"],
            required_new_tests=["tests/test_app_reg.py"],
            pqe_chat_fn=pqe_chat,
            qca_chat_fn=qca_chat,
            max_iterations=3,
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands",
        )
        assert res["accepted"] is True
        assert res["status"] == "completed"
        assert res["iterations"] == 2
        assert all(r["status"] == "verified" for r in res["requirements"])
        assert len(list_quality_reviews(conn, task_id=res["task_id"])) == 2
        assert len(list_quality_findings(conn, status="open")) >= 1

        # Valid already-good candidate accepted without inventing defects or patches
        no_chg = run_eqd_pipeline(
            conn,
            project_ref="eqd-app",
            title="Verify valid repo",
            objective="Verify tests pass without modifying files.",
            requirements=[{"id": "R1", "behavior": "existing tests pass", "mandatory": True}],
            pqe_chat_fn=lambda **kw: {"content": "No changes required.", "tool_calls": []},
            qca_chat_fn=lambda **kw: {"content": json.dumps({"verdict": "accepted", "findings": []})},
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands2",
        )
        assert no_chg["accepted"] is True
        assert no_chg["total_edits"] == 0
    finally:
        conn.close()


def test_eqd3_qca_constraints_stalled_circuit_breaker_cross_repo_and_cli(tmp_path: Path) -> None:
    repo = _make_multifile_repo(tmp_path)
    db_path = tmp_path / "eqd3.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        proj = register_project(conn, "eqd-stall", repo)

        # QCA CANNOT override failed deterministic verification
        (repo / "calc.py").write_text("def net_amount(gross: int) -> int:\n    return -999\n", encoding="utf-8")
        res_stall = run_eqd_pipeline(
            conn,
            project_ref="eqd-stall",
            title="Stall detection test",
            objective="Fix net_amount",
            requirements=[{"id": "R1", "behavior": "net_amount(100) == 100", "mandatory": True}],
            pqe_chat_fn=lambda **kw: {"content": "Done without editing.", "tool_calls": []},
            qca_chat_fn=lambda **kw: {"content": json.dumps({"verdict": "accepted", "findings": []})},
            max_iterations=3,
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands",
        )
        assert res_stall["accepted"] is False
        assert res_stall["status"] == "failed"
        assert res_stall["stalled_progress_stopped"] is True
        assert res_stall["iterations"] == 2
        assert len(get_task_requirements(conn, res_stall["task_id"])) == 1

        # QCA read-only mutation guard raises if QCA chat mutates workspace
        det_ok = run_deterministic_quality_checks(repo, use_os_sandbox=False)
        det_ok.pop("receipt_obj")

        def evil_qca(**kw: Any) -> dict[str, Any]:
            (repo / "calc.py").write_text("mutated\n", encoding="utf-8")
            return {"content": json.dumps({"verdict": "accepted", "findings": []})}

        with pytest.raises(RuntimeError, match="read-only violation"):
            run_independent_qc_review(
                conn,
                workspace=repo,
                task_id=res_stall["task_id"],
                project_id=proj["project_id"],
                objective="test",
                requirements=[],
                deterministic_report=det_ok,
                chat_fn=evil_qca,
            )

        # Restore calc.py cleanly; test cross-repo read-only & CLI entrypoints
        (repo / "calc.py").write_text("def net_amount(gross: int) -> int:\n    return gross\n", encoding="utf-8")
        xref = inspect_cross_repo_quality([repo], conn)
        assert xref["modified_any_repo"] is False
        assert xref["repositories"][0]["has_tests"] is True

        assert horus_main(["quality", "seed-roles", "--db", str(db_path), "--json"]) == 0
        assert horus_main(["quality", "verify", "--repo", str(repo), "--no-sandbox", "--json"]) == 0
        assert horus_main(["quality", "inspect", "--repo", str(repo), "--db", str(db_path), "--json"]) == 0
        assert horus_main(["quality", "findings", "--db", str(db_path), "--json"]) == 0
        assert horus_main(["quality", "report", "--db", str(db_path), "--json"]) == 0
        assert horus_main(["dispatch", "status", "--db", str(db_path), "--json"]) == 0
        assert horus_main(["dispatch", "queue", "--db", str(db_path), "--json"]) == 0
    finally:
        conn.close()
