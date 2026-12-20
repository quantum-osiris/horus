# SPDX-License-Identifier: Apache-2.0
"""A Chrome that does not come up says why, and one that exits is noticed at once."""

from __future__ import annotations

import os
import stat
import time
from pathlib import Path

import pytest

from horus.browser.cdp import CDPTransportError, DirectWebSocketCDP

pytestmark = pytest.mark.skipif(os.name != "posix", reason="the stand-in browser is a shell script")


def _browser(tmp_path: Path, body: str) -> str:
    script = tmp_path / "chrome"
    script.write_text(f"#!/bin/sh\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    return str(script)


def test_a_browser_that_exits_is_reported_with_its_messages(tmp_path: Path) -> None:
    exe = _browser(tmp_path, 'echo "cannot open display: boom" >&2; exit 3')
    started = time.monotonic()
    with pytest.raises(CDPTransportError) as failure:
        DirectWebSocketCDP(exe, timeout_s=30.0).start()
    assert time.monotonic() - started < 10, "an exited browser must not be waited for"
    assert "exited with code 3" in str(failure.value) and "cannot open display: boom" in str(failure.value)


def test_a_browser_that_never_opens_a_page_times_out_and_is_stopped(tmp_path: Path) -> None:
    exe = _browser(tmp_path, "exec sleep 60")
    transport = DirectWebSocketCDP(exe, timeout_s=1.0)
    with pytest.raises(CDPTransportError, match="no page target after 1 s"):
        transport.start()
    assert transport._proc is None and not transport.profile_dir.exists()
