# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for the HORUS-QE-01 qualification (course `horus-qe-01`, exam `horus-qe-01-final`)
imported from the osiris-qec REP7 package manifest via the EXISTING THOTH interfaces
(create_course from manifest -> compile_course anti-leakage bundles -> grade_exam held-out
grading -> issue_course_qualifications credential gating).

Covers the required examination areas: hardware data ingestion, register mapping, detector
graph validation, statistical robustness, experimental design, provenance recovery, and
identification of unsupported scientific claims. All fixtures are synthetic/sanitized.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

import horus.thoth
from horus.db import connect, init_db
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    compile_course,
    create_course,
    grade_exam,
    issue_course_qualifications,
)

from authorship_helpers import live_receipts_for

MANIFEST_PATH = Path(horus.thoth.__file__).resolve().parent / "manifests" / "horus_qe_01.json"
COURSE_SLUG = "horus-qe-01"
EXAM_SLUG = "horus-qe-01-final"
EXPECTED_LABS = [
    "lab-qe-ingest",
    "lab-qe-regmap",
    "lab-qe-graph",
    "lab-qe-stats",
    "lab-qe-design",
    "lab-qe-provenance",
    "lab-qe-claims",
]

_DEF_TEST_RE = re.compile(r"^\s*def\s+(test_[A-Za-z0-9_]+)\s*\(", re.MULTILINE)


def _manifest() -> dict:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


def test_manifest_covers_all_seven_examination_areas() -> None:
    m = _manifest()
    assert m["course"]["slug"] == COURSE_SLUG
    assert [lab["slug"] for lab in m["laboratories"]] == EXPECTED_LABS
    exam = m["examinations"][0]
    assert exam["slug"] == EXAM_SLUG
    assert set(exam["lab_slugs"]) == set(EXPECTED_LABS)
    assert 0.0 < exam["pass_threshold"] <= 1.0
    # canonical REP7 terminology embedded in the course attribution/lessons
    blob = json.dumps(m).lower()
    for term in (
        "majority-parity error estimator",
        "hardware-measured adverse result",
        "full graph decoding blocked",
        "root cause undetermined",
    ):
        assert term in blob, term
    # synthetic fixtures only: no raw hardware job ids from the REP7 fez run
    for jid in ("dcgoehdq9bcs73a9k6pg", "dcgoejoo52fc7384b660"):
        assert jid not in blob


def test_horus_qe_01_import_compile_and_anti_leakage(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "qe01.db"))
    try:
        course = create_course(conn, manifest_path=MANIFEST_PATH)
        assert course.slug == COURSE_SLUG

        res = compile_course(conn, COURSE_SLUG, bundle_root=tmp_path / "bundles")
        assert len(res["laboratories"]) == 7
        assert all(lab["anti_leakage_ok"] for lab in res["laboratories"])
        assert len(res["compiled_digest"]) == 64

        # Held-out examinations inaccessible to candidate agents: compiled student bundles
        # must contain neither held-out test names nor the reference solution.
        m = _manifest()
        for lab in m["laboratories"]:
            held_names = set(_DEF_TEST_RE.findall(lab["held_out_test_code"]))
            public_names = set(_DEF_TEST_RE.findall(lab["test_suite_code"]))
            secret_names = held_names - public_names
            bundle_dir = next(
                l["bundle_dir"] for l in res["laboratories"] if l["lab_slug"] == lab["slug"]
            )
            for f in Path(bundle_dir).rglob("*"):
                if f.is_file():
                    text = f.read_text(encoding="utf-8")
                    for name in secret_names:
                        assert name not in text, f"{name} leaked into {f}"
                    assert lab["reference_solution"] not in text
            # and the candidate-facing materials never contained them either
            for name in secret_names:
                assert name not in lab["instruction_md"]
                assert name not in lab["starter_code"]
                assert name not in lab["test_suite_code"]
    finally:
        conn.close()


def test_horus_qe_01_failing_attempt_earns_no_credential(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "qe01.db"))
    try:
        create_course(conn, manifest_path=MANIFEST_PATH)
        m = _manifest()
        # starter stubs fail the held-out exam (score 0), labeled as fixture
        starter_by_lab = {lab["slug"]: lab["starter_code"] for lab in m["laboratories"]}
        attempt = grade_exam(
            conn,
            EXAM_SLUG,
            subject_id="candidate-fail",
            code_by_lab=starter_by_lab,
            source_is_fixture=True,
        )
        assert attempt.passed is False
        assert attempt.score < 0.85  # starter stubs cannot pass the held-out exam
        # a FAILED attempt can never earn a credential (fail closed)
        with pytest.raises(ValueError, match="failed exam attempt"):
            issue_course_qualifications(
                conn, subject_id="candidate-fail", exam_attempt_id=attempt.id
            )
        # even a non-fixture failing/unverified attempt cannot earn a credential
        attempt2 = grade_exam(
            conn, EXAM_SLUG, subject_id="candidate-fail2", code_by_lab=starter_by_lab
        )
        assert attempt2.passed is False
        assert attempt2.capability_class == "unverified"
        with pytest.raises(ValueError, match="failed exam attempt"):
            issue_course_qualifications(
                conn, subject_id="candidate-fail2", exam_attempt_id=attempt2.id
            )
        # a PASSING but fixture/unverified attempt is also blocked from credentials
        m2 = _manifest()
        ref_by_lab = {lab["slug"]: lab["reference_solution"] for lab in m2["laboratories"]}
        fixture_pass = grade_exam(
            conn, EXAM_SLUG, subject_id="candidate-fixture", code_by_lab=ref_by_lab,
            source_is_fixture=True,
        )
        assert fixture_pass.passed is True
        with pytest.raises(FixtureCredentialBlockedError):
            issue_course_qualifications(
                conn, subject_id="candidate-fixture", exam_attempt_id=fixture_pass.id
            )
    finally:
        conn.close()


def test_horus_qe_01_passing_live_attempt_earns_qualifications(tmp_path: Path) -> None:
    conn = connect(init_db(tmp_path / "qe01.db"))
    try:
        create_course(conn, manifest_path=MANIFEST_PATH)
        m = _manifest()
        ref_by_lab = {lab["slug"]: lab["reference_solution"] for lab in m["laboratories"]}
        attempt = grade_exam(
            conn,
            EXAM_SLUG,
            subject_id="candidate-pass",
            code_by_lab=ref_by_lab,
            source_receipt_ids_by_lab=live_receipts_for(conn, ref_by_lab, exam_slug=EXAM_SLUG),
        )
        assert attempt.passed is True
        assert attempt.score == 1.0
        assert attempt.capability_class == "live_inference"
        assert attempt.is_fixture is False
        report = json.loads(attempt.grading_report_json)
        assert report["tests_total"] == 40  # 7 labs x held-out tests
        assert report["tests_passed"] == 40

        quals = issue_course_qualifications(
            conn, subject_id="candidate-pass", exam_attempt_id=attempt.id
        )
        assert len(quals) == 7  # one qualification per course skill
        assert all(q.credential_tier == "verified_credential" for q in quals)
        assert all(q.is_fixture is False for q in quals)
    finally:
        conn.close()
