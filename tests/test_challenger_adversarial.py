# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Gate-2 adversarial & boundary regression tests for Project HORUS."""

from __future__ import annotations

import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from horus.cli import main as horus_cli_main
from horus.config import retrieve_pre_work_context
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.ollama import OllamaInferenceProvider
from horus.inference.router import InferenceRouter
from horus.memory.service import add_memory, search_memory
from horus.security import ASTFirewall, ASTFirewallViolation, SafePathError, SafePathGuard
from horus.server import validate_loopback_host
from horus.thoth.catalog import PYTHON_FOUNDATIONS_EXAM_SLUG, seed_python_foundations
from horus.thoth.catalog_data.python_foundations import PYTHON_FOUNDATIONS_EXERCISES
from horus.thoth.grader import grade_examination
from horus.thoth.sandbox import run_in_sandbox
from horus.thoth.service import (
    FixtureCredentialBlockedError,
    award_degree,
    grade_exam,
    issue_qualification,
    list_credentials,
)
from horus.workforce.permissions import PermissionDeniedError, grant_permission, require_permission
from horus.workforce.service import (
    assign_agent,
    create_position,
    evaluate_assignment,
    examine_agent,
    hire_agent,
    qualify_agent,
    recruit_agent,
)

from authorship_helpers import live_receipts_for


def _two_fer_test_code() -> str:
    return (
        "import unittest\n"
        "from two_fer import two_fer\n"
        "class T(unittest.TestCase):\n"
        "    def test_ok(self):\n"
        "        self.assertEqual(two_fer(), 'One for you, one for me.')\n"
    )


# ---------------------------------------------------------------------------
# 1. Sandbox & ASTFirewall Bypass Probes (including Regression Tests for Bugs)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "label,snippet",
    [
        (
            "generator_gi_frame_f_builtins",
            "def _g():\n    yield 1\ng = _g()\nb = g.gi_frame.f_builtins\nb['__import__']('os').getcwd()\n",
        ),
        (
            "traceback_tb_frame_f_builtins",
            "try:\n    1 / 0\nexcept ZeroDivisionError as e:\n    e.__traceback__.tb_frame.f_builtins['__import__']('os').getcwd()\n",
        ),
        (
            "sys_subscript_getframe",
            "import sys\ns = (sys,)[0]\ns._getframe(0).f_builtins['__import__']('os').getcwd()\n",
        ),
        (
            "sys_dict_alias_modules",
            "import sys\nd = {'s': sys}\nd['s'].modules['os'].system('id')\n",
        ),
        (
            "dunder_getattribute_class",
            "cls = ().__getattribute__('__class__')\n",
        ),
        (
            "underscore_posixsubprocess",
            "import _posixsubprocess\n",
        ),
        (
            "underscore_socket",
            "import _socket\n",
        ),
        (
            "underscore_ctypes",
            "import _ctypes\n",
        ),
        (
            "codecs_open",
            "import codecs\ncodecs.open('/etc/hostname').read()\n",
        ),
        (
            "linecache_getline",
            "import linecache\nlinecache.getline('/etc/hostname', 1)\n",
        ),
        (
            "glob_glob",
            "import glob\nglob.glob('/etc/*')\n",
        ),
        (
            "sqlite3_connect",
            "import sqlite3\nsqlite3.connect(':memory:')\n",
        ),
        (
            "platform_os_escape",
            "import platform\n_ = platform.os.name\n",
        ),
        (
            "logging_os_escape",
            "import logging\n_ = logging.os.name\n",
        ),
    ],
)
def test_ast_firewall_blocks_creative_bypasses(label: str, snippet: str) -> None:
    fw = ASTFirewall(mode="strict_sandbox")
    res = fw.scan(snippet)
    assert res.allowed is False, f"ASTFirewall bypass [{label}] was unexpectedly allowed!"
    with pytest.raises(ASTFirewallViolation):
        fw.check(snippet)


def test_sandbox_blocks_frame_introspection_exploit_execution() -> None:
    exploit = (
        "def two_fer(name='you'):\n"
        "    def _g():\n"
        "        yield 1\n"
        "    g = _g()\n"
        "    b = g.gi_frame.f_builtins\n"
        "    _ = b['__import__']('os').getcwd()\n"
        "    return f'One for {name}, one for me.'\n"
    )
    res = run_in_sandbox(exploit, _two_fer_test_code(), module_name="two_fer")
    assert res.passed is False
    assert len(res.ast_violations) > 0


def test_sandbox_enforces_clean_timeout_on_toplevel_and_function_loops() -> None:
    for loop_code in (
        "while True:\n    pass\n",
        "def two_fer(name='you'):\n    while True:\n        pass\n",
    ):
        t0 = time.monotonic()
        res = run_in_sandbox(loop_code, _two_fer_test_code(), module_name="two_fer", timeout_s=1)
        elapsed = time.monotonic() - t0
        assert res.passed is False
        assert res.timed_out is True
        assert res.score == 0.0
        assert elapsed < 5.0


# ---------------------------------------------------------------------------
# 2. Fixture-Laundering & SQLite Trigger Probes
# ---------------------------------------------------------------------------


def test_grade_examination_preserves_fixture_provenance_without_receipt_id(tmp_path: Path) -> None:
    """Regression: grade_examination(..., source_is_fixture=True, source_receipt_id=None) must NOT launder."""
    db_path = init_db(tmp_path / "grader_launder.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        attempt = grade_examination(
            conn,
            exam_slug=PYTHON_FOUNDATIONS_EXAM_SLUG,
            subject_id="launder_probe",
            code_by_lab=sols,
            source_receipt_id=None,
            source_capability_class="fixture_driven",
            source_is_fixture=True,
        )
        assert attempt.passed is True
        assert attempt.capability_class == "fixture_driven"
        assert attempt.is_fixture is True

        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id="launder_probe",
                skill_slug=PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,
                exam_attempt_id=attempt.id,
            )
    finally:
        conn.close()


def test_sqlite_blocks_fixture_receipt_mutation(tmp_path: Path) -> None:
    """Regression: DB trigger must prevent mutating a fixture receipt row into deterministic_verification."""
    db_path = init_db(tmp_path / "db_trigger_receipt.db")
    conn = connect(db_path)
    try:
        r_fix = record_inference_receipt(
            conn,
            provider="fixture",
            model="fixture-echo-v1",
            capability_class="fixture_driven",
            is_fixture=True,
            request_payload={"prompt": "fix"},
            response_text="ok",
            latency_ms=1,
        )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                UPDATE inference_receipts
                SET provider = 'deterministic',
                    capability_class = 'deterministic_verification',
                    is_fixture = 0
                WHERE receipt_id = ?
                """,
                (r_fix,),
            )
        conn.rollback()
    finally:
        conn.close()


def test_sqlite_blocks_cross_agent_qualification_and_permission_theft(tmp_path: Path) -> None:
    """Regression: DB triggers must prevent stealing another agent's verified qualification or hire."""
    db_path = init_db(tmp_path / "db_triggers_cross_agent.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        ts = utc_now_iso()
        skill_slug = PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug
        skill_id = str(
            conn.execute("SELECT id FROM thoth_skills WHERE slug = ?", (skill_slug,)).fetchone()["id"]
        )
        exam_id = str(
            conn.execute(
                "SELECT id FROM thoth_examinations WHERE slug = ?",
                (PYTHON_FOUNDATIONS_EXAM_SLUG,),
            ).fetchone()["id"]
        )

        agent_a = recruit_agent(conn, name="AgentA", role_specialization="dev", base_model="gemma3:1b")
        agent_b = recruit_agent(conn, name="AgentB", role_specialization="dev", base_model="gemma3:1b")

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
        )

        # Legitimate verified qualification for Agent A.
        conn.execute(
            """
            INSERT INTO thoth_exam_attempts VALUES
            ('att_detA', ?, ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)
            """,
            (exam_id, agent_a.agent_id, r_live, ts),
        )
        conn.execute(
            """
            INSERT INTO thoth_qualifications VALUES
            ('qual_detA', ?, ?, 'att_detA', 'verified_credential', 'live_inference', 0, 1.0, ?)
            """,
            (agent_a.agent_id, skill_id, ts),
        )
        conn.commit()

        # Agent B cannot steal Agent A's verified_credential qualification in workforce_competencies.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_competencies VALUES
                ('comp_stolen', ?, ?, 1.0, 'qual_detA', 'verified_credential', 'live_inference', 0, ?)
                """,
                (agent_b.agent_id, skill_slug, ts),
            )
        conn.rollback()

        # Agent B cannot bind an execution permission to Agent A's production hire.
        conn.execute(
            """
            INSERT INTO workforce_competencies VALUES
            ('comp_A', ?, ?, 1.0, 'qual_detA', 'verified_credential', 'live_inference', 0, ?)
            """,
            (agent_a.agent_id, skill_slug, ts),
        )
        pos = create_position(
            conn,
            title="Prod Role",
            required_skills=[{"skill": skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        hire_a = hire_agent(conn, agent_a.agent_id, pos.position_id)

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO workforce_execution_permissions VALUES
                ('perm_stolen', ?, ?, 'execute_assignment', 'sql_bypass', 1, ?, NULL)
                """,
                (agent_b.agent_id, hire_a.hire_id, ts),
            )
        conn.rollback()
    finally:
        conn.close()


def test_fixture_passing_all_tests_cannot_launder_credentials_or_production_hire(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "fixture_100pct.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        fixture_map = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        router = InferenceRouter(conn, fixture_provider=FixtureInferenceProvider(responses=fixture_map))
        agent = recruit_agent(conn, name="fix-100", role_specialization="dev", base_model="gemma3:1b")

        attempt = examine_agent(
            conn,
            agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            provider="fixture",
            inference_router=router,
        )
        assert attempt.passed is True
        assert attempt.score == pytest.approx(1.0)
        assert attempt.capability_class == "fixture_driven"
        assert attempt.is_fixture is True

        with pytest.raises(FixtureCredentialBlockedError):
            issue_qualification(
                conn,
                subject_id=agent.agent_id,
                skill_slug=PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug,
                exam_attempt_id=attempt.id,
            )
        with pytest.raises(FixtureCredentialBlockedError):
            award_degree(
                conn,
                subject_id=agent.agent_id,
                course_slug="python-foundations",
                exam_attempt_id=attempt.id,
            )
        with pytest.raises(FixtureCredentialBlockedError):
            qualify_agent(conn, agent.agent_id, attempt.id)

        # Even with non_credentialed_fixture explicitly created, production hire fails closed.
        qualify_agent(conn, agent.agent_id, attempt.id, allow_non_credentialed_fixture=True)
        prod_pos = create_position(
            conn,
            title="Prod Eng",
            required_skills=[{"skill": PYTHON_FOUNDATIONS_EXERCISES[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        with pytest.raises(FixtureCredentialBlockedError):
            hire_agent(conn, agent.agent_id, prod_pos.position_id)
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# 3. Permission, SafePathGuard, and Ollama Loopback/Redirect Probes
# ---------------------------------------------------------------------------


def test_permission_separation_and_fixture_sandbox_restrictions(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "perm_probes.db")
    conn = connect(db_path)
    try:
        seed_python_foundations(conn, compile_bundles=False)
        sols = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        prod_agent = recruit_agent(conn, name="prod", role_specialization="dev", base_model="gemma3:1b")
        # Model-authored attempt backed by TEST-CONSTRUCTED live_inference receipts.
        prod_att = examine_agent(
            conn,
            prod_agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            code_by_lab=sols,
            source_receipt_ids_by_lab=live_receipts_for(conn, sols),
        )
        prod_comps = qualify_agent(conn, prod_agent.agent_id, prod_att.id)
        prod_pos = create_position(
            conn,
            title="Prod",
            required_skills=[{"skill": prod_comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=False,
        )
        prod_hire = hire_agent(conn, prod_agent.agent_id, prod_pos.position_id)

        # Granting read_workspace/run_lab_sandbox still does NOT allow assign_agent.
        grant_permission(conn, prod_agent.agent_id, prod_hire.hire_id, "read_workspace")
        grant_permission(conn, prod_agent.agent_id, prod_hire.hire_id, "run_lab_sandbox")
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, prod_hire.hire_id, "proj", "No execute_assignment permission")

        # Fixture sandbox hire cannot receive propose_patch or execute_assignment.
        fix_map = {f"lab-{ex.slug}": ex.reference_solution for ex in PYTHON_FOUNDATIONS_EXERCISES}
        router = InferenceRouter(conn, fixture_provider=FixtureInferenceProvider(responses=fix_map))
        fix_agent = recruit_agent(conn, name="fix", role_specialization="dev", base_model="gemma3:1b")
        fix_att = examine_agent(
            conn,
            fix_agent.agent_id,
            PYTHON_FOUNDATIONS_EXAM_SLUG,
            provider="fixture",
            inference_router=router,
        )
        fix_comps = qualify_agent(conn, fix_agent.agent_id, fix_att.id, allow_non_credentialed_fixture=True)
        sbx_pos = create_position(
            conn,
            title="Sandbox",
            required_skills=[{"skill": fix_comps[0].skill_slug, "min_proficiency": 0.8}],
            allow_fixture_hire=True,
        )
        sbx_hire = hire_agent(conn, fix_agent.agent_id, sbx_pos.position_id)
        for denied_scope in ("propose_patch", "execute_assignment"):
            with pytest.raises(PermissionDeniedError):
                grant_permission(conn, fix_agent.agent_id, sbx_hire.hire_id, denied_scope)
        with pytest.raises(PermissionDeniedError):
            require_permission(conn, fix_agent.agent_id, "none")

        # Fixture sandbox hire: production assignment always denied; sandbox-only assignment
        # requires run_lab_sandbox and its evaluation can never count as verified experience.
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, sbx_hire.hire_id, "proj", "Production task", sandbox_only=False)
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, sbx_hire.hire_id, "proj", "Sandbox task", sandbox_only=True)
        grant_permission(conn, fix_agent.agent_id, sbx_hire.hire_id, "run_lab_sandbox")
        with pytest.raises(PermissionDeniedError):
            assign_agent(conn, sbx_hire.hire_id, "proj", "Production task")
        sbx_assign = assign_agent(conn, sbx_hire.hire_id, "proj", "Sandbox task", sandbox_only=True)
        assert sbx_assign.status == "sandbox_assigned"
        for laundered_cap in ("deterministic_verification", "live_inference"):
            with pytest.raises(FixtureCredentialBlockedError):
                evaluate_assignment(
                    conn, sbx_assign.assignment_id, passed=True, score=1.0, capability_class=laundered_cap
                )
        evaluate_assignment(
            conn, sbx_assign.assignment_id, passed=True, score=1.0, capability_class="fixture_driven"
        )
        assert list_credentials(conn, subject_id=fix_agent.agent_id)["professional_experience"] == []
    finally:
        conn.close()


def test_safe_path_guard_traversal_symlink_chains_and_secrets(tmp_path: Path) -> None:
    ws = tmp_path / "ws"
    outside = tmp_path / "outside"
    ws.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text("TOP_SECRET", encoding="utf-8")
    (ws / "sub").mkdir()
    (ws / "sub" / "ok.py").write_text("x = 1\n", encoding="utf-8")
    (ws / ".env").write_text("SECRET=1\n", encoding="utf-8")
    (ws / "sub_link").symlink_to(ws / "sub")
    (ws / "escape_link").symlink_to(outside)
    (ws / "chain_link").symlink_to(ws / "escape_link")
    (ws / "broken_escape").symlink_to(outside / "missing.txt")
    (ws / "innocent_to_env").symlink_to(ws / ".env")

    guard = SafePathGuard(ws)
    assert guard.resolve_safe("sub_link/ok.py") == (ws / "sub" / "ok.py").resolve()

    for bad_path in (
        "",
        "sub/a\x00b",
        "../outside/secret.txt",
        "sub_link/../../outside/secret.txt",
        "escape_link/secret.txt",
        "chain_link/secret.txt",
        "broken_escape",
        "innocent_to_env",
        ".env.local",
        ".ENV.local",
        str(ws / ".env.local"),
        "ssh/id_ed25519",
        "certs/ID_ED25519",
        "keys/server.pem",
        "dir/.env/file.txt",
    ):
        with pytest.raises(SafePathError):
            guard.resolve_safe(bad_path)


def test_ollama_rejects_non_loopback_and_redirects_and_serve_host_validation() -> None:
    for bad_url in (
        "http://192.168.1.10:11434",
        "http://0.0.0.0:11434",
        "http://169.254.169.254/latest",
        "http://127.0.0.1@evil.com:11434",
        "http://127.0.0.2:11434",
        "ftp://127.0.0.1:11434",
    ):
        with pytest.raises(ProviderUnavailableError):
            OllamaInferenceProvider(base_url=bad_url)

    for bad_host in ("0.0.0.0", "192.168.1.5", "example.com"):
        with pytest.raises(ValueError):
            validate_loopback_host(bad_host)

    class _RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(302)
            self.send_header("Location", "http://169.254.169.254/latest/meta-data/")
            self.end_headers()

        def log_message(self, *args) -> None:
            return

    srv = HTTPServer(("127.0.0.1", 0), _RedirectHandler)
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        prov = OllamaInferenceProvider(base_url=f"http://127.0.0.1:{port}")
        health = prov.health()
        assert health.available is False
        assert "redirect" in health.reason.lower()
        with pytest.raises(ProviderUnavailableError, match="(?i)redirect"):
            prov.infer(InferenceRequest(prompt="test"))
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------------------
# 4. FTS5 Injection, SQLite WAL Concurrency & Upstream Independence Probes
# ---------------------------------------------------------------------------


def test_fts5_malformed_queries_do_not_crash(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "fts_adv.db")
    conn = connect(db_path)
    try:
        add_memory(
            conn,
            category="engineering_decisions",
            title="OR AND NOT",
            content="sqlite fts5 test entry",
            tags=["OR", "AND"],
        )
        for q in (
            'OR AND NOT () : * ^ ""',
            'NEAR/3 "foo" -bar +baz',
            "title:secret",
            "{title content}: foo",
            '""',
            "()()()***^^^:::",
            "\x00\n\r\t",
            '"unterminated',
            "NOT sqlite",
        ):
            res_fallback = retrieve_pre_work_context(conn, q)
            res_m5 = search_memory(conn, q)
            assert isinstance(res_fallback, list)
            assert isinstance(res_m5, list)
    finally:
        conn.close()


def test_concurrent_subprocess_wal_reads_and_writes(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "wal_conc.db")
    worker_script = (
        "import sys\n"
        "from horus.db import connect\n"
        "from horus.memory.service import add_memory, search_memory\n"
        "db_path, wid = sys.argv[1], sys.argv[2]\n"
        "conn = connect(db_path)\n"
        "try:\n"
        "    for i in range(8):\n"
        "        add_memory(\n"
        "            conn,\n"
        "            category='engineering_decisions',\n"
        "            title=f'Worker {wid} Entry {i}',\n"
        "            content=f'Concurrent WAL write token_{wid}_{i}',\n"
        "            tags=['wal', f'w{wid}'],\n"
        "        )\n"
        "        hits = search_memory(conn, f'token_{wid}_{i}')\n"
        "        assert len(hits) >= 1\n"
        "finally:\n"
        "    conn.close()\n"
    )
    procs = [
        subprocess.Popen(
            [sys.executable, "-c", worker_script, str(db_path), str(w)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        for w in range(6)
    ]
    for p in procs:
        rc = p.wait(timeout=30)
        stderr = p.stderr.read() if p.stderr else ""
        assert rc == 0, f"Concurrent WAL worker failed (rc={rc}): {stderr}"

    conn = connect(db_path)
    try:
        count = conn.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0]
        fts_count = conn.execute("SELECT COUNT(*) FROM memory_fts").fetchone()[0]
        assert count == 48
        assert fts_count == 48
    finally:
        conn.close()


def test_horus_cli_works_from_isolated_dir_without_upstream(tmp_path: Path) -> None:
    iso_cwd = tmp_path / "isolated_no_upstream"
    iso_home = tmp_path / "isolated_horus_home"
    iso_cwd.mkdir()
    db_path = iso_home / "horus.db"

    env = dict(os.environ)
    env["HOME"] = str(iso_cwd)
    env["HORUS_HOME"] = str(iso_home)

    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus",
            "demo",
            "section15",
            "--db",
            str(db_path),
            "--provider",
            "deterministic",
            "--verify-fixture-guard",
            "--json",
        ],
        cwd=str(iso_cwd),
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert proc.returncode == 0, f"Isolated CLI run failed: {proc.stderr}"
    payload = json.loads(proc.stdout)
    assert payload["status"] == "passed"
    assert payload["fixture_guard"]["production_hire_blocked"] is True
    assert payload["fixture_guard"]["verified_credential_awarded"] is False
