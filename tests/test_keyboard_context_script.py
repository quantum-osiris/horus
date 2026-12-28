"""The script the keyboard runs in Termux: what it reads, what it leaves out, and that it changes nothing."""
from __future__ import annotations

import importlib.util
import json
import os
import pty
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from horus.db import init_db
from horus.tui.runtime import TUI_SESSIONS_SQL

MAIN = Path(__file__).resolve().parents[1] / "android/app/src/main"
SCRIPT = MAIN / "assets/keyboard_context.py"
KOTLIN = MAIN / "kotlin/org/osiris/android/ime/context/PhoneContextSources.kt"

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")


@pytest.fixture()
def script():
    spec = importlib.util.spec_from_file_location("keyboard_context", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def app_start_command() -> str:
    """The bash line in the app's own source, so this test and the app can't drift apart."""
    line = re.search(r'arrayOf\("-lc", "((?:[^"\\]|\\.)*)", script\)', KOTLIN.read_text(encoding="utf-8"))
    assert line, "the app starts the script differently now"
    return re.sub(r"\\(.)", r"\1", line.group(1))


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


@pytest.fixture()
def repo(tmp_path):
    r = tmp_path / "demo"
    r.mkdir()
    subprocess.run(["git", "init", "-q", "-b", "main", str(r)], check=True)
    (r / "README.md").write_text("# Demo\n\nLicense: MIT\nAuthor: Someone\n\n"
                                 "A small service that turns saved notes into weekly summaries.\n\n"
                                 "## Next steps\n- Add retries to the importer\n- EXAMPLE_API_KEY=q8w7e6r5t4y3\n")
    (r / "pyproject.toml").write_text("[project]\nname='demo'\n")
    (r / ".env").write_text("DEMO_PASSWORD=never-read-this\n")
    (r / "src").mkdir()
    (r / "src/app.py").write_text("print('hi')\n")
    git(r, "add", "README.md", "pyproject.toml", "src")
    git(r, "commit", "-q", "-m", "Import saved notes")
    (r / "src/app.py").write_text("print('hello')\n")
    return r


@pytest.fixture()
def home(tmp_path, monkeypatch):
    h = tmp_path / "horus"
    h.mkdir()
    monkeypatch.setenv("HORUS_HOME", str(h))
    return h


def fill_db(home: Path, repo: Path) -> None:
    init_db(home / "horus.db")
    import sqlite3
    with sqlite3.connect(home / "horus.db") as db:
        db.executescript(TUI_SESSIONS_SQL)
        db.execute("INSERT INTO tui_engineering_sessions VALUES (?,?,?,'a','b','ollama','m','e','single','agent','j',?,"
                   "'PROPOSED',NULL,'2026-12-28T01:00:00Z','2026-12-28T02:00:00Z')",
                   ("s1", str(repo), "main", "Fix the importer retries"))
        for i, (status, fixture) in enumerate((("active", 0), ("deleted", 0), ("active", 1))):
            db.execute("INSERT INTO memory_entries (id, category, title, content, status, is_fixture, created_at, updated_at)"
                       " VALUES (?, 'engineering_decisions', ?, 'Keep summaries under 200 words', ?, ?, 'x', 'x')",
                       (f"m{i}", f"Summary length {i}", status, fixture))


def test_repo_facts_leave_out_secrets_and_env_files(script, repo):
    item = script.repo_item(str(repo), "open in Termux")
    text = item["text"]
    assert item["label"] == "Repo demo (main)"
    assert "Import saved notes" in text and "src/app.py" in text
    assert "turns saved notes into weekly summaries" in text and "License" not in text
    assert "Add retries to the importer" in text
    assert "q8w7e6r5t4y3" not in text and "never-read-this" not in text
    assert len(text) <= script.MAX_ITEM_CHARS


def test_it_changes_nothing_in_the_repository(script, repo):
    index = (repo / ".git/index").read_bytes()
    marker = repo / "ran"
    # A repository's config can name a program for git to start; this must not start it.
    git(repo, "config", "core.fsmonitor", f"touch {marker}; true")
    git(repo, "config", "diff.external", f"touch {marker}; true")
    script.repo_item(str(repo), "x")
    assert not marker.exists()
    assert (repo / ".git/index").read_bytes() == index


def test_sessions_and_memory_keep_their_status(script, repo, home):
    fill_db(home, repo)
    before = (home / "horus.db").read_bytes()
    recent = script.recent_item(script.sessions())
    assert "Fix the importer retries" in recent["text"] and "[PROPOSED]" in recent["text"]
    memory = script.memory_item()["text"]
    assert "Summary length 0" in memory and "unverified" in memory
    assert "Summary length 1" not in memory and "Summary length 2" not in memory
    assert (home / "horus.db").read_bytes() == before


def test_without_horus_or_a_repo_it_says_so(script, home, monkeypatch):
    monkeypatch.setattr(script, "terminal_folders", lambda: [])
    out = script.collect(list(script.KINDS))
    assert out["items"] == []
    assert any("No repository is open" in n for n in out["notes"])


def test_the_last_session_stands_in_for_a_closed_terminal(script, repo, home, monkeypatch):
    fill_db(home, repo)
    monkeypatch.setattr(script, "terminal_folders", lambda: [])
    items = script.collect(["repo"])["items"]
    assert "from your last HORUS session" in items[0]["text"]


def test_github_uses_gh_when_present_and_the_public_api_otherwise(script, repo, monkeypatch):
    notes: list[str] = []
    assert script.github_item(str(repo), notes) is None and "no GitHub address" in notes[0]
    git(repo, "remote", "add", "origin", "git@github.com:example/demo.git")
    assert script.github_name(str(repo)) == "example/demo"
    answers = {"pr": [{"number": 7, "title": "Retry imports", "isDraft": True, "headRefName": "retry"}],
               "issue": [{"number": 3, "title": "Importer stops"}]}
    monkeypatch.setattr(script.shutil, "which", lambda name: "/bin/gh")
    monkeypatch.setattr(script, "with_gh", lambda name, what, fields: answers[what])
    monkeypatch.setattr(script, "public_api", lambda path: pytest.fail("gh had answered"))
    text = script.github_item(str(repo), notes)["text"]
    assert "#7 Retry imports (branch retry, draft)" in text and "#3 Importer stops" in text

    monkeypatch.setattr(script.shutil, "which", lambda name: None)
    pages = {"pulls": [{"number": 8, "title": "P", "draft": False, "head": {"ref": "b"}}],
             "issues": [{"number": 8, "title": "P", "pull_request": {}}, {"number": 4, "title": "I"}]}
    monkeypatch.setattr(script, "public_api", lambda path: pages[path.split("?")[0].rsplit("/", 1)[1]])
    text = script.github_item(str(repo), notes)["text"]
    assert "#8 P (branch b)" in text and "#4 I" in text and text.count("#8") == 1

    monkeypatch.setattr(script, "public_api", lambda path: None)
    assert script.github_item(str(repo), notes) is None and "gh auth login" in notes[-1]


@pytest.mark.skipif(not Path("/proc/self/stat").exists(), reason="needs /proc")
def test_it_finds_the_open_terminals_folder_the_way_the_app_starts_it(repo, home):
    """Started as the app starts it: bash hands the script to Python as one argument."""
    pid, fd = pty.fork()
    if pid == 0:
        os.chdir(repo / "src")
        os.execvp("bash", ["bash", "--norc", "--noprofile"])
    try:
        time.sleep(0.4)
        os.write(fd, b"sleep 30\n")
        time.sleep(0.4)
        start = app_start_command()
        env = {**os.environ, "PATH": f"{Path(sys.executable).parent}:{os.environ['PATH']}"}
        done = subprocess.run(["bash", "-c", start, SCRIPT.read_text(encoding="utf-8"), "repo"], cwd="/", env=env,
                              capture_output=True, text=True, timeout=30, start_new_session=True)
        assert done.returncode == 0, done.stderr
        out = json.loads(done.stdout.splitlines()[-1])
        assert out["v"] == 1 and done.stdout.splitlines()[-1].startswith('{"v"')
        assert [i["kind"] for i in out["items"]] == ["repo"]
        assert "Repository demo, open in Termux" in out["items"][0]["text"]
    finally:
        os.kill(pid, signal.SIGKILL)
        os.waitpid(pid, 0)
        os.close(fd)
