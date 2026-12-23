# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression: read/stat OSError during Toolbox file access must raise ToolError_, never crash caller."""

from __future__ import annotations

from pathlib import Path

import pytest

from horus.engine import tools as tools_mod
from horus.engine.tools import ToolError_, Toolbox


def test_toolbox_read_file_toctou_or_eacces_raises_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "present.py"
    target.write_text("x = 1\n", encoding="utf-8")
    box = Toolbox(ws, use_os_sandbox=False)

    def _boom_read_lines(*_args, **_kwargs):
        raise PermissionError("EACCES simulated read_lines_safe")

    monkeypatch.setattr(tools_mod, "read_lines_safe", _boom_read_lines)
    with pytest.raises(ToolError_, match="EACCES simulated read_lines_safe"):
        box.read_file("present.py")


def test_toolbox_grep_stat_oserror_raises_tool_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    ws = tmp_path / "ws"
    ws.mkdir()
    target = ws / "present.py"
    target.write_text("x = 1\n", encoding="utf-8")
    box = Toolbox(ws, use_os_sandbox=False)

    orig_stat = Path.stat

    def _boom_stat(self: Path, *args, **kwargs):
        if self.name == "present.py":
            raise PermissionError("EACCES simulated stat")
        return orig_stat(self, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", _boom_stat)
    # Wait until Toolbox.grep inspects candidates; patch is_file True then fail stat
    monkeypatch.setattr(Path, "is_file", lambda self: self.name == "present.py")
    with pytest.raises(ToolError_, match="EACCES simulated stat"):
        box.grep("x", "present.py")
