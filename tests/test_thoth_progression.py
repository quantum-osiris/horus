# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for full THOTH progression, manifest compilation, CLI, and upstream independence."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.db import connect, init_db, utc_now_iso
from horus.thoth.catalog import (
    PYTHON_FOUNDATIONS_COURSE_SLUG,
    PYTHON_FOUNDATIONS_EXAM_SLUG,
    seed_python_foundations,
)
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    compile_course,
    create_course,
    grade_exam,
    issue_course_qualifications,
    list_credentials,
    record_professional_experience,
    run_lab,
)

from authorship_helpers import live_receipts_for


def test_thoth_full_progression_builtin_python_foundations(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "thoth_prog.db")
    conn = connect(db_path)
    try:
        # Insert a memory entry to verify pre-work retrieval hook fires during run_lab & grade_exam.
        ts = utc_now_iso()
        conn.execute(
            """
            INSERT INTO memory_entries (
                id, category, title, content, source_ref, tags_json,
                confidence, status, stale_after_s, revalidated_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "mem_thoth_1",
                "educational_material",
                "Python Foundations Binary Search and Hamming Note",
                "Raise ValueError('Strands must be of equal length.') for Hamming and ValueError('value not in array') for Binary Search.",
                "thoth/notes",
                '["python","hamming","binary-search"]',
                1.0,
                "active",
                3600,
                ts,
                ts,
                ts,
            ),
        )
        conn.commit()

        seed_summary = seed_python_foundations(
            conn,
            compile_bundles=True,
            bundle_root=tmp_path / "bundles",
        )
        assert seed_summary["course_slug"] == PYTHON_FOUNDATIONS_COURSE_SLUG
        assert seed_summary["laboratory_count"] == 8
        assert len(seed_summary["compiled_digest"]) == 64

        subject_id = "agent_scholar_1"
        code_by_lab: dict[str, str] = {}
        for ex in PYTHON_FOUNDATIONS_EXERCISES:
            lab_slug = f"lab-{ex.slug}"
            code_by_lab[lab_slug] = ex.reference_solution
            lab_run = run_lab(
                conn,
                lab_slug,
                subject_id=subject_id,
                code=ex.reference_solution,
            )
            assert lab_run.passed is True
            assert lab_run.tests_passed == lab_run.tests_total
            assert lab_run.tests_total >= 2
            # Operator-supplied code has no authorship receipt: graded honestly, never credentialed.
            assert lab_run.capability_class == "unverified"
            assert lab_run.is_fixture is False
            meta = json.loads(lab_run.metadata_json)
            assert meta["score"] == pytest.approx(1.0)

        # Operator/reference code graded against the held-out exam: scored, but not credentialable.
        operator_attempt = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id=subject_id,
            code_by_lab=code_by_lab,
        )
        assert operator_attempt.passed is True
        assert operator_attempt.score == pytest.approx(1.0)
        assert operator_attempt.capability_class == "unverified"
        with pytest.raises(FixtureCredentialBlockedError):
            issue_course_qualifications(conn, subject_id=subject_id, exam_attempt_id=operator_attempt.id)

        # Model-authored attempt: each lab bound to a TEST-CONSTRUCTED live_inference receipt.
        attempt = grade_exam(
            conn,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id=subject_id,
            code_by_lab=code_by_lab,
            source_receipt_ids_by_lab=live_receipts_for(conn, code_by_lab),
        )
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "live_inference"
        assert attempt.is_fixture is False
        report = json.loads(attempt.grading_report_json)
        assert report["tests_total"] >= 60
        assert report["tests_passed"] == report["tests_total"]
        assert "mem_thoth_1" in report["pre_work_memory_ids"]

        # Partial qualifications cannot award a Degree.
        with pytest.raises(ValueError, match="missing verified_credential qualification"):
            award_degree(
                conn,
                subject_id=subject_id,
                course_slug=PYTHON_FOUNDATIONS_COURSE_SLUG,
                exam_attempt_id=attempt.id,
            )

        # Issue qualifications for every skill in the course, then award verified Degree.
        quals = issue_course_qualifications(
            conn,
            subject_id=subject_id,
            exam_attempt_id=attempt.id,
        )
        assert len(quals) == 8
        assert all(q.credential_tier == "verified_credential" for q in quals)
        assert all(q.is_fixture is False for q in quals)

        degree = award_degree(
            conn,
            subject_id=subject_id,
            course_slug=PYTHON_FOUNDATIONS_COURSE_SLUG,
            exam_attempt_id=attempt.id,
        )
        assert degree.credential_tier == "verified_credential"
        assert degree.is_fixture is False

        exp = record_professional_experience(
            conn,
            subject_id=subject_id,
            project_name="horus-core-utils",
            role_title="Python Systems Engineer",
            outcome="Delivered verified deterministic utility functions",
            artifact_digest=seed_summary["compiled_digest"],
        )
        assert exp.subject_id == subject_id
    finally:
        conn.close()

    # Re-open SQLite DB (restart persistence check) and inspect credentials.
    conn2 = connect(db_path)
    try:
        creds = list_credentials(conn2, subject_id="agent_scholar_1")
        assert len(creds["exam_attempts"]) == 2
        assert len(creds["qualifications"]) == 8
        assert len(creds["degrees"]) == 1
        assert creds["degrees"][0]["credential_tier"] == "verified_credential"
        assert len(creds["professional_experience"]) == 1
    finally:
        conn2.close()


def test_thoth_manifest_create_compile_and_cli_e2e(
    tmp_path: Path, capsys, monkeypatch: pytest.MonkeyPatch, mock_ollama_factory
) -> None:
    db_path = tmp_path / "thoth_cli.db"
    manifest = {
        "schema_version": "horus.thoth.manifest.v1",
        "knowledge": [
            {
                "slug": "arith-know",
                "title": "Arithmetic Foundations",
                "domain": "mathematics",
                "content": "Basic integer addition and multiplication.",
            }
        ],
        "skills": [
            {
                "slug": "arith-add",
                "name": "Integer Addition",
                "knowledge_slug": "arith-know",
                "level": "foundations",
                "description": "Implement pure integer addition.",
            }
        ],
        "course": {
            "slug": "mini-arith",
            "title": "Mini Arithmetic Course",
            "description": "Declarative manifest test course.",
        },
        "lessons": [
            {
                "slug": "lesson-add",
                "title": "Lesson 1: Addition",
                "order_index": 1,
                "skill_slug": "arith-add",
                "content": "Implement add(a, b) returning a + b.",
            }
        ],
        "laboratories": [
            {
                "slug": "lab-arith-add",
                "lesson_slug": "lesson-add",
                "title": "Addition Lab",
                "module_name": "adder",
                "instruction_md": "# Addition\nImplement `add(a, b)` returning `a + b`.\n",
                "starter_code": "def add(a, b):\n    pass\n",
                "test_suite_code": (
                    "import unittest\nfrom adder import add\n\n"
                    "class AddSmokeTest(unittest.TestCase):\n"
                    "    def test_positive_smoke(self):\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                ),
                "held_out_test_code": (
                    "import unittest\nfrom adder import add\n\n"
                    "class AddHeldOutTest(unittest.TestCase):\n"
                    "    def test_positive(self):\n"
                    "        self.assertEqual(add(2, 3), 5)\n"
                    "    def test_negative_heldout(self):\n"
                    "        self.assertEqual(add(-4, 9), 5)\n"
                    "    def test_zero_heldout(self):\n"
                    "        self.assertEqual(add(0, 0), 0)\n"
                ),
                "reference_solution": "def add(a, b):\n    return a + b\n",
            }
        ],
        "examinations": [
            {
                "slug": "exam-mini-arith",
                "title": "Mini Arithmetic Exam",
                "pass_threshold": 1.0,
                "lab_slugs": ["lab-arith-add"],
            }
        ],
    }
    manifest_file = tmp_path / "mini_arith_manifest.json"
    manifest_file.write_text(json.dumps(manifest), encoding="utf-8")

    # 1. catalog
    assert horus_cli_main(["thoth", "catalog", "--db", str(db_path), "--json"]) == 0
    cat_out = json.loads(capsys.readouterr().out)
    assert any(c["slug"] == "python-foundations" for c in cat_out["courses"])

    # 2. create-course --manifest
    assert (
        horus_cli_main(
            [
                "thoth",
                "create-course",
                "--manifest",
                str(manifest_file),
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    created = json.loads(capsys.readouterr().out)
    assert created["slug"] == "mini-arith"

    # 3. compile-course
    bundle_root = tmp_path / "cli_bundles"
    assert (
        horus_cli_main(
            [
                "thoth",
                "compile-course",
                "mini-arith",
                "--bundle-root",
                str(bundle_root),
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    compiled = json.loads(capsys.readouterr().out)
    assert compiled["course_slug"] == "mini-arith"
    assert compiled["laboratories"][0]["anti_leakage_ok"] is True

    # 4. run-lab --code-file
    sub_dir = tmp_path / "submissions"
    sub_dir.mkdir()
    sub_file = sub_dir / "adder.py"
    sub_file.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    assert (
        horus_cli_main(
            [
                "thoth",
                "run-lab",
                "lab-arith-add",
                "--subject",
                "cli_learner",
                "--code-file",
                str(sub_file),
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    lab_res = json.loads(capsys.readouterr().out)
    assert lab_res["passed"] is True
    assert lab_res["capability_class"] == "unverified"

    # 5a. grade-exam --submission-dir --award-qualifications: operator code is graded, but
    #     qualification issuance is blocked (rc=3) because nothing attests model authorship.
    assert (
        horus_cli_main(
            [
                "thoth",
                "grade-exam",
                "exam-mini-arith",
                "--subject",
                "cli_learner",
                "--submission-dir",
                str(sub_dir),
                "--award-qualifications",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 3
    )
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # 5b. grade-exam --provider ollama against MockOllamaServer is detected as fixture_driven
    #     and BLOCKED from earning verified_credential (exit 3) ...
    with mock_ollama_factory(generate_text="def add(a, b):\n    return a + b\n") as srv:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv.base_url)
        rc_mock = horus_cli_main(
            [
                "thoth",
                "grade-exam",
                "exam-mini-arith",
                "--subject",
                "cli_learner",
                "--provider",
                "ollama",
                "--award-qualifications",
                "--db",
                str(db_path),
                "--json",
            ]
        )
    assert rc_mock == 3
    assert json.loads(capsys.readouterr().out)["blocked_fixture_credential"] is True

    # ... while a TEST-CONSTRUCTED attested live_inference receipt earns verified qualifications.
    conn_live = connect(db_path)
    try:
        live_code = {"lab-arith-add": "def add(a, b):\n    return a + b\n"}
        live_attempt = grade_exam(
            conn_live,
            "exam-mini-arith",
            subject_id="cli_learner",
            code_by_lab=live_code,
            source_receipt_ids_by_lab=live_receipts_for(conn_live, live_code, subject_id="cli_learner"),
        )
        assert live_attempt.capability_class == "live_inference"
        quals = issue_course_qualifications(
            conn_live, subject_id="cli_learner", exam_attempt_id=live_attempt.id
        )
        assert len(quals) == 1
        assert quals[0].credential_tier == "verified_credential"
    finally:
        conn_live.close()

    # 6. award-degree
    assert (
        horus_cli_main(
            [
                "thoth",
                "award-degree",
                "--subject",
                "cli_learner",
                "--course",
                "mini-arith",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    deg_res = json.loads(capsys.readouterr().out)
    assert deg_res["credential_tier"] == "verified_credential"

    # 7. credentials
    assert (
        horus_cli_main(
            [
                "thoth",
                "credentials",
                "--subject",
                "cli_learner",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    creds_res = json.loads(capsys.readouterr().out)
    assert len(creds_res["exam_attempts"]) == 3
    assert len(creds_res["qualifications"]) == 1
    assert len(creds_res["degrees"]) == 1


def test_thoth_zero_runtime_dependency_on_upstream_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure THOTH runs even when working directory has no upstream/ checkout."""
    thoth_dir = Path(__file__).resolve().parents[1] / "src" / "horus" / "thoth"
    for py_file in thoth_dir.rglob("*.py"):
        code_lines = [
            line for line in py_file.read_text(encoding="utf-8").splitlines()
            if not line.lstrip().startswith("#")
        ]
        code_text = "\n".join(code_lines)
        assert "upstream/exercism-python" not in code_text
        assert "exercises/practice" not in code_text

    # Run from an empty temp directory with zero upstream/ checkout anywhere beneath cwd.
    monkeypatch.chdir(tmp_path)
    db_path = init_db(tmp_path / "no_upstream.db")
    conn = connect(db_path)
    try:
        res = seed_python_foundations(conn, compile_bundles=True, bundle_root=tmp_path / "b")
        assert res["laboratory_count"] == 8
        run = run_lab(
            conn,
            "lab-two-fer",
            subject_id="no_upstream_subj",
            code="def two_fer(name='you'):\n    return f'One for {name}, one for me.'\n",
        )
        assert run.passed is True
        assert "horus.thoth.catalog_data.python_foundations" in sys.modules
    finally:
        conn.close()
