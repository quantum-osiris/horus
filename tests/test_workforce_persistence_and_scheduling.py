# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for Sprint 07 persistent workforce identity, mission history & 1-resident-model scheduling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from horus.db import connect, init_db
from horus.quality.team_orchestrator import order_layer_for_resident_model
from horus.quality.team_plan import Part
from horus.tui.runtime import HorusRuntimeController
from horus.workbench_api import workforce_overview
from horus.workforce.service import (
    HOST_OLLAMA_ENVELOPE,
    ensure_persistent_workforce_roster,
    list_persistent_team_missions,
    record_workforce_mission_completion,
)


def _fake_engines(*, goose_available: bool = False) -> list[dict[str, Any]]:
    return [
        {"engine_id": "pi", "available": True, "status": "READY", "version": "1.0"},
        {"engine_id": "opencode", "available": True, "status": "READY", "version": "1.0"},
        {"engine_id": "aider", "available": True, "status": "READY", "version": "1.0"},
        {"engine_id": "vibe", "available": True, "status": "READY", "version": "1.0"},
        {
            "engine_id": "goose",
            "available": goose_available,
            "status": "READY" if goose_available else "ENGINE_UNAVAILABLE",
            "unavailable_reason": "" if goose_available else "goose binary not installed",
        },
    ]


def test_persistent_workforce_identity_and_mission_history_survive_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "horus.db"
    init_db(db_path)

    conn1 = connect(db_path)
    roster1 = ensure_persistent_workforce_roster(conn1, available_engines=_fake_engines(goose_available=False))
    by_key1 = {r["role_key"]: r for r in roster1}
    assert set(by_key1) == {"pi", "opencode", "aider", "vibe", "qca", "thoth", "goose"}
    assert by_key1["pi"]["qualified_role"] == "planning"
    assert by_key1["opencode"]["qualified_role"] == "implementation"
    assert by_key1["aider"]["qualified_role"] == "implementation"
    assert by_key1["vibe"]["qualified_role"] == "read_only_review"
    assert by_key1["qca"]["qualified_role"] == "deterministic_verification"
    assert by_key1["thoth"]["qualified_role"] == "competency_qualification"
    # Goose must remain unavailable unless both discovered AND THOTH-qualified
    assert by_key1["goose"]["available"] is False
    assert by_key1["goose"]["availability_status"] == "UNAVAILABLE"

    # Even if goose binary is discovered without THOTH qualification, it stays unavailable
    roster_unqual_goose = ensure_persistent_workforce_roster(
        conn1, available_engines=_fake_engines(goose_available=True)
    )
    goose_entry = next(r for r in roster_unqual_goose if r["role_key"] == "goose")
    assert goose_entry["available"] is False
    assert goose_entry["qualification_status"] == "DISCOVERED_UNQUALIFIED"

    # Record a completed TEAM mission and close the DB to simulate process exit
    list_persistent_team_missions(conn1)
    participants = [
        {"engine_id": "pi", "role": "planner", "model": "qwen25c-7b-16k:latest", "status": "PLANNED"},
        {"engine_id": "opencode", "role": "implementer:p1", "model": "qwen3-8b-16k:latest", "status": "INTERNAL_CHECKS_PASSED"},
        {"engine_id": "vibe", "role": "reviewer", "model": "qwen25c-7b-16k:latest", "status": "approved"},
    ]
    conn1.execute(
        """
        INSERT INTO team_mission_runs (
            task_id, plan_digest, objective, outcome, accepted, capability_class, is_fixture,
            verification_receipt_id, acceptance_receipt_id, participants_json,
            changed_files_json, summary_text, wall_s, recorded_at
        ) VALUES (?, ?, ?, 'VERIFIED_SUCCESS', 1, 'live_inference', 0, 'vrcpt_1', 'arcpt_1', ?, ?, 'verified', 12.4, '2026-12-26T23:00:00Z')
        """,
        ("task_persist_01", "dig_123456", "Repair dna::}{::lang parser", json.dumps(participants), json.dumps(["src/parser.py"])),
    )
    conn1.commit()
    record_workforce_mission_completion(conn1, task_id="task_persist_01", participants=participants, accepted=True)
    sha_snapshot_1 = {r["agent_id"]: r["identity_sha256"] for r in roster1}
    conn1.close()

    # Reopen in a fresh connection + runtime controller + workbench API (Android & IDE surface)
    conn2 = connect(db_path)
    overview = workforce_overview(conn2)
    assert overview["ollama_envelope"] == HOST_OLLAMA_ENVELOPE
    sha_snapshot_2 = {r["agent_id"]: r["identity_sha256"] for r in overview["persistent_roster"]}
    assert sha_snapshot_2 == sha_snapshot_1
    pi_after = next(r for r in overview["persistent_roster"] if r["role_key"] == "pi")
    qca_after = next(r for r in overview["persistent_roster"] if r["role_key"] == "qca")
    assert pi_after["missions_participated"] == 1
    assert pi_after["missions_verified"] == 1
    assert pi_after["last_task_id"] == "task_persist_01"
    assert qca_after["missions_verified"] == 1
    assert len(overview["team_missions"]) == 1
    assert overview["team_missions"][0]["task_id"] == "task_persist_01"
    assert "dna::}{::lang" in overview["team_missions"][0]["objective"]
    conn2.close()

    ws = tmp_path / "repo"
    ws.mkdir()
    (ws / "hello.py").write_text("X = 1\n", encoding="utf-8")
    ctrl = HorusRuntimeController(
        repo=ws,
        db_path=db_path,
        use_os_sandbox=False,
        chat_fn=lambda *_a, **_k: {"content": "ok", "done": True},
    )
    try:
        snap = ctrl.workforce_snapshot()
        assert len(snap["persistent_roster"]) == 7
        assert len(snap["team_missions"]) == 1
        assert snap["team_missions"][0]["acceptance_receipt_id"] == "arcpt_1"
    finally:
        ctrl.close()


def test_order_layer_for_resident_model_minimizes_vram_swaps() -> None:
    parts = {
        "p_alpha": Part(
            id="p_alpha",
            objective="edit a.py",
            engine="opencode",
            after=(),
            files=("a.py",),
            checks=("chk",),
        ),
        "p_beta": Part(
            id="p_beta",
            objective="edit b.py",
            engine="aider",
            after=(),
            files=("b.py",),
            checks=("chk",),
        ),
        "p_gamma": Part(
            id="p_gamma",
            objective="edit c.py",
            engine="native_horus",
            after=(),
            files=("c.py",),
            checks=("chk",),
        ),
    }
    engine_models = {
        "opencode": "qwen3-8b-16k:latest",
        "aider": "qwen25c-7b-16k:latest",
        "native_horus": "qwen25c-7b-16k:latest",
    }
    ordered = order_layer_for_resident_model(
        ("p_alpha", "p_beta", "p_gamma"),
        parts,
        engine_models,
        resident_model="qwen25c-7b-16k:latest",
    )
    # p_beta and p_gamma share the resident model and must run back-to-back before switching to qwen3-8b
    assert ordered == ("p_beta", "p_gamma", "p_alpha")

