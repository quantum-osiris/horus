# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Exercise the operator-facing daily brief with a project copy and isolated SQLite."""

from __future__ import annotations

import json
import shutil
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest

from horus import db, workbench_api
from horus.agile import build_board
from horus.inference.base import ProviderHealth
from horus.projects.service import enqueue_operator_task, register_project


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "horus"
    source = Path(__file__).resolve().parents[1] / "AGILE"
    agile = repo / "AGILE"
    (agile / "Backlog").mkdir(parents=True)
    for name in ("Backlog/roadmap.json", "triage.lock.json", "triage.dna"):
        shutil.copyfile(source / name, agile / name)
    (agile / "plan.py").write_text("raise AssertionError('imported project code')\n")
    (repo / "TASKS.md").write_text("- DONE · unrelated\n- VERIFIED_LOCAL · unrelated\n" * 20)
    monkeypatch.setattr(workbench_api, "_probe_alpha_usb", dict)
    monkeypatch.setattr(workbench_api, "probe_bwrap_sandbox", dict)
    monkeypatch.setattr(
        workbench_api,
        "discover_dnalang",
        lambda: SimpleNamespace(
            available=False,
            dnalang_version="",
            simulator="",
        ),
    )
    offline = SimpleNamespace(health=lambda: ProviderHealth("test", False, "fixture_driven"))
    with closing(db.connect(db.init_db(tmp_path / "test.sqlite"))) as conn:

        def brief():
            return workbench_api.build_daily_brief(
                conn,
                repos=[repo],
                ollama_provider=offline,
                litert_provider=offline,
            )

        yield repo, conn, brief


def test_unobserved_plan_does_not_inherit_task_counts_or_publish_ready_work(project):
    repo, conn, brief = project
    expected = build_board(repo, db=conn)
    payload = brief()
    card = payload["cards"]["agile_backlog"]
    assert payload["tasks_ledger"]["counts"]["done"] == 20
    assert card["done_count"] == 0
    assert card["total_count"] == payload["agile"]["total_stories"] == expected["total_count"]
    assert card["observed_count"] == payload["agile"]["observed_count"] == 0
    assert card["unknown_count"] == payload["agile"]["unknown_count"] == expected["total_count"]
    assert card["authority"] == "NONE"
    assert card["focus"] == {"id": expected["focus"], "signal": "INSPECT"}
    assert not card["observed_busy"]
    assert card["ready_stories"] == []
    assert card["inspect_stories"][0]["id"] == expected["focus"]
    assert payload["agile"]["focus"]["signal"] == "INSPECT"
    assert all(sprint["done_count"] == 0 for sprint in payload["agile"]["sprints"])


def test_only_unblocked_proposals_are_ready_and_claims_suspend_them(project):
    repo, conn, brief = project
    register_project(conn, "horus", repo)
    payload = brief()
    card = payload["cards"]["agile_backlog"]
    assert 0 < card["observed_count"] == payload["agile"]["observed_count"] < card["total_count"]
    assert (
        card["unknown_count"]
        == payload["agile"]["unknown_count"]
        == card["total_count"] - card["observed_count"]
    )
    assert [s["id"] for s in card["ready_stories"]] == ["HA-01"]
    assert card["ready_stories"][0]["files"] == ["horus"]
    enqueue_operator_task(conn, "horus", title="Other work", objective="Busy worker")
    conn.execute("UPDATE scheduled_tasks SET status='claimed'")
    changes = conn.total_changes
    payload = brief()
    assert conn.in_transaction and conn.total_changes == changes
    assert payload["agile"]["observed_busy"]
    assert payload["cards"]["agile_backlog"]["observed_busy"]
    assert payload["cards"]["agile_backlog"]["focus"] is None
    assert payload["cards"]["agile_backlog"]["ready_stories"] == []


def test_completion_without_matching_evidence_is_review_not_done(project):
    repo, conn, brief = project
    register_project(conn, "horus", repo)
    key = build_board(repo, db=conn)["stories"][0]["story_key"]
    enqueue_operator_task(conn, "horus", title="Test", objective="Review", dedup_key=key)
    conn.execute("UPDATE scheduled_tasks SET status='completed'")
    payload = brief()
    card = payload["cards"]["agile_backlog"]
    assert card["done_count"] == 0
    assert card["ready_stories"] == []
    assert [s["id"] for s in card["review_stories"]] == ["HA-01"]
    assert payload["priorities"]["items"][0]["signal"] == "REVIEW"


def test_one_hold_allows_independent_work_but_a_conflict_pauses_proposals(project):
    repo, conn, brief = project
    path = repo / "AGILE/Backlog/roadmap.json"
    plan = json.loads(path.read_text())
    plan["stories"][1]["depends"] = []
    path.write_text(json.dumps(plan))
    register_project(conn, "horus", repo)
    key = build_board(repo, db=conn)["stories"][0]["story_key"]
    enqueue_operator_task(conn, "horus", title="Queued", objective="Wait", dedup_key=key)
    payload = brief()
    assert payload["agile"]["stories"][0]["signal"] == "HOLD"
    assert [s["id"] for s in payload["cards"]["agile_backlog"]["ready_stories"]] == ["HA-02"]

    plan["stories"][0]["title"] += " changed"
    path.write_text(json.dumps(plan))
    payload = brief()
    assert payload["agile"]["focus"]["signal"] == "RECONCILE"
    assert payload["cards"]["agile_backlog"]["ready_stories"] == []


@pytest.mark.parametrize("problem", ["missing", "drift", "linked", "nested", "unavailable_db"])
def test_unreadable_plan_or_evidence_fails_closed(project, problem, monkeypatch):
    repo, conn, brief = project
    agile = repo / "AGILE"
    if problem == "missing":
        (agile / "Backlog/roadmap.json").unlink()
    elif problem == "drift":
        (agile / "triage.dna").write_text("changed")
    elif problem == "linked":
        roadmap = agile / "Backlog/roadmap.json"
        roadmap.symlink_to(roadmap.rename(repo / "other.json"))
    elif problem == "nested":
        (agile / "Backlog/roadmap.json").write_text("[" * 10000 + "0" + "]" * 10000)
    else:
        monkeypatch.setattr(workbench_api, "list_missions", lambda *args, **kwargs: [])
        conn.execute("ALTER TABLE managed_projects RENAME TO unavailable")
    payload = brief()
    assert not payload["agile"]["available"]
    assert payload["agile"]["focus"] is None
    card = payload["cards"]["agile_backlog"]
    assert card["ready_stories"] == []
    assert card["done_count"] == card["total_count"] == 0
    assert card["observed_count"] == card["unknown_count"] == 0
    assert card["focus"] is None


@pytest.mark.parametrize("error", [TypeError, AttributeError, KeyError, IndexError])
def test_malformed_database_rows_do_not_expose_details_or_ready_work(project, monkeypatch, error):
    _, _, brief = project

    def unreadable(*args, **kwargs):
        raise error("unexpected column at /private/backup")

    monkeypatch.setattr(workbench_api, "build_board", unreadable)
    payload = brief()
    assert not payload["agile"]["available"]
    assert not payload["cards"]["agile_backlog"]["ready_stories"]
    assert "/private/backup" not in json.dumps(payload)


def test_imported_text_and_paths_are_not_exposed(project):
    repo, conn, brief = project
    path = repo / "AGILE/Backlog/roadmap.json"
    plan = json.loads(path.read_text())
    plan["sprints"][0] = "Sprint token=never_display_01"
    plan["stories"][0].update(
        title="Review ghp_123456789012345678901234567890",
        outcome="Read ../../hidden/private.env",
        scope=["private/owner_file.py"],
    )
    path.write_text(json.dumps(plan))
    register_project(conn, "horus", repo)
    payload = brief()
    rendered = json.dumps([payload["agile"], payload["cards"]["agile_backlog"], payload["priorities"]])
    for unsafe in ("never_display_01", "12345678901234567890", "hidden/private.env", "owner_file.py"):
        assert unsafe not in rendered


@pytest.mark.parametrize("command", ["agile check", "Agile NEXT"])
def test_agile_terminal_presets_only_read_planning_data(project, command, monkeypatch):
    repo, conn, _ = project
    register_project(conn, "horus", repo)
    path = repo / "AGILE/Backlog/roadmap.json"
    data = json.loads(path.read_text())
    data["stories"][0]["title"] = "Review token=private_example_42"
    path.write_text(json.dumps(data))

    def no_subprocess(*args, **kwargs):
        pytest.fail("The terminal must never execute a served project's planner")

    monkeypatch.setattr(workbench_api.subprocess, "run", no_subprocess)
    for with_script in (True, False):
        if not with_script:
            (repo / "AGILE/plan.py").unlink()
        res = workbench_api.execute_workbench_terminal([repo], body={"command": command})
        assert set(res) == {"ok", "command", "repo", "exit_code", "output", "duration_ms"}
        assert res["ok"] and res["exit_code"] == 0
        assert res["repo"] == repo.name and res["command"] == command
        assert "private_example_42" not in res["output"]
        if command == "agile check":
            assert "PASS" in res["output"] and "NOT_RUN" in res["output"]
        else:
            assert "INSPECT HA-01" in res["output"] and "PROPOSE" not in res["output"]

    (repo / "AGILE/triage.dna").write_text("drift")
    res = workbench_api.execute_workbench_terminal([repo], body={"command": command})
    assert not res["ok"] and res["exit_code"] != 0
    assert "BLOCKED" in res["output"] and str(repo) not in res["output"]


def test_mobile_retry_cannot_duplicate_intent_session_or_dispatch(project):
    repo, conn, _ = project
    from horus.tui.runtime import TUI_SESSIONS_SQL

    conn.executescript(TUI_SESSIONS_SQL)
    register_project(conn, "horus", repo, max_turns_budget=7)
    sessions, dispatches = [], []

    def create(params):
        sessions.append(params)
        return {"session_id": "s"}

    def submit(session_id, request):
        dispatches.append((session_id, request["request_id"]))
        return {"ok": True}

    service = SimpleNamespace(repos=[repo], create_session=create, submit=submit)
    body = {
        "objective": "Investigate failure",
        "dedup_key": "reviewed-decision",
        "acceptance_criteria": ["Retain original receipts"],
        "execute_now": True,
    }
    promote = workbench_api.promote_to_mission
    first = promote(conn, session_service=service, body=body)
    second = promote(conn, session_service=service, body=body)
    assert second["task_id"] == first["task_id"] and second["deduplicated"]
    assert second["dispatched"] is None
    assert len(sessions) == len(dispatches) == 1
    for change in (
        {"objective": "different"},
        {"acceptance_criteria": ["Ignore receipts"]},
        {"constraints": ["different"]},
        {"repo": "outside-project"},
        {"execute_now": False},
        {"execute_now": "false"},
        {"acceptance_criteria": [{"id": "R1", "behavior": "Retain original receipts", "mandatory": "false"}]},
    ):
        with pytest.raises(ValueError):
            promote(conn, session_service=service, body=body | change)
    assert conn.execute("SELECT count(*) FROM operator_intents").fetchone()[0] == 1
    assert conn.execute("SELECT count(*) FROM scheduled_tasks").fetchone()[0] == 1
    assert conn.execute("SELECT max_turns_budget FROM managed_projects").fetchone()[0] == 7
    assert len(sessions) == len(dispatches) == 1


def test_invalid_mobile_requirement_rolls_back_admission(project):
    repo, conn, _ = project
    body = {
        "objective": "Inspect failure",
        "dedup_key": "new",
        "requirements": [{"id": "R1", "behavior": "one"}, {"id": "R1", "behavior": "other"}],
    }
    with pytest.raises(ValueError):
        workbench_api.promote_to_mission(conn, session_service=SimpleNamespace(repos=[repo]), body=body)
    for table in ("operator_intents", "scheduled_tasks", "eqd_requirements"):
        assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0


@pytest.mark.parametrize(
    "field",
    [
        {"write_targets": ["/tmp/a"]},
        {"write_targets": ["foo/../../a"]},
        {"write_targets": ["C:/a"]},
        {"write_targets": ["nested/id_rsa"]},
        {"write_targets": ["a"] * 31},
        {"write_targets": [".env"]},
        {"write_targets": "bad"},
        {"constraints": ["c"] * 21},
        {"acceptance_criteria": ["a"] * 16},
        {"acceptance_criteria": ["x" * 20000]},
        {"origin_session_id": "outside"},
    ],
)
def test_invalid_mobile_boundary_has_no_effect(project, field):
    repo, conn, _ = project
    service = SimpleNamespace(repos=[repo], get_session=lambda sid: {"workspace_path": str(repo.parent)})
    with pytest.raises(ValueError):
        workbench_api.promote_to_mission(
            conn, session_service=service, body={"objective": "Observe", "execute_now": True, **field}
        )
    assert not conn.execute("SELECT 1 FROM scheduled_tasks").fetchone()
    assert not conn.execute("SELECT 1 FROM operator_intents").fetchone()


def test_mobile_dispatch_requires_active_project_and_reconciles_lost_reply(project):
    from horus.tui.runtime import TUI_SESSIONS_SQL

    repo, conn, _ = project
    conn.executescript(TUI_SESSIONS_SQL)
    register_project(conn, "horus", repo)
    effects = []

    def lose_ack(session_id, request):
        effects.append(request["request_id"])
        raise TimeoutError("response lost")

    service = SimpleNamespace(repos=[repo], create_session=lambda body: {"session_id": "s"}, submit=lose_ack)
    body = {"objective": "Review", "execute_now": True, "dedup_key": "decision-2"}
    conn.execute("UPDATE managed_projects SET status='paused'")
    conn.commit()
    with pytest.raises(ValueError):
        workbench_api.promote_to_mission(conn, session_service=service, body=body)
    assert not conn.execute("SELECT 1 FROM scheduled_tasks").fetchone()
    conn.execute("UPDATE managed_projects SET status='active'")
    conn.commit()
    with pytest.raises(TimeoutError):
        workbench_api.promote_to_mission(conn, session_service=service, body=body)
    retry = workbench_api.promote_to_mission(conn, session_service=service, body=body)
    assert retry["deduplicated"] and retry["dispatched"] is None
    assert retry["mission"]["status"] == "paused"
    assert effects == ["mission_" + retry["task_id"]]
