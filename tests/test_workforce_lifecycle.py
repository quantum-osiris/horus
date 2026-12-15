# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for HORUS M4 Computational Workforce 10-stage lifecycle, shared base_model, and persistence."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.config import register_pre_work_retriever
from horus.db import connect, init_db, record_verification_receipt, sha256_text, utc_now_iso
from horus.thoth.catalog import (
    PYTHON_FOUNDATIONS_COURSE_SLUG,
    PYTHON_FOUNDATIONS_EXAM_SLUG,
    seed_python_foundations,
)
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.compiler import upsert_manifest
from horus.thoth.service import list_credentials
from horus.workforce.models import LIFECYCLE_STAGES
from horus.workforce.permissions import list_permissions, require_permission, grant_permission
from horus.workforce.service import (
    assess_agent,
    assign_agent,
    create_position,
    educate_agent,
    evaluate_assignment,
    examine_agent,
    get_status,
    hire_agent,
    improve_agent,
    qualify_agent,
    recruit_agent,
    synthesize_agent,
)

from authorship_helpers import live_receipts_for


def _solution_map() -> dict[str, str]:
    return {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}


def _write_mini_course(conn) -> tuple[str, str, str]:
    manifest = {
        "schema_version": "horus.thoth.manifest.v1",
        "knowledge": [
            {
                "slug": "mini-know",
                "title": "Mini Arithmetic Knowledge",
                "domain": "programming",
                "content": "Pure arithmetic helpers.",
            }
        ],
        "skills": [
            {
                "slug": "mini-add",
                "name": "Mini Addition",
                "knowledge_slug": "mini-know",
                "level": "foundations",
                "description": "Implement add(a, b).",
            }
        ],
        "course": {
            "slug": "mini-wf-course",
            "title": "Mini Workforce Course",
            "description": "Compact course for workforce lifecycle tests.",
        },
        "lessons": [
            {
                "slug": "lesson-mini-add",
                "title": "Lesson 1: Add",
                "order_index": 1,
                "skill_slug": "mini-add",
                "content": "Implement add(a, b) -> a + b.",
            }
        ],
        "laboratories": [
            {
                "slug": "lab-mini-add",
                "lesson_slug": "lesson-mini-add",
                "title": "Mini Add Lab",
                "module_name": "mini_add",
                "instruction_md": "# Mini Add\nImplement `add(a, b)` returning `a + b`.\n",
                "starter_code": "def add(a, b):\n    pass\n",
                "test_suite_code": (
                    "import unittest\nfrom mini_add import add\n\n"
                    "class Smoke(unittest.TestCase):\n"
                    "    def test_smoke(self):\n"
                    "        self.assertEqual(add(1, 2), 3)\n"
                ),
                "held_out_test_code": (
                    "import unittest\nfrom mini_add import add\n\n"
                    "class HeldOut(unittest.TestCase):\n"
                    "    def test_pos(self):\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                    "    def test_neg(self):\n"
                    "        self.assertEqual(add(-2, 5), 3)\n"
                    "    def test_zero(self):\n"
                    "        self.assertEqual(add(0, 0), 0)\n"
                    "    def test_large(self):\n"
                    "        self.assertEqual(add(100, 250), 350)\n"
                ),
                "reference_solution": "def add(a, b):\n    return a + b\n",
            }
        ],
        "examinations": [
            {
                "slug": "exam-mini-wf",
                "title": "Mini Workforce Exam",
                "pass_threshold": 0.5,
                "lab_slugs": ["lab-mini-add"],
            }
        ],
    }
    upsert_manifest(conn, manifest)
    return "mini-wf-course", "exam-mini-wf", "mini-add"


def test_workforce_full_10_stage_lifecycle_and_restart_persistence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_path = init_db(tmp_path / "workforce_lifecycle.db")
    conn = connect(db_path)
    retriever_calls: list[str] = []

    try:
        seed_python_foundations(conn, compile_bundles=False)

        # Seed a pre-work memory entry to verify assign_agent & evaluate_assignment call PreWorkRetriever.
        ts = utc_now_iso()
        conn.execute(
            """
            INSERT INTO memory_entries (
                id, category, title, content, source_ref, tags_json,
                confidence, status, stale_after_s, revalidated_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "mem_wf_arch_1",
                "repository_architecture",
                "HORUS Deterministic Sandbox Protocol",
                "Always run deterministic functional tests for horus-utils before evaluation.",
                "docs/ARCHITECTURE.md",
                '["horus-utils","sandbox","deterministic"]',
                1.0,
                "active",
                3600,
                ts,
                ts,
                ts,
            ),
        )
        conn.commit()

        from horus.config import _default_fts5_retriever

        def spy_retriever(c, query, *, categories=None, limit=5, token_budget=1200):
            retriever_calls.append(query)
            return _default_fts5_retriever(
                c, query, categories=categories, limit=limit, token_budget=token_budget
            )

        register_pre_work_retriever(spy_retriever)

        # 1. Recruit
        agent = recruit_agent(
            conn,
            name="horus-eng-alpha",
            role_specialization="python-systems-engineer",
            base_model="gemma3:1b",
        )
        assert agent.lifecycle_stage == "recruited"
        assert len(agent.identity_sha256) == 64

        # 2. Assess
        assessment = assess_agent(
            conn,
            agent.agent_id,
            assessment_type="baseline",
            score=0.9,
            details={"checks": ["syntax", "logic"]},
        )
        assert assessment.passed is True
        assert assessment.score == pytest.approx(0.9)
        # Operator-asserted score (no provider): recorded honestly as unverified.
        assert assessment.capability_class == "unverified"
        assert assessment.is_fixture is False
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "assessed"

        # 3. Synthesize (harness-agnostic profile preserving base_model)
        synthesized = synthesize_agent(
            conn,
            agent.agent_id,
            system_instructions="Write pure, AST-safe Python modules.",
            harness_profile="portable-v1",
            config={"temperature": 0.0},
        )
        assert synthesized.lifecycle_stage == "synthesized"
        assert synthesized.base_model == "gemma3:1b"
        syn_cfg = json.loads(synthesized.synthesis_config_json)
        assert syn_cfg["harness_agnostic"] is True
        assert syn_cfg["harness_profile"] == "portable-v1"
        assert syn_cfg["system_instructions"] == "Write pure, AST-safe Python modules."

        # 4. Educate
        sols = _solution_map()
        edu_res = educate_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_COURSE_SLUG,
            code_by_lab=sols,
            bundle_root=tmp_path / "wf_bundles",
        )
        assert edu_res["lifecycle_stage"] == "educated"
        assert edu_res["passed_count"] == 8
        assert edu_res["total_count"] == 8

        # 5. Examine (model-authored: each lab bound to a TEST-CONSTRUCTED live_inference receipt)
        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, sols),
        )
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "live_inference"
        assert attempt.is_fixture is False
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "examined"

        # 6. Qualify
        competencies = qualify_agent(conn, agent.agent_id, attempt.id)
        assert len(competencies) == 8
        assert all(c.credential_tier == "verified_credential" for c in competencies)
        assert all(c.is_fixture is False for c in competencies)
        assert all(c.qualification_id for c in competencies)
        assert all(c.proficiency == pytest.approx(1.0) for c in competencies)
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "qualified"

        # 7. Position + Hire (grants ZERO execution permissions)
        pos = create_position(
            conn,
            title="Senior Python Engineer",
            required_skills=[
                {"skill": competencies[0].skill_slug, "min_proficiency": 0.85},
                {"skill": competencies[-1].skill_slug},
            ],
            min_proficiency=0.8,
            allow_fixture_hire=False,
        )
        assert pos.allow_fixture_hire is False
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        assert hire.hire_tier == "production_qualified"
        assert list_permissions(conn, agent.agent_id) == []
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "hired"

        # 8. Grant execute_assignment permission -> Assign
        perm = grant_permission(
            conn,
            agent.agent_id,
            hire.hire_id,
            "execute_assignment",
            granted_by="operator",
        )
        assert perm.is_active is True
        assert require_permission(conn, agent.agent_id, "execute_assignment").permission_id == perm.permission_id

        calls_before_assign = len(retriever_calls)
        assignment = assign_agent(
            conn,
            hire.hire_id,
            project_slug="horus-utils",
            task_description="Implement deterministic sandbox helper for horus-utils",
        )
        assert len(retriever_calls) > calls_before_assign
        mem_ids = json.loads(assignment.pre_work_memory_ids_json)
        assert "mem_wf_arch_1" in mem_ids
        assert assignment.status == "assigned"
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "assigned"

        # 9. Evaluate (populates thoth_professional_experience.verified_by_eval_id with real vrcpt_*)
        calls_before_eval = len(retriever_calls)
        vrid = record_verification_receipt(
            conn,
            {
                "receipt_id": "vrcpt_wflife00001",
                "task_id": assignment.assignment_id,
                "workspace_path": str(tmp_path),
                "command_argv": ["python3", "-m", "pytest", "-q"],
                "returncode": 0,
                "signal_num": None,
                "timed_out": False,
                "collected_tests": 2,
                "passed_tests": 2,
                "failed_tests": 0,
                "error_tests": 0,
                "required_new_tests": [],
                "protected_tests_before": {},
                "protected_tests_after": {},
                "protected_test_tampered": False,
                "source_diff_sha256": "abc123digest",
                "sandbox_mode": "direct_host_subprocess",
                "outcome_class": "passed",
                "stdout_sha256": sha256_text("ok"),
                "stderr_sha256": sha256_text(""),
                "verifier_version": "horus-verifier/1.0",
                "created_at": utc_now_iso(),
                "receipt_sha256": sha256_text("vrcpt_wflife00001"),
            },
        )
        evaluation = evaluate_assignment(
            conn,
            assignment.assignment_id,
            passed=True,
            score=0.95,
            capability_class="deterministic_verification",
            feedback="All deterministic checks passed with clean AST profile.",
            improvement_action="Add edge-case boundary tests for empty sequences",
            artifact_digest="abc123digest",
            verification_receipt_id=vrid,
            require_verifier_receipt=True,
        )
        assert len(retriever_calls) > calls_before_eval
        assert evaluation.passed is True
        assert evaluation.score == pytest.approx(0.95)
        assert get_status(conn, agent_id=agent.agent_id)["agent"]["lifecycle_stage"] == "evaluated"

        creds = list_credentials(conn, subject_id=agent.agent_id)
        assert len(creds["professional_experience"]) == 1
        exp_row = creds["professional_experience"][0]
        assert exp_row["verified_by_eval_id"] == evaluation.eval_id
        assert exp_row["project_name"] == "horus-utils"
        assert exp_row["role_title"] == "Senior Python Engineer"

        # 10. Improve
        imp = improve_agent(conn, agent.agent_id, evaluation.eval_id)
        assert imp["lifecycle_stage"] == "improved"
        assert imp["improvement_iteration"] == 1
        assert imp["last_eval_id"] == evaluation.eval_id
        assert imp["memory_category"] == "successful_solutions"
        assert "Add edge-case boundary tests for empty sequences" in imp["focus_areas"]

        exp_rec = conn.execute(
            "SELECT * FROM experience_records WHERE id = ?",
            (imp["experience_record_id"],),
        ).fetchone()
        assert exp_rec is not None
        assert exp_rec["promoted_memory_id"] == imp["memory_entry_id"]
        assert exp_rec["outcome"] == "passed"

        mem_row = conn.execute(
            "SELECT * FROM memory_entries WHERE id = ?",
            (imp["memory_entry_id"],),
        ).fetchone()
        assert mem_row is not None
        assert mem_row["category"] == "successful_solutions"

        # Also check failed evaluation -> failed_approaches memory category (without professional_experience).
        assignment2 = assign_agent(
            conn,
            hire.hire_id,
            project_slug="horus-retry",
            task_description="Retry parser boundary test",
        )
        eval2 = evaluate_assignment(
            conn,
            assignment2.assignment_id,
            passed=False,
            score=0.4,
            capability_class="deterministic_verification",
            feedback="Missed empty input edge case",
            improvement_action="Validate empty inputs early",
        )
        assert len(list_credentials(conn, subject_id=agent.agent_id)["professional_experience"]) == 1
        imp2 = improve_agent(conn, agent.agent_id, eval2.eval_id)
        assert imp2["improvement_iteration"] == 2
        assert imp2["memory_category"] == "failed_approaches"
        assert len(imp2["focus_areas"]) == 2
        assert set(LIFECYCLE_STAGES) == {
            "recruited",
            "assessed",
            "synthesized",
            "educated",
            "examined",
            "qualified",
            "hired",
            "assigned",
            "evaluated",
            "improved",
        }
        agent_id = agent.agent_id
    finally:
        conn.close()

    # Reopen SQLite DB (in-process restart check)
    conn2 = connect(db_path)
    try:
        st = get_status(conn2, agent_id=agent_id)
        assert st["agent"]["lifecycle_stage"] == "improved"
        assert len(st["assessments"]) == 1
        assert len(st["competencies"]) == 8
        assert len(st["hires"]) == 1
        assert len(st["permissions"]) == 1
        assert len(st["assignments"]) == 2
        assert len(st["evaluations"]) == 2
        assert len(st["experience_records"]) == 2
        cfg2 = json.loads(st["agent"]["synthesis_config_json"])
        assert cfg2["improvement_iteration"] == 2
    finally:
        conn2.close()

    # Real subprocess CLI restart check
    env = dict(os.environ)
    env["HORUS_HOME"] = str(tmp_path / "horus_home")
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus",
            "workforce",
            "status",
            "--agent",
            agent_id,
            "--db",
            str(db_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    cli_st = json.loads(proc.stdout)
    assert cli_st["agent"]["agent_id"] == agent_id
    assert cli_st["agent"]["lifecycle_stage"] == "improved"
    assert len(cli_st["competencies"]) == 8


def test_multiple_agents_share_base_model_and_retake_max_proficiency(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "shared_model.db")
    conn = connect(db_path)
    try:
        course_slug, exam_slug, skill_slug = _write_mini_course(conn)

        alice = recruit_agent(
            conn,
            name="alice-builder",
            role_specialization="feature-engineer",
            base_model="gemma3:1b",
        )
        bob = recruit_agent(
            conn,
            name="bob-auditor",
            role_specialization="security-auditor",
            base_model="gemma3:1b",
        )
        assert alice.agent_id != bob.agent_id
        assert alice.identity_sha256 != bob.identity_sha256
        assert alice.base_model == bob.base_model == "gemma3:1b"

        alice_syn = synthesize_agent(
            conn,
            alice.agent_id,
            system_instructions="Build fast pure functions.",
            harness_profile="builder-v1",
        )
        bob_syn = synthesize_agent(
            conn,
            bob.agent_id,
            system_instructions="Audit AST safety and invariants.",
            harness_profile="auditor-v1",
        )
        assert alice_syn.base_model == bob_syn.base_model == "gemma3:1b"
        assert json.loads(alice_syn.synthesis_config_json)["harness_profile"] == "builder-v1"
        assert json.loads(bob_syn.synthesis_config_json)["harness_profile"] == "auditor-v1"

        # Educate & examine Alice with partial (2/4 = 0.50 -> passes 0.5 threshold), then 4/4 = 1.0, then 0.50 retake.
        partial_code = "def add(a, b):\n    if a < 0 or a >= 100:\n        return -999\n    return a + b\n"
        full_code = "def add(a, b):\n    return a + b\n"

        educate_agent(conn, alice.agent_id, course_slug, code_by_lab={"lab-mini-add": full_code}, bundle_root=tmp_path / "b")

        def live_exam(code: str):
            # Model-authored attempt bound to a TEST-CONSTRUCTED live_inference receipt.
            code_by_lab = {"lab-mini-add": code}
            return examine_agent(
                conn,
                alice.agent_id,
                exam_slug,
                code_by_lab=code_by_lab,
                source_receipt_ids_by_lab=live_receipts_for(conn, code_by_lab),
            )

        att1 = live_exam(partial_code)
        assert att1.passed is True
        assert att1.score == pytest.approx(0.5)
        comps1 = qualify_agent(conn, alice.agent_id, att1.id, skill_slug=skill_slug)
        assert comps1[0].proficiency == pytest.approx(0.5)
        first_qual_id = comps1[0].qualification_id

        # Retake with higher score -> upgrades proficiency and qualification_id.
        att2 = live_exam(full_code)
        assert att2.score == pytest.approx(1.0)
        comps2 = qualify_agent(conn, alice.agent_id, att2.id, skill_slug=skill_slug)
        assert comps2[0].proficiency == pytest.approx(1.0)
        high_qual_id = comps2[0].qualification_id
        assert high_qual_id != first_qual_id

        # Retake with lower score -> MAX(proficiency) preserves 1.0 and high_qual_id!
        att3 = live_exam(partial_code)
        assert att3.score == pytest.approx(0.5)
        comps3 = qualify_agent(conn, alice.agent_id, att3.id, skill_slug=skill_slug)
        assert comps3[0].proficiency == pytest.approx(1.0)
        assert comps3[0].qualification_id == high_qual_id

        # Bob has zero competencies and stays in synthesized stage.
        bob_st = get_status(conn, agent_id=bob.agent_id)
        assert bob_st["agent"]["lifecycle_stage"] == "synthesized"
        assert bob_st["competencies"] == []
    finally:
        conn.close()


def test_workforce_cli_full_lifecycle(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, mock_ollama_factory
) -> None:
    db_path = tmp_path / "wf_cli.db"
    conn = connect(init_db(db_path))
    try:
        course_slug, exam_slug, skill_slug = _write_mini_course(conn)
    finally:
        conn.close()

    sub_dir = tmp_path / "submissions"
    sub_dir.mkdir()
    (sub_dir / "mini_add.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    # 1. recruit
    assert horus_cli_main(["workforce", "recruit", "--name", "cli-worker", "--role", "dev", "--model", "gemma3:1b", "--db", str(db_path), "--json"]) == 0
    agent_id = json.loads(capsys.readouterr().out)["agent_id"]

    # 2. assess
    assert horus_cli_main(["workforce", "assess", "--agent", agent_id, "--score", "0.95", "--passed", "true", "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True

    # 3. synthesize
    assert horus_cli_main(["workforce", "synthesize", "--agent", agent_id, "--harness-profile", "portable", "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lifecycle_stage"] == "synthesized"

    # 4. educate
    assert horus_cli_main(["workforce", "educate", "--agent", agent_id, "--course", course_slug, "--code-dir", str(sub_dir), "--bundle-root", str(tmp_path / "bundles"), "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passed_count"] == 1

    # 5. examine: operator --submission-dir is graded but cannot be qualified (rc=3) ...
    assert horus_cli_main(["workforce", "examine", "--agent", agent_id, "--exam", exam_slug, "--submission-dir", str(sub_dir), "--db", str(db_path), "--json"]) == 0
    operator_attempt = json.loads(capsys.readouterr().out)
    assert operator_attempt["capability_class"] == "unverified"
    assert horus_cli_main(["workforce", "qualify", "--agent", agent_id, "--attempt", operator_attempt["id"], "--skill", skill_slug, "--db", str(db_path), "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # ... and --provider ollama against MockOllamaServer is detected as mock/fixture_driven (rc=3 on qualify) ...
    with mock_ollama_factory(generate_text="def add(a, b):\n    return a + b\n") as srv:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv.base_url)
        assert horus_cli_main(["workforce", "examine", "--agent", agent_id, "--exam", exam_slug, "--provider", "ollama", "--db", str(db_path), "--json"]) == 0
    mock_attempt = json.loads(capsys.readouterr().out)
    assert mock_attempt["capability_class"] == "fixture_driven"
    assert mock_attempt["is_fixture"] is True
    assert horus_cli_main(["workforce", "qualify", "--agent", agent_id, "--attempt", mock_attempt["id"], "--skill", skill_slug, "--db", str(db_path), "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # ... while a TEST-CONSTRUCTED attested live_inference receipt backs the production CLI lifecycle.
    conn_att = connect(db_path)
    try:
        live_code = {"lab-mini-add": "def add(a, b):\n    return a + b\n"}
        live_attempt = examine_agent(
            conn_att,
            agent_id,
            exam_slug,
            code_by_lab=live_code,
            source_receipt_ids_by_lab=live_receipts_for(conn_att, live_code, subject_id=agent_id),
        )
        assert live_attempt.capability_class == "live_inference"
        attempt_id = live_attempt.id
    finally:
        conn_att.close()

    # 6. qualify
    assert horus_cli_main(["workforce", "qualify", "--agent", agent_id, "--attempt", attempt_id, "--skill", skill_slug, "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["competencies"][0]["credential_tier"] == "verified_credential"

    # 7. position-create & hire
    skills_json = json.dumps([{"skill": skill_slug, "min_proficiency": 0.9}])
    assert horus_cli_main(["workforce", "position-create", "--title", "Add Dev", "--skills-json", skills_json, "--db", str(db_path), "--json"]) == 0
    pos_id = json.loads(capsys.readouterr().out)["position_id"]

    assert horus_cli_main(["workforce", "hire", "--agent", agent_id, "--position", pos_id, "--db", str(db_path), "--json"]) == 0
    hire_id = json.loads(capsys.readouterr().out)["hire_id"]

    # 8. grant-permission & assign
    assert horus_cli_main(["workforce", "grant-permission", "--agent", agent_id, "--hire", hire_id, "--scope", "execute_assignment", "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["scope"] == "execute_assignment"

    assert horus_cli_main(["workforce", "assign", "--hire", hire_id, "--project", "cli-proj", "--task", "Build adder", "--db", str(db_path), "--json"]) == 0
    assign_id = json.loads(capsys.readouterr().out)["assignment_id"]

    # 9. evaluate (CLI rejects unreceipted pass by default, succeeds with real vrcpt_*)
    assert horus_cli_main(["workforce", "evaluate", "--assignment", assign_id, "--score", "1.0", "--passed", "true", "--feedback", "Missing receipt", "--db", str(db_path), "--json"]) == 2
    conn_v = connect(db_path)
    try:
        cli_vrid = record_verification_receipt(
            conn_v,
            {
                "receipt_id": "vrcpt_wfcli00001",
                "task_id": assign_id,
                "workspace_path": str(tmp_path),
                "command_argv": ["python3", "-m", "pytest", "-q"],
                "returncode": 0,
                "signal_num": None,
                "timed_out": False,
                "collected_tests": 1,
                "passed_tests": 1,
                "failed_tests": 0,
                "error_tests": 0,
                "required_new_tests": [],
                "protected_tests_before": {},
                "protected_tests_after": {},
                "protected_test_tampered": False,
                "source_diff_sha256": sha256_text("cli_diff"),
                "sandbox_mode": "direct_host_subprocess",
                "outcome_class": "passed",
                "stdout_sha256": sha256_text("ok"),
                "stderr_sha256": sha256_text(""),
                "verifier_version": "horus-verifier/1.0",
                "created_at": utc_now_iso(),
                "receipt_sha256": sha256_text("vrcpt_wfcli00001"),
            },
        )
    finally:
        conn_v.close()
    assert horus_cli_main(["workforce", "evaluate", "--assignment", assign_id, "--score", "1.0", "--passed", "true", "--feedback", "Great work", "--verification-receipt-id", cli_vrid, "--db", str(db_path), "--json"]) == 0
    eval_id = json.loads(capsys.readouterr().out)["eval_id"]

    # 10. improve & status
    assert horus_cli_main(["workforce", "improve", "--agent", agent_id, "--eval", eval_id, "--db", str(db_path), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["lifecycle_stage"] == "improved"

    assert horus_cli_main(["workforce", "status", "--agent", agent_id, "--db", str(db_path), "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["agent"]["lifecycle_stage"] == "improved"
    assert len(st["evaluations"]) == 1
