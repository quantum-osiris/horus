# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

from __future__ import annotations

import json
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from horus.cli import main as horus_main
from horus.db import connect, init_db, record_inference_receipt, utc_now_iso
from horus.desktop.bridge import DesktopPolicy, WindowsDesktopBridge
from horus.projects.service import (
    cancel_task,
    enqueue_gap_proposal,
    enqueue_operator_task,
    inspect_queue,
    list_operator_intents,
    list_projects,
    manual_assign_task,
    pause_project,
    pause_task,
    poll_project_events,
    record_operator_intent,
    register_project,
    resume_project,
    select_qualified_employee,
    tick_scheduler,
)
from horus.workforce.permissions import grant_permission
from horus.workforce.service import create_position, hire_agent, qualify_agent, recruit_agent


def _git(repo: Path, *args: str) -> str:
    proc = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True)
    return (proc.stdout or "").strip()


def _make_sample_project(tmp_path: Path) -> Path:
    repo = tmp_path / "app_repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "calc.py").write_text(
        "def compute(x: int) -> int:\n    return x * 2\n",
        encoding="utf-8",
    )
    (repo / "tests" / "test_calc.py").write_text(
        "from calc import compute\n\ndef test_compute():\n    assert compute(3) == 6\n",
        encoding="utf-8",
    )
    _git(repo, "init")
    _git(repo, "config", "user.email", "test@horus.local")
    _git(repo, "config", "user.name", "HORUS Test")
    _git(repo, "add", ".")
    _git(repo, "commit", "-m", "initial")
    return repo


def _seed_live_employee(
    conn: Any,
    *,
    name: str = "s4-eng",
    skill_slug: str = "python-core",
    grant_exec: bool = True,
) -> tuple[str, str]:
    ts = utc_now_iso()
    agent = recruit_agent(
        conn,
        name=name,
        role_specialization="python-systems-engineer",
        base_model="qiskit-coder:14b",
        provider_hint="ollama",
    )
    rcpt_id = record_inference_receipt(
        conn,
        provider="ollama",
        model="qiskit-coder:14b",
        capability_class="live_inference",
        is_fixture=False,
        request_payload={"kind": "s4_test_exam"},
        response_text="def solve(): return 1",
        latency_ms=25,
        metadata={
            "runtime_attestation": {
                "attested": True,
                "mock_header_detected": False,
                "model_digest": "b" * 64,
            },
            "subject_id": agent.agent_id,
            "exam_slug": f"s4-exam-{skill_slug}",
        },
    )
    kid = f"k_{skill_slug}"
    sid = f"sk_{skill_slug}"
    cid = f"crs_{skill_slug}"
    eid = f"exam_{skill_slug}"
    # The whole id: agent ids are "agent_" + hex, so the first 8 characters kept only two random
    # hex digits and two employees in one test collided one run in 256 (UNIQUE failed, CI 3.14).
    aid = f"att_{agent.agent_id}"
    conn.execute(
        "INSERT OR IGNORE INTO thoth_knowledge (id, slug, title, domain, content, created_at) VALUES (?, ?, ?, 'engineering', 'core', ?)",
        (kid, skill_slug, skill_slug, ts),
    )
    conn.execute(
        "INSERT OR IGNORE INTO thoth_skills (id, slug, name, knowledge_id, level, description) VALUES (?, ?, ?, ?, 'foundational', 'Core')",
        (sid, skill_slug, skill_slug, kid),
    )
    conn.execute(
        "INSERT OR IGNORE INTO thoth_courses (id, slug, title, description, created_at) VALUES (?, ?, ?, 'desc', ?)",
        (cid, f"crs-{skill_slug}", f"Course {skill_slug}", ts),
    )
    conn.execute(
        "INSERT OR IGNORE INTO thoth_examinations (id, course_id, slug, title, pass_threshold, held_out_lab_ids_json) VALUES (?, ?, ?, ?, 0.8, '[]')",
        (eid, cid, f"s4-exam-{skill_slug}", f"Exam {skill_slug}"),
    )
    conn.execute(
        "INSERT INTO thoth_exam_attempts (id, exam_id, subject_id, score, passed, capability_class, is_fixture, receipt_id, grading_report_json, created_at) VALUES (?, ?, ?, 1.0, 1, 'live_inference', 0, ?, '{}', ?)",
        (aid, eid, agent.agent_id, rcpt_id, ts),
    )
    conn.commit()
    qualify_agent(conn, agent.agent_id, aid, skill_slug=skill_slug)
    pos = create_position(
        conn,
        title=f"S4 Position {skill_slug}",
        required_skills=[{"skill": skill_slug, "min_proficiency": 0.8}],
        min_proficiency=0.8,
    )
    hire = hire_agent(conn, agent.agent_id, pos.position_id)
    if grant_exec:
        grant_permission(conn, agent.agent_id, hire.hire_id, "execute_assignment")
    return agent.agent_id, hire.hire_id


def test_s41_change_detection_dedup_lease_recovery_and_write_serialization(tmp_path: Path) -> None:
    repo = _make_sample_project(tmp_path)
    db_path = tmp_path / "horus_s4.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        proj = register_project(conn, "sample-calc", repo, required_competencies=["python-core"])
        assert proj["status"] == "active"
        assert len(list_projects(conn)) == 1

        # Idle poll stays dormant
        idle = poll_project_events(conn, "sample-calc")
        assert idle["dormant"] is True
        assert idle["tasks_queued"] == 0

        # Operator changes calc.py interface -> AST finds impacted tests/test_calc.py -> 1 task queued
        (repo / "calc.py").write_text("def compute(x: int) -> int:\n    return x * 3\n", encoding="utf-8")
        _git(repo, "add", "calc.py")
        _git(repo, "commit", "-m", "break compute")

        evt1 = poll_project_events(conn, "sample-calc")
        assert evt1["dormant"] is False
        assert evt1["events_created"] == 1
        assert evt1["tasks_queued"] == 1
        assert "tests/test_calc.py" in evt1["impacted_tests"]

        # Duplicate poll at same revision creates zero new tasks
        evt2 = poll_project_events(conn, "sample-calc")
        assert evt2["dormant"] is True
        assert evt2["tasks_queued"] == 0
        assert len(inspect_queue(conn, project_ref="sample-calc")) == 1

        # Simulate write-target serialization: insert another task targeting calc.py claimed & unexpired
        t_busy = enqueue_operator_task(
            conn,
            "sample-calc",
            title="Concurrent writer",
            objective="Edit calc.py",
            write_targets=["calc.py"],
            priority=5,
        )
        future_exp = (datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat()
        conn.execute(
            "UPDATE scheduled_tasks SET status = 'claimed', claim_owner = 'other-worker', claim_lease_expires_at = ? WHERE task_id = ?",
            (future_exp, t_busy["task_id"]),
        )
        conn.commit()

        _seed_live_employee(conn, skill_slug="python-core", grant_exec=True)

        # Since max_concurrent_tasks=1 and calc.py is busy, tick does NOT claim change task
        blocked_tick = tick_scheduler(conn, project_ref="sample-calc", use_os_sandbox=False, candidate_base_dir=tmp_path / "cands")
        assert blocked_tick["dormant"] is True
        assert blocked_tick["executed"] == 0

        # Simulate crashed lease (expired timestamp) -> recovered cleanly back to queued
        past_exp = (datetime.now(timezone.utc) - timedelta(seconds=60)).isoformat()
        conn.execute(
            "UPDATE scheduled_tasks SET status = 'running', claim_lease_expires_at = ? WHERE task_id = ?",
            (past_exp, t_busy["task_id"]),
        )
        conn.commit()
        cancel_task(conn, evt1["task_id"])  # test cancel while leaving t_busy to recover

        turn = 0

        def fix_chat(**kwargs: Any) -> dict[str, Any]:
            nonlocal turn
            turn += 1
            if turn == 1:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "c1", "function": {"name": "read_file", "arguments": {"path": "calc.py"}}}
                    ],
                    "prompt_eval_count": 15,
                    "eval_count": 6,
                }
            if turn == 2:
                return {
                    "content": "",
                    "tool_calls": [
                        {
                            "id": "c2",
                            "function": {
                                "name": "apply_edit",
                                "arguments": {
                                    "path": "calc.py",
                                    "search": "    return x * 3",
                                    "replace": "    return x * 2",
                                },
                            },
                        }
                    ],
                    "prompt_eval_count": 20,
                    "eval_count": 10,
                }
            if turn == 3:
                return {
                    "content": "",
                    "tool_calls": [
                        {"id": "c3", "function": {"name": "run_command", "arguments": {"command": "python3 -m pytest -q"}}}
                    ],
                    "prompt_eval_count": 20,
                    "eval_count": 8,
                }
            return {
                "content": "Fixed calc.py back to x * 2 and tests pass.",
                "tool_calls": [],
                "prompt_eval_count": 15,
                "eval_count": 8,
            }

        res_tick = tick_scheduler(
            conn,
            project_ref="sample-calc",
            chat_fn=fix_chat,
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands",
        )
        assert t_busy["task_id"] in res_tick["recovered_leases"]
        assert res_tick["executed"] == 1
        assert res_tick["tasks"][0]["status"] == "completed", res_tick
        assert res_tick["tasks"][0]["passed"] is True
        # Second tick after completion is dormant (zero duplicate execution)
        assert tick_scheduler(conn, project_ref="sample-calc", use_os_sandbox=False)["dormant"] is True
    finally:
        conn.close()


def test_s42_qualification_permission_priority_nochange_and_gap_promotion(tmp_path: Path) -> None:
    repo = _make_sample_project(tmp_path)
    db_path = tmp_path / "horus_s42.db"
    init_db(db_path)
    conn = connect(db_path)
    try:
        register_project(conn, "proj2", repo, required_competencies=["missing-skill"])

        # Seed employee WITHOUT permission -> blocked
        aid_noperm, _ = _seed_live_employee(conn, name="no-perm-eng", skill_slug="missing-skill", grant_exec=False)
        sel_block = select_qualified_employee(conn, ["missing-skill"])
        assert sel_block["qualified"] is False

        t1 = enqueue_operator_task(
            conn,
            "proj2",
            title="Need qualified eng",
            objective="Verify calc.py",
            priority=20,
        )
        # Unqualified / unpermitted escalates to THOTH
        esc = tick_scheduler(conn, project_ref="proj2", use_os_sandbox=False)
        assert esc["executed"] == 1
        assert esc["tasks"][0]["status"] == "escalated_to_thoth"

        # Now seed fully permitted qualified employee on python-core
        aid_ok, _ = _seed_live_employee(conn, name="ok-eng", skill_slug="python-core", grant_exec=True)

        # Insert an open gap proposal and promote it (priority=70) vs operator task (priority=10)
        ts = utc_now_iso()
        conn.execute(
            """
            INSERT INTO gap_proposals (
                gap_id, dedup_key, title, classification, severity, affected_paths_json,
                evidence_json, required_competencies_json, acceptance_criteria_json,
                upstream_candidates_json, status, created_at, updated_at
            ) VALUES ('gap_s4demo', 'demo:gap', 'Improve calc docstring', 'missing_doc', 'P2',
                      '["calc.py"]', '{}', '["python-core"]', '["tests pass"]', '[]', 'open', ?, ?)
            """,
            (ts, ts),
        )
        conn.commit()
        g_task = enqueue_gap_proposal(conn, "proj2", "gap_s4demo", priority=70, required_competencies=["python-core"])
        # Re-enqueuing same gap is deduplicated
        g_dup = enqueue_gap_proposal(conn, "proj2", "gap_s4demo", priority=70, required_competencies=["python-core"])
        assert g_dup["deduplicated"] is True

        op_task = enqueue_operator_task(
            conn,
            "proj2",
            title="Genuine no-change check",
            objective="Verify tests pass cleanly without edits.",
            required_competencies=["python-core"],
            priority=10,
        )

        # Priority 10 runs before priority 70 gap task; genuine no-change produces no patch
        no_edit_tick = tick_scheduler(
            conn,
            project_ref="proj2",
            max_tasks=1,
            chat_fn=lambda **kw: {"content": "No changes needed.", "tool_calls": [], "prompt_eval_count": 10, "eval_count": 5},
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands",
        )
        assert no_edit_tick["tasks"][0]["task_id"] == op_task["task_id"]
        assert no_edit_tick["tasks"][0]["no_change_verified"] is True
        assert no_edit_tick["tasks"][0]["edits_applied"] == 0

        # Repeated failure circuit breaker test
        fail_task = enqueue_operator_task(
            conn,
            "proj2",
            title="Repeated failing task",
            objective="Fail twice identically",
            required_competencies=["python-core"],
            priority=5,
        )
        bad_turn = 0

        def break_chat(**kw: Any) -> dict[str, Any]:
            nonlocal bad_turn
            bad_turn += 1
            return {"content": "Failed.", "tool_calls": [], "prompt_eval_count": 5, "eval_count": 2}

        # Seed a failing verifier by writing failing test in repo clone via task objective? Instead break calc temporarily in project repo
        (repo / "calc.py").write_text("def compute(x: int) -> int:\n    return x * 99\n", encoding="utf-8")
        r1 = tick_scheduler(
            conn,
            project_ref="proj2",
            max_tasks=1,
            chat_fn=break_chat,
            use_os_sandbox=False,
            auto_retry_once=True,
            candidate_base_dir=tmp_path / "cands",
        )
        assert r1["tasks"][0]["task_id"] == fail_task["task_id"]
        assert r1["tasks"][0]["status"] == "queued"

        r2 = tick_scheduler(
            conn,
            project_ref="proj2",
            max_tasks=1,
            chat_fn=break_chat,
            use_os_sandbox=False,
            auto_retry_once=True,
            candidate_base_dir=tmp_path / "cands",
        )
        assert r2["tasks"][0]["status"] == "failed"
        assert r2["tasks"][0]["repeated_failure_stopped"] is True

        # Restore calc.py and run gap task to tested completion
        (repo / "calc.py").write_text("def compute(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
        g_done = tick_scheduler(
            conn,
            project_ref="proj2",
            max_tasks=1,
            chat_fn=lambda **kw: {"content": "Gap verified.", "tool_calls": [], "prompt_eval_count": 8, "eval_count": 4},
            use_os_sandbox=False,
            candidate_base_dir=tmp_path / "cands",
        )
        assert g_done["tasks"][0]["task_id"] == g_task["task_id"]
        assert g_done["tasks"][0]["status"] == "completed"
        gap_row = conn.execute("SELECT status FROM gap_proposals WHERE gap_id = 'gap_s4demo'").fetchone()
        assert str(gap_row["status"]) == "resolved"

        # Intent tracking separates inferred intent from privileged authorization
        intent = record_operator_intent(
            conn,
            project_ref="proj2",
            summary="Merge RC into main automatically",
            intent_type="inferred_intent",
            authorization_level="authorized_reversible",
            requires_protected_or_destructive=True,
        )
        assert intent["authorization_level"] == "operator_approval_required"
        assert len(list_operator_intents(conn, project_ref="proj2")) == 1

        # Pause/resume project & task controls & manual assign + CLI coverage
        assert pause_project(conn, "proj2")["status"] == "paused"
        assert poll_project_events(conn, "proj2")["dormant"] is True
        assert resume_project(conn, "proj2")["status"] == "active"
        t_ctl = enqueue_operator_task(conn, "proj2", title="Manual control", objective="Check controls", required_competencies=["python-core"])
        assert pause_task(conn, t_ctl["task_id"])["status"] == "paused"
        assert manual_assign_task(conn, t_ctl["task_id"], aid_ok)["assigned_agent_id"] == aid_ok
        assert cancel_task(conn, t_ctl["task_id"])["status"] == "cancelled"
        assert horus_main(["projects", "list", "--db", str(db_path), "--json"]) == 0
    finally:
        conn.close()


def test_desktop_bridge_prunes_dead_spawned_launcher_pids() -> None:
    bridge = WindowsDesktopBridge(policy=DesktopPolicy(allowed_processes=("notepad.exe",)))
    bridge._stopped = False
    bridge._launched_pids = {331368: "Notepad", 294700: "Notepad"}
    bridge._rpc = lambda op, **kw: {"ok": True, "closed_pid": kw["pid"]}  # type: ignore[method-assign]
    bridge.list_windows = lambda limit=100: [{"pid": 1234, "process_name": "explorer"}]  # type: ignore[method-assign]
    bridge.close_launched_app(331368)
    assert bridge._launched_pids == {}
