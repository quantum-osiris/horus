# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Negative integrity tests for HORUS M4 workforce fixture guards, SQL triggers, and permissions."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.db import connect, init_db, utc_now_iso
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.router import InferenceRouter
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG, seed_python_foundations
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.service import FixtureCredentialBlockedError
from horus.workforce.permissions import (
    PermissionDeniedError,
    grant_permission,
    list_permissions,
    require_permission,
    revoke_permission,
)
from horus.workforce.service import (
    assess_agent,
    assign_agent,
    create_position,
    educate_agent,
    examine_agent,
    hire_agent,
    qualify_agent,
    recruit_agent,
)

from authorship_helpers import live_receipts_for


def _fixture_router(conn) -> InferenceRouter:
    fixture_map = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
    fixture_map["assess-baseline"] = "Baseline diagnostic complete."
    return InferenceRouter(conn, fixture_provider=FixtureInferenceProvider(responses=fixture_map))


def test_fixture_competencies_blocked_from_production_hire_and_sql_triggers(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "wf_fixture_guard.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        router = _fixture_router(conn)

        agent = recruit_agent(conn, name="fix-agent", role_specialization="dev", base_model="gemma3:1b")

        # Baseline assessment via fixture preserves fixture_driven taint.
        assess = assess_agent(
            conn,
            agent.agent_id,
            assessment_type="baseline",
            provider="fixture",
            inference_router=router,
        )
        assert assess.capability_class == "fixture_driven"
        assert assess.is_fixture is True

        # Educate & examine via fixture (100% functionally passing code still tainted as fixture_driven!).
        edu = educate_agent(
            conn,
            agent.agent_id,
            "python-foundations",
            provider="fixture",
            inference_router=router,
            bundle_root=tmp_path / "b",
        )
        assert edu["passed_count"] == 8
        assert all(r["is_fixture"] is True for r in edu["labs_run"])

        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            provider="fixture",
            inference_router=router,
        )
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "fixture_driven"
        assert attempt.is_fixture is True

        # Default qualify_agent MUST block verified_credential issuance from fixture exam attempt.
        with pytest.raises(FixtureCredentialBlockedError):
            qualify_agent(conn, agent.agent_id, attempt.id)

        # Explicitly recording non_credentialed_fixture competencies is allowed for sandbox testing.
        fix_comps = qualify_agent(
            conn,
            agent.agent_id,
            attempt.id,
            allow_non_credentialed_fixture=True,
        )
        assert len(fix_comps) == 8
        assert all(c.credential_tier == "non_credentialed_fixture" for c in fix_comps)
        assert all(c.is_fixture is True for c in fix_comps)

        # Direct SQL INSERT/UPDATE attempting to forge verified_credential competency MUST fail!
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE workforce_competencies
                SET credential_tier = 'verified_credential',
                    is_fixture = 0,
                    capability_class = 'deterministic_verification'
                WHERE id = ?
                """,
                (fix_comps[0].id,),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_competencies (
                    id, agent_id, skill_slug, proficiency, qualification_id,
                    credential_tier, capability_class, is_fixture, established_at
                ) VALUES (?, ?, ?, 1.0, ?, 'verified_credential', 'deterministic_verification', 0, ?)
                """,
                (
                    "comp_forged",
                    agent.agent_id,
                    "forged-skill",
                    fix_comps[0].qualification_id,
                    utc_now_iso(),
                ),
            )
        conn.rollback()

        # Production position (allow_fixture_hire=False) MUST reject non_credentialed_fixture competencies.
        prod_pos = create_position(
            conn,
            title="Production Python Engineer",
            required_skills=[{"skill": fix_comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        assert prod_pos.allow_fixture_hire is False

        with pytest.raises(FixtureCredentialBlockedError):
            hire_agent(conn, agent.agent_id, prod_pos.position_id)

        # Direct SQL bypass attempts into workforce_hires MUST fail via DB triggers!
        comp_ids_json = json.dumps([fix_comps[0].id])
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_hires (
                    hire_id, agent_id, position_id, hire_tier,
                    matched_competencies_json, hired_at, status
                ) VALUES (?, ?, ?, 'fixture_sandbox_only', ?, ?, 'active')
                """,
                ("hire_bypass_1", agent.agent_id, prod_pos.position_id, comp_ids_json, utc_now_iso()),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_hires (
                    hire_id, agent_id, position_id, hire_tier,
                    matched_competencies_json, hired_at, status
                ) VALUES (?, ?, ?, 'production_qualified', ?, ?, 'active')
                """,
                ("hire_bypass_2", agent.agent_id, prod_pos.position_id, comp_ids_json, utc_now_iso()),
            )
        conn.rollback()

        # Sandbox position (allow_fixture_hire=True) produces fixture_sandbox_only hire,
        # and UPDATE bypass attempting to flip it to production_qualified MUST fail!
        sbx_pos = create_position(
            conn,
            title="Fixture Sandbox Test Role",
            required_skills=[{"skill": fix_comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=True,
        )
        sbx_hire = hire_agent(conn, agent.agent_id, sbx_pos.position_id)
        assert sbx_hire.hire_tier == "fixture_sandbox_only"

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE workforce_hires SET hire_tier = 'production_qualified' WHERE hire_id = ?",
                (sbx_hire.hire_id,),
            )
        conn.rollback()

        # fixture_sandbox_only hire may hold read_workspace / run_lab_sandbox,
        # but is structurally DENIED propose_patch & execute_assignment at BOTH service and DB layers!
        p_read = grant_permission(conn, agent.agent_id, sbx_hire.hire_id, "read_workspace")
        assert p_read.scope == "read_workspace"
        p_lab = grant_permission(conn, agent.agent_id, sbx_hire.hire_id, "run_lab_sandbox")
        assert p_lab.scope == "run_lab_sandbox"

        for restricted in ("propose_patch", "execute_assignment"):
            with pytest.raises(PermissionDeniedError):
                grant_permission(conn, agent.agent_id, sbx_hire.hire_id, restricted)

            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO workforce_execution_permissions (
                        permission_id, agent_id, hire_id, scope, granted_by,
                        is_active, granted_at, revoked_at
                    ) VALUES (?, ?, ?, ?, 'sql_bypass', 1, ?, NULL)
                    """,
                    (f"perm_sql_{restricted}", agent.agent_id, sbx_hire.hire_id, restricted, utc_now_iso()),
                )
            conn.rollback()

            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    "UPDATE workforce_execution_permissions SET scope = ? WHERE permission_id = ?",
                    (restricted, p_read.permission_id),
                )
            conn.rollback()

        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, sbx_hire.hire_id, "sandbox-proj", "Should fail for fixture_sandbox_only")
    finally:
        conn.close()


def test_hiring_grants_zero_permissions_and_enforces_proficiency_and_revocation(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "wf_perm_separation.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        agent = recruit_agent(conn, name="prod-agent", role_specialization="eng", base_model="gemma3:1b")
        sols = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}

        # Score ~0.875 (7/8 labs passed, 1 missing) -> passes exam (threshold 0.85).
        partial_sols = dict(sols)
        partial_sols.pop("lab-binary-search")
        # Model-authored submissions bound to TEST-CONSTRUCTED live_inference receipts.
        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=partial_sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, partial_sols),
        )
        assert attempt.passed is True
        assert attempt.capability_class == "live_inference"
        assert 0.85 <= attempt.score < 0.99
        comps = qualify_agent(conn, agent.agent_id, attempt.id)
        assert all(c.credential_tier == "verified_credential" for c in comps)

        # Position requiring 0.99 proficiency MUST reject agent with score < 0.99.
        high_pos = create_position(
            conn,
            title="Principal Engineer",
            required_skills=[{"skill": comps[0].skill_slug, "min_proficiency": 0.99}],
            allow_fixture_hire=False,
        )
        with pytest.raises(ValueError, match="below required minimum"):
            hire_agent(conn, agent.agent_id, high_pos.position_id)

        # Position requiring an unacquired skill MUST reject agent.
        missing_pos = create_position(
            conn,
            title="Rust Engineer",
            required_skills=[{"skill": "rust-ownership", "min_proficiency": 0.5}],
            allow_fixture_hire=False,
        )
        with pytest.raises(ValueError, match="lacks required"):
            hire_agent(conn, agent.agent_id, missing_pos.position_id)

        # Valid production hire still grants ZERO execution permissions!
        valid_pos = create_position(
            conn,
            title="Staff Python Engineer",
            required_skills=[{"skill": comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        hire = hire_agent(conn, agent.agent_id, valid_pos.position_id)
        assert hire.hire_tier == "production_qualified"
        assert list_permissions(conn, agent.agent_id) == []

        with pytest.raises(PermissionDeniedError):
            require_permission(conn, agent.agent_id, "execute_assignment")
        with pytest.raises(PermissionDeniedError):
            require_permission(conn, agent.agent_id, "propose_patch")
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, hire.hire_id, "proj-x", "Should fail until permission granted")

        # Grant, verify active, then revoke and verify denied again.
        perm = grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
        assert require_permission(conn, agent.agent_id, "execute_assignment").permission_id == perm.permission_id

        revoked = revoke_permission(conn, perm.permission_id)
        assert revoked.is_active is False
        assert revoked.revoked_at is not None

        with pytest.raises(PermissionDeniedError):
            require_permission(conn, agent.agent_id, "execute_assignment")
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, hire.hire_id, "proj-x", "Should fail after revocation")
    finally:
        conn.close()


def test_workforce_cli_blocks_fixture_credentials_and_missing_permissions(tmp_path: Path, capsys) -> None:
    db_path = init_db(tmp_path / "wf_cli_guard.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        router = _fixture_router(conn)
        agent = recruit_agent(conn, name="cli-fix", role_specialization="dev", base_model="gemma3:1b")
        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            provider="fixture",
            inference_router=router,
        )
        assert attempt.passed is True
        assert attempt.is_fixture is True
        prod_pos = create_position(
            conn,
            title="Prod Role",
            required_skills=[{"skill": "python-default-arguments-and-formatting", "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        sbx_pos = create_position(
            conn,
            title="Sandbox Role",
            required_skills=[{"skill": "python-default-arguments-and-formatting", "min_proficiency": 0.8}],
            allow_fixture_hire=True,
        )
    finally:
        conn.close()

    # CLI qualify without --allow-non-credentialed-fixture MUST block (rc=3)
    rc_qual = horus_cli_main(
        [
            "workforce",
            "qualify",
            "--agent",
            agent.agent_id,
            "--attempt",
            attempt.id,
            "--db",
            str(db_path),
            "--json",
        ]
    )
    assert rc_qual == 3
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # Allow explicit non_credentialed_fixture, then verify production hire blocks (rc=3)
    assert (
        horus_cli_main(
            [
                "workforce",
                "qualify",
                "--agent",
                agent.agent_id,
                "--attempt",
                attempt.id,
                "--allow-non-credentialed-fixture",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    capsys.readouterr()

    rc_hire_prod = horus_cli_main(
        [
            "workforce",
            "hire",
            "--agent",
            agent.agent_id,
            "--position",
            prod_pos.position_id,
            "--db",
            str(db_path),
            "--json",
        ]
    )
    assert rc_hire_prod == 3
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # Sandbox hire succeeds, but grant-permission execute_assignment MUST deny (rc=4)
    assert (
        horus_cli_main(
            [
                "workforce",
                "hire",
                "--agent",
                agent.agent_id,
                "--position",
                sbx_pos.position_id,
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    sbx_hire_id = json.loads(capsys.readouterr().out)["hire_id"]

    rc_grant = horus_cli_main(
        [
            "workforce",
            "grant-permission",
            "--agent",
            agent.agent_id,
            "--hire",
            sbx_hire_id,
            "--scope",
            "execute_assignment",
            "--db",
            str(db_path),
            "--json",
        ]
    )
    assert rc_grant == 4
    assert json.loads(capsys.readouterr().out)["permission_denied"] is True
