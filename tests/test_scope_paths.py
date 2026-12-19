# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""File-scope checks compare the real path: dot-files keep their dot, and nothing outside the
workspace can pass for a file inside it.

Found while fixing the repository index: the normaliser stripped every leading `.` and `/`, so
`.env` was checked as `env`, and `../src/x.py` passed a scope of `src/`.
"""

from __future__ import annotations

import pytest

from horus.quality.verifier import _is_path_permitted, _normalize_rel_posix


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("./src/a.py", "src/a.py"),
        ("././src/a.py", "src/a.py"),
        ("src\\pkg\\a.py", "src/pkg/a.py"),
        (".env", ".env"),
        (".github/workflows/ci.yml", ".github/workflows/ci.yml"),
        ("../src/x.py", "../src/x.py"),
        ("/etc/passwd", "/etc/passwd"),
        (".", ""),
        ("", ""),
    ],
)
def test_only_a_leading_dot_slash_is_dropped(raw: str, expected: str) -> None:
    assert _normalize_rel_posix(raw) == expected


def test_paths_outside_the_workspace_are_never_in_scope() -> None:
    for outside in ("../src/x.py", "src/../../etc/passwd", "/abs/src/x.py", ".."):
        assert not _is_path_permitted(outside, ["src/", "abs/", "etc/", "../src/x.py"])


def test_scope_patterns_keep_their_meaning() -> None:
    assert _is_path_permitted("src/pkg/a.py", ["src/"])
    assert _is_path_permitted("src/pkg/a.py", ["./src/"])
    assert _is_path_permitted("src", ["src/"])
    assert _is_path_permitted("src/a.py", ["./src/a.py"])
    assert _is_path_permitted(".github/workflows/ci.yml", [".github/"])
    assert not _is_path_permitted("github/workflows/ci.yml", [".github/"])
    assert not _is_path_permitted(".env", ["env"])
    assert not _is_path_permitted("srcx/a.py", ["src/"])
    assert not _is_path_permitted("src/a.py", ["/"])


def test_the_protected_test_manifest_sees_tests_in_dot_folders(tmp_path) -> None:
    """Workspace hashes keep the leading dot; a manifest that stripped it read such a test as
    MISSING before and after, so an edit to it could not change the digest."""
    from horus.quality.acceptance import compute_live_workspace_digest, compute_protected_manifest_digest

    guard = tmp_path / ".ci" / "test_guard.py"
    guard.parent.mkdir()
    guard.write_text("def test_guard():\n    assert True\n", encoding="utf-8")
    _, before = compute_live_workspace_digest(tmp_path)
    digest_before, manifest = compute_protected_manifest_digest(before, ["./.ci/test_guard.py"])
    assert manifest == {".ci/test_guard.py": before[".ci/test_guard.py"]}

    guard.write_text("def test_guard():\n    pass\n", encoding="utf-8")
    _, after = compute_live_workspace_digest(tmp_path)
    digest_after, _ = compute_protected_manifest_digest(after, [".ci/test_guard.py"])
    assert digest_after != digest_before


def test_the_toolbox_scope_check_keeps_the_dot(tmp_path) -> None:
    from horus.engine.tools import Toolbox, ToolError_

    tb = Toolbox(tmp_path, protect_tests=False, use_os_sandbox=False, permitted_files=["github/"])
    with pytest.raises(ToolError_):
        tb.dispatch("write_file", {"path": ".github/workflows/ci.yml", "content": "on: push\n"})
    assert not (tmp_path / ".github").exists()
    tb.dispatch("write_file", {"path": "github/notes.md", "content": "x\n"})

    tb2 = Toolbox(tmp_path, protect_tests=False, use_os_sandbox=False, permitted_files=[".github/"])
    tb2.dispatch("write_file", {"path": ".github/workflows/ci.yml", "content": "on: push\n"})
    assert (tmp_path / ".github/workflows/ci.yml").exists()
