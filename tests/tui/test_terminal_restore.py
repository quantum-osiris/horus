# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-005 (#36): the terminal is restored after the console is interrupted.

The real console runs on a pseudo-terminal. It must switch the terminal to raw mode while it reads
keys, and give back echo and line editing however it ends: Ctrl-C at the prompt, or a SIGTERM
(a closed Termux session or a service stop).
"""

from __future__ import annotations

import os
import pty
import select
import signal
import subprocess
import sys
import termios
import time
from pathlib import Path

import pytest

MODES = termios.ECHO | termios.ICANON


def _drain(fd: int, quiet_s: float = 0.6, limit_s: float = 15.0, *, wait_for_raw: int | None = None) -> bytes:
    """Drain redraws and optionally wait for the console to take control of the slave PTY."""
    out, last, start = b"", time.monotonic(), time.monotonic()
    while time.monotonic() - start < limit_s:
        ready, _, _ = select.select([fd], [], [], 0.05)
        if ready:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            out, last = out + chunk, time.monotonic()
        elif out and time.monotonic() - last >= quiet_s:
            # Startup output can go quiet while the workspace is still loading.
            # Keep the same deadline and require raw mode before sending input.
            if wait_for_raw is not None and termios.tcgetattr(wait_for_raw)[3] & MODES:
                continue
            break
    return out


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    r = tmp_path / "repo"
    r.mkdir()
    (r / "app.py").write_text("X = 1\n")
    subprocess.run(["git", "init", "-q", str(r)], check=True)
    return r


@pytest.mark.parametrize("console", ["workspace", "inline"])
@pytest.mark.parametrize("ending", ["ctrl_c", "sigterm"])
def test_the_terminal_is_restored_however_the_console_ends(repo: Path, ending: str, console: str) -> None:
    master, slave = pty.openpty()
    before = termios.tcgetattr(slave)
    assert before[3] & MODES == MODES, "the pty did not start in normal mode"
    env = {**os.environ, "COLUMNS": "80", "LINES": "24", "TERM": "xterm-256color"}
    proc = subprocess.Popen([sys.executable, "-m", "horus", "--mode", console, "--repo", str(repo)], stdin=slave, stdout=slave,
                            stderr=slave, env=env, start_new_session=True, close_fds=True)
    try:
        _drain(master, wait_for_raw=slave)
        during = termios.tcgetattr(slave)
        assert during[3] & MODES == 0, "the console did not take the terminal into raw mode"
        if ending == "ctrl_c":
            os.write(master, b"half-typed")
            _drain(master)
            for _ in range(3):  # Ctrl-C clears the line, then ends the console
                os.write(master, b"\x03")
                _drain(master, quiet_s=0.4, limit_s=3)
                if proc.poll() is not None:
                    break
            if proc.poll() is None:
                os.write(master, b"\x04")  # Ctrl-D on the empty prompt
        else:
            proc.send_signal(signal.SIGTERM)
        deadline = time.monotonic() + 10
        while proc.poll() is None and time.monotonic() < deadline:
            _drain(master, quiet_s=0.2, limit_s=0.5)
        assert proc.poll() is not None, "the console did not end"
        after = termios.tcgetattr(slave)
        assert after[3] & MODES == before[3] & MODES, "echo or line editing was left off"
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()
        os.close(master)
        os.close(slave)
