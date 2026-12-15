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
from horus.engine.tools import Toolbox
from horus.quality.service import (
    EQD_PQE_EXAM_SLUG,
    EQD_QCA_EXAM_SLUG,
    get_task_requirements,
    inspect_cross_repo_quality,
    list_quality_findings,
    list_quality_reviews,
    register_platform_tools,
    run_eqd_pipeline,
    run_independent_qc_review,
    seed_eqd_roles_and_qualifications,
)
from horus.sandbox_os import probe_bwrap_sandbox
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


def test_eqd4_receipt_bindings_os_sandbox_per_req_and_platform_tools(tmp_path: Path) -> None:
    repo = _make_multifile_repo(tmp_path)
    db_path = tmp_path / "eqd4.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        proj4 = register_project(conn, "eqd4-app", repo)
        ts = utc_now_iso()
        agent = recruit_agent(conn, name="eqd4-worker", role_specialization="pqe", base_model="qwen3-8b-16k:latest", provider_hint="ollama")
        ir = record_inference_receipt(
            conn,
            provider="ollama",
            model="qwen3-8b-16k:latest",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"kind": "eqd4"},
            response_text="ok",
            latency_ms=10,
            metadata={"runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "e" * 64}, "subject_id": agent.agent_id, "exam_slug": "eqd4-ex"},
        )
        seed_eqd_roles_and_qualifications(conn)
        conn.execute(
            "INSERT INTO thoth_exam_attempts VALUES ('att_eqd4', 'exam_horus_pqe', ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
            (agent.agent_id, ir, ts),
        )
        conn.commit()
        qualify_agent(conn, agent.agent_id, "att_eqd4", skill_slug="horus-pqe")
        pos = create_position(conn, title="PQE4", required_skills=[{"skill": "horus-pqe", "min_proficiency": 0.8}])
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
        asn = assign_agent(conn, hire.hire_id, "eqd4-proj", "Binding check")

        # EQD-D02: malformed required_new_tests_json & mismatched task/workspace/tests fail closed
        vrid_mal = "vrcpt_eqd4malformed"
        conn.execute(
            """
            INSERT INTO verification_receipts (
                receipt_id, task_id, workspace_path, command_argv_json, returncode, signal_num,
                timed_out, collected_tests, passed_tests, failed_tests, error_tests,
                required_new_tests_json, protected_tests_before_json, protected_tests_after_json,
                protected_test_tampered, source_diff_sha256, sandbox_mode, outcome_class,
                stdout_sha256, stderr_sha256, verifier_version, created_at, receipt_sha256
            ) VALUES (?, ?, ?, '["python3","-m","pytest","-q"]', 0, NULL, 0, 1, 1, 0, 0,
                      '{not_json', '{}', '{}', 0, 'diff_eqd4', 'bwrap_isolated', 'passed',
                      ?, ?, 'horus-verifier/1.0', ?, ?)
            """,
            (
                vrid_mal,
                "task_other",
                str(repo),
                sha256_text("ok"),
                sha256_text(""),
                ts,
                sha256_text(vrid_mal),
            ),
        )
        conn.commit()
        with pytest.raises(ValueError, match="mismatches expected_task_id"):
            evaluate_assignment(conn, asn.assignment_id, passed=True, score=1.0, verification_receipt_id=vrid_mal, expected_task_id="task_expected")
        with pytest.raises(ValueError, match="mismatches expected_workspace"):
            evaluate_assignment(conn, asn.assignment_id, passed=True, score=1.0, verification_receipt_id=vrid_mal, expected_workspace=tmp_path / "wrong_ws")
        with pytest.raises(ValueError, match="failed independent checks"):
            evaluate_assignment(conn, asn.assignment_id, passed=True, score=1.0, verification_receipt_id=vrid_mal)

        # EQD-D05: Partial per-requirement tracking + failure_excerpt passed into corrective redispatch
        captured_prompts: list[str] = []
        turn = 0

        def pqe_spy(**kw: Any) -> dict[str, Any]:
            nonlocal turn
            turn += 1
            captured_prompts.append(str(kw["messages"][1]["content"]))
            if turn == 1:
                # Break calc so pytest fails on iteration 1 and produces real failure_excerpt
                return {"content": "", "tool_calls": [{"id": "t1", "function": {"name": "write_file", "arguments": {"path": "calc.py", "content": "def net_amount(gross: int) -> int:\n    return 0\n"}}}]}
            if turn == 2:
                return {"content": "Updated calc.", "tool_calls": []}
            return {"content": "", "tool_calls": [{"id": "t2", "function": {"name": "write_file", "arguments": {"path": "calc.py", "content": "def net_amount(gross: int) -> int:\n    return gross\n"}}}]} if turn == 3 else {"content": "Fixed.", "tool_calls": []}

        def qca_per_req(**kw: Any) -> dict[str, Any]:
            if len(captured_prompts) <= 2:
                return {
                    "content": json.dumps(
                        {
                            "verdict": "rejected",
                            "requirement_statuses": {"R1": "failed", "R2": "verified"},
                            "findings": [{"category": "confirmed_defect", "severity": "P1", "path": "calc.py", "observed": "returns 0", "expected": "returns gross", "acceptance_criteria": "return gross"}],
                        }
                    )
                }
            return {"content": json.dumps({"verdict": "accepted", "requirement_statuses": {"R1": "verified", "R2": "verified"}, "findings": []})}

        probe = probe_bwrap_sandbox()
        pipe_res = run_eqd_pipeline(
            conn,
            project_ref="eqd4-app",
            title="Per-req & sandbox test",
            objective="Ensure net_amount returns gross and keep tests/test_app.py unmodified.",
            requirements=[
                {"id": "R1", "behavior": "net_amount returns gross", "mandatory": True},
                {"id": "R2", "behavior": "protected tests/test_app.py remains unmodified", "mandatory": True},
            ],
            protected_tests=["tests/test_app.py"],
            pqe_chat_fn=pqe_spy,
            qca_chat_fn=qca_per_req,
            use_os_sandbox=bool(probe["available"]),
            max_iterations=2,
            candidate_base_dir=tmp_path / "cands_d05",
        )
        assert pipe_res["accepted"] is True
        assert any("Latest verification failure output" in p for p in captured_prompts[2:])
        if probe["available"]:
            assert pipe_res["sandbox_mode"] == "bwrap_isolated"

        # ACT-06: platform tools register cleanly onto shared Toolbox
        box = Toolbox(repo, protect_tests=True, use_os_sandbox=False)
        register_platform_tools(box, repo_root=repo, db_path=db_path)
        names = {s["function"]["name"] for s in box.schemas()}
        assert {"quality_inspect", "quality_verify", "quality_findings", "dispatch_status", "projects_poll", "thoth_catalog", "workforce_status", "memory_retrieve"}.issubset(names)
        assert '"project_id"' in box.dispatch("dispatch_status", {})
        assert '"repo_root"' in box.dispatch("quality_inspect", {})

        # ACT-05 QCA blocking/non-blocking calibration checks:
        det_pass = run_deterministic_quality_checks(repo, task_id=pipe_res["task_id"], use_os_sandbox=False)
        det_pass.pop("receipt_obj")
        # (a) Unmet mandatory requirement + non-stylistic finding rejects even if labeled P2/suspected_defect
        rev_mand_fail = run_independent_qc_review(
            conn,
            workspace=repo,
            task_id=pipe_res["task_id"],
            project_id=proj4["project_id"],
            objective="Validate boundary check",
            requirements=[{"id": "R1", "behavior": "clamp_age rejects age <= 0", "mandatory": True}],
            deterministic_report=det_pass,
            chat_fn=lambda **kw: {
                "content": json.dumps(
                    {
                        "verdict": "accepted",
                        "requirement_statuses": {"R1": "failed"},
                        "findings": [
                            {
                                "category": "suspected_defect",
                                "severity": "P2",
                                "path": "app.py",
                                "observed": "age == 0 not rejected",
                                "expected": "raise ValueError on age <= 0",
                                "acceptance_criteria": "if age <= 0: raise ValueError",
                            }
                        ],
                    }
                )
            },
        )
        assert rev_mand_fail["verdict"] == "rejected"
        assert len(rev_mand_fail["upserted_gap_ids"]) == 1

        # (b) Pure stylistic/P3 note with all mandatory requirements verified remains accepted
        rev_style_ok = run_independent_qc_review(
            conn,
            workspace=repo,
            task_id=pipe_res["task_id"],
            project_id=proj4["project_id"],
            objective="Validate clean code with minor style note",
            requirements=[{"id": "R1", "behavior": "net_amount works", "mandatory": True}],
            deterministic_report=det_pass,
            chat_fn=lambda **kw: {
                "content": json.dumps(
                    {
                        "verdict": "accepted",
                        "requirement_statuses": {"R1": "verified"},
                        "findings": [
                            {
                                "category": "stylistic",
                                "severity": "P3",
                                "path": "calc.py",
                                "observed": "Could add docstring",
                                "expected": "Optional docstring",
                                "acceptance_criteria": "Optional",
                            }
                        ],
                    }
                )
            },
        )
        assert rev_style_ok["verdict"] == "accepted"
        assert rev_style_ok["upserted_gap_ids"] == []
    finally:
        conn.close()
