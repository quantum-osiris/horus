# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for HORUS M5 8-category institutional memory, BM25F+FTS5+RRF, staleness, and audit trail."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.config import get_pre_work_retriever, retrieve_pre_work_context
from horus.db import connect, init_db
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.router import InferenceRouter
from horus.inference.base import InferenceRequest
from horus.memory import (
    MEMORY_CATEGORIES,
    add_memory,
    delete_memory,
    get_history,
    list_stale_memories,
    pre_work_retriever,
    record_experience,
    register_memory_pre_work_retriever,
    revalidate_memory,
    search_memory,
    update_memory,
)


def test_all_eight_categories_and_bm25f_title_weighting(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "mem_8cats.db")
    conn = connect(db_path)
    try:
        assert len(MEMORY_CATEGORIES) == 8
        expected_cats = {
            "repository_architecture",
            "operator_objectives",
            "engineering_decisions",
            "successful_solutions",
            "failed_approaches",
            "scientific_knowledge",
            "educational_material",
            "professional_experience",
        }
        assert set(MEMORY_CATEGORIES) == expected_cats

        for idx, cat in enumerate(MEMORY_CATEGORIES):
            entry = add_memory(
                conn,
                category=cat,
                title=f"Entry {idx} for {cat}",
                content=f"Canonical institutional knowledge payload for category {cat} token_{idx}.",
                source_ref=f"docs/{cat}.md",
                tags=[cat, f"tag_{idx}"],
            )
            assert entry.category == cat
            assert entry.status == "active"
            assert entry.is_stale is False

        # Add two entries for BM25F field-weight check: title match (2.5x) vs body-only match (1.0x).
        body_only = add_memory(
            conn,
            category="engineering_decisions",
            title="General Database Notes",
            content="Use quantum_stabilizer verification during nightly builds.",
            tags=["notes"],
        )
        title_hit = add_memory(
            conn,
            category="engineering_decisions",
            title="Quantum_Stabilizer Architecture Contract",
            content="Standard specification for module layout and verification.",
            tags=["quantum_stabilizer"],
        )

        hits = search_memory(conn, "quantum_stabilizer", limit=5)
        assert len(hits) >= 2
        assert hits[0].id == title_hit.id
        assert hits[0].bm25f_score > hits[1].bm25f_score
        assert hits[0].rrf_score > 0.0
        assert hits[1].id == body_only.id
    finally:
        conn.close()

    # Reopen across process-like DB reconnect and confirm category retrieval persists.
    conn2 = connect(db_path)
    try:
        for idx, cat in enumerate(MEMORY_CATEGORIES):
            cat_hits = search_memory(conn2, f"token_{idx}", categories=[cat], limit=3)
            assert len(cat_hits) == 1
            assert cat_hits[0].category == cat
    finally:
        conn2.close()


def test_fts5_syntax_injection_escaping_and_token_budget(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "mem_escape.db")
    conn = connect(db_path)
    try:
        add_memory(
            conn,
            category="failed_approaches",
            title="Parser Error on foo bar baz",
            content="Always quote tokens like foo, bar, and baz before sending to FTS5 MATCH.",
            tags=["fts5", "foo", "bar"],
        )
        add_memory(
            conn,
            category="successful_solutions",
            title="Second foo bar entry",
            content="Additional long context " + ("word " * 120),
            tags=["foo"],
        )

        # Malicious/malformed FTS5 syntax must NOT raise OperationalError.
        nasty_queries = [
            'foo:bar (baz) OR NOT "unclosed* [brackets]^',
            'title:foo NEAR/5 "bar" )(',
            '--- +++ *** ::: ""',
        ]
        hits = search_memory(conn, nasty_queries[0], limit=5)
        assert len(hits) >= 1
        assert "foo" in hits[0].content.lower()

        hits_near = search_memory(conn, nasty_queries[1], limit=5)
        assert len(hits_near) >= 1

        # Punctuation-only query returns empty safely without crashing.
        assert search_memory(conn, nasty_queries[2], limit=5) == []

        # Token budget capping keeps response within budget.
        capped = search_memory(conn, "foo bar", limit=5, token_budget=20)
        assert len(capped) == 1
        assert len(capped[0].content) <= 80
    finally:
        conn.close()


def test_staleness_demotion_revalidation_and_mem0_audit_trail(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "mem_stale.db")
    conn = connect(db_path)
    try:
        active_entry = add_memory(
            conn,
            category="scientific_knowledge",
            title="Plaquette Stabilizer Bound",
            content="Verify plaquette parity check over GF(2) matrices.",
            tags=["plaquette", "gf2"],
        )

        # Stale entry 1: explicit status='stale'.
        explicit_stale = add_memory(
            conn,
            category="scientific_knowledge",
            title="Plaquette Stabilizer Bound Legacy",
            content="Verify plaquette parity check over GF(2) matrices.",
            tags=["plaquette", "gf2"],
            status="stale",
        )

        # Stale entry 2: elapsed stale_after_s via backdated timestamp.
        old_ts = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
        ttl_stale = add_memory(
            conn,
            category="scientific_knowledge",
            title="Plaquette Stabilizer TTL Aged",
            content="Old plaquette calibration note requiring revalidation.",
            tags=["plaquette"],
            stale_after_s=60,
            created_at=old_ts,
        )

        hits = search_memory(conn, "plaquette parity gf2", limit=5)
        by_id = {h.id: h for h in hits}
        assert by_id[active_entry.id].is_stale is False
        assert by_id[explicit_stale.id].is_stale is True
        assert by_id[ttl_stale.id].is_stale is True
        # Identical text/confidence except staleness: 0.35x demotion puts active strictly ahead.
        assert by_id[active_entry.id].score > by_id[explicit_stale.id].score
        assert by_id[explicit_stale.id].score == pytest.approx(
            by_id[active_entry.id].score * 0.35, rel=0.05
        )

        stale_list = list_stale_memories(conn)
        stale_ids = {e.id for e in stale_list}
        assert explicit_stale.id in stale_ids
        assert ttl_stale.id in stale_ids
        assert active_entry.id not in stale_ids

        # Revalidate explicit_stale and ttl_stale.
        reval_1 = revalidate_memory(
            conn,
            explicit_stale.id,
            note="Verified against osiris-qec GF(2) suite",
            actor_id="auditor-1",
        )
        assert reval_1.status == "active"
        assert reval_1.is_stale is False
        assert reval_1.revalidated_at is not None

        reval_2 = revalidate_memory(conn, ttl_stale.id, note="TTL refreshed")
        assert reval_2.is_stale is False
        assert list_stale_memories(conn) == []

        # Update & delete to test full Mem0-style audit trail.
        updated = update_memory(
            conn,
            active_entry.id,
            content="Verify plaquette parity check over GF(2) matrices (updated).",
            actor_id="engineer-1",
        )
        assert "updated" in updated.content
        assert delete_memory(conn, ttl_stale.id, actor_id="operator") is True

        # Deleted entry is removed from search results.
        after_delete_ids = {h.id for h in search_memory(conn, "plaquette calibration", limit=10)}
        assert ttl_stale.id not in after_delete_ids

        hist_reval = get_history(conn, explicit_stale.id)
        assert [ev.event for ev in hist_reval] == ["ADD", "REVALIDATE"]
        assert "osiris-qec GF(2)" in (hist_reval[1].new_content or "")
        assert hist_reval[1].actor_id == "auditor-1"

        hist_active = get_history(conn, active_entry.id)
        assert [ev.event for ev in hist_active] == ["ADD", "UPDATE"]

        hist_deleted = get_history(conn, ttl_stale.id)
        assert [ev.event for ev in hist_deleted] == ["ADD", "REVALIDATE", "DELETE"]
        assert hist_deleted[-1].is_deleted is True
    finally:
        conn.close()


def test_pre_work_retriever_hook_and_experience_promotion(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "mem_hook.db")
    conn = connect(db_path)
    try:
        register_memory_pre_work_retriever()
        assert get_pre_work_retriever() is pre_work_retriever

        exp = record_experience(
            conn,
            agent_id="agent_sec_test",
            task_type="sandbox_parsing",
            context_summary="Parse binary_search edge cases",
            action_summary="Added empty list guard before midpoint calculation",
            outcome="passed",
            score=0.95,
            capability_class="deterministic_verification",
            lesson_learned="Always guard empty input sequences in binary_search.",
            promote_to_memory=True,
            tags=["binary_search", "guard"],
        )
        assert exp.promoted_memory_id is not None

        pre_hits = retrieve_pre_work_context(conn, "binary_search empty sequence guard", limit=3)
        assert len(pre_hits) >= 1
        assert pre_hits[0]["id"] == exp.promoted_memory_id
        assert "bm25f_score" in pre_hits[0]
        assert "rrf_score" in pre_hits[0]

        router = InferenceRouter(
            conn,
            fixture_provider=FixtureInferenceProvider(default_response="ok"),
        )
        resp = router.infer(
            InferenceRequest(prompt="Implement binary_search safely"),
            provider="fixture",
            with_memory=True,
        )
        assert exp.promoted_memory_id in resp.metadata.get("memory_hit_ids", [])
    finally:
        conn.close()


def test_memory_cli_subcommands(tmp_path: Path, capsys) -> None:
    db_path = tmp_path / "mem_cli.db"
    assert (
        horus_cli_main(
            [
                "memory",
                "add",
                "--category",
                "operator_objectives",
                "--title",
                "CLI Memory Test",
                "--content",
                "Preserve horus architecture decisions across CLI invocations.",
                "--tags",
                "cli,architecture",
                "--status",
                "stale",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    added = json.loads(capsys.readouterr().out)
    entry_id = added["id"]
    assert added["is_stale"] is True

    assert horus_cli_main(["memory", "stale", "--db", str(db_path), "--json"]) == 0
    stale_out = json.loads(capsys.readouterr().out)
    assert any(e["id"] == entry_id for e in stale_out["entries"])

    assert (
        horus_cli_main(
            [
                "memory",
                "revalidate",
                entry_id,
                "--note",
                "CLI revalidation check",
                "--db",
                str(db_path),
                "--json",
            ]
        )
        == 0
    )
    reval_out = json.loads(capsys.readouterr().out)
    assert reval_out["status"] == "active"
    assert reval_out["is_stale"] is False

    assert horus_cli_main(["memory", "search", "architecture CLI", "--db", str(db_path), "--json"]) == 0
    search_out = json.loads(capsys.readouterr().out)
    assert search_out["count"] >= 1
    assert search_out["hits"][0]["id"] == entry_id

    assert horus_cli_main(["memory", "history", entry_id, "--db", str(db_path), "--json"]) == 0
    hist_out = json.loads(capsys.readouterr().out)
    assert [ev["event"] for ev in hist_out["events"]] == ["ADD", "REVALIDATE"]
