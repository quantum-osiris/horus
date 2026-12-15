# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""End-to-end tests for HORUS Section 15 multi-subprocess vertical slice."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from horus.db import connect
from horus.demo import run_section15_demo


def test_section15_cli_e2e_multi_subprocess_and_fixture_guard(tmp_path: Path) -> None:
    db_path = tmp_path / "section15_e2e.db"
    env = dict(os.environ)
    env["HORUS_HOME"] = str(tmp_path / "isolated_home")

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus",
            "demo",
            "section15",
            "--db",
            str(db_path),
            "--provider",
            "deterministic",
            "--verify-fixture-guard",
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    report = json.loads(proc.stdout)

    assert report["status"] == "passed"
    assert report["provider"] == "deterministic"
    # Reference solutions are test fixtures: graded deterministically, never earned competence.
    assert report["capability_class"] == "fixture_driven+deterministic_verification"
    assert report["submission_authorship"] == "fixture_driven"
    assert report["grading"] == "deterministic_verification"
    assert report["credentials_earned"] is False
    assert report["verified_credential_rows"] == 0
    assert "--provider ollama" in report["credential_note"]
    assert report["subprocess_count"] >= 20
    assert db_path.is_file()

    # Memory & pre-work retrieval checks
    assert len(report["memory"]["seeded_categories"]) == 8
    assert len(report["memory"]["pre_work_retrieved_ids"]) >= 1
    assert report["memory"]["experience_retrieved_after_restart"] is True

    # THOTH checks
    assert report["thoth"]["course_slug"] == "python-foundations"
    assert report["thoth"]["compiled_digest"]
    assert report["thoth"]["degree_tier"] == "non_credentialed_fixture"
    assert report["thoth"]["exam_capability_class"] == "fixture_driven"

    # Workforce lifecycle, weight-sharing isolation, permission separation, & sandbox experience
    wf = report["workforce"]
    assert wf["agent_id"] != wf["peer_agent_id"]
    assert wf["shared_base_model"]
    assert wf["peer_lifecycle_stage"] == "synthesized"
    assert wf["qualified_count"] == 8
    assert wf["competency_tier"] == "non_credentialed_fixture"
    assert wf["position_allows_fixture_hire"] is True
    assert wf["hire_tier"] == "fixture_sandbox_only"
    assert wf["permissions_on_hire"] == 0
    assert wf["permission_scope"] == "run_lab_sandbox"
    assert wf["assignment_status"] == "sandbox_assigned"
    assert wf["production_assignment_denied"] is True
    assert wf["eval_capability_class"] == "fixture_driven"
    assert wf["improvement_iteration"] == 1
    assert wf["professional_experience_eval_id"] is None
    assert wf["final_lifecycle_stage"] == "improved"

    # Dataset export checks: neither fixture submissions nor operator-asserted assessments enter SFT/RL.
    assert report["datasets"]["contextual"]["exported_count"] >= 9
    assert report["datasets"]["sft_rl"]["exported_count"] == 0
    assert report["datasets"]["sft_rl"]["excluded_count"] >= 2
    assert report["datasets"]["sft_rl"]["weights_downloaded"] is False

    # Fixture guard checks
    fg = report["fixture_guard"]
    assert fg["executed"] is True
    assert fg["qualify_blocked_rc"] == 3
    assert fg["hire_blocked_rc"] == 3
    assert fg["verified_credential_awarded"] is False
    assert fg["production_hire_blocked"] is True
    assert fg["demo_agent_production_hire_blocked"] is True

    # Independent DB verification after demo exits
    conn = connect(db_path)
    try:
        for table in ("thoth_qualifications", "thoth_degrees", "workforce_competencies"):
            verified_rows = conn.execute(
                f"SELECT COUNT(*) FROM {table} WHERE credential_tier = 'verified_credential'"
            ).fetchone()[0]
            assert verified_rows == 0, table
        production_hires = conn.execute(
            "SELECT COUNT(*) FROM workforce_hires WHERE hire_tier = 'production_qualified'"
        ).fetchone()[0]
        assert production_hires == 0
        credential_eligible_attempts = conn.execute(
            "SELECT COUNT(*) FROM thoth_exam_attempts WHERE capability_class = 'live_inference'"
        ).fetchone()[0]
        assert credential_eligible_attempts == 0

        forged_hires = conn.execute(
            """
            SELECT COUNT(*) FROM workforce_hires h
            JOIN workforce_positions p ON p.position_id = h.position_id
            WHERE p.allow_fixture_hire = 0 AND h.hire_tier != 'production_qualified'
            """
        ).fetchone()[0]
        assert forged_hires == 0

        asn_row = conn.execute(
            "SELECT pre_work_memory_ids_json, status FROM workforce_assignments WHERE assignment_id = ?",
            (wf["assignment_id"],),
        ).fetchone()
        assert asn_row is not None
        assert len(json.loads(asn_row[0])) >= 1
        assert asn_row[1] == "completed"

        # Fixture sandbox work is preserved as experience but never as professional experience.
        exp_rows = conn.execute(
            "SELECT COUNT(*) FROM thoth_professional_experience WHERE subject_id = ?",
            (wf["agent_id"],),
        ).fetchone()[0]
        assert exp_rows == 0
        xrec = conn.execute(
            "SELECT capability_class FROM experience_records WHERE id = ?",
            (wf["experience_record_id"],),
        ).fetchone()
        assert xrec is not None and xrec[0] == "fixture_driven"
    finally:
        conn.close()

    # Independent fresh CLI process query confirming persistent recovery
    restart_proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus",
            "workforce",
            "status",
            "--agent",
            wf["agent_id"],
            "--db",
            str(db_path),
            "--json",
        ],
        capture_output=True,
        text=True,
        env=env,
        check=False,
    )
    assert restart_proc.returncode == 0, restart_proc.stderr
    st = json.loads(restart_proc.stdout)
    assert st["agent"]["lifecycle_stage"] == "improved"
    assert len(st["competencies"]) == 8


def test_section15_temp_db_cleanup_and_invalid_provider(tmp_path: Path) -> None:
    report = run_section15_demo(provider="deterministic", verify_fixture_guard=True, keep_db=False)
    assert report["status"] == "passed"
    assert report["credentials_earned"] is False
    assert report["db_persisted"] is False
    assert not Path(report["db_path"]).exists()

    with pytest.raises(ValueError, match="Unsupported Section 15 demo provider"):
        run_section15_demo(db_path=tmp_path / "bad.db", provider="fixture")
