# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Adversarial regression tests closing the 8 Phase 2 epistemic integrity gaps."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.config import retrieve_pre_work_context
from horus.datasets import export_dataset
from horus.db import connect, init_db, record_inference_receipt, sha256_text, utc_now_iso
from horus.inference.base import InferenceRequest
from horus.inference.ollama import OllamaInferenceProvider
from horus.inference.router import InferenceRouter
from horus.memory import add_memory, record_experience, register_memory_pre_work_retriever, search_memory
from horus.thoth.audit import audit_and_remediate_credentials
from horus.thoth.catalog import PYTHON_FOUNDATIONS_COURSE_SLUG, PYTHON_FOUNDATIONS_EXAM_SLUG, seed_python_foundations
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    grade_exam,
    issue_course_qualifications,
)
from horus.workforce.permissions import grant_permission
from horus.workforce.service import (
    assess_agent,
    assign_agent,
    create_position,
    evaluate_assignment,
    examine_agent,
    hire_agent,
    improve_agent,
    qualify_agent,
    recruit_agent,
)

from authorship_helpers import DEFAULT_TEST_DIGEST, live_receipts_for, record_test_live_receipt


def _sols() -> dict[str, str]:
    return {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}


def test_1_mock_and_2_silent_impersonator_blocked_from_credentials(
    tmp_path: Path, mock_ollama_factory
) -> None:
    db_path = init_db(tmp_path / "ep_mock_imp.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = _sols()

        # 1. MockOllamaServer (X-Horus-Mock-Server) -> fixture_driven, never live_inference.
        with mock_ollama_factory(generate_text=sols["lab-two-fer"]) as srv_mock:
            router = InferenceRouter(
                conn, ollama_provider=OllamaInferenceProvider(base_url=srv_mock.base_url)
            )
            resp = router.infer(InferenceRequest(prompt="two_fer"), provider="ollama")
            assert resp.capability_class == "fixture_driven"
            assert resp.is_fixture is True
            assert resp.metadata["runtime_attestation"]["mock_header_detected"] is True

        # 2. Silent endpoint impersonator (no mock header, non-11434 port) -> unverified, blocked.
        with mock_ollama_factory(
            generate_text=sols["lab-two-fer"], send_mock_header=False, version=None, digest=None
        ) as srv_imp:
            imp_router = InferenceRouter(
                conn, ollama_provider=OllamaInferenceProvider(base_url=srv_imp.base_url)
            )
            imp_resp = imp_router.infer(InferenceRequest(prompt="two_fer"), provider="ollama")
            assert imp_resp.capability_class == "unverified"
            assert imp_resp.is_fixture is False
            assert imp_resp.metadata["runtime_attestation"]["attested"] is False

            # Even if submitted as per-lab receipts, unattested endpoint cannot earn credentials.
            attempt = grade_exam(
                conn,
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                subject_id="imp_subj",
                code_by_lab=sols,
                source_receipt_ids_by_lab={lab: imp_resp.receipt_id for lab in sols},
            )
            assert attempt.capability_class == "unverified"
            with pytest.raises(FixtureCredentialBlockedError):
                issue_course_qualifications(conn, subject_id="imp_subj", exam_attempt_id=attempt.id)
    finally:
        conn.close()


def test_3_receipt_replay_and_cross_exam_reuse_blocked(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "ep_replay.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = _sols()
        receipts = live_receipts_for(conn, sols, subject_id="agent_one")

        first = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="agent_one",
            code_by_lab=sols,
            source_receipt_ids_by_lab=receipts,
        )
        assert first.capability_class == "live_inference"
        bound_count = conn.execute(
            "SELECT COUNT(*) FROM thoth_exam_receipt_bindings WHERE exam_attempt_id = ?",
            (first.id,),
        ).fetchone()[0]
        assert bound_count == len(sols)

        # Replaying those exact receipt IDs on a second exam attempt MUST fail closed!
        replay = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="agent_one",
            code_by_lab=sols,
            source_receipt_ids_by_lab=receipts,
        )
        assert replay.capability_class == "unverified"
        report = json.loads(replay.grading_report_json)
        assert any("receipt_replay_detected" in r for r in report["authorship_failure_reasons"])

        # Reusing a single receipt across multiple labs in the same exam is also blocked.
        one_rid = record_test_live_receipt(conn, sols["lab-two-fer"], lab_slug="lab-two-fer")
        dup = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="agent_two",
            code_by_lab=sols,
            source_receipt_ids_by_lab={lab: one_rid for lab in sols},
        )
        assert dup.capability_class == "unverified"
    finally:
        conn.close()


def test_4_agent_subject_and_model_identity_mismatch_blocked(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "ep_identity.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = _sols()
        agent = recruit_agent(
            conn, name="qwen-worker", role_specialization="dev", base_model="qwen3-8b-16k:latest"
        )

        # Model mismatch: receipt generated by gemma3:1b for an agent whose base_model is qwen3-8b-16k:latest.
        wrong_model_receipts = live_receipts_for(
            conn, sols, model="gemma3:1b", subject_id=agent.agent_id
        )
        att_bad_model = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=wrong_model_receipts,
        )
        assert att_bad_model.capability_class == "unverified"
        assert any(
            "model_identity_mismatch" in r
            for r in json.loads(att_bad_model.grading_report_json)["authorship_failure_reasons"]
        )

        # Subject mismatch: receipt stamped for someone else cannot be claimed by this agent.
        wrong_subj_receipts = live_receipts_for(
            conn, sols, model="qwen3-8b-16k:latest", subject_id="other_agent"
        )
        att_bad_subj = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=wrong_subj_receipts,
        )
        assert att_bad_subj.capability_class == "unverified"
        assert any(
            "subject_identity_mismatch" in r
            for r in json.loads(att_bad_subj.grading_report_json)["authorship_failure_reasons"]
        )

        # Tag normalization (:latest optional) succeeds when identity & model genuinely match.
        matching_receipts = live_receipts_for(
            conn, sols, model="qwen3-8b-16k", subject_id=agent.agent_id
        )
        att_ok = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=matching_receipts,
        )
        assert att_ok.capability_class == "live_inference"
    finally:
        conn.close()


def test_5_submission_digest_mismatch_and_receipt_content_immutability(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "ep_digest.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = _sols()
        receipts = live_receipts_for(conn, sols)

        # Wrong expected_digests_by_lab -> downgraded to unverified.
        att_bad_dig = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="dig_subj",
            code_by_lab=sols,
            source_receipt_ids_by_lab=receipts,
            expected_digests_by_lab={"lab-two-fer": "0" * 64},
        )
        assert att_bad_dig.capability_class == "unverified"
        assert any(
            "expected_submission_digest_mismatch" in r
            for r in json.loads(att_bad_dig.grading_report_json)["authorship_failure_reasons"]
        )

        # Attempting to tamper with inference_receipts.response_text is blocked by SQLite trigger.
        one_rid = next(iter(receipts.values()))
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute(
                "UPDATE inference_receipts SET response_text = 'tampered' WHERE receipt_id = ?",
                (one_rid,),
            )
        conn.rollback()
    finally:
        conn.close()


def test_6_historical_invalid_credentials_detected_blocked_and_remediated(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "ep_legacy_audit.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        agent = recruit_agent(conn, name="legacy-agent", role_specialization="dev", base_model="gemma3:1b")
        ts = utc_now_iso()
        skill_id = str(
            conn.execute(
                "SELECT id FROM thoth_skills WHERE slug = ?",
                (PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,),
            ).fetchone()["id"]
        )
        course_id = str(
            conn.execute(
                "SELECT id FROM thoth_courses WHERE slug = ?",
                (PYTHON_FOUNDATIONS_COURSE_SLUG,),
            ).fetchone()["id"]
        )
        exam_id = str(
            conn.execute(
                "SELECT id FROM thoth_examinations WHERE slug = ?",
                (PYTHON_FOUNDATIONS_EXAM_SLUG,),
            ).fetchone()["id"]
        )

        # Simulate a legacy pre-remediation receipt WITHOUT runtime_attestation.
        unattested_rid = record_inference_receipt(
            conn,
            provider="ollama",
            model="gemma3:1b",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"prompt": "legacy unattested"},
            response_text="legacy",
            latency_ms=1,
            metadata={},
        )
        # Legacy databases hold such rows from before the attestation triggers existed.
        conn.execute("DROP TRIGGER trg_exam_attempt_live_attestation_insert")
        conn.execute(
            "INSERT INTO thoth_exam_attempts VALUES ('att_leg', ?, ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
            (exam_id, agent.agent_id, unattested_rid, ts),
        )
        conn.execute(
            "INSERT INTO thoth_qualifications VALUES ('q_leg', ?, ?, 'att_leg', 'verified_credential', 'live_inference', 0, 1.0, ?)",
            (agent.agent_id, skill_id, ts),
        )
        conn.execute(
            "INSERT INTO thoth_degrees VALUES ('d_leg', ?, ?, 'att_leg', '[\"q_leg\"]', 'Legacy Degree', 'verified_credential', 'live_inference', 0, ?)",
            (agent.agent_id, course_id, ts),
        )
        conn.execute(
            "INSERT INTO workforce_competencies VALUES ('c_leg', ?, ?, 1.0, 'q_leg', 'verified_credential', 'live_inference', 0, ?)",
            (agent.agent_id, PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug, ts),
        )
        pos = create_position(
            conn,
            title="Prod Engineer",
            required_skills=[{"skill": PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        # Pre-existing legacy production hire referencing that invalid competency.
        conn.execute(
            "INSERT INTO workforce_hires VALUES ('h_leg', ?, ?, 'production_qualified', '[\"c_leg\"]', ?, 'active')",
            (agent.agent_id, pos.position_id, ts),
        )
        conn.commit()
        init_db(db_path)  # upgrade path reinstalls the attestation trigger over the legacy rows

        # 1. Runtime gates block new hires and block assigning the legacy invalid hire.
        with pytest.raises(FixtureCredentialBlockedError):
            hire_agent(conn, agent.agent_id, pos.position_id)
        grant_permission(conn, agent.agent_id, "h_leg", "execute_assignment")
        with pytest.raises(FixtureCredentialBlockedError):
            assign_agent(conn, "h_leg", "proj", "run work")

        # 2. Audit detects all 4 invalid items; --remediate downgrades & revokes them.
        report_ro = audit_and_remediate_credentials(conn, apply=False)
        assert report_ro["invalid_count"] == 4

        report_fix = audit_and_remediate_credentials(conn, apply=True)
        assert report_fix["remediated"] == {
            "hires_revoked": 1,
            "competencies_downgraded": 1,
            "degrees_downgraded": 1,
            "qualifications_downgraded": 1,
        }
        assert audit_and_remediate_credentials(conn, apply=False)["invalid_count"] == 0
    finally:
        conn.close()

    # CLI exit codes: 1 when un-remediated? No, now remediated -> 0; doctor reports 0.
    assert horus_cli_main(["thoth", "audit-credentials", "--db", str(db_path), "--json"]) == 0


def test_7_fixture_experience_excluded_from_default_retrieval_and_professional_memory(
    tmp_path: Path,
) -> None:
    db_path = init_db(tmp_path / "ep_fix_mem.db")
    conn = connect(db_path)
    try:
        register_memory_pre_work_retriever()
        # Fixture experience cannot be promoted to 'professional_experience'.
        with pytest.raises(FixtureCredentialBlockedError):
            record_experience(
                conn,
                agent_id="fix-ag",
                task_type="utc_parse",
                context_summary="Fix Z suffix",
                action_summary="fixture",
                outcome="passed",
                score=1.0,
                capability_class="fixture_driven",
                lesson_learned="Fixture lesson must not be promoted to professional_experience.",
                promote_to_memory=True,
                memory_category="professional_experience",
            )

        # Fixture memory in successful_solutions is flagged is_fixture=1 & excluded from default retrieval.
        fix_mem = add_memory(
            conn,
            category="successful_solutions",
            title="Fixture Z-timestamp trick",
            content="Unique token ep_fixture_only_token_991 for fixture retrieval check.",
            capability_class="fixture_driven",
            is_fixture=True,
        )
        assert fix_mem.is_fixture is True
        verified_mem = add_memory(
            conn,
            category="successful_solutions",
            title="Verified Z-timestamp solution",
            content="Unique token ep_verified_only_token_992 from attested run.",
            capability_class="live_inference",
            is_fixture=False,
        )

        assert search_memory(conn, "ep_fixture_only_token_991") == []
        assert retrieve_pre_work_context(conn, "ep_fixture_only_token_991") == []
        assert [h.id for h in search_memory(conn, "ep_fixture_only_token_991", include_fixtures=True)] == [
            fix_mem.id
        ]
        assert [h.id for h in search_memory(conn, "ep_verified_only_token_992")] == [verified_mem.id]

        ctx_path = tmp_path / "ctx_default.jsonl"
        ctx_sum = export_dataset(conn, ctx_path, mode="contextual", include_fixtures=False)
        assert ctx_sum["excluded_count"] == 1
        assert "ep_fixture_only_token_991" not in ctx_path.read_text(encoding="utf-8")
    finally:
        conn.close()


def test_8_operator_asserted_scores_and_unattested_evals_excluded_from_sft_rl(
    tmp_path: Path,
) -> None:
    db_path = init_db(tmp_path / "ep_sft_guard.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = _sols()
        agent = recruit_agent(conn, name="sft-guard-ag", role_specialization="dev", base_model="gemma3:1b")
        assess = assess_agent(conn, agent.agent_id, score=0.97, passed=True)
        assert assess.capability_class == "unverified"

        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, sols, subject_id=agent.agent_id),
        )
        comps = qualify_agent(conn, agent.agent_id, attempt.id)
        pos = create_position(
            conn,
            title="SFT Guard Dev",
            required_skills=[{"skill": comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
        asn = assign_agent(conn, hire.hire_id, "proj-sft", "Run task")

        # Operator-asserted evaluation (no artifact_digest, no verification_receipt_id)
        evaluate_assignment(
            conn,
            asn.assignment_id,
            passed=True,
            score=0.91,
            capability_class="deterministic_verification",
            feedback="Operator asserted evaluation feedback XYZ_SECRET_MARKER",
            require_verifier_receipt=False,
        )

        out = tmp_path / "sft.jsonl"
        export_dataset(conn, out, mode="sft_rl")
        text = out.read_text(encoding="utf-8")
        assert "XYZ_SECRET_MARKER" not in text
        assert "operator-asserted" not in text
    finally:
        conn.close()
