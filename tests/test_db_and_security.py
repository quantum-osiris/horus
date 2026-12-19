# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for SQLite schema integrity triggers, FTS5 retrieval, SafePathGuard, and ASTFirewall."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from horus.config import quote_fts5_query, retrieve_pre_work_context
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.security import ASTFirewall, ASTFirewallViolation, SafePathError, SafePathGuard


def _seed_thoth_basics(conn: sqlite3.Connection) -> None:
    ts = utc_now_iso()
    conn.execute(
        "INSERT INTO thoth_knowledge VALUES ('k1','py-basics','Python Basics','programming','Basics',?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO thoth_skills VALUES ('s1','two-fer','Two Fer','k1','foundations','Two-fer skill')"
    )
    conn.execute(
        "INSERT INTO thoth_courses VALUES ('c1','py-foundations','Python Foundations','Intro','','{}',?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO thoth_lessons VALUES ('l1','c1','lesson-1','Lesson 1',1,'s1','Content')"
    )
    conn.execute(
        """
        INSERT INTO thoth_laboratories
        VALUES ('lab1','c1','l1','lab-two-fer','Two Fer Lab','md','starter','tests','heldout','ref','','')
        """
    )
    conn.execute(
        "INSERT INTO thoth_examinations VALUES ('ex1','c1','exam-1','Exam 1',0.8,'[\"lab1\"]')"
    )
    conn.commit()


def test_db_pragmas_and_schema(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        bt = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        assert fk == 1
        assert bt == 5000
        assert jm.lower() == "wal"

        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        expected = {
            "inference_receipts",
            "thoth_knowledge",
            "thoth_skills",
            "thoth_courses",
            "thoth_lessons",
            "thoth_laboratories",
            "thoth_lab_runs",
            "thoth_examinations",
            "thoth_exam_attempts",
            "thoth_qualifications",
            "thoth_degrees",
            "thoth_professional_experience",
            "workforce_agents",
            "workforce_assessments",
            "workforce_competencies",
            "workforce_positions",
            "workforce_hires",
            "workforce_execution_permissions",
            "workforce_assignments",
            "workforce_evaluations",
            "memory_entries",
            "memory_fts",
            "memory_history",
            "experience_records",
        }
        assert expected.issubset(tables)
    finally:
        conn.close()


def test_sqlite_anti_fixture_and_update_bypass_triggers(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "triggers.db")
    conn = connect(db_path)
    try:
        _seed_thoth_basics(conn)
        ts = utc_now_iso()

        # Receipt CHECK invariant: fixture provider cannot claim deterministic_verification.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO inference_receipts VALUES
                ('r_bad','fixture','m','deterministic_verification',0,'a','b','{}','ok',1,'{}',?)
                """,
                (ts,),
            )

        r_fix = record_inference_receipt(
            conn,
            provider="fixture",
            model="fixture-echo-v1",
            capability_class="fixture_driven",
            is_fixture=True,
            request_payload={"prompt": "test"},
            response_text="ok",
            latency_ms=1,
        )
        r_det = record_inference_receipt(
            conn,
            provider="deterministic",
            model="deterministic-verifier",
            capability_class="deterministic_verification",
            is_fixture=False,
            request_payload={"prompt": "verify"},
            response_text="ok",
            latency_ms=1,
        )
        # TEST-CONSTRUCTED live_inference authorship receipt (no real model involved).
        r_live = record_inference_receipt(
            conn,
            provider="ollama",
            model="gemma3:1b",
            capability_class="live_inference",
            is_fixture=False,
            request_payload={"prompt": "test-constructed live receipt", "test_constructed": True},
            response_text="ok",
            latency_ms=1,
            metadata={
                "test_constructed": True,
                "runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "b" * 64},
            },
        )

        # Fixture receipt cannot be laundered into deterministic lab_run or exam_attempt.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_lab_runs VALUES
                ('lr_bad','lab1','subj1','code','sha',1,1,1,'','',1,'deterministic_verification',0,?,'{}',?)
                """,
                (r_fix, ts),
            )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_exam_attempts VALUES
                ('att_bad','ex1','subj1',1.0,1,'deterministic_verification',0,?,'{}',?)
                """,
                (r_fix, ts),
            )

        # Valid fixture exam attempt & valid deterministic exam attempt.
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_fix','ex1','subj1',1.0,1,'fixture_driven',1,?,'{}',?)
            """,
            (r_fix, ts),
        )
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_det_fail','ex1','subj1',0.2,0,'deterministic_verification',0,?,'{}',?)
            """,
            (r_det, ts),
        )
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_det_pass','ex1','subj1',1.0,1,'deterministic_verification',0,?,'{}',?)
            """,
            (r_det, ts),
        )
        # A live_inference attempt must be backed by a live authorship receipt, not a grader receipt.
        with pytest.raises(sqlite3.IntegrityError, match="authorship receipt"):
            conn.execute(
                """
                INSERT INTO thoth_exam_attempts VALUES
                ('att_live_forged','ex1','subj1',1.0,1,'live_inference',0,?,'{}',?)
                """,
                (r_det, ts),
            )
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_live_pass','ex1','subj1',1.0,1,'live_inference',0,?,'{}',?)
            """,
            (r_live, ts),
        )
        conn.commit()

        # Fixture attempt cannot issue verified_credential qualification.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_qualifications VALUES
                ('q_bad','subj1','s1','att_fix','verified_credential','fixture_driven',1,1.0,?)
                """,
                (ts,),
            )
        # Failed deterministic attempt cannot issue verified_credential qualification.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_qualifications VALUES
                ('q_bad2','subj1','s1','att_det_fail','verified_credential','deterministic_verification',0,0.2,?)
                """,
                (ts,),
            )

        # Insert non_credentialed_fixture qualification, then verify UPDATE bypass fails!
        conn.execute(
            """
            INSERT INTO thoth_qualifications VALUES
            ('q_fix','subj1','s1','att_fix','non_credentialed_fixture','fixture_driven',1,1.0,?)
            """,
            (ts,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE thoth_qualifications
                SET credential_tier='verified_credential', is_fixture=0, capability_class='deterministic_verification'
                WHERE id='q_fix'
                """
            )
        conn.rollback()

        # Passed non-fixture but NON-live (deterministically graded operator) attempt cannot
        # back a verified_credential qualification or degree, whatever class the row claims.
        for claimed_cap in ("deterministic_verification", "live_inference"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO thoth_qualifications VALUES
                    ('q_det_bad','subj1','s1','att_det_pass','verified_credential',?,0,1.0,?)
                    """,
                    (claimed_cap, ts),
                )
        conn.rollback()

        # Insert valid verified qualification (model-authored live_inference attempt).
        conn.execute(
            """
            INSERT INTO thoth_qualifications VALUES
            ('q_ok','subj1','s1','att_live_pass','verified_credential','live_inference',0,1.0,?)
            """,
            (ts,),
        )

        # Degree blocked if referencing non-credentialed qualification or fixture attempt.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO thoth_degrees VALUES
                ('d_bad','subj1','c1','att_det_pass','["q_fix"]','Python Cert','verified_credential','deterministic_verification',0,?)
                """,
                (ts,),
            )
        with pytest.raises(sqlite3.IntegrityError, match="live_inference"):
            conn.execute(
                """
                INSERT INTO thoth_degrees VALUES
                ('d_det_bad','subj1','c1','att_det_pass','["q_ok"]','Python Cert','verified_credential','live_inference',0,?)
                """,
                (ts,),
            )
        conn.execute(
            """
            INSERT INTO thoth_degrees VALUES
            ('d_fix','subj1','c1','att_fix','["q_fix"]','Fixture Cert','non_credentialed_fixture','fixture_driven',1,?)
            """,
            (ts,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE thoth_degrees
                SET credential_tier='verified_credential', is_fixture=0, capability_class='deterministic_verification'
                WHERE id='d_fix'
                """
            )
        conn.rollback()

        # Workforce fixture guard triggers: agent, assessment, competency, hire, permission.
        conn.execute(
            """
            INSERT INTO workforce_agents VALUES
            ('subj1','Agent One','python-dev','gemma3:1b','ollama','{}','qualified','hash1',?,?)
            """,
            (ts, ts),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_assessments VALUES
                ('as_bad','subj1','baseline',1.0,1,'deterministic_verification',0,?,'{}',?)
                """,
                (r_fix, ts),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_competencies VALUES
                ('comp_bad','subj1','two-fer',1.0,'q_fix','verified_credential','deterministic_verification',0,?)
                """,
                (ts,),
            )
        conn.execute(
            """
            INSERT INTO workforce_competencies VALUES
            ('comp_fix','subj1','two-fer',1.0,'q_fix','non_credentialed_fixture','fixture_driven',1,?)
            """,
            (ts,),
        )
        conn.commit()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE workforce_competencies
                SET credential_tier='verified_credential', is_fixture=0, capability_class='deterministic_verification'
                WHERE id='comp_fix'
                """
            )
        conn.rollback()

        conn.execute(
            """
            INSERT INTO workforce_competencies VALUES
            ('comp_ok','subj1','two-fer',1.0,'q_ok','verified_credential','live_inference',0,?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO workforce_positions VALUES
            ('pos_prod','Prod Eng','[{"skill":"two-fer","min_proficiency":0.8}]',0.8,0,?)
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO workforce_positions VALUES
            ('pos_sand','Sandbox Eng','[{"skill":"two-fer","min_proficiency":0.8}]',0.8,1,?)
            """,
            (ts,),
        )

        # Fixture competency cannot be hired into allow_fixture_hire=0 position.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_hires VALUES
                ('h_bad','subj1','pos_prod','production_qualified','["comp_fix"]',?,'active')
                """,
                (ts,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_hires VALUES
                ('h_bad2','subj1','pos_prod','fixture_sandbox_only','["comp_fix"]',?,'active')
                """,
                (ts,),
            )

        # Fixture sandbox hire allowed only on allow_fixture_hire=1 and denied execute_assignment.
        conn.execute(
            """
            INSERT INTO workforce_hires VALUES
            ('h_sand','subj1','pos_sand','fixture_sandbox_only','["comp_fix"]',?,'active')
            """,
            (ts,),
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_execution_permissions VALUES
                ('p_bad','subj1','h_sand','execute_assignment','admin',1,?,NULL)
                """,
                (ts,),
            )

        # Valid production hire and permission.
        conn.execute(
            """
            INSERT INTO workforce_hires VALUES
            ('h_ok','subj1','pos_prod','production_qualified','["comp_ok"]',?,'active')
            """,
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO workforce_execution_permissions VALUES
            ('p_ok','subj1','h_ok','execute_assignment','admin',1,?,NULL)
            """,
            (ts,),
        )
        conn.commit()
    finally:
        conn.close()


def test_memory_fts_sync_quoting_and_staleness(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "memory.db")
    conn = connect(db_path)
    try:
        now = datetime.now(timezone.utc)
        old_ts = (now - timedelta(hours=2)).isoformat()
        fresh_ts = now.isoformat()

        conn.execute(
            """
            INSERT INTO memory_entries
            (id, category, title, content, source_ref, tags_json, confidence, status, stale_after_s, revalidated_at, created_at, updated_at)
            VALUES
            ('m_fresh','successful_solutions','SQLite WAL Guide','Enable WAL mode and foreign_keys for concurrency','docs/db.md','["sqlite","wal"]',1.0,'active',3600,?,?,?)
            """,
            (fresh_ts, fresh_ts, fresh_ts),
        )
        conn.execute(
            """
            INSERT INTO memory_entries
            (id, category, title, content, source_ref, tags_json, confidence, status, stale_after_s, revalidated_at, created_at, updated_at)
            VALUES
            ('m_stale','engineering_decisions','SQLite WAL Note','Enable WAL mode and foreign_keys for concurrency','docs/old.md','["sqlite"]',1.0,'active',60,?,?,?)
            """,
            (old_ts, old_ts, old_ts),
        )
        conn.commit()

        # FTS5 punctuation-heavy query must not raise syntax error.
        assert quote_fts5_query('sqlite: (WAL) "OR" ***') == '"sqlite" OR "WAL" OR "OR"'
        assert quote_fts5_query("*** :::") == ""
        assert retrieve_pre_work_context(conn, "*** :::") == []

        hits = retrieve_pre_work_context(conn, 'sqlite: (WAL) "concurrency" ???')
        assert [h["id"] for h in hits] == ["m_fresh", "m_stale"]
        assert hits[0]["is_stale"] is False
        assert hits[1]["is_stale"] is True
        assert hits[1]["score"] < hits[0]["score"]

        # Superseded status removes entry from memory_fts via AFTER UPDATE trigger.
        conn.execute("UPDATE memory_entries SET status='superseded' WHERE id='m_fresh'")
        conn.commit()
        hits_after = retrieve_pre_work_context(conn, "SQLite WAL")
        assert [h["id"] for h in hits_after] == ["m_stale"]
    finally:
        conn.close()


def test_safe_path_guard(tmp_path: Path) -> None:
    ws = tmp_path / "workspace"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (ws / "src").mkdir()
    safe_file = ws / "src" / "app.py"
    safe_file.write_text("print('ok')\n", encoding="utf-8")

    secret_outside = outside / "secret.txt"
    secret_outside.write_text("top-secret", encoding="utf-8")
    escape_link = ws / "src" / "escape"
    escape_link.symlink_to(outside)

    guard = SafePathGuard(ws)
    assert guard.resolve_safe("src/app.py") == safe_file.resolve()
    assert guard.is_safe("src/new_file.py") is True

    with pytest.raises(SafePathError):
        guard.resolve_safe("../outside/secret.txt")
    with pytest.raises(SafePathError):
        guard.resolve_safe("src/escape/secret.txt")

    for bad_secret in (
        ".env",
        ".env.local",
        "config/apikey_prod.json",
        "certs/server.pem",
        "certs/private.key",
        "vault/key.age",
        "ssh/id_ed25519",
        ".bash_history",
        ".netrc",
    ):
        assert guard.is_safe(bad_secret) is False


def test_ast_firewall_strict_sandbox() -> None:
    fw = ASTFirewall(mode="strict_sandbox")
    ok = fw.scan(
        "import math\nfrom collections import Counter\ndef solve(x):\n    return math.gcd(x, 12)\n"
    )
    assert ok.allowed is True
    assert ok.violations == []

    bad_snippets = [
        "exec('print(1)')",
        "eval('1+1')",
        "compile('1', 'x', 'eval')",
        "__import__('os').system('id')",
        "open('/etc/passwd').read()",
        "import os\nos.system('id')",
        "import os as _o\n_o.popen('ls')",
        "import posix",
        "import nt",
        "import subprocess\nsubprocess.run(['ls'])",
        "import pty",
        "import importlib\nimportlib.import_module('os')",
        "from pathlib import Path\nPath('.').read_text()",
        "import shutil",
        "import socket",
        "import ctypes",
        "import sys\nsys.modules['os'] = None",
        "import sys as s\ns._getframe()",
        "from sys import exit\nexit(0)",
        "getattr(object, '__subclasses__')()",
        "from math import *\nsin(0)",
        "x = eval\nx('1')",
        "def broken(:",
    ]
    for snippet in bad_snippets:
        res = fw.scan(snippet)
        assert res.allowed is False, f"Expected ASTFirewall to block: {snippet}"
        with pytest.raises(ASTFirewallViolation):
            fw.check(snippet)
