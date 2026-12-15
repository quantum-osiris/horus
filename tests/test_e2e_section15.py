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
    assert report["capability_class"] == "deterministic_verification"
    assert report["subprocess_count"] >= 20
    assert db_path.is_file()

    # Memory & pre-work retrieval checks
    assert len(report["memory"]["seeded_categories"]) == 8
    assert len(report["memory"]["pre_work_retrieved_ids"]) >= 1

    # THOTH checks
    assert report["thoth"]["course_slug"] == "python-foundations"
    assert report["thoth"]["compiled_digest"]
    assert report["thoth"]["degree_tier"] == "verified_credential"

    # Workforce lifecycle, weight-sharing isolation, permission separation, & experience link
    wf = report["workforce"]
    assert wf["agent_id"] != wf["peer_agent_id"]
    assert wf["shared_base_model"]
    assert wf["peer_lifecycle_stage"] == "synthesized"
    assert wf["qualified_count"] == 8
    assert wf["hire_tier"] == "production_qualified"
    assert wf["permissions_on_hire"] == 0
    assert wf["improvement_iteration"] == 1
    assert wf["professional_experience_eval_id"] == wf["eval_id"]
    assert wf["final_lifecycle_stage"] == "improved"

    # Dataset export checks
    assert report["datasets"]["contextual"]["exported_count"] >= 9
    assert report["datasets"]["sft_rl"]["exported_count"] >= 4
    assert report["datasets"]["sft_rl"]["excluded_count"] >= 2
    assert report["datasets"]["sft_rl"]["weights_downloaded"] is False

    # Fixture guard checks
    fg = report["fixture_guard"]
    assert fg["executed"] is True
    assert fg["qualify_blocked_rc"] == 3
    assert fg["hire_blocked_rc"] == 3
    assert fg["verified_credential_awarded"] is False
    assert fg["production_hire_blocked"] is True

    # Independent DB verification after demo exits
    conn = connect(db_path)
    try:
        forged_quals = conn.execute(
            """
            SELECT COUNT(*) FROM thoth_qualifications
            WHERE credential_tier = 'verified_credential' AND is_fixture = 1
            """
        ).fetchone()[0]
        assert forged_quals == 0

        forged_hires = conn.execute(
            """
            SELECT COUNT(*) FROM workforce_hires h
            JOIN workforce_positions p ON p.position_id = h.position_id
            WHERE p.allow_fixture_hire = 0 AND h.hire_tier != 'production_qualified'
            """
        ).fetchone()[0]
        assert forged_hires == 0

        asn_row = conn.execute(
            "SELECT pre_work_memory_ids_json FROM workforce_assignments WHERE assignment_id = ?",
            (wf["assignment_id"],),
        ).fetchone()
        assert asn_row is not None
        assert len(json.loads(asn_row[0])) >= 1

        exp_row = conn.execute(
            "SELECT verified_by_eval_id FROM thoth_professional_experience WHERE subject_id = ?",
            (wf["agent_id"],),
        ).fetchone()
        assert exp_row is not None
        assert exp_row[0] == wf["eval_id"]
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
    assert report["db_persisted"] is False
    assert not Path(report["db_path"]).exists()

    with pytest.raises(ValueError, match="Unsupported Section 15 demo provider"):
        run_section15_demo(db_path=tmp_path / "bad.db", provider="fixture")
