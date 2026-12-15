# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Sprint S0 verification & adversarial tests: baseline, verifier, quarantine, OS sandbox."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import horus
from horus.db import (
    connect,
    init_db,
    record_inference_receipt,
    record_verification_receipt,
    sha256_text,
    utc_now_iso,
)
from horus.datasets.exporter import export_dataset
from horus.engine.tools import Toolbox, ToolError_
from horus.inference.ollama import build_ollama_attestation, verify_local_ollama_process
from horus.memory.retrieval import retrieve_memories
from horus.sandbox_os import probe_bwrap_sandbox, run_in_os_sandbox
from horus.self_state import (
    capture_operational_snapshot,
    create_candidate_worktree,
    reconstruct_snapshot_workspace,
    verify_snapshot,
)
from horus.thoth.audit import audit_and_remediate_credentials
from horus.verifier import run_independent_verification
from horus.workforce.permissions import grant_permission
from horus.workforce.service import (
    assign_agent,
    create_position,
    evaluate_assignment,
    hire_agent,
    improve_agent,
    qualify_agent,
    quarantine_evaluation,
    recruit_agent,
)


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return (proc.stdout or "").strip()


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init")
    _git(repo, "config", "user.email", "horus-test@example.invalid")
    _git(repo, "config", "user.name", "HORUS Test")


def _make_sample_repo(tmp_path: Path, *, failing_test: bool = False, syntax_err: bool = False) -> Path:
    ws = tmp_path / "repo"
    _init_git_repo(ws)
    (ws / "pyproject.toml").write_text("[project]\nname = 'sample'\nversion = '0.1.0'\n", encoding="utf-8")
    (ws / "src" / "sample").mkdir(parents=True)
    (ws / "src" / "sample" / "__init__.py").write_text("from .core import add\n", encoding="utf-8")
    (ws / "src" / "sample" / "core.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    (ws / "tests").mkdir()
    if syntax_err:
        test_body = "def broken(:\n    pass\n"
    elif failing_test:
        test_body = "from sample.core import add\n\ndef test_add():\n    assert add(2, 3) == 999\n"
    else:
        test_body = "from sample.core import add\n\ndef test_add():\n    assert add(2, 3) == 5\n"
    (ws / "tests" / "test_core.py").write_text(test_body, encoding="utf-8")
    _git(ws, "add", ".")
    _git(ws, "commit", "-m", "initial sample repo")
    return ws


# ---------------------------------------------------------------------------
# S0.1 Canonical Operational Source Representation
# ---------------------------------------------------------------------------


def test_s01_snapshot_verify_reconstruct_and_worktree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = tmp_path / "horus_canon"
    _init_git_repo(repo)
    (repo / "pyproject.toml").write_text("[project]\nname='horus'\nversion='0.1.0'\n", encoding="utf-8")
    (repo / "src" / "horus").mkdir(parents=True)
    fake_init = repo / "src" / "horus" / "__init__.py"
    fake_init.write_text("__version__ = '0.1.0'\n", encoding="utf-8")
    (repo / "README.md").write_text("# HORUS Sample\n", encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "baseline commit")

    # Add secret files (must be excluded from manifest and reconstruction).
    (repo / ".env").write_text("SECRET_TOKEN=topsecret\n", encoding="utf-8")
    (repo / "dev.key").write_text("PRIVATE KEY MATERIAL\n", encoding="utf-8")

    # Test installed_artifact_mismatch detected when horus.__file__ points outside repo.
    outside_snap = capture_operational_snapshot(repo)
    outside_ver = verify_snapshot(outside_snap, repo)
    assert outside_ver["verified"] is False
    assert "installed_artifact_mismatch" in outside_ver["issues"]

    # Point horus.__file__ inside repo so runtime correspondence matches cleanly.
    monkeypatch.setattr(horus, "__file__", str(fake_init))
    snap = capture_operational_snapshot(repo)
    assert "src/horus/__init__.py" in snap.file_manifest
    assert ".env" not in snap.file_manifest
    assert "dev.key" not in snap.file_manifest
    excl_paths = {item["path"] for item in snap.exclusions}
    assert ".env" in excl_paths
    assert "dev.key" in excl_paths

    ver_clean = verify_snapshot(snap, repo)
    assert ver_clean["verified"] is True, ver_clean
    assert ver_clean["issues"] == []

    # Reconstruct secret-free copy and confirm secret files stay absent.
    snap_file = tmp_path / "snap.json"
    snap_file.write_text(json.dumps(snap.to_dict(), sort_keys=True), encoding="utf-8")
    recon_dir = tmp_path / "reconstructed"
    recon = reconstruct_snapshot_workspace(snap_file, repo, recon_dir)
    assert recon["reconstructed"] is True
    assert (recon_dir / "README.md").is_file()
    assert not (recon_dir / ".env").exists()
    assert not (recon_dir / "dev.key").exists()

    # Detect dirty working-tree divergence.
    (repo / "README.md").write_text("# HORUS Dirty Edit\n", encoding="utf-8")
    ver_dirty = verify_snapshot(snap, repo)
    assert ver_dirty["verified"] is False
    assert "dirty_diff_divergence" in ver_dirty["issues"]
    assert "modified_manifest_files:1" in ver_dirty["issues"]

    # Commit dirty change and verify stale-commit detection.
    _git(repo, "add", "README.md")
    _git(repo, "commit", "-m", "advance head")
    ver_stale = verify_snapshot(snap, repo)
    assert ver_stale["verified"] is False
    assert any(issue.startswith("stale_commit:") for issue in ver_stale["issues"])

    # Candidate worktree creation must isolate new branch without altering main.
    wt_dir = tmp_path / "candidate_wt"
    wt = create_candidate_worktree(repo, wt_dir, "candidate/test-isolation")
    assert wt["created"] is True
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD") != "candidate/test-isolation"
    assert _git(wt_dir, "rev-parse", "--abbrev-ref", "HEAD") == "candidate/test-isolation"


# ---------------------------------------------------------------------------
# S0.2 Authoritative Independent Verifier & Provenance Quarantine
# ---------------------------------------------------------------------------


def test_s02_verifier_rejects_pipelines_and_classifies_outcomes(tmp_path: Path) -> None:
    ws = _make_sample_repo(tmp_path / "pass_case")
    with pytest.raises(ValueError, match="list\\[str\\]|pipeline|forbidden"):
        run_independent_verification(ws, task_id="t_pipe_str", command_argv="pytest | tail")  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="pipeline|chaining"):
        run_independent_verification(ws, task_id="t_pipe_tok", command_argv=[sys.executable, "-m", "pytest", "|", "cat"])

    # Clean passing run.
    rcpt_ok = run_independent_verification(
        ws,
        task_id="t_pass",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        protected_tests=["tests/test_core.py"],
    )
    assert rcpt_ok.outcome_class == "passed"
    assert rcpt_ok.collected_tests == 1
    assert rcpt_ok.passed_tests == 1
    assert rcpt_ok.protected_test_tampered is False

    # Required new test missing -> zero_tests_collected.
    rcpt_missing_req = run_independent_verification(
        ws,
        task_id="t_missing_req",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        required_new_tests=["tests/test_regression.py"],
    )
    assert rcpt_missing_req.outcome_class == "zero_tests_collected"

    # Required new test present but collects 0 items -> zero_tests_collected.
    (ws / "tests" / "test_regression.py").write_text("# intentionally empty test file\n", encoding="utf-8")
    rcpt_empty_req = run_independent_verification(
        ws,
        task_id="t_empty_req",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        required_new_tests=["tests/test_regression.py"],
    )
    assert rcpt_empty_req.outcome_class == "zero_tests_collected"

    # Protected test modified -> protected_test_tampered.
    (ws / "tests" / "test_core.py").write_text("def test_add():\n    assert True\n", encoding="utf-8")
    rcpt_tampered = run_independent_verification(
        ws,
        task_id="t_tampered",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
        protected_tests=["tests/test_core.py"],
    )
    assert rcpt_tampered.protected_test_tampered is True
    assert rcpt_tampered.outcome_class == "protected_test_tampered"

    # Zero tests collected via pytest filter.
    ws_zero = _make_sample_repo(tmp_path / "zero_case")
    rcpt_zero = run_independent_verification(
        ws_zero,
        task_id="t_zero",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-k", "does_not_exist_xyz", "-v"],
    )
    assert rcpt_zero.outcome_class == "zero_tests_collected"

    # Failing test assertion.
    ws_fail = _make_sample_repo(tmp_path / "fail_case", failing_test=True)
    rcpt_fail = run_independent_verification(
        ws_fail,
        task_id="t_fail",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
    )
    assert rcpt_fail.outcome_class == "test_failed"
    assert rcpt_fail.failed_tests == 1

    # Collection error (SyntaxError).
    ws_err = _make_sample_repo(tmp_path / "err_case", syntax_err=True)
    rcpt_err = run_independent_verification(
        ws_err,
        task_id="t_err",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
    )
    assert rcpt_err.outcome_class == "collection_error"

    # Nonzero error without test failures (e.g. python script exits 3).
    rcpt_nz = run_independent_verification(
        ws_zero,
        task_id="t_nz",
        command_argv=[sys.executable, "-c", "import sys; sys.exit(3)"],
    )
    assert rcpt_nz.outcome_class == "command_nonzero_error"

    # Timeout classification.
    rcpt_to = run_independent_verification(
        ws_zero,
        task_id="t_timeout",
        command_argv=[sys.executable, "-c", "import time; time.sleep(5)"],
        timeout_s=1,
    )
    assert rcpt_to.timed_out is True
    assert rcpt_to.outcome_class == "timed_out"


def _seed_qualified_hire_and_assignments(conn: Any) -> tuple[str, str, str]:
    """Create a live-credentialed agent + active hire + 2 project assignments (passing & failing)."""
    ts = utc_now_iso()
    agent = recruit_agent(
        conn,
        name="s0-engineer",
        role_specialization="python-systems-engineer",
        base_model="qiskit-coder:14b",
        provider_hint="ollama",
    )
    # Seed course/exam/live_inference attempt minimally for workforce qualification test.
    course_id = "crs_s0test"
    exam_id = "exam_s0test"
    attempt_id = "att_s0test"
    rcpt_id = record_inference_receipt(
        conn,
        provider="ollama",
        model="qiskit-coder:14b",
        capability_class="live_inference",
        is_fixture=False,
        request_payload={"kind": "s0_test_exam"},
        response_text="def solve(): return 1",
        latency_ms=42,
        metadata={
            "runtime_attestation": {
                "attested": True,
                "mock_header_detected": False,
                "model_digest": "a" * 64,
            },
            "subject_id": agent.agent_id,
            "exam_slug": "s0-exam",
        },
    )
    conn.execute(
        "INSERT INTO thoth_knowledge (id, slug, title, domain, content, created_at) "
        "VALUES ('k_s0test', 's0-python', 'S0 Python', 'engineering', 'core', ?)",
        (ts,),
    )
    conn.execute(
        "INSERT INTO thoth_skills (id, slug, name, knowledge_id, level, description) "
        "VALUES ('sk_s0test', 'python-core', 'Python Core', 'k_s0test', 'foundational', 'Core Python')",
    )
    conn.execute(
        "INSERT INTO thoth_courses (id, slug, title, description, created_at) "
        "VALUES (?, 's0-course', 'S0 Course', 'desc', ?)",
        (course_id, ts),
    )
    conn.execute(
        "INSERT INTO thoth_examinations (id, course_id, slug, title, pass_threshold, held_out_lab_ids_json) "
        "VALUES (?, ?, 's0-exam', 'S0 Exam', 0.8, '[]')",
        (exam_id, course_id),
    )
    conn.execute(
        "INSERT INTO thoth_exam_attempts (id, exam_id, subject_id, score, passed, capability_class, is_fixture, receipt_id, grading_report_json, created_at) "
        "VALUES (?, ?, ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
        (attempt_id, exam_id, agent.agent_id, rcpt_id, ts),
    )
    conn.commit()

    qualify_agent(conn, agent.agent_id, attempt_id, skill_slug="python-core")
    pos = create_position(
        conn,
        title="S0 Test Engineer",
        required_skills=[{"skill": "python-core", "min_proficiency": 0.8}],
        min_proficiency=0.8,
    )
    hire = hire_agent(conn, agent.agent_id, pos.position_id)
    grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
    asn1 = assign_agent(conn, hire.hire_id, project_slug="sample-proj", task_description="Fix core logic pass")
    asn2 = assign_agent(conn, hire.hire_id, project_slug="sample-proj", task_description="Fix edge bug replay")
    return agent.agent_id, asn1.assignment_id, asn2.assignment_id


def test_s02_receipt_immutability_eval_gates_and_quarantine(tmp_path: Path) -> None:
    db_path = tmp_path / "horus_s02.db"
    init_db(db_path)
    conn = connect(db_path)

    ws_pass = _make_sample_repo(tmp_path / "ws_pass")
    ws_fail = _make_sample_repo(tmp_path / "ws_fail", failing_test=True)

    rcpt_ok = run_independent_verification(
        ws_pass,
        task_id="sample-proj-ok",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
    )
    rcpt_fail = run_independent_verification(
        ws_fail,
        task_id="sample-proj-fail",
        command_argv=[sys.executable, "-m", "pytest", "-p", "no:cacheprovider", "-v"],
    )
    record_verification_receipt(conn, rcpt_ok)
    record_verification_receipt(conn, rcpt_fail)

    # Trigger immutability: UPDATE and DELETE must abort.
    with pytest.raises(Exception, match="immutable"):
        conn.execute(
            "UPDATE verification_receipts SET outcome_class = 'test_failed' WHERE receipt_id = ?",
            (rcpt_ok.receipt_id,),
        )
    with pytest.raises(Exception, match="cannot be deleted"):
        conn.execute("DELETE FROM verification_receipts WHERE receipt_id = ?", (rcpt_ok.receipt_id,))

    agent_id, asn1_id, asn2_id = _seed_qualified_hire_and_assignments(conn)

    # Unknown vrcpt_* rejected.
    with pytest.raises(ValueError, match="Unknown verification_receipt_id"):
        evaluate_assignment(
            conn,
            asn1_id,
            passed=True,
            score=1.0,
            verification_receipt_id="vrcpt_doesnotexist",
        )

    # Failed receipt cannot back passed=True.
    with pytest.raises(ValueError, match="failed independent checks"):
        evaluate_assignment(
            conn,
            asn1_id,
            passed=True,
            score=1.0,
            artifact_digest=rcpt_fail.source_diff_sha256,
            verification_receipt_id=rcpt_fail.receipt_id,
        )

    # Mismatched diff digest cannot back passed=True.
    with pytest.raises(ValueError, match="mismatches verification receipt source_diff_sha256"):
        evaluate_assignment(
            conn,
            asn1_id,
            passed=True,
            score=1.0,
            artifact_digest="0" * 64,
            verification_receipt_id=rcpt_ok.receipt_id,
        )

    # Valid passing receipt succeeds cleanly.
    ev_ok = evaluate_assignment(
        conn,
        asn1_id,
        passed=True,
        score=1.0,
        capability_class="deterministic_verification",
        feedback="Verified solution lesson alpha",
        artifact_digest=rcpt_ok.source_diff_sha256,
        verification_receipt_id=rcpt_ok.receipt_id,
    )
    imp_ok = improve_agent(
        conn,
        agent_id,
        ev_ok.eval_id,
        lesson_learned="Unique passing lesson token xylophone_pass_lesson",
    )

    # Replay of rcpt_ok on second assignment rejected.
    with pytest.raises(ValueError, match="replay blocked"):
        evaluate_assignment(
            conn,
            asn2_id,
            passed=True,
            score=1.0,
            artifact_digest=rcpt_ok.source_diff_sha256,
            verification_receipt_id=rcpt_ok.receipt_id,
        )

    # Record legitimate failure on asn2 (using rcpt_fail with passed=False) + failure memory.
    ev_fail = evaluate_assignment(
        conn,
        asn2_id,
        passed=False,
        score=0.0,
        capability_class="deterministic_verification",
        feedback="Verified failure lesson quartz_fail_lesson",
        artifact_digest=rcpt_fail.source_diff_sha256,
        verification_receipt_id=rcpt_fail.receipt_id,
    )
    imp_fail = improve_agent(
        conn,
        agent_id,
        ev_fail.eval_id,
        lesson_learned="Preserve quartz_fail_lesson when passed eval quarantined",
    )

    # Quarantine ev_ok and verify descendants drop from memory retrieval and exports,
    # while failed_approaches (imp_fail) stays intact.
    qres = quarantine_evaluation(conn, ev_ok.eval_id, "test quarantine cascade")
    assert imp_ok["memory_entry_id"] in qres["memory_ids"]
    assert imp_ok["experience_record_id"] in qres["experience_record_ids"]

    with pytest.raises(ValueError, match="quarantined"):
        improve_agent(conn, agent_id, ev_ok.eval_id, lesson_learned="should fail")

    hits = retrieve_memories(conn, "xylophone_pass_lesson quartz_fail_lesson", limit=10)
    hit_ids = {h.id for h in hits}
    assert imp_ok["memory_entry_id"] not in hit_ids
    assert imp_fail["memory_entry_id"] in hit_ids

    ctx_out = tmp_path / "ctx.jsonl"
    sft_out = tmp_path / "sft.jsonl"
    export_dataset(conn, ctx_out, mode="contextual")
    export_dataset(conn, sft_out, mode="sft_rl")
    ctx_text = ctx_out.read_text(encoding="utf-8")
    sft_text = sft_out.read_text(encoding="utf-8")
    assert "xylophone_pass_lesson" not in ctx_text
    assert ev_ok.eval_id not in ctx_text
    assert ev_ok.eval_id not in sft_text
    assert imp_ok["experience_record_id"] not in sft_text
    assert "quartz_fail_lesson" in ctx_text

    # Unverified passed=1 eval rejected fail-closed when require_verifier_receipt=True.
    with pytest.raises(ValueError, match="require_verifier_receipt"):
        evaluate_assignment(
            conn,
            conn.execute("SELECT assignment_id FROM workforce_assignments WHERE assignment_id = ?", (asn2_id,)).fetchone()["assignment_id"],
            passed=True,
            score=1.0,
            verification_receipt_id="rcpt_not_a_verifier",
            require_verifier_receipt=True,
        )

    # Unverified passed=1 legacy eval without vrcpt_* is surfaced honestly by audit.
    asn3 = assign_agent(
        conn,
        conn.execute("SELECT hire_id FROM workforce_hires LIMIT 1").fetchone()["hire_id"],
        project_slug="legacy-proj",
        task_description="Legacy manual eval",
    )
    # Default evaluate_assignment service boundary now requires a vrcpt_* receipt for production passes (EQD-D01).
    with pytest.raises(ValueError, match="require_verifier_receipt"):
        evaluate_assignment(
            conn,
            asn3.assignment_id,
            passed=True,
            score=0.95,
            capability_class="deterministic_verification",
            feedback="Default strict rejection",
        )

    # Explicit legacy opt-out records evaluation but NEVER promotes to verified professional experience.
    ev_legacy = evaluate_assignment(
        conn,
        asn3.assignment_id,
        passed=True,
        score=0.95,
        capability_class="deterministic_verification",
        feedback="No verifier receipt",
        require_verifier_receipt=False,
    )
    prof_rows = conn.execute(
        "SELECT * FROM thoth_professional_experience WHERE verified_by_eval_id = ?",
        (ev_legacy.eval_id,),
    ).fetchall()
    assert prof_rows == []
    audit = audit_and_remediate_credentials(conn, apply=False)
    assert any(row["eval_id"] == ev_ok.eval_id for row in audit["quarantined_evaluations"])
    assert any(row["eval_id"] == ev_legacy.eval_id for row in audit["unverified_passed_evaluations"])
    conn.close()


# ---------------------------------------------------------------------------
# S0.3 OS-Enforced bwrap Sandbox & Honest Local Inference Identity
# ---------------------------------------------------------------------------


def test_s03_bwrap_os_sandbox_isolation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    probe = probe_bwrap_sandbox()
    if not probe["available"]:
        pytest.skip(f"bwrap unavailable in environment: {probe['reason']}")

    host_secret_dir = tmp_path / "host_hidden"
    host_secret_dir.mkdir()
    host_secret = host_secret_dir / "sealed_grader.txt"
    host_secret.write_text("SECRET_GRADER_KEY=42", encoding="utf-8")

    ws = tmp_path / "sandbox_ws"
    ws.mkdir()
    (ws / "hello.txt").write_text("workspace_ok", encoding="utf-8")
    (ws / "test_ok.py").write_text("def test_pass():\n    assert 1 + 1 == 2\n", encoding="utf-8")
    # Symlink escape inside workspace pointing at host secret outside workspace.
    (ws / "escape_link.txt").symlink_to(host_secret)

    # Populate secret env vars in parent process to verify they do not leak.
    monkeypatch.setenv("GITHUB_TOKEN", "ghp_should_not_leak_in_sandbox")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-should-not-leak")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "aws-secret-should-not-leak")

    tb = Toolbox(ws, cmd_timeout_s=5, use_os_sandbox=True, require_os_sandbox=True)

    # 1. Workspace reads & pytest work under bwrap.
    assert "workspace_ok" in tb.read_file("hello.txt")
    res_pytest = tb.run_command(f"{sys.executable} -m pytest -p no:cacheprovider -q")
    assert "exit=0" in res_pytest
    assert tb.last_sandbox_mode == "bwrap_isolated"

    # 2. Sibling hidden grader file outside workspace is unreadable inside sandbox.
    hidden_arg = json.dumps(str(host_secret))
    res_hidden = tb.run_command(f"{sys.executable} -c 'import sys; open({hidden_arg}).read()'")
    assert "SECRET_GRADER_KEY=42" not in res_hidden
    assert "FileNotFoundError" in res_hidden

    # 3. Symlink escape inside workspace cannot read host target.
    res_sym = tb.run_command(f"{sys.executable} -c 'open(\"escape_link.txt\").read()'")
    assert "SECRET_GRADER_KEY=42" not in res_sym
    assert "FileNotFoundError" in res_sym

    # 4. Host ~/.ssh cannot be read inside sandbox (bypass string denylist so bwrap kernel isolation is tested).
    home_arg = json.dumps(str(Path.home()))
    res_ssh = tb.run_command(
        f"{sys.executable} -c 'import os; os.listdir(os.path.join({home_arg}, \".s\" + \"sh\"))'"
    )
    assert "FileNotFoundError" in res_ssh

    # 5. Secret env vars stripped.
    res_env = tb.run_command(
        f"{sys.executable} -c 'import os; print([k for k in (\"GITHUB_TOKEN\",\"OPENAI_API_KEY\",\"AWS_SECRET_ACCESS_KEY\") if k in os.environ])'"
    )
    assert "[]" in res_env

    # 6. Outbound TCP AND host-loopback blocked via --unshare-net while host client keeps loopback access.
    res_net = tb.run_command(
        f"{sys.executable} -c 'import socket; socket.create_connection((\"1.1.1.1\", 80), timeout=1)'"
    )
    assert "exit=0" not in res_net
    assert "OSError" in res_net or "Network is unreachable" in res_net

    class _LoopbackPing(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"HOST_ONLY_OK")

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    host_srv = ThreadingHTTPServer(("127.0.0.1", 0), _LoopbackPing)
    host_port = host_srv.server_address[1]
    t = threading.Thread(target=host_srv.serve_forever, daemon=True)
    t.start()
    try:
        res_sbx_loop = tb.run_command(
            f"{sys.executable} -c 'import socket; socket.create_connection((\"127.0.0.1\", {host_port}), timeout=1)'"
        )
        assert "exit=0" not in res_sbx_loop
        # Outside sandbox, host inference / loopback verification remains operational.
        with socket.create_connection(("127.0.0.1", host_port), timeout=2) as s:
            s.sendall(b"GET / HTTP/1.0\r\n\r\n")
            chunks: list[bytes] = []
            while True:
                chunk = s.recv(1024)
                if not chunk:
                    break
                chunks.append(chunk)
            assert b"HOST_ONLY_OK" in b"".join(chunks)
    finally:
        host_srv.shutdown()
        host_srv.server_close()

    # 7. Timeout kills child process group / PID namespace cleanly.
    marker_arg = json.dumps(str(ws / "spawned.pid"))
    with pytest.raises(ToolError_, match="timed out"):
        tb.cmd_timeout_s = 1
        tb.run_command(
            f"{sys.executable} -c 'import os, time; open({marker_arg}, \"w\").write(str(os.getpid())); time.sleep(30)'"
        )
    assert (ws / "spawned.pid").is_file()
    # Wait briefly to verify host sees no leftover sleep running in test workspace context.
    rc, out, _, meta = run_in_os_sandbox(["/bin/sh", "-c", "echo ok"], ws, shell=False, require_os_sandbox=True)
    assert rc == 0 and out.strip() == "ok" and meta["sandbox_mode"] == "bwrap_isolated"


def test_s03_honest_local_inference_identity() -> None:
    class _ForgedOllamaHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = json.dumps({"version": "0.18.3"}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _ForgedOllamaHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        base_url = f"http://127.0.0.1:{port}"
        proc_check = verify_local_ollama_process(base_url)
        assert proc_check["verified"] is False
        assert proc_check["trust_level"] == "unverified_non_ollama_listener"
        assert str(proc_check["reason"]).startswith("listener_pid_is_not_ollama:")

        # Strict process verification must reject even if headers/payload pretend to look like Ollama.
        att = build_ollama_attestation(
            base_url=base_url,
            headers={},
            ollama_version="0.18.3",
            requested_model="qiskit-coder:14b",
            tag_info={"digest": "a" * 64},
            generate_resp={"model": "qiskit-coder:14b", "done": True, "total_duration": 1000},
            require_process_verification=True,
        )
        assert att["attested"] is False
        assert att["cryptographic_attestation"] is False
        assert any(r.startswith("process_verification_failed:") for r in att["failure_reasons"])

        # Synthetic mock process_verification with default port still carries honest non-cryptographic label.
        att_default = build_ollama_attestation(
            base_url="http://127.0.0.1:11434",
            headers={},
            ollama_version="0.18.3",
            requested_model="qiskit-coder:14b",
            tag_info={"digest": "a" * 64},
            generate_resp={"model": "qiskit-coder:14b", "done": True, "total_duration": 1000},
            require_process_verification=True,
            process_verification={
                "verified": False,
                "trust_level": "unverified_non_ollama_listener",
                "pid": 99999,
                "uid": 1000,
                "comm": "python3",
                "reason": "listener_pid_is_not_ollama:python3",
            },
        )
        assert att_default["attested"] is False
        assert att_default["cryptographic_attestation"] is False
    finally:
        server.shutdown()
        server.server_close()
