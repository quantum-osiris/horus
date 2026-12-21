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


def test_read_time_oserror_in_expanders_is_reported_not_raised(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    repo = _repo(tmp_path)
    import horus.tui.input.completion as comp_mod

    def _boom_read_safe(_p: Path):  # type: ignore[no-untyped-def]
        raise PermissionError("EACCES simulated TOCTOU")

    monkeypatch.setattr(comp_mod, "read_safe", _boom_read_safe)
    expanded, attached, blocked = expand_safe_file_references("Check @src/real.py", repo)
    assert attached == []
    assert any("EACCES simulated TOCTOU" in b for b in blocked)
    assert "[Blocked/Unavailable References:" in expanded

    orig_read_text = Path.read_text

    def _boom_read_text(self: Path, *args, **kwargs):  # type: ignore[no-untyped-def]
        if self.name == "real.py":
            raise PermissionError("EACCES repl read_text")
        return orig_read_text(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _boom_read_text)
    repl_out, _ = _expand_file_references("Check @src/real.py", repo)
    assert "[blocked reference @src/real.py: EACCES repl read_text]" in repl_out


def test_browser_upload_missing_file_raises_browser_policy_error(tmp_path: Path) -> None:
    from horus.browser.service import BrowserPolicy, BrowserPolicyError, BrowserSession

    svc = BrowserSession(BrowserPolicy(allowed_hosts=("127.0.0.1",), upload_root=tmp_path))
    with pytest.raises(BrowserPolicyError, match="Upload file does not exist"):
        svc.upload_file("#file", "does_not_exist.txt")
