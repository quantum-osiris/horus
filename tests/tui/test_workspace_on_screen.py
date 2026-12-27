# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The real `horus` command on a terminal: it opens full screen, and gives the terminal back as it was."""

from __future__ import annotations

import os
import re
import select
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from screen import SRC, Console, FakeOllama, FullScreen  # noqa: E402

READY = "Ask about this project"
MOUSE = {"1000", "1002", "1003", "1006"}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "demo"
    root.mkdir()
    (root / "app.py").write_text("VALUE = 1\n")
    for args in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "i"]):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def _screen(c: Console) -> FullScreen:
    assert isinstance(c.screen, FullScreen)
    return c.screen


def _ended(c: Console) -> None:
    c.wait(lambda: c.proc.poll() is not None, 15)
    c.read(0.2)
    screen = _screen(c)
    assert not screen.alternate
    assert "25" in screen.modes  # the cursor is visible again
    assert not screen.modes & (MOUSE | {"2004"})


def test_a_turn_from_start_to_exit(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama(
        [{"thinking": "Read it first.\n\n"}, 0.1, {"thinking": "Then edit."}, {"name": "read_file", "arguments": {"path": "app.py"}}],
        [{"name": "write_file", "arguments": {"path": "app.py", "content": "VALUE = 2\n"}}],
        ["VALUE is ", "2 now."],
        ["Once upon ", 30, "never"],
    )
    with Console(repo, tmp_path, ollama=ollama.url, cols=80, rows=24, full=True) as c:
        c.wait(READY)
        assert _screen(c).alternate and MOUSE & _screen(c).modes
        assert "H O R U S" in c.screen.text().splitlines()[0]
        c.keys("Set VALUE to 2 in app.py\r")
        c.wait("VALUE is 2 now.")
        c.wait("[Y] Approve")
        c.read(0.3)
        text = c.screen.text()
        assert "+VALUE = 2" in text and "-VALUE = 1" in text and "Read it first" not in text
        assert (repo / "app.py").read_text() == "VALUE = 2\n"

        c.resize(120, 40)
        c.wait(lambda: len(c.screen.text().splitlines()) == 40 and "▸ Thinking (" in c.screen.text())
        assert "· 2 steps)" in c.screen.text()

        c.keys("Tell me a story\r")
        c.wait("Once upon")
        c.wait("[Esc Stop]")
        c.keys("\x1b")
        c.wait("Stopped.", 6)
        c.wait("Idle")

        c.keys("/exit\r")
        _ended(c)
        assert c.proc.returncode == 0
        session = re.search(r"horus --session (hsess_\w+)", c.screen.text())
        assert session

    with Console(repo, tmp_path, "--session", session.group(1), ollama=ollama.url, cols=80, rows=24, full=True) as c:
        c.wait("Tell me a story")
        c.keys("\x04")
        _ended(c)


def test_an_idle_screen_is_quiet(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path, cols=100, rows=30, full=True) as c:
        c.wait(READY)
        c.read(1.5)
        written = 0
        end = time.monotonic() + 2.5
        while time.monotonic() < end:
            if select.select([c.fd], [], [], 0.05)[0]:
                written += len(os.read(c.fd, 65536))
        assert written < 4000  # at most the memory figure changes


@pytest.mark.parametrize("stop", [signal.SIGTERM, signal.SIGHUP])
def test_a_signal_gives_the_terminal_back(repo: Path, tmp_path: Path, stop: signal.Signals) -> None:
    ollama = FakeOllama(["Once upon ", 30, "never"])
    with Console(repo, tmp_path, ollama=ollama.url, cols=80, rows=24, full=True) as c:
        c.wait(READY)
        c.keys("Tell me a story\r")
        c.wait("Once upon")
        os.kill(c.proc.pid, stop)
        _ended(c)


@pytest.mark.parametrize("settings", [{"NO_COLOR": "1"}, {"HORUS_ASCII_ONLY": "1"}, {"NO_COLOR": "1", "HORUS_ASCII_ONLY": "1"}])
def test_plain_terminals(repo: Path, tmp_path: Path, settings: dict[str, str]) -> None:
    ollama = FakeOllama([{"thinking": "Hm."}, "# Title\n\nSome `code`."])
    with Console(repo, tmp_path, ollama=ollama.url, cols=80, rows=24, full=True, extra_env=settings) as c:
        c.wait(READY)
        c.keys("What does app.py hold?\r")
        c.wait("Title")
        c.wait("Idle")
        c.keys("\x10")
        c.wait("Command palette")
        assert bool(_screen(c).colours) == ("NO_COLOR" not in settings), _screen(c).colours
        assert c.screen.text().isascii() == ("HORUS_ASCII_ONLY" in settings)


@pytest.mark.parametrize("args", [["--mode=inline"], ["--mode", "inline"], ["--inline"]])
def test_inline_stays_in_the_scrollback(repo: Path, tmp_path: Path, args: list[str]) -> None:
    with Console(repo, tmp_path, *args, cols=80, rows=24, full=True) as c:
        c.wait("❯")
        c.keys("/exit\r")
        c.wait(lambda: c.proc.poll() is not None)
        assert "1049" not in _screen(c).modes and not _screen(c).alternate


TERMUX = {"TERMUX_VERSION": "0.118"}


@pytest.mark.parametrize("env", [{}, TERMUX])
def test_a_narrow_terminal_opens_inline(repo: Path, tmp_path: Path, env: dict[str, str]) -> None:
    with Console(repo, tmp_path, cols=60, rows=24, full=True, extra_env=env) as c:
        c.wait("❯")
        c.keys("/exit\r")
        c.wait(lambda: c.proc.poll() is not None)
        assert "1049" not in _screen(c).modes and not _screen(c).alternate
        assert READY not in c.screen.everything()


@pytest.mark.parametrize(("args", "cols"), [([], 100), (["--mode=workspace"], 60)])
def test_termux_opens_the_workspace_when_wide_or_asked(repo: Path, tmp_path: Path, args: list[str], cols: int) -> None:
    with Console(repo, tmp_path, *args, cols=cols, rows=24, full=True, extra_env=TERMUX) as c:
        c.wait(READY)
        assert _screen(c).alternate
        c.keys("\x04")
        _ended(c)


def test_folding_keeps_the_workspace_and_it_redraws_narrow(repo: Path, tmp_path: Path) -> None:
    ollama = FakeOllama(["VALUE is 1."])
    with Console(repo, tmp_path, ollama=ollama.url, cols=100, rows=30, full=True, extra_env=TERMUX) as c:
        c.wait(READY)
        c.resize(50, 30)  # the Fold folded with horus open
        c.read(0.8)
        assert _screen(c).alternate
        c.keys("What is VALUE?\r")
        c.wait("VALUE is 1.")
        c.read(0.3)
        lines = c.screen.text().splitlines()
        assert any(ln.startswith("╭─ [") and ln.rstrip().endswith("╮") and len(ln.rstrip()) == 50 for ln in lines), lines
        c.keys("\x04")
        _ended(c)


def test_unfolding_keeps_the_inline_console_and_it_widens(repo: Path, tmp_path: Path) -> None:
    with Console(repo, tmp_path, cols=50, rows=24, full=True, extra_env=TERMUX) as c:
        c.wait("❯")
        c.resize(110, 24)  # the Fold unfolded with horus open
        c.read(0.5)
        c.keys("/status\r")
        c.read(1.5)
        assert not _screen(c).alternate
        bars = [ln.rstrip() for ln in c.screen.everything().splitlines() if ln.startswith("─ demo (main)")]
        assert bars and len(bars[-1]) > 60, bars  # the status rule is drawn at the new width
        c.keys("/exit\r")
        c.wait(lambda: c.proc.poll() is not None)


def _pipe(repo: Path, tmp_path: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    base = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "HORUS_HOME": str(tmp_path / "horus"), "PYTHONPATH": str(SRC),
            "TERM": "xterm-256color", "LANG": "C.UTF-8", "HORUS_OLLAMA_HOST": "http://127.0.0.1:9"}
    return subprocess.run([sys.executable, "-m", "horus", "--repo", str(repo), "--no-os-sandbox", *args], input="/help\n/exit\n",
                          capture_output=True, text=True, env={**base, **env}, timeout=60)


@pytest.mark.parametrize("args", [[], ["--mode=workspace"], ["--mode=inline"]])
def test_a_pipe_gets_plain_text(repo: Path, tmp_path: Path, args: list[str]) -> None:
    done: Any = _pipe(repo, tmp_path, *args)
    assert done.returncode == 0, done.stderr
    assert "/model" in done.stdout and "\x1b[?1049h" not in done.stdout and "\x1b[" not in done.stdout
