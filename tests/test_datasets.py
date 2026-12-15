# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for HORUS M5 dataset export distinguishing contextual vs SFT/RL parameter adaptation."""

from __future__ import annotations

import json
from pathlib import Path

from horus.cli import main as horus_cli_main
from horus.datasets import export_dataset
from horus.db import connect, init_db, record_inference_receipt, record_verification_receipt, sha256_text, utc_now_iso
from horus.inference.base import InferenceRequest
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.router import InferenceRouter
from horus.memory import add_memory, record_experience
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG, seed_python_foundations
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.service import run_lab
from horus.workforce.permissions import grant_permission
from horus.workforce.service import (
    assign_agent,
    create_position,
    evaluate_assignment,
    examine_agent,
    hire_agent,
    qualify_agent,
    recruit_agent,
)

from authorship_helpers import live_receipts_for, record_test_live_receipt


def _seed_mixed_provenance_db(db_path: Path) -> None:
    conn = connect(init_db(db_path))
    try:
        seed_python_foundations(conn, compile_bundles=False)
        add_memory(
            conn,
            category="repository_architecture",
            title="HORUS Dataset Provenance Rule",
            content="Exclude fixture_driven and unverified rollouts from SFT/RL training prep by default.",
            tags=["datasets", "provenance"],
        )

        # Operator lab run (unverified authorship) + model-authored exam backed by
        # TEST-CONSTRUCTED live_inference receipts + workforce evaluation.
        sols = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        agent = recruit_agent(conn, name="ds-prod-agent", role_specialization="dev", base_model="gemma3:1b")
        run_lab(conn, "lab-two-fer", subject_id=agent.agent_id, code=sols["lab-two-fer"])
        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, sols),
        )
        comps = qualify_agent(conn, agent.agent_id, attempt.id)
        pos = create_position(
            conn,
            title="Dataset Engineer",
            required_skills=[{"skill": comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        hire = hire_agent(conn, agent.agent_id, pos.position_id)
        grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
        asn = assign_agent(conn, hire.hire_id, "ds-proj", "Verify two_fer")
        patch_digest = sha256_text("verified_two_fer_patch")
        vrid = record_verification_receipt(
            conn,
            {
                "receipt_id": "vrcpt_dsverify0001",
                "task_id": asn.assignment_id,
                "workspace_path": "/tmp/ds_verify",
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
                "source_diff_sha256": patch_digest,
                "sandbox_mode": "direct_host_subprocess",
                "outcome_class": "passed",
                "stdout_sha256": sha256_text("ok"),
                "stderr_sha256": sha256_text(""),
                "verifier_version": "horus-verifier/1.0",
                "created_at": utc_now_iso(),
                "receipt_sha256": sha256_text("vrcpt_dsverify0001"),
            },
        )
        evaluate_assignment(
            conn,
            asn.assignment_id,
            passed=True,
            score=0.95,
            capability_class="deterministic_verification",
            feedback="Clean verified implementation",
            artifact_digest=patch_digest,
            verification_receipt_id=vrid,
            require_verifier_receipt=True,
        )
        # Operator-asserted evaluation (bare artifact_digest or no receipt) MUST be excluded from sft_rl (EQD-D03).
        asn_op = assign_agent(conn, hire.hire_id, "ds-proj-op", "Operator asserted check")
        evaluate_assignment(
            conn,
            asn_op.assignment_id,
            passed=True,
            score=0.88,
            capability_class="deterministic_verification",
            feedback="Operator asserted score without verification receipt",
            artifact_digest=sha256_text("unverified_digest_only"),
            require_verifier_receipt=False,
        )
        record_experience(
            conn,
            agent_id=agent.agent_id,
            task_type="two_fer",
            context_summary="Default greeting helper",
            action_summary="Used default parameter name='you'",
            outcome="passed",
            score=1.0,
            capability_class="deterministic_verification",
            lesson_learned="Use default parameter rather than None branching when possible.",
        )

        # Add attested TEST-CONSTRUCTED live_inference receipt (eligible for SFT/RL).
        record_test_live_receipt(
            conn,
            "two_fer returns 'One for <name>, one for me.' defaulting to 'you'.",
            lab_slug="standalone-explain",
        )

        # Add fixture_driven receipt + lab run + experience + unverified receipt (MUST be excluded by default in sft_rl).
        router = InferenceRouter(
            conn,
            fixture_provider=FixtureInferenceProvider(
                responses={"lab-two-fer": sols["lab-two-fer"]}
            ),
        )
        run_lab(
            conn,
            "lab-two-fer",
            subject_id="fixture-agent",
            provider="fixture",
            inference_router=router,
        )
        router.infer(InferenceRequest(prompt="Fixture standalone prompt"), provider="fixture")
        record_experience(
            conn,
            agent_id="fixture-agent",
            task_type="fixture_probe",
            context_summary="Fixture response",
            action_summary="Echoed fixture",
            outcome="passed",
            score=1.0,
            capability_class="fixture_driven",
            lesson_learned="Fixture lesson must never enter default SFT/RL.",
        )
        record_inference_receipt(
            conn,
            provider="litert_lm",
            model="litert-unverified",
            capability_class="unverified",
            is_fixture=False,
            request_payload={"prompt": "Unverified prompt"},
            response_text="Unverified draft output",
            latency_ms=5,
        )
    finally:
        conn.close()


def test_contextual_vs_sft_rl_export_and_fixture_exclusion(tmp_path: Path) -> None:
    db_path = tmp_path / "datasets.db"
    _seed_mixed_provenance_db(db_path)

    ctx_path = tmp_path / "out" / "contextual.jsonl"
    sft_default_path = tmp_path / "out" / "sft_rl_default.jsonl"
    sft_with_fixtures_path = tmp_path / "out" / "sft_rl_with_fixtures.jsonl"

    conn = connect(db_path)
    try:
        ctx_summary = export_dataset(conn, ctx_path, mode="contextual")
        assert ctx_summary["mode"] == "contextual"
        assert ctx_summary["learning_paradigm"] == "contextual_learning"
        assert ctx_summary["weights_downloaded"] is False
        assert ctx_summary["training_executed"] is False
        assert ctx_summary["exported_count"] >= 3
        ctx_rows = [
            json.loads(line)
            for line in ctx_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert all(r["learning_mode"] == "contextual" for r in ctx_rows)
        assert any(r["record_type"] == "contextual_memory" for r in ctx_rows)
        assert any(r["record_type"] == "contextual_experience" for r in ctx_rows)
        assert any(r["record_type"] == "contextual_professional_experience" for r in ctx_rows)
        assert all(not r["is_fixture"] for r in ctx_rows)

        # Default sft_rl MUST exclude fixture_driven & unverified rows.
        sft_summary = export_dataset(conn, sft_default_path, mode="sft_rl")
        assert sft_summary["mode"] == "sft_rl"
        assert sft_summary["learning_paradigm"] == "parameter_adaptation"
        assert sft_summary["include_fixtures"] is False
        assert sft_summary["weights_downloaded"] is False
        assert sft_summary["training_executed"] is False
        assert sft_summary["excluded_count"] >= 4
        assert sft_summary["exported_count"] >= 4

        sft_rows = [
            json.loads(line)
            for line in sft_default_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert len(sft_rows) == sft_summary["exported_count"]
        for row in sft_rows:
            assert row["is_fixture"] is False
            assert row["capability_class"] in ("deterministic_verification", "live_inference")
            assert "Operator asserted score" not in json.dumps(row)
            assert 0.0 <= row["verifier_reward"] <= 1.0
            assert len(row["messages"]) >= 2
            assert row["provenance"]["learning_mode"] == "parameter_adaptation"

        # Explicit include_fixtures=True exports fixture_driven and unverified rows cleanly tagged.
        sft_all_summary = export_dataset(
            conn, sft_with_fixtures_path, mode="sft_rl", include_fixtures=True
        )
        assert sft_all_summary["include_fixtures"] is True
        assert sft_all_summary["excluded_count"] == 0
        assert sft_all_summary["exported_count"] == (
            sft_summary["exported_count"] + sft_summary["excluded_count"]
        )
        all_rows = [
            json.loads(line)
            for line in sft_with_fixtures_path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        assert any(r["capability_class"] == "fixture_driven" and r["is_fixture"] is True for r in all_rows)
        assert any(r["capability_class"] == "unverified" and r["is_fixture"] is False for r in all_rows)
    finally:
        conn.close()


def test_dataset_cli_export(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "datasets_cli.db"
    _seed_mixed_provenance_db(db_path)

    out_sft = tmp_path / "cli_sft.jsonl"
    assert (
        horus_cli_main(
            [
                "dataset",
                "export",
                "--out",
                str(out_sft),
                "--mode",
                "sft_rl",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "sft_rl"
    assert summary["include_fixtures"] is False
    assert summary["excluded_count"] >= 4
    assert out_sft.is_file()

    out_inc = tmp_path / "cli_sft_inc.jsonl"
    assert (
        horus_cli_main(
            [
                "dataset",
                "export",
                "--out",
                str(out_inc),
                "--mode",
                "sft_rl",
                "--include-fixtures",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    summary_inc = json.loads(capsys.readouterr().out)
    assert summary_inc["include_fixtures"] is True
    assert summary_inc["excluded_count"] == 0
    assert summary_inc["exported_count"] > summary["exported_count"]
