# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Unit tests for M2 assimilated open-source and selective OSIRIS modules.

All tests are strictly self-contained and MUST NOT require `upstream/*/`
checkouts to be present on disk.
"""

from __future__ import annotations

import json
import re
import sqlite3
from pathlib import Path

import pytest

from horus.assimilated import (
    BundleError,
    MemoryHistoryStore,
    NeMoRolloutRecord,
    RewardFileEmptyError,
    RewardFileNotFoundError,
    Score,
    Target,
    TaskDirectory,
    TaskPostChecker,
    VerifierOutputParseError,
    VerifierResult,
    all_pairs_commute,
    check_chsh,
    check_efficiency,
    check_entropy_ceiling,
    check_not_refuted_constant,
    check_radiation_thrust,
    check_rim_speed,
    derive_wen_stabilizers,
    exact_match,
    filter_training_rollouts,
    functional_unittest_scorer,
    gf2_rank,
    is_refuted_osiris_constant,
    load_skill_bundle,
    normalized_reward,
    numeric_tolerance,
    package_files_digest,
    parse_reward_json,
    parse_reward_text,
    parse_verifier_rewards,
    pauli_from_support,
    stabilizer_membership,
    value_to_float,
    verify_stabilizer_parity,
    verify_wen_plaquette_code,
)
from horus.db import connect, init_db

REPO_ROOT = Path(__file__).resolve().parents[1]


# ---------------------------------------------------------------------------
# 1. Skill2Env Bundle & Anti-Leakage PostChecker Tests
# ---------------------------------------------------------------------------


def test_skill2env_bundle_load_and_digest(tmp_path: Path) -> None:
    skill_dir = tmp_path / "demo-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text(
        "---\nname: demo-skill\ndescription: Clean skill\nlicense: Apache-2.0\n---\n# Demo\n",
        encoding="utf-8",
    )
    (skill_dir / "helper.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")

    bundle = load_skill_bundle(skill_dir)
    assert bundle.id == "demo-skill"
    assert bundle.license == "Apache-2.0"
    assert bundle.entry_document == "SKILL.md"
    assert len(bundle.files) == 2
    assert len(bundle.digest) == 64

    # Deterministic across repeated loads and matching in-memory packaging digest
    bundle2 = load_skill_bundle(skill_dir)
    assert bundle.digest == bundle2.digest

    records, mem_digest = package_files_digest(
        {
            "SKILL.md": (skill_dir / "SKILL.md").read_text(encoding="utf-8"),
            "helper.py": (skill_dir / "helper.py").read_text(encoding="utf-8"),
        }
    )
    assert len(records) == 2
    assert mem_digest == bundle.digest


def test_skill2env_bundle_rejects_symlink_escape(tmp_path: Path) -> None:
    outside = tmp_path / "secret.txt"
    outside.write_text("TOP_SECRET", encoding="utf-8")

    skill_dir = tmp_path / "bad-skill"
    skill_dir.mkdir()
    (skill_dir / "SKILL.md").write_text("---\nname: bad\n---\n", encoding="utf-8")
    (skill_dir / "leak.txt").symlink_to(outside)

    with pytest.raises(BundleError) as exc_info:
        load_skill_bundle(skill_dir)
    assert exc_info.value.code == "symlink_escape"


def test_skill2env_post_checker_blocks_privileged_leaks(tmp_path: Path) -> None:
    # Valid agent lab directory
    clean_lab = tmp_path / "clean_lab"
    clean_lab.mkdir()
    (clean_lab / "instruction.md").write_text("Implement two_fer(name=None).", encoding="utf-8")
    (clean_lab / "two_fer.py").write_text("def two_fer(name='you'):\n    return ''\n", encoding="utf-8")

    checker = TaskPostChecker()
    clean_report = checker.check_agent_lab_dir(clean_lab)
    assert clean_report.ok is True
    assert clean_report.errors == []

    # Leak reference solution into agent lab
    leaked_lab = tmp_path / "leaked_lab"
    leaked_lab.mkdir()
    (leaked_lab / "two_fer.py").write_text("# TODO", encoding="utf-8")
    (leaked_lab / "reference_solution.py").write_text("def two_fer(): pass", encoding="utf-8")
    (leaked_lab / "held_out_tests.py").write_text("assert True", encoding="utf-8")
    (leaked_lab / ".env.local").write_text("SECRET=123", encoding="utf-8")

    bad_report = checker.check_agent_lab_dir(leaked_lab)
    assert bad_report.ok is False
    assert any("reference_solution.py" in e for e in bad_report.errors)
    assert any("held_out_tests.py" in e for e in bad_report.errors)
    assert any(".env.local" in e for e in bad_report.errors)

    # Task bundle check catches Dockerfile ingesting tests/solution
    task_dir = tmp_path / "task_bundle"
    (task_dir / "environment").mkdir(parents=True)
    (task_dir / "tests").mkdir()
    (task_dir / "solution").mkdir()
    (task_dir / "instruction.md").write_text("Solve task.", encoding="utf-8")
    (task_dir / "tests" / "test.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (task_dir / "solution" / "solve.sh").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    (task_dir / "environment" / "Dockerfile").write_text(
        "FROM python:3.12\nCOPY solution/ /app/\n", encoding="utf-8"
    )

    bundle_report = checker.check_task_bundle(task_dir, require_dockerfile=True)
    assert bundle_report.ok is False
    assert bundle_report.checks["privacy"] is False


# ---------------------------------------------------------------------------
# 2. Harbor TaskDirectory & Strict Verifier Reward Parsing Tests
# ---------------------------------------------------------------------------


def test_harbor_task_directory_and_reward_parsing(tmp_path: Path) -> None:
    task_dir = tmp_path / "harbor_task"
    td = TaskDirectory(task_dir)
    assert len(td.validate_layout()) > 0

    task_dir.mkdir()
    td.tests_dir.mkdir()
    td.solution_dir.mkdir()
    td.instruction_path.write_text("# Task\n", encoding="utf-8")
    assert td.validate_layout() == []

    # Parse valid reward.txt and reward.json
    td.verifier_dir.mkdir()
    td.reward_text_path.write_text("0.875\n", encoding="utf-8")
    res_txt = parse_verifier_rewards(td.verifier_dir)
    assert isinstance(res_txt, VerifierResult)
    assert normalized_reward(res_txt) == pytest.approx(0.875)

    td.reward_json_path.write_text('{"reward": 1.0, "passed": 4}', encoding="utf-8")
    res_json = parse_verifier_rewards(td.verifier_dir)
    assert normalized_reward(res_json) == pytest.approx(1.0)


def test_harbor_rejects_empty_missing_bool_and_non_finite_rewards(tmp_path: Path) -> None:
    vdir = tmp_path / "verifier"
    vdir.mkdir()

    with pytest.raises(RewardFileNotFoundError):
        parse_verifier_rewards(vdir)

    empty_txt = vdir / "reward.txt"
    empty_txt.write_text("", encoding="utf-8")
    with pytest.raises(RewardFileEmptyError):
        parse_reward_text(empty_txt)

    nan_txt = vdir / "reward.txt"
    nan_txt.write_text("NaN", encoding="utf-8")
    with pytest.raises(VerifierOutputParseError):
        parse_reward_text(nan_txt)

    inf_json = vdir / "reward.json"
    inf_json.write_text('{"reward": 1e309}', encoding="utf-8")
    with pytest.raises(VerifierOutputParseError):
        parse_reward_json(inf_json)

    bool_json = vdir / "reward.json"
    bool_json.write_text('{"reward": true}', encoding="utf-8")
    with pytest.raises(VerifierOutputParseError):
        parse_reward_json(bool_json)

    out_of_range = VerifierResult(rewards={"reward": 1.5})
    with pytest.raises(VerifierOutputParseError):
        normalized_reward(out_of_range)


# ---------------------------------------------------------------------------
# 3. Inspect-AI Scorer Primitives Tests
# ---------------------------------------------------------------------------


def test_inspect_scorer_primitives() -> None:
    tgt = Target(["42", "forty-two"])
    assert len(tgt) == 2
    assert tgt.text == "42forty-two"

    s_exact = exact_match("  FORTY-TWO ", tgt)
    assert s_exact.value == 1.0
    assert s_exact.as_bool() is True

    s_empty = exact_match("   ", tgt)
    assert s_empty.value == 0.0
    assert s_empty.reason == "no_response"

    s_num_ok = numeric_tolerance("Result is 3.14159", "3.1416", abs_tol=1e-4)
    assert s_num_ok.value == 1.0

    s_num_bad = numeric_tolerance("Result is 2.71", "3.1416", abs_tol=1e-4)
    assert s_num_bad.value == 0.0

    s_func = functional_unittest_scorer(3, 4)
    assert s_func.value == pytest.approx(0.75)
    assert s_func.metadata["passed_count"] == 3
    assert s_func.metadata["total_count"] == 4

    s_zero = functional_unittest_scorer(0, 0)
    assert s_zero.value == 0.0
    assert s_zero.reason == "scoring_failed"

    assert value_to_float("C") == 1.0
    assert value_to_float("P") == 0.5
    assert value_to_float("I") == 0.0

    with pytest.raises(ValueError):
        Score(value=1.5)


# ---------------------------------------------------------------------------
# 4. Mem0 MemoryHistoryStore Tests
# ---------------------------------------------------------------------------


def test_mem0_history_store_standalone_and_horus_db(tmp_path: Path) -> None:
    # Standalone connection
    store = MemoryHistoryStore(":memory:")
    ev1 = store.add_history("entry-1", None, "Initial fact", "ADD", actor_id="architect", role="user")
    ev2 = store.add_history(
        "entry-1", "Initial fact", "Updated fact", "UPDATE", actor_id="horus", role="system"
    )
    assert ev1.is_deleted is False
    assert ev2.event == "UPDATE"

    added = store.batch_add_history(
        [
            {"entry_id": "entry-2", "old_content": None, "new_content": "A", "event": "ADD"},
            {"entry_id": "entry-2", "old_content": "A", "new_content": None, "event": "DELETE", "is_deleted": 1},
        ]
    )
    assert added == 2

    hist1 = store.get_history("entry-1")
    assert [e.event for e in hist1] == ["ADD", "UPDATE"]
    hist2 = store.get_history("entry-2")
    assert hist2[-1].is_deleted is True
    assert len(store.list_recent(limit=10)) == 4
    store.close()

    # Shared connection with canonical horus.db schema
    db_path = tmp_path / "horus.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        db_store = MemoryHistoryStore(conn)
        db_store.add_history("mem-99", None, "Canonical memory", "ADD", actor_id="system", role="core")
        conn.commit()
        rows = db_store.get_history("mem-99")
        assert len(rows) == 1
        assert rows[0].new_content == "Canonical memory"
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 5. Physics Bounds & GF(2) Stabilizer Verification Tests
# ---------------------------------------------------------------------------


def test_gf2_wen_plaquette_classical_verification() -> None:
    report = verify_wen_plaquette_code(check_distance=True)
    assert report["n_data_qubits"] == 16
    assert report["n_stabilizer_generators"] == 16
    assert report["all_pairs_commute"] is True
    assert report["stabilizer_rank"] == 14
    assert report["n_logical_qubits_k"] == 2
    assert report["distance"] == 4
    assert report["logical_representatives_valid"] is True
    assert report["capability_class"] == "deterministic_verification"
    assert report["execution_mode"] == "CLASSICAL_SIMULATION"
    assert report["execution_mode"] != "PHYSICAL_QPU"

    # Direct syndrome & group membership checks
    stabs = [pauli_from_support(pt, sup) for pt, sup in derive_wen_stabilizers()]
    assert all_pairs_commute(stabs) is True
    assert gf2_rank([[1, 0, 1], [0, 1, 1], [1, 1, 0]]) == 2

    # Stabilizer element -> trivial syndrome & in group
    s0_check = verify_stabilizer_parity(stabs[0], stabs)
    assert s0_check["trivial_syndrome"] is True
    assert s0_check["in_stabilizer_group"] is True

    # Single-qubit X error -> non-trivial syndrome & outside group
    x_err = pauli_from_support("X", (0,))
    err_check = verify_stabilizer_parity(x_err, stabs)
    assert err_check["trivial_syndrome"] is False
    assert err_check["in_stabilizer_group"] is False
    assert stabilizer_membership(x_err, stabs) is False


def test_codata_bounds_and_refuted_osiris_constants_blocked() -> None:
    assert check_rim_speed(1.0, 10.0).verdict == "CONSISTENT"
    assert check_rim_speed(1e9, 1.0).verdict == "RULED_OUT"

    assert check_chsh(2.5).verdict == "CONSISTENT"
    assert check_chsh(2.9).verdict == "RULED_OUT"

    assert check_efficiency(0.85).verdict == "CONSISTENT"
    assert check_efficiency(1.25).verdict == "RULED_OUT"

    assert check_radiation_thrust(1e6, mass_kg=100.0).verdict == "RULED_OUT"
    assert check_entropy_ceiling(1024, reported_bits=8.0).verdict == "CONSISTENT"
    assert check_entropy_ceiling(1024, reported_bits=12.0).verdict == "RULED_OUT"

    # Refuted historical OSIRIS constants MUST be flagged & ruled out
    for val in (51.843, 0.97871, 0.7734, 46e-6, 46.0):
        assert is_refuted_osiris_constant(val) is not None
        res = check_not_refuted_constant(val)
        assert res.verdict == "RULED_OUT"

    assert is_refuted_osiris_constant(0.5) is None
    assert check_not_refuted_constant(0.5).verdict == "CONSISTENT"


# ---------------------------------------------------------------------------
# 6. NeMo Gym Schema & UPSTREAM_LOCK.json Validation Tests
# ---------------------------------------------------------------------------


def test_nemo_rollout_schema_excludes_fixtures_by_default() -> None:
    real_rec = NeMoRolloutRecord(
        task_id="two-fer",
        messages=[{"role": "user", "content": "Solve"}, {"role": "assistant", "content": "ok"}],
        verifier_reward=1.0,
        capability_class="deterministic_verification",
        is_fixture=False,
    )
    fix_rec = NeMoRolloutRecord(
        task_id="two-fer",
        messages=[{"role": "user", "content": "Solve"}, {"role": "assistant", "content": "stub"}],
        verifier_reward=1.0,
        capability_class="fixture_driven",
        is_fixture=True,
    )
    assert real_rec.is_training_eligible is True
    assert fix_rec.is_training_eligible is False
    assert filter_training_rollouts([real_rec, fix_rec]) == [real_rec]
    assert len(filter_training_rollouts([real_rec, fix_rec], include_fixtures=True)) == 2


def test_upstream_lock_and_inventory_schema_without_upstream_checkouts() -> None:
    lock_path = REPO_ROOT / "upstream" / "UPSTREAM_LOCK.json"
    inv_path = REPO_ROOT / "docs" / "UPSTREAM_INVENTORY.md"
    assert lock_path.is_file()
    assert inv_path.is_file()

    data = json.loads(lock_path.read_text(encoding="utf-8"))
    assert data["schema_version"] == "horus.upstream_lock.v1"

    upstreams = {item["name"]: item for item in data["upstreams"]}
    expected_names = {
        "skill2env",
        "harbor",
        "exercism-python",
        "inspect_ai",
        "nemo-gym",
        "mem0",
        "litert-lm",
    }
    assert expected_names.issubset(upstreams.keys())
    sha_re = re.compile(r"^[0-9a-f]{40}$")
    for name in expected_names:
        entry = upstreams[name]
        assert sha_re.match(entry["commit_sha"]), f"Invalid commit_sha for {name}"
        assert entry["license_spdx"] in {"Apache-2.0", "MIT"}
        assert entry["url"].startswith("https://github.com/")

    inheritances = {item["name"]: item for item in data["osiris_inheritances"]}
    assert "osiris-qec" in inheritances
    assert inheritances["osiris-qec"]["license_spdx"] == "Apache-2.0"
    assert inheritances["osiris-cli"]["license_spdx"] == "LicenseRef-OSIRIS-Dual-v1.0"
    assert inheritances["osiris-cli"]["inheritance_type"] == "clean_room_reimplementation"

    inv_text = inv_path.read_text(encoding="utf-8")
    for name in expected_names:
        assert upstreams[name]["commit_sha"] in inv_text
