# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for archived ideal_results.json domain audit and v2 derivative remediation."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from horus.research.probability_domain import (
    SCHEMA_V2,
    audit_records,
    build_versioned_derivative,
    validate_record,
)

EXPECTED_ORIGINAL_SHA256 = "72f1b80fe49a2e7c7aadf36328f89190bed5b5f67d21e2a24f195ee0abbb3b8b"


def _evidence_dir() -> Path:
    return (
        Path(__file__).resolve().parents[1]
        / "quantum-research"
        / "dna_research_library_v1"
        / "dna_research_library"
        / "evidence"
    )


def test_original_archive_untouched_and_four_violations_detected(tmp_path: Path) -> None:
    ev_dir = _evidence_dir()
    orig_path = ev_dir / "ideal_results.json"
    v2_path = ev_dir / "ideal_results.v2.json"

    assert hashlib.sha256(orig_path.read_bytes()).hexdigest() == EXPECTED_ORIGINAL_SHA256
    orig_records = json.loads(orig_path.read_text(encoding="utf-8"))
    orig_audit = audit_records(orig_records)
    assert orig_audit["total_records"] == 141
    assert [v["index"] for v in orig_audit["violations"]] == [79, 80, 81, 82]

    # Checked-in v2 derivative must exist and pass all 141 domain validations cleanly
    assert v2_path.is_file()
    v2_payload = json.loads(v2_path.read_text(encoding="utf-8"))
    assert v2_payload["schema"] == SCHEMA_V2
    assert v2_payload["parent_sha256"] == EXPECTED_ORIGINAL_SHA256
    assert v2_payload["remediated_indices"] == [79, 80, 81, 82]
    assert audit_records(v2_payload["records"])["violation_count"] == 0

    # Rebuilding into tmp_path matches deterministically
    rebuilt = build_versioned_derivative(orig_path, tmp_path / "ideal_results.v2.json")
    assert rebuilt["receipt_sha256"] == v2_payload["receipt_sha256"]


def test_domain_validator_rejects_large_violations_and_non_finite(tmp_path: Path) -> None:
    bad_records = [
        {"p_zero": 1.001, "p_all_one": 0.0, "parity": 0.0, "z": [0.0], "distribution": {"0": 1.0}},
        {"p_zero": -0.001, "p_all_one": 0.0, "parity": 0.0, "z": [0.0], "distribution": {"0": 1.0}},
        {"p_zero": 1.0, "p_all_one": 0.0, "parity": 1.001, "z": [0.0], "distribution": {"0": 1.0}},
        {"p_zero": 1.0, "p_all_one": 0.0, "parity": 1.0, "z": [0.0], "distribution": {"0": 0.5, "1": 0.2}},
        {"p_zero": float("nan"), "p_all_one": 0.0, "parity": 0.0, "z": [0.0], "distribution": {"0": 1.0}},
    ]
    for idx, bad in enumerate(bad_records):
        assert validate_record(bad)
        bad_file = tmp_path / f"bad_{idx}.json"
        bad_file.write_text(json.dumps([bad]), encoding="utf-8")
        with pytest.raises(ValueError):
            build_versioned_derivative(bad_file, tmp_path / f"out_{idx}.json")
