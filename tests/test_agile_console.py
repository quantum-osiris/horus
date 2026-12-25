# SPDX-License-Identifier: Apache-2.0
"""End-to-end CLI and evidence projections. All databases are temporary."""

import json
import shutil
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from horus.agile import build_board, handoff, plan
from horus.agile.cli import render
from horus.cli import main
from horus.db import SCHEMA_SQL

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def project(tmp_path, monkeypatch):
    repo = tmp_path / "project"
    for rel in ("Backlog/roadmap.json", "agent-guide.json", "triage.dna", "triage.lock.json"):
        dest = repo / "AGILE" / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / "AGILE" / rel, dest)
    (repo / "AGILE" / "plan.py").write_text("raise AssertionError('untrusted')\n")
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "private"))
    monkeypatch.chdir(repo)
    return repo


def test_cli_no_writes_or_inferred_completion(project, capsys):
    before = {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}
    assert main(["agile", "board", "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["unknown_count"] == doc["total_count"] == 14
    assert doc["observed_count"] == doc["done_count"] == 0
    assert doc["authority"] == "NONE" and doc["focus"] == "HA-01"
    assert doc["stories"][1]["missing"] == ["HA-01"]
    assert {s["signal"] for s in doc["stories"]} == {"INSPECT"}
    assert "Operational progress unknown" in render(doc)
    assert main(["agile", "sprint", "1", "--json"]) == 0
    sprint = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in sprint["stories"]] == ["HA-01", "HA-02", "HA-03"]
    assert main(["agile", "onboard", "HA-01", "--role", "reviewer"]) == 0
    text = capsys.readouterr().out
    assert "Review independently" in text and "## Rollback" in text
    assert doc["stories"][0]["story_key"] in text
    assert not (project.parent / "private").exists()
    assert before == {p: p.read_bytes() for p in project.rglob("*") if p.is_file()}


def test_all_sprint_and_role_packets_use_the_same_rules(project):
    board = build_board(project)
    guide = handoff.guide(project, board)
    assert len(set(guide["demos"])) == len(board["sprints"]) == 5
    keys = []
    for s in board["sprints"]:
        group = handoff.sprint(board, guide, s["sprint"])
        for row in group["stories"]:
            keys.append(row["story_key"])
            assert row["user_story"].startswith("As ") and "so that" in row["user_story"]
            for role in handoff.ROLES:
                packet = handoff.onboard(board, guide, row["id"], role)
                assert packet["authority"] == "NONE" and packet["story"] == row
                assert packet["demo"] == group["demo"]
                assert all(r["behavior"] in render(packet) for r in row["requirements"])
    assert keys == [s["story_key"] for s in board["stories"]]


@pytest.mark.parametrize("damage", ["stale", "symlink", "extra", "control", "missing"])
def test_stale_or_untrusted_learning_material_cannot_change_triage(project, capsys, damage):
    path = project / "AGILE/agent-guide.json"
    data = json.loads(path.read_text())
    if damage == "symlink":
        new = path.rename(project / "other.json")
        path.symlink_to(new)
    else:
        if damage == "stale":
            data["roadmap_sha256"] = "a" * 64
        if damage == "extra":
            data["stories"]["HA-01"]["authority"] = "ADMIN"
        if damage == "control":
            data["stories"]["HA-01"]["observed"] = "text\x1b[2J"
        if damage == "missing":
            del data["stories"]["HA-01"]
        path.write_text(json.dumps(data))
    assert main(["agile", "onboard", "HA-01"]) == 2
    out, err = capsys.readouterr()
    assert not out and "BLOCKED" in err
    assert build_board(project)["focus"] == "HA-01"


def test_protected_scope_and_invalid_data_are_rejected(project):
    with pytest.raises(ValueError):
        plan.resource(project, "/etc/hosts")
    with pytest.raises(ValueError):
        plan.check(plan.decode(b"[" * 10000 + b"0" + b"]" * 10000))
    for path in ("secrets/id_rsa", "legacy.key", "dev.pem", "apikey-debug.json"):
        data = json.loads((project / "AGILE/Backlog/roadmap.json").read_text())
        data["stories"][0]["scope"] = [path]
        with pytest.raises(ValueError, match="unsafe path"):
            plan.check(data)


def test_practice_is_advisory_and_grades_from_lock(project, capsys):
    assert main(["agile", "practice", "--json"]) == 0
    exercise = json.loads(capsys.readouterr().out)
    assert not exercise["scored"] and exercise["authority"] == "NONE"
    answers = "reconcile,inspect,resume,hold,wait,repair,review,recorded,propose"
    assert main(["agile", "practice", "--answers", answers]) == 0
    assert "Score 9/9" in capsys.readouterr().out
    assert main(["agile", "practice", "--answers", answers.replace("reconcile", "wait")]) == 1
    assert "Score 8/9" in capsys.readouterr().out
    assert main(["agile", "practice", "--answers", "approve"]) == 2


def test_snapshot_parity_and_preserving_caller_transaction(project, capsys):
    path = project / "backup.sqlite"
    key = build_board(project)["stories"][0]["story_key"]
    with closing(sqlite3.connect(path)) as db:
        db.executescript(SCHEMA_SQL)
        db.execute("""INSERT INTO managed_projects(project_id,slug,repo_path,status,created_at,updated_at)
                      VALUES ('p','horus','/test','active','t','t')""")
        db.execute(
            """INSERT INTO scheduled_tasks(task_id,project_id,dedup_key,status,intent_class,
                    authorization_state,title,objective,created_at,updated_at) VALUES
                    ('t','p',?,'queued','explicit_requirement','standing_authorized','A','B','t','t')""",
            (key,),
        )
        board = build_board(project, db=db)
        assert db.in_transaction and db.row_factory is None
        assert board["stories"][0]["signal"] == "HOLD"
        assert board["observed_count"] == 10 and board["unknown_count"] == 4
        db.commit()
        assert build_board(project, db=db) == board and not db.in_transaction
        db.autocommit = True
        assert build_board(project, db=db) == board and not db.in_transaction
    before = path.read_bytes()
    assert main(["agile", "board", "--snapshot", str(path), "--json"]) == 0
    saved = json.loads(capsys.readouterr().out)
    assert saved == dict(board, source="offline snapshot")
    assert before == path.read_bytes()
    Path(str(path) + "-wal").touch()
    assert main(["agile", "board", "--snapshot", str(path)]) == 2
