# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Independent black-box acceptance tests for Project HORUS (H0-H5)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Sequence

from horus import __version__
from horus.db import connect, record_verification_receipt, sha256_text, utc_now_iso
from horus.workforce.service import examine_agent

from authorship_helpers import live_receipts_for

REPO_ROOT = Path(__file__).resolve().parents[1]
PROHIBITED_TOKENS = ("51.843", "0.97871", "0.7734", "agent_profile.py")


def _horus_bin() -> str:
    candidate = Path(sys.executable).with_name("horus")
    if candidate.is_file():
        return str(candidate)
    resolved = shutil.which("horus")
    assert resolved is not None, "Installed `horus` CLI entrypoint not found"
    return resolved


def _isolated_env(tmp_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    env["HORUS_HOME"] = str(tmp_path / "isolated_horus_home")
    env["HORUS_OLLAMA_HOST"] = "http://127.0.0.1:9"
    env.pop("HORUS_OLLAMA_MODEL", None)
    env.pop("HORUS_LITERT_MODEL_PATH", None)
    env.pop("HORUS_ALLOW_GPU_CONTEND", None)
    return env


def _run_cli(
    args: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [_horus_bin(), *args],
        cwd=str(cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def _run_cli_json(
    args: Sequence[str],
    *,
    cwd: Path,
    env: dict[str, str],
) -> dict[str, Any]:
    proc = _run_cli(args, cwd=cwd, env=env)
    assert proc.returncode == 0, f"CLI failed ({args}):\nSTDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    payload = json.loads(proc.stdout)
    assert isinstance(payload, dict)
    return payload


def test_cli_entrypoint_outside_repo_without_upstream_dir(tmp_path: Path) -> None:
    outside_cwd = tmp_path / "outside_repo_cwd"
    outside_cwd.mkdir()
    assert not (outside_cwd / "upstream").exists()
    env = _isolated_env(tmp_path)

    ver_proc = _run_cli(["--version"], cwd=outside_cwd, env=env)
    assert ver_proc.returncode == 0, ver_proc.stderr
    assert f"horus {__version__}" in ver_proc.stdout

    init_out = _run_cli_json(["init", "--json"], cwd=outside_cwd, env=env)
    expected_home = (tmp_path / "isolated_horus_home").resolve()
    expected_db = expected_home / "horus.db"
    assert init_out["status"] == "initialized"
    assert Path(init_out["horus_home"]) == expected_home
    assert Path(init_out["db_path"]) == expected_db
    assert expected_db.is_file()

    doc_out = _run_cli_json(["doctor", "--json"], cwd=outside_cwd, env=env)
    assert doc_out["horus_version"] == __version__
    assert doc_out["horus_home_exists"] is True
    assert doc_out["db_exists"] is True
    assert doc_out["fts5_enabled"] is True
    assert doc_out["db_journal_mode"].lower() == "wal"
    assert doc_out["db_table_count"] >= 15
    assert doc_out["providers"]["litert_lm"]["available"] is False
    assert doc_out["providers"]["litert_lm"]["capability_class"] == "unverified"
    assert doc_out["providers"]["fixture"]["available"] is True
    assert doc_out["providers"]["fixture"]["capability_class"] == "fixture_driven"


def test_cli_load_automatically_upgrades_pre_work_retriever_hook(tmp_path: Path) -> None:
    outside_cwd = tmp_path / "hook_cwd"
    outside_cwd.mkdir()
    db_path = tmp_path / "hook_check.db"
    env = _isolated_env(tmp_path)

    script = """
import json, sys
from horus.config import get_pre_work_retriever, retrieve_pre_work_context
from horus.db import connect, record_verification_receipt, sha256_text, utc_now_iso, init_db

before = get_pre_work_retriever()
from horus.cli import build_parser
build_parser()
after = get_pre_work_retriever()

from horus.memory.retrieval import pre_work_retriever
from horus.memory.service import add_memory

db = init_db(sys.argv[1])
conn = connect(db)
try:
    add_memory(
        conn,
        category="engineering_decisions",
        title="BM25F FTS5 RRF Hook Upgrade",
        content="Verify automatic PreWorkRetriever upgrade when CLI subparsers load.",
        tags=["bm25f", "rrf"],
    )
    hits = retrieve_pre_work_context(conn, "BM25F RRF Hook")
finally:
    conn.close()

print(json.dumps({
    "before_name": before.__name__,
    "after_is_memory_retriever": after is pre_work_retriever,
    "after_module": after.__module__,
    "hit_count": len(hits),
    "has_bm25f_and_rrf": bool(hits and "bm25f_score" in hits[0] and "rrf_score" in hits[0]),
}))
"""
    proc = subprocess.run(
        [sys.executable, "-c", script, str(db_path)],
        cwd=str(outside_cwd),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"STDERR:\n{proc.stderr}\nSTDOUT:\n{proc.stdout}"
    data = json.loads(proc.stdout)
    assert data["before_name"] == "_default_fts5_retriever"
    assert data["after_is_memory_retriever"] is True
    assert data["after_module"] == "horus.memory.retrieval"
    assert data["hit_count"] == 1
    assert data["has_bm25f_and_rrf"] is True


def test_governance_docs_and_excluded_artifacts() -> None:
    required_files = [
        REPO_ROOT / "LICENSE",
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "ARCHITECTURE.md",
        REPO_ROOT / "docs" / "UPSTREAM_INVENTORY.md",
        REPO_ROOT / "docs" / "LITERT_COMPATIBILITY.md",
        REPO_ROOT / "docs" / "H6_H10_ROADMAP.md",
        REPO_ROOT / "upstream" / "UPSTREAM_LOCK.json",
    ]
    for path in required_files:
        assert path.is_file(), f"Missing required document: {path}"

    license_text = (REPO_ROOT / "LICENSE").read_text(encoding="utf-8")
    assert "Apache License" in license_text
    assert "Version 2.0" in license_text

    lock_data = json.loads((REPO_ROOT / "upstream" / "UPSTREAM_LOCK.json").read_text(encoding="utf-8"))
    assert lock_data["schema_version"] == "horus.upstream_lock.v1"
    upstream_names = {entry["name"] for entry in lock_data["upstreams"]}
    assert {
        "skill2env",
        "harbor",
        "exercism-python",
        "inspect_ai",
        "nemo-gym",
        "mem0",
        "litert-lm",
    }.issubset(upstream_names)

    # Confirm no restored agent_profile.py exists anywhere under src/
    assert not list((REPO_ROOT / "src").rglob("*agent_profile*"))

    # Strict docs must have zero occurrences of prohibited tokens.
    strict_zero_files = [
        REPO_ROOT / "LICENSE",
        REPO_ROOT / "README.md",
        REPO_ROOT / "docs" / "ARCHITECTURE.md",
        REPO_ROOT / "docs" / "LITERT_COMPATIBILITY.md",
        REPO_ROOT / "docs" / "H6_H10_ROADMAP.md",
    ]
    for path in strict_zero_files:
        text = path.read_text(encoding="utf-8")
        for token in PROHIBITED_TOKENS:
            assert token not in text, f"Unexpected prohibited token {token!r} in {path}"

    # Inventory and lock files may mention them ONLY in explicit exclusion notes.
    exclusion_only_files = [
        REPO_ROOT / "docs" / "UPSTREAM_INVENTORY.md",
        REPO_ROOT / "upstream" / "UPSTREAM_LOCK.json",
    ]
    for path in exclusion_only_files:
        for line_no, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if any(tok in line for tok in PROHIBITED_TOKENS):
                assert "excluded" in line.lower(), (
                    f"{path}:{line_no} references refuted/excluded artifact without explicit exclusion note: {line}"
                )


def test_workforce_hires_to_professional_experience_cross_restart_cli_recovery(tmp_path: Path) -> None:
    outside_cwd = tmp_path / "cli_workflow_cwd"
    outside_cwd.mkdir()
    env = _isolated_env(tmp_path)
    db_path = tmp_path / "cross_restart_recovery.db"

    _run_cli_json(["init", "--db", str(db_path), "--json"], cwd=outside_cwd, env=env)
    _run_cli_json(["thoth", "catalog", "--seed", "--db", str(db_path), "--json"], cwd=outside_cwd, env=env)
    _run_cli_json(
        [
            "memory",
            "add",
            "--category",
            "successful_solutions",
            "--title",
            "Exercism verification practice",
            "--content",
            "Verify python-foundations implementations against held-out unittest suites.",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )

    agent = _run_cli_json(
        [
            "workforce",
            "recruit",
            "--name",
            "Blackbox-Verifier",
            "--role",
            "python-engineer",
            "--model",
            "deterministic-reference",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    agent_id = agent["agent_id"]

    _run_cli_json(
        [
            "workforce",
            "educate",
            "--agent",
            agent_id,
            "--course",
            "python-foundations",
            "--use-reference-solutions",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )

    # Export reference solutions into a clean submission directory for held-out exam grading.
    sub_dir = tmp_path / "exam_submissions"
    sub_dir.mkdir()
    reference_code_by_lab: dict[str, str] = {}
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT slug, reference_solution FROM thoth_laboratories ORDER BY slug"
        ).fetchall()
        assert len(rows) == 8
        for row in rows:
            mod_name = str(row["slug"]).removeprefix("lab-").replace("-", "_")
            (sub_dir / f"{mod_name}.py").write_text(str(row["reference_solution"]), encoding="utf-8")
            reference_code_by_lab[str(row["slug"])] = str(row["reference_solution"])
    finally:
        conn.close()

    operator_attempt = _run_cli_json(
        [
            "workforce",
            "examine",
            "--agent",
            agent_id,
            "--exam",
            "python-foundations-final",
            "--submission-dir",
            str(sub_dir),
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    # Operator-supplied reference code is graded honestly but has no authorship receipt.
    assert operator_attempt["passed"] == 1
    assert operator_attempt["capability_class"] == "unverified"
    blocked = _run_cli(
        [
            "workforce",
            "qualify",
            "--agent",
            agent_id,
            "--attempt",
            operator_attempt["id"],
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    assert blocked.returncode == 3
    assert json.loads(blocked.stdout)["blocked_fixture_credential"] is True

    # Model-authored exam attempt backed by TEST-CONSTRUCTED live_inference receipts (no real model).
    conn = connect(db_path)
    try:
        live_attempt = examine_agent(
            conn,
            agent_id,
            "python-foundations-final",
            code_by_lab=reference_code_by_lab,
            source_receipt_ids_by_lab=live_receipts_for(
                conn,
                reference_code_by_lab,
                model="deterministic-reference",
                subject_id=agent_id,
            ),
        )
    finally:
        conn.close()
    attempt = {"id": live_attempt.id, "passed": int(live_attempt.passed)}
    assert attempt["passed"] == 1
    assert live_attempt.capability_class == "live_inference"

    qual = _run_cli_json(
        [
            "workforce",
            "qualify",
            "--agent",
            agent_id,
            "--attempt",
            attempt["id"],
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    assert len(qual["competencies"]) == 8
    first_skill_slug = qual["competencies"][0]["skill_slug"]

    pos = _run_cli_json(
        [
            "workforce",
            "position-create",
            "--title",
            "Python Verification Specialist",
            "--skills-json",
            json.dumps([{"skill": first_skill_slug, "min_proficiency": 0.9}]),
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )

    hire = _run_cli_json(
        [
            "workforce",
            "hire",
            "--agent",
            agent_id,
            "--position",
            pos["position_id"],
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    assert hire["hire_tier"] == "production_qualified"

    _run_cli_json(
        [
            "workforce",
            "grant-permission",
            "--agent",
            agent_id,
            "--hire",
            hire["hire_id"],
            "--scope",
            "execute_assignment",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )

    assignment = _run_cli_json(
        [
            "workforce",
            "assign",
            "--hire",
            hire["hire_id"],
            "--project",
            "python-foundations-verification",
            "--task",
            "Verify python-foundations held-out test compliance",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )
    assert json.loads(assignment["pre_work_memory_ids_json"])

    conn_bb = connect(db_path)
    try:
        vrid = record_verification_receipt(
            conn_bb,
            {
                "receipt_id": "vrcpt_blackbox001",
                "task_id": assignment["assignment_id"],
                "workspace_path": str(outside_cwd),
                "command_argv": ["python3", "-m", "pytest", "-q"],
                "returncode": 0,
                "signal_num": None,
                "timed_out": False,
                "collected_tests": 2,
                "passed_tests": 2,
                "failed_tests": 0,
                "error_tests": 0,
                "required_new_tests": [],
                "protected_tests_before": {},
                "protected_tests_after": {},
                "protected_test_tampered": False,
                "source_diff_sha256": sha256_text("blackbox_diff"),
                "sandbox_mode": "direct_host_subprocess",
                "outcome_class": "passed",
                "stdout_sha256": sha256_text("ok"),
                "stderr_sha256": sha256_text(""),
                "verifier_version": "horus-verifier/1.0",
                "created_at": utc_now_iso(),
                "receipt_sha256": sha256_text("vrcpt_blackbox001"),
            },
        )
    finally:
        conn_bb.close()

    evaluation = _run_cli_json(
        [
            "workforce",
            "evaluate",
            "--assignment",
            assignment["assignment_id"],
            "--score",
            "1.0",
            "--passed",
            "true",
            "--capability-class",
            "deterministic_verification",
            "--verification-receipt-id",
            vrid,
            "--feedback",
            "All held-out checks verified.",
            "--db",
            str(db_path),
            "--json",
        ],
        cwd=outside_cwd,
        env=env,
    )

    # Fresh CLI invocations after all mutations verify cross-restart persistence across all four tables.
    wf_status = _run_cli_json(
        ["workforce", "status", "--agent", agent_id, "--db", str(db_path), "--json"],
        cwd=outside_cwd,
        env=env,
    )
    assert [h["hire_id"] for h in wf_status["hires"]] == [hire["hire_id"]]
    assert [a["assignment_id"] for a in wf_status["assignments"]] == [assignment["assignment_id"]]
    assert wf_status["assignments"][0]["status"] == "completed"
    assert [e["eval_id"] for e in wf_status["evaluations"]] == [evaluation["eval_id"]]
    assert wf_status["evaluations"][0]["passed"] == 1

    creds = _run_cli_json(
        ["thoth", "credentials", "--subject", agent_id, "--db", str(db_path), "--json"],
        cwd=outside_cwd,
        env=env,
    )
    assert len(creds["professional_experience"]) == 1
    exp = creds["professional_experience"][0]
    assert exp["verified_by_eval_id"] == evaluation["eval_id"]
    assert exp["project_name"] == "python-foundations-verification"
