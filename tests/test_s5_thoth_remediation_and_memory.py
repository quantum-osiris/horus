# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any

import pytest

from horus.assimilated.skill2env_bundle import TaskPostChecker
from horus.datasets.exporter import export_dataset
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.experiments.memory_transfer import (
    CLEAN_SMOKE_TASKS,
    build_token_matched_control,
    run_memory_transfer_smoke,
    verify_clean_corpus,
)
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG
from horus.thoth.catalog_data.se_remediation import (
    POSTTEST_TASKS,
    PRETEST_TASKS,
    ROLE_COMPETENCY_SKILLS,
    SE_REMEDIATION_EXERCISES,
)
from horus.thoth.service import compile_course
from horus.thoth.remediation import (
    SE_REMEDIATION_COURSE_SLUG,
    SE_REMEDIATION_EXAM_SLUG,
    extract_remediation_signals,
    run_remediation_pilot,
    seed_se_remediation_program,
)


def test_s51_trajectory_diagnosis_disjointness_and_remediation_antileakage(tmp_path: Path) -> None:
    traj = tmp_path / "fail_sess.jsonl"
    events = [
        {"event": "tool_result", "ok": False, "content": "INVALID_JSON malformed arguments"},
        {"event": "tool_result", "ok": False, "content": "edit failed: SEARCH not found"},
        {"event": "session_end", "stats": {"test_runs": 0, "verifier_outcome_class": "zero_tests_collected", "edits_failed": 1, "invalid_tool_calls": 1}},
    ]
    traj.write_text("\n".join(json.dumps(e) for e in events) + "\n", encoding="utf-8")

    sig = extract_remediation_signals([traj])
    assert sig["analyzed_files"] == 1
    assert "test_authoring_omission" in sig["active_deficiencies"]
    assert "json_escaping_malformed_tool_call" in sig["active_deficiencies"]
    assert "edit_context_mismatch" in sig["active_deficiencies"]
    # Never leaks held-out module or function names
    joined_guidance = " ".join(sig["procedural_guidance"])
    assert "parse_header" not in joined_guidance
    assert "remaining_quota" not in joined_guidance
    assert "clean_segment" not in joined_guidance

    # Strict disjointness of practice labs, pretest, posttest, and smoke tasks
    practice_slugs = {e["slug"] for e in SE_REMEDIATION_EXERCISES}
    pre_slugs = {t.slug for t in PRETEST_TASKS}
    post_slugs = {t.slug for t in POSTTEST_TASKS}
    smoke_slugs = {t.slug for t in CLEAN_SMOKE_TASKS}
    assert practice_slugs.isdisjoint(pre_slugs)
    assert practice_slugs.isdisjoint(post_slugs)
    assert pre_slugs.isdisjoint(post_slugs)
    assert smoke_slugs.isdisjoint(practice_slugs | pre_slugs | post_slugs)
    assert SE_REMEDIATION_EXAM_SLUG != PYTHON_FOUNDATIONS_EXAM_SLUG

    db_path = tmp_path / "horus_s51.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        info = seed_se_remediation_program(conn)
        assert len(info["role_skills_seeded"]) == len(ROLE_COMPETENCY_SKILLS) == 9
        bundles = compile_course(conn, SE_REMEDIATION_COURSE_SLUG, bundle_root=tmp_path / "bundles")
        checker = TaskPostChecker()
        for b in bundles["laboratories"]:
            assert b["anti_leakage_ok"] is True
            report = checker.check_agent_lab_dir(Path(b["bundle_dir"]))
            assert report.ok, report.errors

        # Deterministic fixture pilot keeps credentials_awarded=False and compares control vs remediated
        pilot = run_remediation_pilot(
            conn,
            model="fixture-test",
            chat_fn=lambda **kw: {"content": "No edit.", "tool_calls": [], "prompt_eval_count": 10, "eval_count": 3},
            trajectory_paths=[traj],
            use_os_sandbox=False,
        )
        assert pilot["credentials_awarded"] is False
        assert pilot["is_fixture"] is True
        assert pilot["pretest"]["total"] == 3
        assert pilot["posttest_remediated"]["total"] == 3
        assert pilot["posttest_no_instruction_control"]["total"] == 3
    finally:
        conn.close()


def test_s52_memory_transfer_quarantine_guard_counterbalance_and_null_retention(tmp_path: Path) -> None:
    db_path = tmp_path / "horus_s52.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        ts = utc_now_iso()
        # Insert 1 active clean memory + 1 quarantined memory
        conn.execute(
            """
            INSERT INTO memory_entries (
                id, category, title, content, tags_json, confidence, status,
                capability_class, is_fixture, created_at, updated_at
            ) VALUES ('mem_clean1', 'failed_approaches', 'Validate inputs', 'Always check python exception contract and read_file before apply_edit.', '["python","valueerror"]', 0.9, 'active', 'deterministic_verification', 0, ?, ?)
            """,
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO memory_entries (
                id, category, title, content, tags_json, confidence, status,
                capability_class, is_fixture, created_at, updated_at
            ) VALUES ('mem_bad1', 'successful_solutions', 'Bad mem', 'python exception contract edit read_file valueerror secret leak', '["python"]', 0.9, 'active', 'live_inference', 0, ?, ?)
            """,
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO provenance_quarantine (
                id, target_table, target_id, reason, quarantined_by, created_at
            ) VALUES ('q_bad1', 'memory_entries', 'mem_bad1', 'invalid_eval', 'test_s52', ?)
            """,
            (ts,),
        )
        conn.commit()

        hygiene = verify_clean_corpus(conn)
        assert hygiene["clean"] is True
        assert hygiene["quarantined_memory_count"] == 1

        ctrl = build_token_matched_control(200)
        assert abs(len(ctrl) - 200) <= 10

        res = run_memory_transfer_smoke(
            conn,
            model="fixture-smoke",
            tasks=CLEAN_SMOKE_TASKS[:3],
            chat_fn=lambda **kw: {"content": "No edit.", "tool_calls": [], "prompt_eval_count": 12, "eval_count": 4},
            use_os_sandbox=False,
        )
        assert res["general_transfer_claimed"] is False
        assert res["result_classification"] == "null_result_retained"
        assert len(res["trials"]) == 9
        # Check counterbalancing orders exist (0, 1, 2)
        first_positions = {t["task_index"]: t["condition"] for t in res["trials"] if t["counterbalance_order"] == 0}
        assert first_positions == {0: "no_memory", 1: "clean_memory", 2: "token_matched_control"}
        # Control context length matched within +/- 5% of clean memory
        for idx in range(3):
            c_clean = next(t["context_chars"] for t in res["trials"] if t["task_index"] == idx and t["condition"] == "clean_memory")
            c_ctrl = next(t["context_chars"] for t in res["trials"] if t["task_index"] == idx and t["condition"] == "token_matched_control")
            assert abs(c_ctrl - c_clean) <= max(10, int(0.05 * c_clean))
    finally:
        conn.close()


def test_s53_dataset_exporter_splits_holdout_and_secret_filtering(tmp_path: Path) -> None:
    db_path = tmp_path / "horus_s53.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        # Clean live receipt
        record_inference_receipt(
            conn,
            provider="ollama",
            model="qwen3-8b-16k:latest",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"prompt": "Keep clean record A"},
            response_text="Clean implementation A",
            latency_ms=10,
            metadata={"runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "c" * 64}},
        )
        # Holdout receipt
        r_hold = record_inference_receipt(
            conn,
            provider="ollama",
            model="qwen3-8b-16k:latest",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"prompt": "Holdout task X"},
            response_text="Holdout answer X",
            latency_ms=10,
            metadata={"runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "c" * 64}},
        )
        # Secret-bearing receipt (synthetic token pattern)
        record_inference_receipt(
            conn,
            provider="ollama",
            model="qwen3-8b-16k:latest",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"prompt": "Leak token"},
            response_text="token=ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456",
            latency_ms=10,
            metadata={"runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "c" * 64}},
        )

        out_jsonl = tmp_path / "export_sft.jsonl"
        rep = export_dataset(
            conn,
            out_jsonl,
            mode="sft_rl",
            holdout_ids={r_hold},
            source_revision="testrev123",
            rights_status="apache-2.0-internal",
        )
        assert rep["holdout_excluded_count"] == 1
        assert rep["secret_filtered_count"] == 1
        assert rep["exported_count"] == 1
        rows = [json.loads(ln) for ln in out_jsonl.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert rows[0]["split"] in ("train", "validation", "test")
        assert rows[0]["lineage"]["source_revision"] == "testrev123"
        assert "ghp_" not in out_jsonl.read_text(encoding="utf-8")
    finally:
        conn.close()
