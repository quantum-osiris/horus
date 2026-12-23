# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression: missing paths passed to Toolbox._resolve must raise ToolError_, never raw OSError."""

from __future__ import annotations

from pathlib import Path

import pytest

from horus.engine.structured_tools import register_structured_tools
from horus.engine.tools import ToolError_, Toolbox


def _box(tmp_path: Path) -> Toolbox:
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "present.py").write_text("x = 1\n", encoding="utf-8")
    box = Toolbox(ws, use_os_sandbox=False)
    register_structured_tools(box)
    return box


def test_toolbox_read_file_missing_raises_tool_error(tmp_path: Path) -> None:
    box = _box(tmp_path)
    with pytest.raises(ToolError_, match="not found|does_not_exist"):
        box.read_file("does_not_exist.py")


def test_toolbox_grep_missing_scope_raises_tool_error(tmp_path: Path) -> None:
    box = _box(tmp_path)
    with pytest.raises(ToolError_, match="not found|no_such_dir"):
        box.grep("x", "no_such_dir")


def test_structured_dispatch_missing_target_raises_tool_error(tmp_path: Path) -> None:
    box = _box(tmp_path)
    with pytest.raises(ToolError_, match="not found|missing_tests"):
        box.dispatch("inspect_test_failures", {"target": "missing_tests"})
