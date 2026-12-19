# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for three high-severity review findings (reviewed at 186bb87).

1. ``INSERT OR REPLACE`` (and DELETE + re-INSERT) rewrote an existing ``inference_receipts``
   row, bypassing the BEFORE UPDATE immutability triggers and laundering a fixture receipt
   into a ``live_inference`` one that could back a ``verified_credential``.
2. The SQLite live-authorship trigger accepted any ``ollama``/``litert_lm`` live receipt,
   with no runtime attestation, so a hand-written receipt could mint a credential in SQL.
3. ``HORUS_ALLOW_GPU_CONTEND=1`` had no effect through ``InferenceRouter`` or the CLIs,
   because every layer passed ``allow_gpu_contend=False`` instead of leaving it unset.

Receipts below are TEST-CONSTRUCTED; no model, network or GPU is involved (the Ollama
endpoint is the loopback ``MockOllamaServer``).
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest

from horus.cli import build_parser, main
from horus.db import SCHEMA_SQL, connect, init_db, record_inference_receipt
from horus.inference.router import InferenceRouter
from horus.thoth.catalog import seed_python_foundations

from authorship_helpers import record_test_live_receipt


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _seeded(tmp_path: Path, name: str) -> tuple[sqlite3.Connection, str, str, Path]:
    db_path = Path(init_db(tmp_path / name))
    conn = connect(db_path)
    seed_python_foundations(conn, compile_bundles=False)
    exam_id = conn.execute("SELECT id FROM thoth_examinations ORDER BY id LIMIT 1").fetchone()[0]
    skill_id = conn.execute("SELECT id FROM thoth_skills ORDER BY id LIMIT 1").fetchone()[0]
    return conn, str(exam_id), str(skill_id), db_path


def _fixture_receipt(conn: sqlite3.Connection) -> str:
    return record_inference_receipt(
        conn,
        provider="fixture",
        model="fixture-model",
        capability_class="fixture_driven",
        is_fixture=True,
        request_payload={"prompt": "TEST-CONSTRUCTED fixture"},
        response_text="def f():\n    return 1\n",
        latency_ms=1,
    )


def _replace_as_live(conn: sqlite3.Connection, receipt_id: str) -> None:
    """Rewrite an existing receipt row as a live ollama receipt with INSERT OR REPLACE."""
    row = dict(
        conn.execute("SELECT * FROM inference_receipts WHERE receipt_id = ?", (receipt_id,)).fetchone()
    )
    row.update(provider="ollama", capability_class="live_inference", is_fixture=0)
    cols = ", ".join(row)
    marks = ", ".join("?" for _ in row)
    conn.execute(f"INSERT OR REPLACE INTO inference_receipts ({cols}) VALUES ({marks})", tuple(row.values()))


def _insert_attempt(
    conn: sqlite3.Connection, attempt_id: str, exam_id: str, receipt_id: str, *, cap: str, is_fixture: int
) -> None:
    conn.execute(
        """
        INSERT INTO thoth_exam_attempts (
            id, exam_id, subject_id, score, passed, capability_class, is_fixture,
            receipt_id, grading_report_json, created_at
        ) VALUES (?, ?, 'subject-x', 1.0, 1, ?, ?, ?, '{}', '2026-12-19T00:00:00Z')
        """,
        (attempt_id, exam_id, cap, is_fixture, receipt_id),
    )


def _hand_written_live_receipt(conn: sqlite3.Connection, metadata: dict[str, Any]) -> str:
    return record_inference_receipt(
        conn,
        provider="ollama",
        model="gemma3:1b",
        capability_class="live_inference",
        is_fixture=False,
        request_payload={"prompt": "TEST-CONSTRUCTED hand-written receipt"},
        response_text="def f():\n    return 1\n",
        latency_ms=1,
        metadata=metadata,
    )


def _attested(**overrides: Any) -> dict[str, Any]:
    att: dict[str, Any] = {
        "attested": True,
        "mock_header_detected": False,
        "model_digest": "c" * 64,
    }
    att.update(overrides)
    return {"test_constructed": True, "runtime_attestation": att}


# ---------------------------------------------------------------------------
# Finding 1: receipt immutability survives INSERT OR REPLACE and DELETE
# ---------------------------------------------------------------------------


def test_insert_or_replace_cannot_rewrite_receipt_provenance(tmp_path: Path) -> None:
    conn, exam_id, skill_id, _ = _seeded(tmp_path, "replace.db")
    try:
        rid = _fixture_receipt(conn)
        _insert_attempt(conn, "att-fixture", exam_id, rid, cap="fixture_driven", is_fixture=1)
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            _replace_as_live(conn, rid)
        conn.rollback()

        row = conn.execute(
            "SELECT provider, capability_class, is_fixture FROM inference_receipts WHERE receipt_id = ?",
            (rid,),
        ).fetchone()
        assert tuple(row) == ("fixture", "fixture_driven", 1)

        # The downstream laundering chain therefore stays closed.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE thoth_exam_attempts SET capability_class = 'live_inference', is_fixture = 0 "
                "WHERE id = 'att-fixture'"
            )
        conn.rollback()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_qualifications (
                    id, subject_id, skill_id, exam_attempt_id, credential_tier,
                    capability_class, is_fixture, score, awarded_at
                ) VALUES ('q-laundered', 'subject-x', ?, 'att-fixture', 'verified_credential',
                          'live_inference', 0, 1.0, '2026-12-19T00:00:00Z')
                """,
                (skill_id,),
            )
        conn.rollback()
    finally:
        conn.close()


def test_receipt_immutability_does_not_depend_on_connection_pragmas(tmp_path: Path) -> None:
    """A raw sqlite3 connection (no foreign_keys, no recursive_triggers) is still refused."""
    conn, exam_id, _, db_path = _seeded(tmp_path, "raw.db")
    try:
        rid = _fixture_receipt(conn)
        _insert_attempt(conn, "att-raw", exam_id, rid, cap="fixture_driven", is_fixture=1)
        conn.commit()
    finally:
        conn.close()

    raw = sqlite3.connect(str(db_path))
    raw.row_factory = sqlite3.Row
    try:
        assert raw.execute("PRAGMA foreign_keys").fetchone()[0] == 0
        assert raw.execute("PRAGMA recursive_triggers").fetchone()[0] == 0

        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            _replace_as_live(raw, rid)
        raw.rollback()

        # DELETE + re-INSERT is the two-statement form of the same rewrite.
        with pytest.raises(sqlite3.IntegrityError, match="cannot be deleted"):
            raw.execute("DELETE FROM inference_receipts WHERE receipt_id = ?", (rid,))
        raw.rollback()

        assert raw.execute(
            "SELECT capability_class FROM inference_receipts WHERE receipt_id = ?", (rid,)
        ).fetchone()[0] == "fixture_driven"
    finally:
        raw.close()


def test_new_receipt_inserts_are_unaffected(tmp_path: Path) -> None:
    conn, _, _, _ = _seeded(tmp_path, "insert_ok.db")
    try:
        first = _fixture_receipt(conn)
        second = _fixture_receipt(conn)
        assert first != second
        # A plain duplicate INSERT still fails (primary key), as before.
        with pytest.raises(sqlite3.IntegrityError):
            row = dict(conn.execute("SELECT * FROM inference_receipts WHERE receipt_id = ?", (first,)).fetchone())
            cols = ", ".join(row)
            conn.execute(
                f"INSERT INTO inference_receipts ({cols}) VALUES ({', '.join('?' for _ in row)})",
                tuple(row.values()),
            )
        conn.rollback()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Finding 2: live authorship in SQLite requires a runtime-attested receipt
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "metadata",
    [
        pytest.param({}, id="no_runtime_attestation"),
        pytest.param({"runtime_attestation": "yes"}, id="attestation_not_object"),
        pytest.param(_attested(attested=False), id="attested_false"),
        pytest.param(_attested(attested=1), id="attested_integer_not_true"),
        pytest.param(_attested(attested="true"), id="attested_string_not_true"),
        pytest.param(_attested(mock_header_detected=True), id="mock_header_detected"),
        pytest.param(_attested(model_digest=""), id="missing_digest"),
        pytest.param(_attested(model_digest="z" * 64), id="non_hex_digest"),
        pytest.param(_attested(model_digest="c" * 63), id="short_digest"),
    ],
)
def test_live_attempt_rejects_unattested_receipt(tmp_path: Path, metadata: dict[str, Any]) -> None:
    conn, exam_id, skill_id, _ = _seeded(tmp_path, "unattested.db")
    try:
        rid = _hand_written_live_receipt(conn, metadata)
        with pytest.raises(sqlite3.IntegrityError, match="runtime-attested"):
            _insert_attempt(conn, "att-hand", exam_id, rid, cap="live_inference", is_fixture=0)
        conn.rollback()

        # Same via UPDATE: an unverified attempt cannot be promoted to live_inference.
        _insert_attempt(conn, "att-unverified", exam_id, rid, cap="unverified", is_fixture=0)
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError, match="runtime-attested"):
            conn.execute(
                "UPDATE thoth_exam_attempts SET capability_class = 'live_inference' WHERE id = 'att-unverified'"
            )
        conn.rollback()

        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_exam_attempts WHERE capability_class = 'live_inference'"
        ).fetchone()[0] == 0
        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_qualifications WHERE credential_tier = 'verified_credential'"
        ).fetchone()[0] == 0
    finally:
        conn.close()


def test_live_attempt_accepts_attested_receipt(tmp_path: Path) -> None:
    conn, exam_id, _, _ = _seeded(tmp_path, "attested.db")
    try:
        # Digest only at the top level of metadata is accepted, matching grader.verify_receipt_attestation.
        top_level = {"test_constructed": True, "model_digest": "D" * 64,
                     "runtime_attestation": {"attested": True, "mock_header_detected": False}}
        for i, rid in enumerate(
            (
                record_test_live_receipt(conn, "def f():\n    return 1\n", lab_slug="lab-two-fer"),
                _hand_written_live_receipt(conn, top_level),
            )
        ):
            _insert_attempt(conn, f"att-ok-{i}", exam_id, rid, cap="live_inference", is_fixture=0)
        conn.commit()
        assert conn.execute(
            "SELECT COUNT(*) FROM thoth_exam_attempts WHERE capability_class = 'live_inference'"
        ).fetchone()[0] == 2
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Migration: databases created before this change get the new triggers from init_db
# ---------------------------------------------------------------------------

NEW_TRIGGERS = (
    "trg_receipt_block_rewrite_insert",
    "trg_receipt_block_delete",
    "trg_exam_attempt_live_attestation_insert",
    "trg_exam_attempt_live_attestation_update",
)


def test_init_db_installs_new_triggers_on_existing_database(tmp_path: Path) -> None:
    db_path = tmp_path / "legacy.db"
    legacy = sqlite3.connect(str(db_path))
    try:
        legacy.executescript(SCHEMA_SQL)
        for name in NEW_TRIGGERS:
            legacy.execute(f"DROP TRIGGER IF EXISTS {name}")
        legacy.commit()
        assert legacy.execute(
            f"SELECT COUNT(*) FROM sqlite_master WHERE type = 'trigger' AND name IN ({','.join('?' * len(NEW_TRIGGERS))})",
            NEW_TRIGGERS,
        ).fetchone()[0] == 0
    finally:
        legacy.close()

    init_db(db_path)
    conn = connect(db_path)
    try:
        present = {
            r[0]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'").fetchall()
        }
        assert set(NEW_TRIGGERS) <= present
        rid = _fixture_receipt(conn)
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            _replace_as_live(conn, rid)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Finding 3: HORUS_ALLOW_GPU_CONTEND=1 reaches Ollama when no flag is given
# ---------------------------------------------------------------------------


def test_router_honors_env_override_when_flag_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HORUS_ALLOW_GPU_CONTEND", "1")
    assert InferenceRouter().ollama.allow_gpu_contend is True
    # An explicit False from a programmatic caller still wins over the environment.
    assert InferenceRouter(allow_gpu_contend=False).ollama.allow_gpu_contend is False

    monkeypatch.setenv("HORUS_ALLOW_GPU_CONTEND", "0")
    assert InferenceRouter().ollama.allow_gpu_contend is False
    monkeypatch.delenv("HORUS_ALLOW_GPU_CONTEND")
    assert InferenceRouter().ollama.allow_gpu_contend is False


@pytest.mark.parametrize(
    "argv",
    [
        ["doctor"],
        ["infer", "--prompt", "x"],
        ["serve"],
        ["thoth", "run-lab", "lab-two-fer", "--subject", "s", "--code-file", "x.py"],
        ["thoth", "grade-exam", "exam-x", "--subject", "s", "--submission-dir", "d"],
        ["workforce", "assess", "--agent", "a"],
        ["workforce", "educate", "--agent", "a", "--course", "c", "--code-dir", "d"],
        ["workforce", "examine", "--agent", "a", "--exam", "e", "--submission-dir", "d"],
    ],
)
def test_cli_gpu_contend_flag_is_unset_unless_given(argv: list[str]) -> None:
    parser = build_parser()
    assert parser.parse_args(argv).allow_gpu_contend is None
    assert parser.parse_args([*argv, "--allow-gpu-contend"]).allow_gpu_contend is True


def test_cli_infer_honors_env_override(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], mock_ollama_factory
) -> None:
    db = str(tmp_path / "cli.db")
    with mock_ollama_factory(tags=["gemma3:1b"], resident=["qwen3-8b-16k:latest"]) as srv:
        monkeypatch.setenv("HORUS_OLLAMA_HOST", srv.base_url)
        argv = ["infer", "--provider", "ollama", "--model", "gemma3:1b", "--prompt", "hi", "--db", db, "--json"]

        # Without the override the GPU guard blocks (unchanged behaviour).
        assert main(argv) == 2
        assert "qwen3-8b-16k:latest" in capsys.readouterr().out

        # With HORUS_ALLOW_GPU_CONTEND=1 and no flag, the documented override takes effect.
        monkeypatch.setenv("HORUS_ALLOW_GPU_CONTEND", "1")
        assert main(argv) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["provider"] == "ollama"
        # MockOllamaServer is labelled honestly; contention override never upgrades provenance.
        assert payload["capability_class"] == "fixture_driven"
