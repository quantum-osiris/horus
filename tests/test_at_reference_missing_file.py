# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression: a pasted `@path` that does not exist must be reported as blocked, never crash the console.

Found on Node Beta (2026-12-20): pasting a reference such as `@supabase/...` into the inline console
raised FileNotFoundError out of `SafePathGuard.resolve_safe(..., allow_nonexistent=False)` — strict
resolution raises OSError, not SafePathError — and the uncaught error killed the whole session.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from horus.engine.repl import _expand_file_references
from horus.tui.input.completion import expand_safe_file_references


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    (repo / "src").mkdir(parents=True)
    (repo / "src" / "real.py").write_text("x = 1\n", encoding="utf-8")
    return repo


def test_inline_console_missing_reference_is_blocked_not_raised(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    text = "Read @src/real.py, @src, @supabase/migrations/0001_init.sql and @missing.txt"
    try:
        expanded, attached, blocked = expand_safe_file_references(text, repo)
    except FileNotFoundError as exc:
        pytest.fail(f"a missing @reference must be reported blocked, not crash the console: {exc}")

    assert attached == ["src/real.py"]
    assert blocked == [
        "@src (not found)",
        "@supabase/migrations/0001_init.sql (not found)",
        "@missing.txt (not found)",
    ]
    assert expanded.startswith(text)
    assert "[Blocked/Unavailable References:" in expanded
    assert "## Referenced: src/real.py" in expanded


def test_repl_missing_reference_warns_not_raises(tmp_path: Path) -> None:
    repo = _repo(tmp_path)
    try:
        expanded, seen = _expand_file_references("Read @src/real.py and @missing.txt", repo)
    except FileNotFoundError as exc:
        pytest.fail(f"a missing @reference must warn, not crash the REPL: {exc}")

    assert seen == ["missing.txt", "src/real.py"]
    assert "[missing file @missing.txt]" in expanded
    assert "## Referenced file: src/real.py" in expanded
