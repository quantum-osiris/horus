# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests: credentials require model-authored work, not deterministic grading alone.

Deterministic grading of operator-supplied or reference-solution code is recorded honestly
(scored, receipt-backed), but such submissions resolve to ``unverified`` / ``fixture_driven``
authorship and can never earn ``verified_credential`` qualifications/degrees/competencies or
``production_qualified`` hires. Live receipts used below are TEST-CONSTRUCTED (see
``authorship_helpers``); no model, network, or GPU is involved.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from horus.datasets import export_dataset
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.thoth.catalog import (
    PYTHON_FOUNDATIONS_COURSE_SLUG,
    PYTHON_FOUNDATIONS_EXAM_SLUG,
    seed_python_foundations,
)
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    grade_exam,
    issue_course_qualifications,
    issue_qualification,
    run_lab,
)
from horus.workforce.service import (
    assess_agent,
    create_position,
    educate_agent,
    examine_agent,
    hire_agent,
    qualify_agent,
    recruit_agent,
)

from authorship_helpers import live_receipts_for, record_test_live_receipt

NEW_TRIGGERS = (
    "trg_exam_attempt_live_authorship_insert",
    "trg_exam_attempt_live_authorship_update",
    "trg_qual_require_live_attempt_insert",
    "trg_qual_require_live_attempt_update",
    "trg_degree_require_live_attempt_insert",
    "trg_degree_require_live_attempt_update",
    "trg_comp_require_live_capability_insert",
    "trg_comp_require_live_capability_update",
)


def _reference_solutions() -> dict[str, str]:
    return {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}


def _seeded_conn(tmp_path: Path, name: str) -> sqlite3.Connection:
    conn = connect(init_db(tmp_path / name))
    seed_python_foundations(conn, compile_bundles=False)
    return conn


def _receipt_row(conn: sqlite3.Connection, receipt_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT provider, capability_class, is_fixture FROM inference_receipts WHERE receipt_id = ?",
        (receipt_id,),
    ).fetchone()
    assert row is not None
    return row


def test_reference_or_operator_submission_is_scored_but_never_credentialed(tmp_path: Path) -> None:
    conn = _seeded_conn(tmp_path, "operator_submission.db")
    try:
        sols = _reference_solutions()

        # Positive: graded honestly with a deterministic grading receipt and full score.
        attempt = grade_exam(conn, PYTHON_FOUNDATIONS_EXAM_SLUG, subject_id="operator", code_by_lab=sols)
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "unverified"
        assert attempt.is_fixture is False
        grading_receipt = _receipt_row(conn, attempt.receipt_id)
        assert grading_receipt["provider"] == "deterministic"
        assert grading_receipt["capability_class"] == "deterministic_verification"

        # Same for a --submission-dir style directory of operator files.
        sub_dir = tmp_path / "subs"
        sub_dir.mkdir()
        for ex in PYTHON_FOUNDATIONS_EXERCISES:
            (sub_dir / f"{ex.module_name}.py").write_text(ex.reference_solution, encoding="utf-8")
        dir_attempt = grade_exam(
            conn, PYTHON_FOUNDATIONS_EXAM_SLUG, subject_id="operator", submission_dir=sub_dir
        )
        assert dir_attempt.passed is True
        assert dir_attempt.capability_class == "unverified"

        # Operator --code-file lab runs are unverified; flagged ones are fixture_driven.
        lab_run = run_lab(conn, "lab-two-fer", subject_id="operator", code=sols["lab-two-fer"])
        assert lab_run.passed is True
        assert lab_run.capability_class == "unverified"
        fix_run = run_lab(
            conn, "lab-two-fer", subject_id="operator", code=sols["lab-two-fer"], submission_is_fixture=True
        )
        assert fix_run.capability_class == "fixture_driven"
        assert fix_run.is_fixture is True

        # Negative: default qualify/award calls are blocked.
        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id="operator",
                skill_slug=PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,
                exam_attempt_id=attempt.id,
            )
        with pytest.raises(FixtureCredentialBlockedError):
            award_degree(
                conn,
                subject_id="operator",
                course_slug=PYTHON_FOUNDATIONS_COURSE_SLUG,
                exam_attempt_id=attempt.id,
            )

        # Explicit opt-in yields only the non-credentialed tier.
        quals = issue_course_qualifications(
            conn, subject_id="operator", exam_attempt_id=attempt.id, allow_non_credentialed_fixture=True
        )
        assert quals and all(q.credential_tier == "non_credentialed_fixture" for q in quals)
        degree = award_degree(
            conn,
            subject_id="operator",
            course_slug=PYTHON_FOUNDATIONS_COURSE_SLUG,
            exam_attempt_id=attempt.id,
            allow_non_credentialed_fixture=True,
        )
        assert degree.credential_tier == "non_credentialed_fixture"

        # Workforce path: reference-solution education and operator exam cannot qualify.
        agent = recruit_agent(conn, name="ref-agent", role_specialization="dev", base_model="gemma3:1b")
        edu = educate_agent(conn, agent.agent_id, PYTHON_FOUNDATIONS_COURSE_SLUG, use_reference_solutions=True,
                            bundle_root=tmp_path / "bundles")
        assert all(r["capability_class"] == "fixture_driven" for r in edu["labs_run"])
        wf_attempt = examine_agent(conn, agent.agent_id, PYTHON_FOUNDATIONS_EXAM_SLUG, code_by_lab=sols)
        assert wf_attempt.capability_class == "unverified"
        with pytest.raises(FixtureCredentialBlockedError):
            qualify_agent(conn, agent.agent_id, wf_attempt.id)

        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_deterministic_grading_receipt_cannot_launder_authorship(tmp_path: Path) -> None:
    conn = _seeded_conn(tmp_path, "launder_receipt.db")
    try:
        sols = _reference_solutions()
        first = grade_exam(conn, PYTHON_FOUNDATIONS_EXAM_SLUG, subject_id="launderer", code_by_lab=sols)
        grader_rid = first.receipt_id
        assert _receipt_row(conn, grader_rid)["capability_class"] == "deterministic_verification"

        # Re-submitting the prior grader receipt as the "authorship" receipt, even while
        # claiming live_inference, still resolves to unverified.
        for claim in (None, "live_inference", "deterministic_verification"):
            laundered = grade_exam(
                conn,
                PYTHON_FOUNDATIONS_EXAM_SLUG,
                subject_id="launderer",
                code_by_lab=sols,
                source_receipt_id=grader_rid,
                source_capability_class=claim,
            )
            assert laundered.capability_class == "unverified"
            with pytest.raises(FixtureCredentialBlockedError):
                issue_course_qualifications(conn, subject_id="launderer", exam_attempt_id=laundered.id)

        # A deterministic receipt mapped per lab is equally rejected.
        per_lab = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launderer",
            code_by_lab=sols,
            source_receipt_ids_by_lab={lab: grader_rid for lab in sols},
        )
        assert per_lab.capability_class == "unverified"

        # An operator lab-run receipt (response_text == the code) is not an authorship receipt.
        lab_run = run_lab(conn, "lab-two-fer", subject_id="launderer", code=sols["lab-two-fer"])
        lab_launder = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launderer",
            code_by_lab=sols,
            source_receipt_ids_by_lab={**live_receipts_for(conn, sols), "lab-two-fer": lab_run.receipt_id},
        )
        assert lab_launder.capability_class == "unverified"

        # An unrelated live receipt (model output != graded code) cannot vouch for operator code.
        unrelated = record_test_live_receipt(conn, "Two-fer returns a greeting.", lab_slug="assess-baseline")
        unrelated_attempt = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launderer",
            code_by_lab=sols,
            source_receipt_id=unrelated,
        )
        assert unrelated_attempt.capability_class == "unverified"

        # A single live receipt cannot vouch for every lab of a multi-lab exam.
        one_lab = record_test_live_receipt(conn, sols["lab-two-fer"], lab_slug="lab-two-fer")
        single = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launderer",
            code_by_lab=sols,
            source_receipt_id=one_lab,
        )
        assert single.capability_class == "unverified"

        # Fixture taint on any bound receipt still wins.
        fix_rid = record_inference_receipt(
            conn,
            provider="fixture",
            model="fixture-echo-v1",
            capability_class="fixture_driven",
            is_fixture=True,
            request_payload={"prompt": "fixture"},
            response_text=sols["lab-leap"],
            latency_ms=1,
        )
        tainted = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launderer",
            code_by_lab=sols,
            source_receipt_ids_by_lab={**live_receipts_for(conn, sols), "lab-leap": fix_rid},
        )
        assert tainted.capability_class == "fixture_driven"
        assert tainted.is_fixture is True

        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_live_authored_submission_earns_credential_and_production_hire(tmp_path: Path) -> None:
    conn = _seeded_conn(tmp_path, "live_authored.db")
    try:
        sols = _reference_solutions()
        agent = recruit_agent(conn, name="live-agent", role_specialization="dev", base_model="gemma3:1b")
        # Each lab's code is bound to a TEST-CONSTRUCTED live_inference receipt (provider=ollama).
        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, sols),
        )
        assert attempt.passed is True
        assert attempt.capability_class == "live_inference"
        assert attempt.is_fixture is False
        authorship = _receipt_row(conn, attempt.receipt_id)
        assert authorship["provider"] == "ollama"
        assert authorship["capability_class"] == "live_inference"

        comps = qualify_agent(conn, agent.agent_id, attempt.id)
        assert len(comps) == 8
        assert all(c.credential_tier == "verified_credential" for c in comps)
        assert all(c.capability_class == "live_inference" for c in comps)

        degree = award_degree(
            conn,
            subject_id=agent.agent_id,
            course_slug=PYTHON_FOUNDATIONS_COURSE_SLUG,
            exam_attempt_id=attempt.id,
        )
        assert degree.credential_tier == "verified_credential"

        pos = create_position(
            conn,
            title="Production Python Engineer",
            required_skills=[{"skill": comps[0].skill_slug, "min_proficiency": 0.9}],
            allow_fixture_hire=False,
        )
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        assert hire.hire_tier == "production_qualified"
    finally:
        conn.close()


def test_triggers_reject_verified_credential_on_non_live_attempt(tmp_path: Path) -> None:
    conn = _seeded_conn(tmp_path, "trigger_non_live.db")
    try:
        sols = _reference_solutions()
        ts = utc_now_iso()
        skill_id = str(
            conn.execute(
                "SELECT id FROM thoth_skills WHERE slug = ?",
                (PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,),
            ).fetchone()["id"]
        )
        course_id = str(
            conn.execute(
                "SELECT id FROM thoth_courses WHERE slug = ?", (PYTHON_FOUNDATIONS_COURSE_SLUG,)
            ).fetchone()["id"]
        )
        operator_attempt = grade_exam(conn, PYTHON_FOUNDATIONS_EXAM_SLUG, subject_id="subj", code_by_lab=sols)
        assert operator_attempt.passed is True

        # Legacy-style passed deterministic_verification attempt (pre-fix semantics).
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_legacy_det', ?, 'subj', 1.0, 1, 'deterministic_verification', 0, ?, '{}', ?)
            """,
            (operator_attempt.exam_id, operator_attempt.receipt_id, ts),
        )
        conn.commit()

        for attempt_id in (operator_attempt.id, "att_legacy_det"):
            for claimed_cap in ("deterministic_verification", "live_inference"):
                with pytest.raises(sqlite3.IntegrityError):
                    conn.execute(
                        """
                        INSERT INTO thoth_qualifications VALUES
                        ('q_forged', 'subj', ?, ?, 'verified_credential', ?, 0, 1.0, ?)
                        """,
                        (skill_id, attempt_id, claimed_cap, ts),
                    )
                conn.rollback()

        # Forging the attempt itself as live_inference on a grader receipt is rejected too.
        with pytest.raises(sqlite3.IntegrityError, match="authorship receipt"):
            conn.execute(
                "UPDATE thoth_exam_attempts SET capability_class = 'live_inference' WHERE id = ?",
                (operator_attempt.id,),
            )
        conn.rollback()

        # Non-credentialed qualification on the same attempt is allowed, but cannot be upgraded.
        conn.execute(
            """
            INSERT INTO thoth_qualifications VALUES
            ('q_noncred', 'subj', ?, ?, 'non_credentialed_fixture', 'unverified', 0, 1.0, ?)
            """,
            (skill_id, operator_attempt.id, ts),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE thoth_qualifications
                SET credential_tier = 'verified_credential', capability_class = 'live_inference'
                WHERE id = 'q_noncred'
                """
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_degrees VALUES
                ('d_forged', 'subj', ?, ?, '["q_noncred"]', 'Forged', 'verified_credential', 'live_inference', 0, ?)
                """,
                (course_id, operator_attempt.id, ts),
            )
        conn.rollback()
        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_init_db_idempotent_and_installs_authorship_triggers_on_existing_db(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    init_db(db_path)
    init_db(db_path)  # idempotent re-run
    conn = connect(db_path)
    try:
        # Simulate a database created before the authorship gates existed.
        for name in NEW_TRIGGERS:
            conn.execute(f"DROP TRIGGER IF EXISTS {name}")
        conn.commit()
    finally:
        conn.close()

    init_db(db_path)
    conn = connect(db_path)
    try:
        present = {
            str(r["name"])
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
        }
        assert set(NEW_TRIGGERS) <= present
        # Pre-existing fixture/unverified trigger checks are retained.
        assert {"trg_qual_block_fixture_insert", "trg_degree_block_fixture_insert"} <= present
    finally:
        conn.close()


def test_operator_asserted_assessment_is_unverified_and_excluded_from_sft_rl(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "operator_assessment.db"))
    try:
        agent = recruit_agent(conn, name="asserted", role_specialization="dev", base_model="gemma3:1b")
        assessment = assess_agent(conn, agent.agent_id, score=0.94, passed=True)
        # The score is asserted by the operator, not computed: never deterministic_verification.
        assert assessment.passed is True
        assert assessment.score == pytest.approx(0.94)
        assert assessment.capability_class == "unverified"
        assert assessment.is_fixture is False
        receipt = conn.execute(
            "SELECT provider, model, capability_class, is_fixture FROM inference_receipts WHERE receipt_id = ?",
            (assessment.receipt_id,),
        ).fetchone()
        assert receipt["provider"] == "deterministic"
        assert receipt["model"] == "operator-asserted"
        assert receipt["capability_class"] == "unverified"
        assert receipt["is_fixture"] == 0

        def exported_receipt_ids(path: Path) -> set[str]:
            return {
                str(json.loads(line)["provenance"].get("receipt_id"))
                for line in path.read_text(encoding="utf-8").splitlines()
                if line.strip()
            }

        default_out = tmp_path / "sft_default.jsonl"
        summary = export_dataset(conn, default_out, mode="sft_rl")
        assert assessment.receipt_id not in exported_receipt_ids(default_out)
        assert summary["exported_count"] == 0
        assert summary["excluded_count"] >= 1

        # Only an explicit include_fixtures export carries it, tagged unverified with zero reward.
        inc_out = tmp_path / "sft_inc.jsonl"
        export_dataset(conn, inc_out, mode="sft_rl", include_fixtures=True)
        rows = [json.loads(line) for line in inc_out.read_text(encoding="utf-8").splitlines() if line.strip()]
        asserted = [r for r in rows if r["provenance"].get("receipt_id") == assessment.receipt_id]
        assert len(asserted) == 1
        assert asserted[0]["capability_class"] == "unverified"
        assert asserted[0]["verifier_reward"] == 0.0
    finally:
        conn.close()
