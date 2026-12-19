# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""The repository index stays inside the project, stays quiet, and stays bounded.

Found live: `/plan` started in the home folder parsed every Python file under it (caches,
virtualenvs, an SDK, an archive), twice, for over six minutes, and Python's SyntaxWarnings for
those files were printed into the console.
"""

from __future__ import annotations

import warnings
from pathlib import Path

import pytest

from horus.quality import procedures
from horus.quality.procedures import discover_dependencies, index_repository


def _write(root: Path, files: dict[str, str]) -> None:
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text, encoding="utf-8")


def test_parsing_a_file_with_bad_escapes_raises_no_warning(tmp_path: Path) -> None:
    _write(tmp_path, {"pkg/odd.py": 'PATTERN = "\\d+\\(x\\)"\n\ndef f():\n    return PATTERN\n'})
    with warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        idx = index_repository(tmp_path)
    assert not [w for w in seen if issubclass(w.category, SyntaxWarning)]
    assert idx["python_symbols"]["pkg/odd.py"]["functions"] == ["f"]


def test_virtualenvs_caches_and_secret_files_are_not_indexed(tmp_path: Path) -> None:
    _write(
        tmp_path,
        {
            "src/app.py": "def main():\n    return 0\n",
            "aider-venv/pyvenv.cfg": "home = /usr/bin\n",
            "aider-venv/lib/python3.12/site-packages/pydub/utils.py": "def x():\n    pass\n",
            "tools/lib/site-packages/vendored.py": "def y():\n    pass\n",
            ".cache/uv/archive-v0/abc/mod.py": "def z():\n    pass\n",
            ".gradle/caches/x.py": "def w():\n    pass\n",
            ".github/workflows/ci.yml": "on: push\n",
            ".env": "TOKEN=not-a-real-token\n",
        },
    )
    files = set(index_repository(tmp_path)["files"])
    assert "src/app.py" in files and ".github/workflows/ci.yml" in files  # a project's own dot-folders stay
    assert not any(f.startswith(("aider-venv/", "tools/lib/site-packages/", ".cache/", ".gradle/")) for f in files)
    assert ".env" not in files


def test_a_huge_tree_is_cut_off_deterministically_and_says_so(tmp_path: Path) -> None:
    _write(tmp_path, {f"d{i:02d}/m{j:02d}.py": "def f():\n    return 1\n" for i in range(6) for j in range(10)})
    small = index_repository(tmp_path, max_files=25, max_python_files=10)
    again = index_repository(tmp_path, max_files=25, max_python_files=10)
    assert small["truncated"] is True and small["file_count"] == 25
    assert len(small["python_symbols"]) == 10
    assert small["files"] == again["files"]
    whole = index_repository(tmp_path)
    assert whole["truncated"] is False and whole["file_count"] == 60


def test_dependencies_reuse_an_index_they_are_given(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _write(tmp_path, {"src/pkg/core.py": "def a():\n    return 1\n", "src/pkg/use.py": "from pkg.core import a\n"})
    idx = index_repository(tmp_path)
    monkeypatch.setattr(procedures, "index_repository", lambda *a, **k: pytest.fail("indexed a second time"))
    deps = discover_dependencies(tmp_path, idx=idx)
    assert "pkg.core" in deps["local_modules"]


def test_plan_in_the_home_folder_does_not_index_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from horus.tui import HorusRuntimeController
    from horus.tui.commands import registry
    from horus.tui.rendering.theme import detect_render_profile

    home = tmp_path / "home"
    _write(home, {"src/repo/app.py": "def main():\n    return 0\n", ".cache/junk.py": "x = 1\n"})
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(registry, "index_repository", lambda *a, **k: pytest.fail("indexed the home folder"))
    ctrl = HorusRuntimeController(repo=home, db_path=tmp_path / "h.db", use_os_sandbox=False)
    try:
        res = registry.execute_slash_command("/plan - make the build pass", ctrl, detect_render_profile(force_plain=True))
    finally:
        ctrl.close()
    assert res.ok
    assert "home folder" in res.text and "not indexed" in res.text
    assert res.data["indexed_files"] == 0


def test_plan_indexes_a_project_once(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from horus.tui import HorusRuntimeController
    from horus.tui.commands import registry
    from horus.tui.rendering.theme import detect_render_profile

    repo = tmp_path / "repo"
    _write(repo, {"src/pkg/core.py": "def a():\n    return 1\n"})
    calls: list[Path] = []
    real = procedures.index_repository

    def counting(ws, **kw):
        calls.append(Path(ws))
        return real(ws, **kw)

    monkeypatch.setattr(registry, "index_repository", counting)
    monkeypatch.setattr(procedures, "index_repository", counting)
    ctrl = HorusRuntimeController(repo=repo, db_path=tmp_path / "h.db", use_os_sandbox=False)
    try:
        res = registry.execute_slash_command("/plan - add a test", ctrl, detect_render_profile(force_plain=True))
    finally:
        ctrl.close()
    assert res.ok and res.data["indexed_files"] == 1
    assert len(calls) == 1


def test_a_toolbox_lists_existing_tests_on_first_change_not_on_open(tmp_path: Path) -> None:
    """Opening a session in a big folder walked the whole tree for test files before anything ran.

    The walk now waits for the first change, and still protects exactly the tests that were there
    before it: an existing test cannot be edited; a test the worker adds may be edited again.
    """
    from horus.engine.tools import Toolbox, ToolError_

    _write(tmp_path, {"tests/test_old.py": "def test_old():\n    assert True\n", "src/a.py": "X = 1\n"})
    tb = Toolbox(tmp_path, protect_tests=True, allow_new_tests=True, use_os_sandbox=False)
    tb.dispatch("read_file", {"path": "src/a.py"})
    tb.dispatch("list_files", {"pattern": ""})
    tb.dispatch("grep", {"pattern": "X", "path": "."})
    assert tb._initial_tests is None  # reading never walks the tree for tests

    with pytest.raises(ToolError_, match="modifying test files is not allowed"):
        tb.dispatch("write_file", {"path": "tests/test_old.py", "content": "def test_old():\n    pass\n",
                                   "overwrite": True})
    assert tb._initial_tests == {(tmp_path / "tests/test_old.py").resolve()}

    tb.dispatch("write_file", {"path": "tests/test_new.py", "content": "def test_new():\n    assert 1\n"})
    tb.dispatch("read_file", {"path": "tests/test_new.py"})
    tb.dispatch("apply_edit", {"path": "tests/test_new.py", "search": "assert 1", "replace": "assert 2"})
    assert "assert 2" in (tmp_path / "tests/test_new.py").read_text(encoding="utf-8")
    with pytest.raises(ToolError_, match="modifying test files is not allowed"):
        tb.dispatch("apply_edit", {"path": "tests/test_old.py", "search": "assert True", "replace": "pass"})


def test_a_command_lists_existing_tests_before_it_runs(tmp_path: Path) -> None:
    from horus.engine.tools import Toolbox, ToolError_

    _write(tmp_path, {"tests/test_old.py": "def test_old():\n    assert True\n"})
    tb = Toolbox(tmp_path, protect_tests=True, allow_new_tests=True, use_os_sandbox=False)
    assert tb._initial_tests is None
    tb.dispatch("run_command", {"command": "echo hello"})
    assert tb._initial_tests == {(tmp_path / "tests/test_old.py").resolve()}
    with pytest.raises(ToolError_, match="modifying test files is not allowed"):
        tb.dispatch("write_file", {"path": "tests/test_old.py", "content": "", "overwrite": True})


def test_at_completion_skips_virtualenvs_and_caches_and_reads_the_tree_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from horus.tui.input import completion

    _write(
        tmp_path,
        {
            "src/pkg/widget.py": "class Widget:\n    pass\n\ndef make_widget():\n    return Widget()\n",
            "aider-venv/pyvenv.cfg": "home = /usr/bin\n",
            "aider-venv/lib/site-packages/widgetlib/widget.py": "def vendored_widget():\n    pass\n",
            ".cache/pip/widget.py": "def cached_widget():\n    pass\n",
            ".env": "WIDGET_TOKEN=not-real\n",
        },
    )
    walks: list[Path] = []
    real = procedures.list_project_files

    def counting(ws, **kw):
        walks.append(Path(ws))
        return real(ws, **kw)

    monkeypatch.setattr(procedures, "list_project_files", counting)
    monkeypatch.setattr(completion, "list_project_files", counting, raising=False)
    found = completion.complete_at_reference("@widget", tmp_path, limit=50)
    assert "@src/pkg/widget.py" in found
    assert "@src/pkg/widget.py:Widget" in found and "@src/pkg/widget.py:make_widget" in found
    assert not any("venv" in f or ".cache" in f or ".env" in f for f in found)
    assert len(walks) == 1


def test_at_completion_in_the_home_folder_lists_files_but_parses_none(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from horus.tui.input import completion

    home = tmp_path / "home"
    _write(home, {"notes/widget.py": "def make_widget():\n    pass\n"})
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(procedures, "_python_outline", lambda *a, **k: pytest.fail("parsed a file in the home folder"))
    found = completion.complete_at_reference("@widget", home)
    assert found == ["@notes/widget.py"]
