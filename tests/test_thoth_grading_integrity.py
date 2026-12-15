# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Security, anti-leakage, sandbox, and anti-fixture credential integrity tests for THOTH."""

from __future__ import annotations

import json
import os
import sqlite3
from pathlib import Path

import pytest

from horus.assimilated.skill2env_bundle import PostCheckError, TaskPostChecker
from horus.cli import main as horus_cli_main
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.router import InferenceRouter
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG, seed_python_foundations
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.compiler import compile_course_bundles, upsert_manifest
from horus.thoth.sandbox import build_scrubbed_env, run_in_sandbox
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    grade_exam,
    issue_qualification,
    run_lab,
)


def test_compiled_lab_bundles_enforce_strict_anti_leakage(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "antileak.db")
    conn = connect(db_path)
    try:
        summary = seed_python_foundations(
            conn,
            compile_bundles=True,
            bundle_root=tmp_path / "bundles",
        )
        checker = TaskPostChecker()
        for lab_meta in summary["laboratories"]:
            lab_dir = Path(lab_meta["bundle_dir"])
            assert lab_dir.is_dir()
            assert checker.check_agent_lab_dir(lab_dir).ok is True

            # Held-out test files and reference solutions must NEVER exist in staged lab dir.
            rel_files = {p.relative_to(lab_dir).as_posix() for p in lab_dir.rglob("*") if p.is_file()}
            assert "instruction.md" in rel_files
            assert "SKILL.md" in rel_files
            assert "tests/test.sh" in rel_files
            assert "solution" not in rel_files
            assert "reference_solution.py" not in rel_files
            assert "held_out_tests.py" not in rel_files
            assert not any("solution" in r.lower() for r in rel_files)
            assert not any("held_out" in r.lower() for r in rel_files)

            # Verify held-out-only test names and reference solutions do not appear in file contents.
            slug = lab_meta["lab_slug"].removeprefix("lab-")
            payload = next(ex for ex in PYTHON_FOUNDATIONS_EXERCISES if ex.slug == slug)
            corpus = "\n".join(
                (lab_dir / r).read_text(encoding="utf-8") for r in sorted(rel_files)
            )
            assert payload.reference_solution.strip() not in corpus

        # Verify compiler fails closed if a manifest leaks reference solution into starter code.
        leaking_manifest = {
            "knowledge": [{"slug": "k-leak", "title": "K", "domain": "d", "content": "c"}],
            "skills": [
                {
                    "slug": "s-leak",
                    "name": "S",
                    "knowledge_slug": "k-leak",
                    "level": "foundations",
                    "description": "d",
                }
            ],
            "course": {"slug": "leak-course", "title": "Leak", "description": "d"},
            "lessons": [
                {
                    "slug": "l-leak",
                    "title": "L",
                    "order_index": 1,
                    "skill_slug": "s-leak",
                    "content": "c",
                }
            ],
            "laboratories": [
                {
                    "slug": "lab-leak",
                    "lesson_slug": "l-leak",
                    "title": "Leak Lab",
                    "module_name": "leakmod",
                    "instruction_md": "# Leak\n",
                    "starter_code": "def f():\n    return 'secret_reference_token_42'\n",
                    "test_suite_code": "import unittest\nfrom leakmod import f\nclass T(unittest.TestCase):\n    def test_smoke(self):\n        self.assertEqual(f(), 'secret_reference_token_42')\n",
                    "held_out_test_code": "import unittest\nfrom leakmod import f\nclass T(unittest.TestCase):\n    def test_held_out_secret(self):\n        self.assertEqual(f(), 'secret_reference_token_42')\n",
                    "reference_solution": "def f():\n    return 'secret_reference_token_42'\n",
                }
            ],
        }
        upsert_manifest(conn, leaking_manifest)
        with pytest.raises(PostCheckError):
            compile_course_bundles(conn, "leak-course", bundle_root=tmp_path / "leak_bundles")
    finally:
        conn.close()


def test_held_out_exam_catches_smoke_overfit_solution(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "smoke_cheat.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)

        # Passes leap public smoke tests (2015 -> False, 1996 -> True) but fails century rule!
        naive_leap = "def leap_year(year):\n    return year % 4 == 0\n"
        lab_run = run_lab(conn, "lab-leap", subject_id="smoke_cheater", code=naive_leap)
        assert lab_run.passed is True

        # Grade against full held-out suite (only leap submitted -> fails exam).
        code_by_lab = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        code_by_lab["lab-leap"] = naive_leap
        attempt = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="smoke_cheater",
            code_by_lab=code_by_lab,
        )
        report = json.loads(attempt.grading_report_json)
        leap_report = next(r for r in report["labs"] if r["lab_slug"] == "lab-leap")
        assert leap_report["passed"] is False
        assert leap_report["tests_passed"] < leap_report["tests_total"]
    finally:
        conn.close()


def test_sandbox_ast_firewall_scrubbed_env_and_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HORUS_TEST_SECRET_ENV", "MUST_NOT_LEAK_TO_SANDBOX")

    env = build_scrubbed_env(tmp_path)
    assert set(env.keys()) == {"PATH", "PYTHONDONTWRITEBYTECODE", "PYTHONNOUSERSITE", "HOME"}
    assert "HORUS_TEST_SECRET_ENV" not in env

    test_code = (
        "import unittest\n"
        "from two_fer import two_fer\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(two_fer(), 'One for you, one for me.')\n"
    )

    malicious_snippets = [
        "import os\ndef two_fer(name='you'):\n    os.system('id')\n    return ''\n",
        "import subprocess\ndef two_fer(name='you'):\n    return ''\n",
        "from pathlib import Path\ndef two_fer(name='you'):\n    return str(Path('.'))\n",
        "import socket\ndef two_fer(name='you'):\n    return ''\n",
        "import ctypes\ndef two_fer(name='you'):\n    return ''\n",
        "def two_fer(name='you'):\n    return eval('1+1')\n",
        "def two_fer(name='you'):\n    return open('/etc/passwd').read()\n",
        "import sys\ndef two_fer(name='you'):\n    sys.modules['os'] = None\n    return ''\n",
    ]
    for snippet in malicious_snippets:
        res = run_in_sandbox(snippet, test_code, module_name="two_fer")
        assert res.passed is False
        assert res.score == 0.0
        assert len(res.ast_violations) > 0

    # Timeout enforcement on infinite loop.
    infinite_loop = "def two_fer(name='you'):\n    while True:\n        pass\n"
    timed_res = run_in_sandbox(infinite_loop, test_code, module_name="two_fer", timeout_s=1)
    assert timed_res.passed is False
    assert timed_res.timed_out is True
    assert timed_res.score == 0.0


def test_fixture_provenance_taint_blocks_verified_credentials_and_update_bypass(
    tmp_path: Path, capsys
) -> None:
    db_path = init_db(tmp_path / "fixture_taint.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)

        # Configure FixtureInferenceProvider returning 100% functionally passing reference code!
        fixture_map = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        fix_provider = FixtureInferenceProvider(responses=fixture_map)
        router = InferenceRouter(conn, fixture_provider=fix_provider)

        # 1. Fixture-driven lab run passes tests, yet remains tainted as fixture_driven!
        lab_run = run_lab(
            conn,
            "lab-two-fer",
            subject_id="fixture_agent",
            provider="fixture",
            inference_router=router,
        )
        assert lab_run.passed is True
        assert lab_run.capability_class == "fixture_driven"
        assert lab_run.is_fixture is True

        # 2. Fixture-driven exam attempt scores 1.0 (100% passing), yet remains tainted!
        attempt = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="fixture_agent",
            provider="fixture",
            inference_router=router,
        )
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "fixture_driven"
        assert attempt.is_fixture is True

        # 3. Attempting to issue a verified qualification or degree MUST fail closed!
        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id="fixture_agent",
                skill_slug="python-default-arguments-and-formatting",
                exam_attempt_id=attempt.id,
            )

        with pytest.raises(FixtureCredentialBlockedError):
            award_degree(
                conn,
                subject_id="fixture_agent",
                course_slug="python-foundations",
                exam_attempt_id=attempt.id,
            )

        # 4. Explicit non-credentialed fixture test record is allowed ONLY with non_credentialed_fixture tier.
        non_cred_qual = issue_qualification(
            conn,
            subject_id="fixture_agent",
            skill_slug="python-default-arguments-and-formatting",
            exam_attempt_id=attempt.id,
            allow_non_credentialed_fixture=True,
        )
        assert non_cred_qual.credential_tier == "non_credentialed_fixture"
        assert non_cred_qual.is_fixture is True

        # 5. Direct SQL bypass attempts (UPDATE to verified_credential or laundering receipt) MUST fail!
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE thoth_qualifications
                SET credential_tier = 'verified_credential',
                    is_fixture = 0,
                    capability_class = 'deterministic_verification'
                WHERE id = ?
                """,
                (non_cred_qual.id,),
            )
        conn.rollback()

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_exam_attempts (
                    id, exam_id, subject_id, score, passed, capability_class,
                    is_fixture, receipt_id, grading_report_json, created_at
                ) VALUES (?, ?, ?, 1.0, 1, 'deterministic_verification', 0, ?, '{}', ?)
                """,
                (
                    "att_launder",
                    attempt.exam_id,
                    "fixture_agent",
                    attempt.receipt_id,
                    utc_now_iso(),
                ),
            )
        conn.rollback()

        # Verify zero verified_credential rows exist in DB.
        verified_count = conn.execute(
            "SELECT COUNT(*) FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
        ).fetchone()[0]
        assert verified_count == 0
        fixture_attempt_id = attempt.id
    finally:
        conn.close()

    # 6. CLI `horus thoth award-degree` on a passed fixture exam attempt MUST block (rc=3).
    rc_deg = horus_cli_main(
        [
            "thoth",
            "award-degree",
            "--subject",
            "fixture_agent",
            "--course",
            "python-foundations",
            "--exam-attempt",
            fixture_attempt_id,
            "--db",
            str(db_path),
            "--json",
        ]
    )
    assert rc_deg == 3
    deg_err = json.loads(capsys.readouterr().out)
    assert deg_err["blocked_fixture_credential"] is True

    # 7. CLI `horus thoth grade-exam --provider fixture` records fixture_driven and awards zero credentials.
    rc = horus_cli_main(
        [
            "thoth",
            "grade-exam",
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            "--subject",
            "cli_fixture_agent",
            "--provider",
            "fixture",
            "--award-qualifications",
            "--db",
            str(db_path),
            "--json",
        ]
    )
    assert rc == 1
    exam_out = json.loads(capsys.readouterr().out)
    assert exam_out["capability_class"] == "fixture_driven"
    assert exam_out["is_fixture"] is True
    assert exam_out["awarded_qualifications"] == []


def test_grade_exam_preserves_fixture_and_unverified_without_receipt_id(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "no_receipt_taint.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}

        att_fix = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="subj_fix_no_rid",
            code_by_lab=sols,
            source_receipt_id=None,
            source_capability_class="fixture_driven",
            source_is_fixture=True,
        )
        assert att_fix.passed is True
        assert att_fix.capability_class == "fixture_driven"
        assert att_fix.is_fixture is True
        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id="subj_fix_no_rid",
                skill_slug=PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,
                exam_attempt_id=att_fix.id,
            )

        att_unv = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="subj_unv_no_rid",
            code_by_lab=sols,
            source_receipt_id=None,
            source_capability_class="unverified",
            source_is_fixture=False,
        )
        assert att_unv.passed is True
        assert att_unv.capability_class == "unverified"
        assert att_unv.is_fixture is False
        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id="subj_unv_no_rid",
                skill_slug=PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,
                exam_attempt_id=att_unv.id,
            )
    finally:
        conn.close()
