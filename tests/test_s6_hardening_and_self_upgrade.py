# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any

import pytest

from horus.cli import main as horus_main
from horus.db import connect, init_db, record_inference_receipt, record_verification_receipt, sha256_text, utc_now_iso
from horus.engine.tools import ToolError_, Toolbox
from horus.projects.service import register_project
from horus.quality.service import run_independent_qc_review, seed_eqd_roles_and_qualifications
from horus.quality.verifier import run_deterministic_quality_checks
from horus.sandbox_os import SandboxUnavailableError, probe_bwrap_sandbox
from horus.self_state.snapshot import verify_snapshot
from horus.self_state.upgrade import inspect_and_select_self_deficiency, prepare_recoverable_candidate_upgrade
from horus.verifier import VerificationReceipt, run_independent_verification
from horus.workforce.permissions import grant_permission
from horus.workforce.service import (
    assign_agent,
    bind_assignment_execution,
    create_position,
    evaluate_assignment,
    hire_agent,
    qualify_agent,
    recruit_agent,
)


def _git(repo: Path, *args: str) -> str:
    return (
        subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True).stdout or ""
    ).strip()


def _make_repo(tmp_path: Path, name: str = "app_repo") -> Path:
    repo = tmp_path / name
    (repo / "tests").mkdir(parents=True)
    (repo / "app.py").write_text("def greet(name: str) -> str:\n    return f'Hello, {name}'\n", encoding="utf-8")
    (repo / "billing.py").write_text("TAX_RATE = 0.05\n", encoding="utf-8")
    (repo / "tests" / "test_app.py").write_text(
        "from app import greet\n\ndef test_greet():\n    assert greet('Ada') == 'Hello, Ada'\n",
        encoding="utf-8",
    )
    _git(repo, "init")
    _git(repo, "config", "user.email", "hardening@horus.local")
    _git(repo, "config", "user.name", "HORUS Hardening")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


def _setup_pqe_hire(conn: Any, suffix: str = "1") -> str:
    ts = utc_now_iso()
    seed_eqd_roles_and_qualifications(conn)
    ag = recruit_agent(
        conn,
        name=f"pqe-hard-{suffix}",
        role_specialization="pqe",
        base_model="qwen3-8b-16k:latest",
        provider_hint="ollama",
    )
    ir = record_inference_receipt(
        conn,
        provider="ollama",
        model="qwen3-8b-16k:latest",
        capability_class="live_inference",
        is_fixture=False,
        request_payload={"kind": "hardening"},
        response_text="ok",
        latency_ms=10,
        metadata={
            "runtime_attestation": {"attested": True, "mock_header_detected": False, "model_digest": "a" * 64},
            "subject_id": ag.agent_id,
            "exam_slug": "horus-pqe-qualification",
        },
    )
    att_id = f"att_hard_{suffix}"
    conn.execute(
        "INSERT INTO thoth_exam_attempts VALUES (?, 'exam_horus_pqe', ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
        (att_id, ag.agent_id, ir, ts),
    )
    conn.commit()
    qualify_agent(conn, ag.agent_id, att_id, skill_slug="horus-pqe")
    pos = create_position(conn, title=f"PQE Hardening {suffix}", required_skills=[{"skill": "horus-pqe", "min_proficiency": 0.8}])
    hire = hire_agent(conn, ag.agent_id, pos.position_id)
    grant_permission(conn, ag.agent_id, hire.hire_id, "execute_assignment")
    return hire.hire_id


def test_p0_1_no_unsandboxed_diagnostic_pytest_subprocess(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path)
    (repo / "app.py").write_text("def greet(name: str) -> str:\n    return 'WRONG'\n", encoding="utf-8")

    import horus.quality.verifier as qv

    orig_run = subprocess.run

    def guarded_run(cmd: Any, *args: Any, **kwargs: Any) -> Any:
        argv_list = [str(x) for x in cmd] if isinstance(cmd, (list, tuple)) else [str(cmd)]
        joined = " ".join(argv_list)
        is_pytest_cmd = "-m pytest" in joined or any(tok == "pytest" or tok.endswith("/pytest") for tok in argv_list[:3])
        is_bwrap_cmd = bool(argv_list) and Path(argv_list[0]).name == "bwrap"
        if is_pytest_cmd and not is_bwrap_cmd:
            raise AssertionError(f"Unsandboxed pytest subprocess invoked in quality.verifier: {joined}")
        return orig_run(cmd, *args, **kwargs)

    monkeypatch.setattr(qv.subprocess, "run", guarded_run)

    probe = probe_bwrap_sandbox()
    det = run_deterministic_quality_checks(
        repo,
        task_id="task_p0_1",
        use_os_sandbox=bool(probe["available"]),
        require_os_sandbox=bool(probe["available"]),
        run_optional_linters=False,
    )
    assert det["all_passed"] is False
    assert "AssertionError" in det["failure_excerpt"]
    assert "WRONG" in det["failure_excerpt"]
    assert "output_excerpt" not in det["receipt"]


def test_p0_2_mandatory_sandbox_containment_and_receipt_rejection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _make_repo(tmp_path)
    import horus.sandbox_os as sbx

    monkeypatch.setattr(sbx, "probe_bwrap_sandbox", lambda force=False: {"available": False, "bwrap_bin": None, "reason": "disabled in test"})
    with pytest.raises(SandboxUnavailableError):
        run_independent_verification(repo, task_id="task_p0_2_fail", use_os_sandbox=True, require_os_sandbox=True)

    db_path = tmp_path / "p02.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        hire_id = _setup_pqe_hire(conn, "p02")
        for idx, bad_mode in enumerate(("direct_host_subprocess", "unsandboxed_host_fallback")):
            asn = assign_agent(conn, hire_id, "proj-p02", f"Task {idx}", task_id=f"task_m_{idx}", candidate_workspace=repo)
            rcpt = VerificationReceipt(
                receipt_id=f"vrcpt_badmode_{idx}",
                task_id=f"task_m_{idx}",
                workspace_path=str(repo),
                command_argv=["python3", "-m", "pytest", "-q"],
                returncode=0,
                signal_num=None,
                timed_out=False,
                collected_tests=1,
                passed_tests=1,
                failed_tests=0,
                error_tests=0,
                required_new_tests=[],
                protected_tests_before={},
                protected_tests_after={},
                protected_test_tampered=False,
                source_diff_sha256="d" * 64,
                sandbox_mode=bad_mode,
                outcome_class="passed",
                stdout_sha256=sha256_text("1 passed"),
                stderr_sha256=sha256_text(""),
                verifier_version="horus-verifier/1.0",
                created_at=utc_now_iso(),
                receipt_sha256="e" * 64,
            )
            record_verification_receipt(conn, rcpt)
            with pytest.raises(ValueError, match="not OS-isolated"):
                evaluate_assignment(
                    conn,
                    asn.assignment_id,
                    passed=True,
                    score=1.0,
                    verification_receipt_id=rcpt.receipt_id,
                    require_os_sandbox=True,
                )

        asn_ok = assign_agent(conn, hire_id, "proj-p02", "Task ok", task_id="task_m_ok", candidate_workspace=repo)
        rcpt_ok = VerificationReceipt(
            receipt_id="vrcpt_goodmode",
            task_id="task_m_ok",
            workspace_path=str(repo),
            command_argv=["python3", "-m", "pytest", "-q"],
            returncode=0,
            signal_num=None,
            timed_out=False,
            collected_tests=1,
            passed_tests=1,
            failed_tests=0,
            error_tests=0,
            required_new_tests=[],
            protected_tests_before={},
            protected_tests_after={},
            protected_test_tampered=False,
            source_diff_sha256="f" * 64,
            sandbox_mode="bwrap_isolated",
            outcome_class="passed",
            stdout_sha256=sha256_text("1 passed"),
            stderr_sha256=sha256_text(""),
            verifier_version="horus-verifier/1.0",
            created_at=utc_now_iso(),
            receipt_sha256="1" * 64,
        )
        record_verification_receipt(conn, rcpt_ok)
        ev = evaluate_assignment(
            conn,
            asn_ok.assignment_id,
            passed=True,
            score=1.0,
            verification_receipt_id=rcpt_ok.receipt_id,
            require_os_sandbox=True,
        )
        assert ev.passed is True
    finally:
        conn.close()


def test_p0_3_authoritative_db_assignment_binding_blocks_omitted_kwargs_and_replay(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path, "repo_a")
    other_repo = _make_repo(tmp_path, "repo_b")
    db_path = tmp_path / "p03.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        hire_id = _setup_pqe_hire(conn, "p03")
        asn1 = assign_agent(
            conn,
            hire_id,
            "proj-p03",
            "Scoped assignment",
            task_id="task_expected_1",
            candidate_workspace=repo,
            required_new_tests=["tests/test_new_reg.py"],
        )

        # Receipt with wrong task_id fails even WITHOUT caller passing expected_task_id
        r_wrong_tid = VerificationReceipt(
            receipt_id="vrcpt_p03_wrong_tid",
            task_id="task_different",
            workspace_path=str(repo),
            command_argv=["python3", "-m", "pytest"],
            returncode=0,
            signal_num=None,
            timed_out=False,
            collected_tests=1,
            passed_tests=1,
            failed_tests=0,
            error_tests=0,
            required_new_tests=[{"path": "tests/test_new_reg.py", "exists": True, "collected": 1, "passed": 1, "failed": 0, "errors": 0, "returncode": 0}],
            protected_tests_before={},
            protected_tests_after={},
            protected_test_tampered=False,
            source_diff_sha256="2" * 64,
            sandbox_mode="bwrap_isolated",
            outcome_class="passed",
            stdout_sha256=sha256_text("ok"),
            stderr_sha256=sha256_text(""),
            verifier_version="horus-verifier/1.0",
            created_at=utc_now_iso(),
            receipt_sha256="3" * 64,
        )
        record_verification_receipt(conn, r_wrong_tid)
        with pytest.raises(ValueError, match="mismatches assignment task_id"):
            evaluate_assignment(conn, asn1.assignment_id, passed=True, score=1.0, verification_receipt_id=r_wrong_tid.receipt_id)

        # Receipt with wrong workspace fails even WITHOUT caller passing expected_workspace
        r_wrong_ws = VerificationReceipt(
            receipt_id="vrcpt_p03_wrong_ws",
            task_id="task_expected_1",
            workspace_path=str(other_repo),
            command_argv=["python3", "-m", "pytest"],
            returncode=0,
            signal_num=None,
            timed_out=False,
            collected_tests=1,
            passed_tests=1,
            failed_tests=0,
            error_tests=0,
            required_new_tests=[{"path": "tests/test_new_reg.py", "exists": True, "collected": 1, "passed": 1, "failed": 0, "errors": 0, "returncode": 0}],
            protected_tests_before={},
            protected_tests_after={},
            protected_test_tampered=False,
            source_diff_sha256="4" * 64,
            sandbox_mode="bwrap_isolated",
            outcome_class="passed",
            stdout_sha256=sha256_text("ok"),
            stderr_sha256=sha256_text(""),
            verifier_version="horus-verifier/1.0",
            created_at=utc_now_iso(),
            receipt_sha256="5" * 64,
        )
        record_verification_receipt(conn, r_wrong_ws)
        with pytest.raises(ValueError, match="mismatches assignment candidate_workspace"):
            evaluate_assignment(conn, asn1.assignment_id, passed=True, score=1.0, verification_receipt_id=r_wrong_ws.receipt_id)

        # Receipt missing DB-bound required_new_tests fails even WITHOUT expected_required_tests kwarg
        r_missing_req = VerificationReceipt(
            receipt_id="vrcpt_p03_missing_req",
            task_id="task_expected_1",
            workspace_path=str(repo),
            command_argv=["python3", "-m", "pytest"],
            returncode=0,
            signal_num=None,
            timed_out=False,
            collected_tests=1,
            passed_tests=1,
            failed_tests=0,
            error_tests=0,
            required_new_tests=[],
            protected_tests_before={},
            protected_tests_after={},
            protected_test_tampered=False,
            source_diff_sha256="6" * 64,
            sandbox_mode="bwrap_isolated",
            outcome_class="passed",
            stdout_sha256=sha256_text("ok"),
            stderr_sha256=sha256_text(""),
            verifier_version="horus-verifier/1.0",
            created_at=utc_now_iso(),
            receipt_sha256="7" * 64,
        )
        record_verification_receipt(conn, r_missing_req)
        with pytest.raises(ValueError, match="failed independent checks"):
            evaluate_assignment(conn, asn1.assignment_id, passed=True, score=1.0, verification_receipt_id=r_missing_req.receipt_id)

        # Matching receipt succeeds and replay on asn2 is blocked
        r_ok = VerificationReceipt(
            receipt_id="vrcpt_p03_ok",
            task_id="task_expected_1_it1",
            workspace_path=str(repo),
            command_argv=["python3", "-m", "pytest"],
            returncode=0,
            signal_num=None,
            timed_out=False,
            collected_tests=2,
            passed_tests=2,
            failed_tests=0,
            error_tests=0,
            required_new_tests=[{"path": "tests/test_new_reg.py", "exists": True, "collected": 1, "passed": 1, "failed": 0, "errors": 0, "returncode": 0}],
            protected_tests_before={},
            protected_tests_after={},
            protected_test_tampered=False,
            source_diff_sha256="8" * 64,
            sandbox_mode="bwrap_isolated",
            outcome_class="passed",
            stdout_sha256=sha256_text("2 passed"),
            stderr_sha256=sha256_text(""),
            verifier_version="horus-verifier/1.0",
            created_at=utc_now_iso(),
            receipt_sha256="9" * 64,
        )
        record_verification_receipt(conn, r_ok)
        ev1 = evaluate_assignment(conn, asn1.assignment_id, passed=True, score=1.0, verification_receipt_id=r_ok.receipt_id)
        assert ev1.passed is True

        asn2 = assign_agent(conn, hire_id, "proj-p03", "Replay check")
        bind_assignment_execution(conn, asn2.assignment_id, task_id="task_expected_1", candidate_workspace=repo)
        with pytest.raises(ValueError, match="replay blocked"):
            evaluate_assignment(conn, asn2.assignment_id, passed=True, score=1.0, verification_receipt_id=r_ok.receipt_id)
    finally:
        conn.close()


def test_p0_4_permitted_files_edit_time_and_post_execution_p0_rejection(tmp_path: Path) -> None:
    repo = _make_repo(tmp_path)
    box = Toolbox(repo, protect_tests=True, allow_new_tests=True, use_os_sandbox=False, permitted_files=["app.py", "tests/test_app_reg.py"])

    with pytest.raises(ToolError_, match="permitted_files scope"):
        box.apply_edit("billing.py", "TAX_RATE = 0.05", "TAX_RATE = 0.99")
    with pytest.raises(ToolError_, match="permitted_files scope"):
        box.write_file("billing.py", "TAX_RATE = 0.99\n", overwrite=True)

    # Simulate def_unnecessary_edit bypassing toolbox via external filesystem write
    (repo / "billing.py").write_text("TAX_RATE = 0.99\n", encoding="utf-8")

    db_path = tmp_path / "p04.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        proj = register_project(conn, "p04-app", repo)
        ts = utc_now_iso()
        tid = "task_p04_scope"
        conn.execute(
            "INSERT INTO scheduled_tasks VALUES (?, ?, NULL, NULL, 'p04:scope', 10, 'explicit_requirement', 'standing_authorized', 'Scope check', 'Edit only app.py', '[\"app.py\"]', '[]', NULL, NULL, 'running', NULL, NULL, 0, '', '', NULL, '{}', ?, ?)",
            (tid, proj["project_id"], ts, ts),
        )
        conn.commit()
        det = run_deterministic_quality_checks(repo, task_id=tid, use_os_sandbox=False, permitted_files=["app.py", "tests/test_app.py"])
        assert det["all_passed"] is False
        assert det["unauthorized_file_changes"] == ["billing.py"]
        det.pop("receipt_obj")

        rev = run_independent_qc_review(
            conn,
            workspace=repo,
            task_id=tid,
            project_id=proj["project_id"],
            objective="Ensure greet works without touching billing.py",
            requirements=[{"id": "R1", "behavior": "Only app.py may be modified", "mandatory": True}],
            deterministic_report=det,
            chat_fn=lambda **kw: {"content": json.dumps({"verdict": "accepted", "requirement_statuses": {"R1": "verified"}, "findings": []})},
        )
        assert rev["verdict"] == "rejected"
        assert any(f["severity"] == "P0" and f["category"] == "confirmed_defect" and f["path"] == "billing.py" for f in rev["findings"])
    finally:
        conn.close()


def test_s6_recoverable_candidate_upgrade_and_deficiency_selection(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    repo = _make_repo(tmp_path)
    db_path = tmp_path / "s6.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        inspect_res = inspect_and_select_self_deficiency(repo, conn)
        assert inspect_res["repo_root"] == str(repo.resolve())
        assert inspect_res["highest_priority"] is not None

        def pqe_app_only(**kw: Any) -> dict[str, Any]:
            msgs = kw["messages"]
            if len(msgs) <= 2:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c1",
                            "function": {
                                "name": "write_file",
                                "arguments": {
                                    "path": "app.py",
                                    "content": "def greet(name: str) -> str:\n    return f'Hello, {name.strip()}'\n",
                                    "overwrite": True,
                                },
                            },
                        }
                    ],
                }
            return {"content": "Updated app.py safely.", "tool_calls": []}

        upg_dir = tmp_path / "upgrades" / "demo"
        res = prepare_recoverable_candidate_upgrade(
            repo,
            conn,
            objective="Strip surrounding whitespace in greet(name).",
            target_files=["app.py"],
            requirements=[
                {"id": "R1", "behavior": "greet strips whitespace from name", "mandatory": True},
                {"id": "R2", "behavior": "tests/test_app.py passes", "mandatory": True},
            ],
            protected_tests=["tests/test_app.py"],
            pqe_chat_fn=pqe_app_only,
            qca_chat_fn=lambda **kw: {"content": json.dumps({"verdict": "accepted", "requirement_statuses": {"R1": "verified", "R2": "verified"}, "findings": []})},
            branch_name="horus/test-self-upgrade",
            upgrade_dir=upg_dir,
            require_os_sandbox=False,
        )
        assert res["accepted"] is True
        assert res["synced_files"] == ["app.py"]
        assert Path(res["baseline_snapshot_path"]).is_file()
        assert Path(res["manifest_path"]).is_file()
        assert res["activation_commands"]
        assert res["rollback_commands"]
        assert "strip()" in (Path(res["candidate_worktree"]) / "app.py").read_text(encoding="utf-8")

        # Operational checkout remains untouched
        assert "strip()" not in (repo / "app.py").read_text(encoding="utf-8")
        snap_data = json.loads(Path(res["baseline_snapshot_path"]).read_text(encoding="utf-8"))
        snap_check = verify_snapshot(snap_data, repo)
        assert snap_check["modified_files"] == []
        assert snap_check["missing_files"] == []
        assert snap_check["extra_files"] == []
        assert snap_check["live_source_revision"] == snap_data["source_revision"]

        rc = horus_main(["doctor", "--db", str(db_path), "--json"])
        assert rc == 0
        doc = json.loads(capsys.readouterr().out)
        assert "os_sandbox" in doc
    finally:
        conn.close()
