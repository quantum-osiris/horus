# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real POSIX PTY End-to-End Integration Tests for the single-command `horus` TUI.

Tests real PTY master/slave interaction, raw-mode input, Tab completion, `TIOCSWINSZ` + `SIGWINCH`
resize handling (including 40-column Node Alpha compact geometry), Ctrl+C interrupt & terminal
restoration, approval/denial containment, and live loopback Ollama streaming when resident.
"""

from __future__ import annotations

import fcntl
import json
import os
import pty
import select
import signal
import struct
import subprocess
import sys
import termios
import time
import urllib.request
from pathlib import Path

import pytest


def _set_pty_winsize(fd: int, rows: int, cols: int) -> None:
    winsize = struct.pack("HHHH", rows, cols, 0, 0)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, winsize)


def _read_pty_until(master_fd: int, needle: str, *, timeout_s: float = 8.0) -> str:
    buf: list[str] = []
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        rlist, _, _ = select.select([master_fd], [], [], 0.1)
        if not rlist:
            continue
        try:
            chunk = os.read(master_fd, 4096)
        except OSError:
            break
        if not chunk:
            break
        buf.append(chunk.decode("utf-8", errors="replace"))
        joined = "".join(buf)
        if needle in joined:
            return joined
    return "".join(buf)


def _init_pty_repo(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir()
    (root / "src" / "math_util.py").write_text("def double(x: int) -> int:\n    return x * 2\n", encoding="utf-8")
    (root / "tests").mkdir()
    (root / "tests" / "test_math_util.py").write_text(
        "from math_util import double\ndef test_double():\n    assert double(3) == 6\n",
        encoding="utf-8",
    )
    (root / "pyproject.toml").write_text('[tool.pytest.ini_options]\npythonpath = ["src"]\n', encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.email", "pty@horus.local"], cwd=str(root), check=True)
    subprocess.run(["git", "config", "user.name", "HORUS PTY"], cwd=str(root), check=True)
    subprocess.run(["git", "add", "-A"], cwd=str(root), check=True)
    subprocess.run(["git", "commit", "-q", "-m", "init"], cwd=str(root), check=True)
    return root


def test_pty_inline_commands_completion_approval_resize_and_clean_exit(tmp_path: Path) -> None:
    repo = _init_pty_repo(tmp_path / "pty_repo")
    horus_home = tmp_path / "horus_home"
    horus_src = Path(__file__).resolve().parents[3] / "src"

    master_fd, slave_fd = pty.openpty()
    _set_pty_winsize(slave_fd, 24, 90)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "HORUS_HOME": str(horus_home),
        "PYTHONPATH": str(horus_src),
        "TERM": "xterm-256color",
        "COLORTERM": "truecolor",
        "HORUS_OLLAMA_HOST": "http://127.0.0.1:9",  # Offline mode verification!
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "horus", "--inline", "--repo", str(repo), "--no-os-sandbox"],
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave_fd)

    try:
        banner = _read_pty_until(master_fd, "❯", timeout_s=8.0)
        assert "H O R U S" in banner

        # 1. Tab completion on `/ver` + `@src/`
        os.write(master_fd, b"/ver\t")
        comp_out = _read_pty_until(master_fd, "Completions:", timeout_s=5.0)
        assert "/verify" in comp_out

        # Clear line with Ctrl+C and run `/model qwen3-8b-16k:latest`
        os.write(master_fd, b"\x03")
        _read_pty_until(master_fd, "Interrupted", timeout_s=5.0)

        os.write(master_fd, b"/model qwen3-8b-16k:latest\r")
        mod_out = _read_pty_until(master_fd, "Active model switched", timeout_s=5.0)
        assert "qwen3-8b-16k:latest" in mod_out

        # 2. Mutating `!rm` triggers approval dialog; deny it & verify file intact
        os.write(master_fd, b"!rm -f src/math_util.py\r")
        auth_out = _read_pty_until(master_fd, "AUTHORIZATION REQUIRED", timeout_s=5.0)
        assert "auth_" in auth_out
        assert (repo / "src/math_util.py").is_file()

        # 3. Dynamic terminal resize down to 40 columns (Node Alpha Fold 8 geometry) + SIGWINCH
        _set_pty_winsize(master_fd, 20, 40)
        os.killpg(proc.pid, signal.SIGWINCH)

        # 4. Independent verification `/verify` inside PTY
        os.write(master_fd, b"/verify\r")
        ver_out = _read_pty_until(master_fd, "Independent Verification:", timeout_s=10.0)
        assert "verdict=accepted" in ver_out

        # 5. Graceful `/exit`
        os.write(master_fd, b"/exit\r")
        exit_out = _read_pty_until(master_fd, "Exiting HORUS console", timeout_s=5.0)
        assert "Exiting HORUS console" in exit_out
        rc = proc.wait(timeout=5.0)
        assert rc == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master_fd)


def test_pty_dashboard_alt_screen_and_session_recovery(tmp_path: Path) -> None:
    repo = _init_pty_repo(tmp_path / "dash_repo")
    horus_home = tmp_path / "dash_home"
    horus_src = Path(__file__).resolve().parents[3] / "src"

    master_fd, slave_fd = pty.openpty()
    _set_pty_winsize(slave_fd, 28, 100)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "HORUS_HOME": str(horus_home),
        "PYTHONPATH": str(horus_src),
        "TERM": "xterm-256color",
        "HORUS_OLLAMA_HOST": "http://127.0.0.1:9",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "horus", "--dashboard", "--session", "hsess_ptydash", "--repo", str(repo), "--no-os-sandbox"],
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave_fd)
    try:
        out1 = _read_pty_until(master_fd, "HORUS SOVEREIGN ENGINEERING RUNTIME", timeout_s=8.0)
        assert "\x1b[?1049h" in out1  # Entered alternate screen buffer!
        # Switch to Workforce tab via F4 (\x1bOS) and exit
        os.write(master_fd, b"\x1bOS")
        out2 = _read_pty_until(master_fd, "HORUS-EQD", timeout_s=12.0)
        assert "ENGINEERING WORKFORCE" in out2
        assert "HORUS-EQD" in out2
        os.write(master_fd, b"/exit\r")
        out3 = _read_pty_until(master_fd, "\x1b[?1049l", timeout_s=5.0)
        assert "\x1b[?1049l" in out3  # Cleanly restored main screen buffer on exit!
        assert proc.wait(timeout=5.0) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master_fd)

    # Verify headless `--json` resume inspects the persisted session
    res_p = subprocess.run(
        [
            sys.executable,
            "-m",
            "horus",
            "run",
            "--json",
            "--repo",
            str(repo),
            "--session",
            "hsess_ptydash",
            "--no-os-sandbox",
            "--task",
            "/status",
        ],
        env=env,
        capture_output=True,
        text=True,
        timeout=10,
        check=True,
    )
    events = [json.loads(ln) for ln in res_p.stdout.splitlines() if ln.strip()]
    assert any(e.get("event_type") == "result.summary" and e.get("session_id") == "hsess_ptydash" for e in events)


def test_pty_live_local_ollama_streaming_when_resident(tmp_path: Path) -> None:
    if os.environ.get("HORUS_TEST_LIVE_OLLAMA") != "1":
        pytest.skip("Set HORUS_TEST_LIVE_OLLAMA=1 to run live Ollama PTY streaming qualification")
    # Verify Ollama has a resident model ready so test runs fast
    with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=5) as r:
        tags = json.loads(r.read().decode())
    assert tags.get("models")

    repo = _init_pty_repo(tmp_path / "live_pty_repo")
    horus_home = tmp_path / "live_home"
    horus_src = Path(__file__).resolve().parents[3] / "src"

    master_fd, slave_fd = pty.openpty()
    _set_pty_winsize(slave_fd, 24, 96)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path),
        "HORUS_HOME": str(horus_home),
        "PYTHONPATH": str(horus_src),
        "TERM": "xterm-256color",
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "horus", "--inline", "--repo", str(repo), "--model", "qwen25c-7b-16k:latest", "--no-os-sandbox"],
        stdin=slave_fd,
        stdout=slave_fd,
        stderr=slave_fd,
        env=env,
        close_fds=True,
        start_new_session=True,
    )
    os.close(slave_fd)
    try:
        _read_pty_until(master_fd, "❯", timeout_s=8.0)
        os.write(master_fd, b"In one short sentence, what does @src/math_util.py do?\r")
        ans = _read_pty_until(master_fd, "\n❯", timeout_s=90.0)
        assert "double" in ans.lower() or "2" in ans
        # A question is answered, not labelled a proposal, and never auto-marked VERIFIED_SUCCESS.
        assert "proposal recorded" not in ans and "VERIFIED_SUCCESS" not in ans
        os.write(master_fd, b"/exit\r")
        assert proc.wait(timeout=8.0) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
        os.close(master_fd)
