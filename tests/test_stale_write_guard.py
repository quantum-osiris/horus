# SPDX-License-Identifier: Apache-2.0
"""HORUS never overwrites a file that changed after the model read it (directive section 18)."""

from __future__ import annotations

from pathlib import Path

import pytest

from horus.engine.tools import Toolbox, ToolError_


def _box(tmp_path: Path) -> tuple[Toolbox, Path]:
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "app.py").write_text("A = 1\nB = 2\n", encoding="utf-8")
    return Toolbox(repo, use_os_sandbox=False, allow_new_tests=True), repo


def test_an_outside_edit_after_the_read_blocks_a_whole_file_write(tmp_path: Path) -> None:
    box, repo = _box(tmp_path)
    box.read_file("app.py")
    (repo / "app.py").write_text("A = 1\nB = 2\nOPERATOR = 3\n", encoding="utf-8")  # the operator edits meanwhile
    with pytest.raises(ToolError_, match="changed since you last read it"):
        box.write_file("app.py", "A = 10\nB = 2\n", overwrite=True)
    assert "OPERATOR = 3" in (repo / "app.py").read_text(encoding="utf-8")


def test_an_outside_edit_blocks_a_search_replace_even_when_the_text_still_matches(tmp_path: Path) -> None:
    box, repo = _box(tmp_path)
    box.read_file("app.py")
    (repo / "app.py").write_text("A = 1\nB = 2\nOPERATOR = 3\n", encoding="utf-8")
    with pytest.raises(ToolError_, match="changed since you last read it"):
        box.apply_edit("app.py", "A = 1", "A = 10")
    box.read_file("app.py")  # reading again takes the current text as the new basis
    box.apply_edit("app.py", "A = 1", "A = 10")
    assert (repo / "app.py").read_text(encoding="utf-8") == "A = 10\nB = 2\nOPERATOR = 3\n"


def test_horus_own_successive_edits_do_not_trip_the_guard(tmp_path: Path) -> None:
    box, repo = _box(tmp_path)
    box.read_file("app.py")
    box.apply_edit("app.py", "A = 1", "A = 10")
    box.apply_edit("app.py", "B = 2", "B = 20")
    box.write_file("app.py", "A = 10\nB = 20\nC = 30\n", overwrite=True)
    box.apply_edit("app.py", "C = 30", "C = 31")
    assert (repo / "app.py").read_text(encoding="utf-8") == "A = 10\nB = 20\nC = 31\n"


def test_a_file_deleted_after_the_read_is_not_recreated(tmp_path: Path) -> None:
    box, repo = _box(tmp_path)
    box.read_file("app.py")
    (repo / "app.py").unlink()
    with pytest.raises(ToolError_, match="was deleted since you last read it"):
        box.write_file("app.py", "A = 1\n")
    assert not (repo / "app.py").exists()


def test_files_the_model_never_read_keep_the_existing_rules(tmp_path: Path) -> None:
    box, repo = _box(tmp_path)
    box.apply_edit("app.py", "A = 1", "A = 10")  # exact-match search/replace is its own check
    assert (repo / "app.py").read_text(encoding="utf-8").startswith("A = 10")
