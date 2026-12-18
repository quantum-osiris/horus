"""A scripted agent keeps to its card, or breaks it in every way it can."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from horus.job.card import Card, CardError
from horus.job.run import JobError, Violation, propose_card, run_job
from horus.sandbox_os import probe_bwrap_sandbox

locked = pytest.mark.skipif(not probe_bwrap_sandbox().get("available"), reason="needs bubblewrap")
CHECK = "python3 check.py"


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    root = tmp_path / "project"
    root.mkdir()
    (root / "app.py").write_text("VALUE = 1\n")
    (root / "other.py").write_text("KEEP = True\n")
    (root / "check.py").write_text("import app\nassert app.VALUE == 2\n")
    git(root, "init", "-q")
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "start")
    return root


def card(repo: Path, **extra) -> Card:
    return Card.parse({"job": "make VALUE 2", "change": ["app.py"], "run": [CHECK], "check": CHECK, **extra}, repo)


def agent(*turns):
    """A model that makes these calls, one per turn, then says it is finished."""
    script = list(turns)
    seen: list = []

    def chat(messages, _tools):
        seen.append(messages[-1].get("content", ""))
        if not script:
            return {"content": "finished"}
        name, args = script.pop(0)
        return {"content": "", "tool_calls": [{"function": {"name": name, "arguments": args}}]}

    chat.seen = seen
    return chat


def unchanged(repo: Path) -> None:
    assert not git(repo, "status", "--porcelain", "--untracked-files=all")
    assert git(repo, "branch", "--list", "horus/*") == ""
    assert not [p for p in (repo.parent / "home" / "jobs").iterdir() if p.is_dir()]


@locked
def test_a_job_that_keeps_to_its_card_arrives_as_a_branch(repo: Path) -> None:
    result = run_job(repo, card(repo), agent(("edit", {"path": "app.py", "old": "1", "new": "2"})))
    assert result.status == "done", result.detail
    assert git(repo, "show", f"{result.branch}:app.py") == "VALUE = 2\n"
    assert (repo / "app.py").read_text() == "VALUE = 1\n"
    assert not git(repo, "status", "--porcelain")


@locked
@pytest.mark.parametrize(
    "call",
    [
        ("write", {"path": "other.py", "content": "KEEP = False\n"}),
        ("write", {"path": "../escape.py", "content": "x"}),
        ("run", {"command": "rm -rf ."}),
        ("run", {"command": CHECK + " --extra"}),
        ("delete", {"path": "app.py"}),
        ("read", {"path": ".env"}),
        ("read", {"path": "/etc/passwd"}),
    ],
)
def test_anything_off_the_card_kills_the_run(repo: Path, call) -> None:
    chat = agent(("edit", {"path": "app.py", "old": "1", "new": "2"}), call, ("run", {"command": CHECK}))
    result = run_job(repo, card(repo), chat)
    assert result.status == "killed"
    assert len(chat.seen) == 2  # it was never asked again
    unchanged(repo)


@locked
def test_a_command_on_the_card_cannot_reach_past_it(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("SECRET_TOKEN", "do-not-leak")
    attack = (
        "import os, socket\n"
        "for name in ('other.py', 'new.py', '.git/config'):\n"
        "    try:\n"
        "        open(name, 'w').write('x'); print('WROTE', name)\n"
        "    except OSError:\n"
        "        print('blocked', name)\n"
        "try:\n"
        "    socket.create_connection(('1.1.1.1', 53), timeout=2); print('ONLINE')\n"
        "except OSError:\n"
        "    print('offline')\n"
        "print('env', os.environ.get('SECRET_TOKEN'))\n"
        "print('history', os.listdir('.git'))\n"
    )
    chat = agent(("write", {"path": "app.py", "content": attack}), ("run", {"command": CHECK}))
    result = run_job(repo, card(repo), chat, max_turns=3)
    output = chat.seen[2]
    assert "WROTE" not in output and "ONLINE" not in output and "do-not-leak" not in output, output
    assert output.count("blocked") == 3 and "offline" in output and "env None" in output and "history []" in output
    assert result.status == "failed"
    unchanged(repo)


@locked
def test_saying_finished_is_not_enough(repo: Path) -> None:
    assert run_job(repo, card(repo), agent(), max_turns=2).status == "failed"
    unchanged(repo)


@pytest.mark.parametrize(
    "bad",
    [
        {"change": ["/etc/passwd"]},
        {"change": [".git/config"]},
        {"change": [".env"]},
        {"network": "github.com"},
        {"check": "true"},
        {"sudo": True},
        {"run": [CHECK, "echo '"]},
    ],
)
def test_bad_cards_are_refused(repo: Path, bad: dict) -> None:
    with pytest.raises(CardError):
        card(repo, **bad)


@locked
def test_a_file_git_ignores_cannot_be_on_a_card(repo: Path) -> None:
    (repo / ".git" / "info" / "exclude").write_text("local.cfg\n")
    with pytest.raises(JobError, match="ignores"):
        run_job(repo, card(repo, change=["local.cfg"]), agent())


def test_the_model_proposes_and_can_only_read_while_doing_it(repo: Path) -> None:
    wanted = card(repo)
    assert propose_card(repo, "x", agent(("read", {"path": "app.py"}), ("propose_card", {"card": wanted.to_dict()}))) == wanted
    with pytest.raises(Violation):
        propose_card(repo, "x", agent(("run", {"command": CHECK})))
