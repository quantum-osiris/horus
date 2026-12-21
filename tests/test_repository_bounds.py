# SPDX-License-Identifier: Apache-2.0
"""Repository traversal, ignore, symlink, and bounded-I/O regressions."""

from __future__ import annotations

import itertools
import os
import subprocess
import tracemalloc
from pathlib import Path

import pytest

from horus.assimilated.vibe_io import read_lines_safe
from horus.engine.loop import run_loop
from horus.engine.repomap import build_repo_map, build_repo_map_report, iter_repo_files, scan_repo_files
from horus.engine.session import Session
from horus.engine.tools import Toolbox
from horus.quality.procedures import WorkspaceSnapshotError, _snapshot_workspace_bytes, index_repository
from horus.repository import RepositoryFile, TraversalLimits, walk_repository


def _write(root: Path, relative: str, content: str = "def f():\n    return 1\n") -> Path:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def test_repomap_excludes_virtualenvs_and_generated_directories(tmp_path: Path) -> None:
    _write(tmp_path, "src/app.py", "def app():\n    return 1\n")
    _write(tmp_path, "aider-venv/pyvenv.cfg", "home = /usr/bin\n")
    _write(tmp_path, "aider-venv/lib/site-packages/vendored.py", "def vendored():\n    return 2\n")
    _write(tmp_path, "node_modules/pkg/index.js", "function vendored() {}\n")
    _write(tmp_path, ".next/cache.ts", "export const cached = 1;\n")
    _write(tmp_path, "build/generated.py", "def generated():\n    return 3\n")

    paths = {path.relative_to(tmp_path).as_posix() for path in iter_repo_files(tmp_path)}
    rendered = build_repo_map(tmp_path, "app vendored cached generated")

    assert "src/app.py" in paths
    assert not any(
        path.startswith(("aider-venv/", "node_modules/", ".next/", "build/"))
        for path in paths
    )
    assert "vendored.py" not in rendered
    assert "generated.py" not in rendered


def test_repomap_char_budget_always_reports_truncation(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "def alpha():\n    return 1\n")
    _write(tmp_path, "b.py", "def beta():\n    return 2\n")

    rendered = build_repo_map(tmp_path, "alpha beta", max_files=2, max_chars=1)

    assert "[truncated:" in rendered
    assert "partial" in rendered.lower()


def test_repository_gitignore_is_respected(tmp_path: Path) -> None:
    subprocess.run(["git", "init", "--quiet", str(tmp_path)], check=True, timeout=10)
    _write(tmp_path, ".gitignore", "ignored.py\n*.log\n")
    _write(tmp_path, "keep.py")
    _write(tmp_path, "ignored.py")
    _write(tmp_path, "debug.log", "not source\n")

    paths = {path.relative_to(tmp_path).as_posix() for path in iter_repo_files(tmp_path)}

    assert "keep.py" in paths
    assert "ignored.py" not in paths
    assert "debug.log" not in paths


def test_repomap_does_not_follow_symlinks_by_default(tmp_path: Path) -> None:
    _write(tmp_path, "actual.py")
    (tmp_path / "alias.py").symlink_to(tmp_path / "actual.py")

    paths = {path.name for path in iter_repo_files(tmp_path)}

    assert "actual.py" in paths
    assert "alias.py" not in paths


def test_long_line_read_has_bounded_allocation(tmp_path: Path) -> None:
    path = tmp_path / "long.txt"
    path.write_bytes(b"x" * (4 * 1024 * 1024))

    tracemalloc.start()
    result = read_lines_safe(path, start_line=1, limit=400, max_bytes=4096)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert sum(len(line) for line in result.lines) <= 4096
    assert peak < 500_000


def test_read_file_hashing_has_bounded_allocation(tmp_path: Path) -> None:
    path = tmp_path / "big.txt"
    line = b"x" * 4095 + b"\n"
    path.write_bytes(line * 1024)
    box = Toolbox(tmp_path, use_os_sandbox=False)
    _ = box.restrictions  # prewarm lazy configuration imports; measure file I/O only

    tracemalloc.start()
    result = box.read_file("big.txt", offset=0, limit=1)
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert "big.txt" in result
    assert peak < 2_000_000


def test_depth_directory_and_file_limits_are_explicit(tmp_path: Path) -> None:
    depth_root = tmp_path / "depth"
    _write(depth_root, "d1/d2/deep.py")
    depth = walk_repository(depth_root, limits=TraversalLimits(max_depth=1))
    assert "d1/d2/deep.py" not in {file.relative_path for file in depth.files}
    assert depth.as_dict()["truncated_reasons"].get("depth", 0) >= 1

    directories_root = tmp_path / "directories"
    _write(directories_root, "d1/a.py")
    _write(directories_root, "d2/b.py")
    directories = walk_repository(directories_root, limits=TraversalLimits(max_directories=1))
    assert directories.as_dict()["directories_visited"] == 1
    assert directories.as_dict()["truncated_reasons"].get("directories", 0) >= 1

    files_root = tmp_path / "files"
    _write(files_root, "a.py")
    _write(files_root, "b.py")
    files = walk_repository(files_root, limits=TraversalLimits(max_files=1))
    assert len(files.files) == 1
    assert files.as_dict()["truncated_reasons"].get("files", 0) >= 1


def test_selected_and_actual_byte_budgets_are_enforced(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "a" * 600)
    _write(tmp_path, "b.py", "b" * 600)
    result = walk_repository(tmp_path, limits=TraversalLimits(max_bytes=700))

    assert len(result.files) == 1
    assert result.as_dict()["truncated_reasons"].get("bytes", 0) >= 1
    first = result.files[0]
    assert len(result.read_bytes(first) or b"") == 600
    second_path = tmp_path / ("b.py" if first.relative_path == "a.py" else "a.py")
    second = RepositoryFile(second_path.name, second_path, 600)
    assert len(result.read_bytes(second) or b"") == 100
    assert result.as_dict()["bytes_read"] == 700


def test_time_limit_is_enforced_with_an_injected_clock(tmp_path: Path) -> None:
    _write(tmp_path, "a.py")
    ticks = itertools.count(1)
    result = walk_repository(
        tmp_path,
        limits=TraversalLimits(max_seconds=2),
        clock=lambda: float(next(ticks)),
    )

    assert result.as_dict()["truncated_reasons"].get("time", 0) >= 1


def test_context_token_budget_is_enforced_and_reported(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "def alpha():\n    return 1\n")
    _write(tmp_path, "b.py", "def beta():\n    return 2\n")
    scan = scan_repo_files(tmp_path, limits=TraversalLimits(max_context_tokens=3))

    assert scan.add_context("12345678") is True
    assert scan.add_context("12345678") is False
    assert scan.as_dict()["context_tokens"] == 2
    assert scan.as_dict()["truncated_reasons"].get("context_tokens", 0) >= 1

    rendered, coverage = build_repo_map_report(
        tmp_path,
        "alpha beta",
        max_chars=1,
        scan=scan,
    )
    assert "[truncated:" in rendered
    assert coverage["truncated"] is True


def test_symlink_following_is_optional_and_confined(tmp_path: Path) -> None:
    root = tmp_path / "repo"
    _write(root, "actual.py")
    (root / "alias.py").symlink_to(root / "actual.py")
    outside = tmp_path / "outside.py"
    _write(tmp_path, "outside.py")
    (root / "escape.py").symlink_to(outside)

    result = walk_repository(root, limits=TraversalLimits(follow_symlinks=True))
    paths = {file.relative_path for file in result.files}

    assert "actual.py" in paths
    assert "alias.py" in paths
    assert "escape.py" not in paths
    assert result.as_dict()["symlinks_skipped"] >= 1


def test_list_and_grep_report_partial_coverage(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "def alpha():\n    return 1\n")
    _write(tmp_path, "b.py", "needle = True\n")
    box = Toolbox(tmp_path, use_os_sandbox=False)
    limits = TraversalLimits(max_files=1)

    listed = box.list_files(limits=limits)
    searched = box.grep("needle", limits=limits)

    assert "[truncated:" in listed
    assert "partial" in listed
    assert "[truncated:" in searched
    assert "partial" in searched


def test_shared_cache_revalidates_changed_files(tmp_path: Path) -> None:
    path = _write(tmp_path, "a.py", "before = True\n")
    result = walk_repository(tmp_path)
    file = result.files[0]
    assert result.read_text(file) == "before = True\n"

    path.write_text("after = True\n", encoding="utf-8")
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 1_000_000))

    assert result.read_text(file) == "after = True\n"


def test_incomplete_snapshot_and_index_coverage_are_explicit(tmp_path: Path) -> None:
    _write(tmp_path, "a.py")
    _write(tmp_path, "b.py")

    with pytest.raises(WorkspaceSnapshotError, match="incomplete"):
        _snapshot_workspace_bytes(tmp_path, limits=TraversalLimits(max_files=1))

    indexed = index_repository(tmp_path, max_files=1)
    assert indexed["truncated"] is True
    assert indexed["coverage"]["truncated_reasons"].get("files", 0) >= 1


def test_run_loop_honors_configured_repository_limits(tmp_path: Path) -> None:
    _write(tmp_path, "a.py", "def alpha():\n    return 1\n")
    _write(tmp_path, "b.py", "def beta():\n    return 2\n")
    seen: dict[str, str] = {}

    def chat(*, messages: list[dict[str, object]], **_: object) -> dict[str, object]:
        seen["user"] = next(
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "user"
        )
        return {"content": "done", "tool_calls": []}

    run_loop(
        repo=tmp_path,
        objective="alpha beta",
        model="fixture",
        session=Session(tmp_path / "session.jsonl", task="bounded", model="fixture"),
        max_turns=1,
        chat_fn=chat,
        use_os_sandbox=False,
        enable_structured_tools=False,
        repository_limits=TraversalLimits(max_files=1),
    )

    assert "a.py" in seen["user"]
    assert "b.py" not in seen["user"]
    assert "[truncated:" in seen["user"]
    assert "partial" in seen["user"]


def test_original_snapshot_refuses_oversized_sparse_file_without_large_allocation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from horus.quality import originals

    repo = tmp_path / "repo"
    repo.mkdir()
    with (repo / "huge.bin").open("wb") as handle:
        handle.truncate(originals.MAX_STORED_BYTES + 1)
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "horus-home"))
    originals._store()  # prewarm the isolated store before measuring

    tracemalloc.start()
    record = originals.record_request_original(repo, "oversized")
    _current, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert record is None
    assert peak < 4_000_000


def test_git_probe_failure_uses_marked_fallback_without_erasing_scan(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    _write(tmp_path, "a.py", "def a():\n    return 1\n")

    def missing_git(*args, **kwargs):
        raise FileNotFoundError("git unavailable")

    monkeypatch.setattr("horus.repository.subprocess.run", missing_git)
    result = walk_repository(tmp_path)
    assert [file.relative_path for file in result.files] == ["a.py"]
    assert result.coverage.files_included == 1
    assert result.coverage.bytes_selected == (tmp_path / "a.py").stat().st_size
    assert result.coverage.ignore_mode == "root-gitignore-fallback-probe-unavailable"
    assert result.coverage.truncated_reasons.get("ignore_rules") == 1
    assert result.coverage.truncated is True


def test_not_a_project_returns_empty_marked_report_without_walking() -> None:
    root = Path("/")
    limits = TraversalLimits(
        max_files=1,
        max_directories=1,
        max_bytes=1024,
        max_seconds=0.05,
    )

    result = scan_repo_files(root, limits=limits)

    assert result.files == []
    assert result.coverage.truncated is True
    assert result.coverage.truncated_reasons.get("not_a_project") == 1
    assert result.coverage.ignore_mode == "not-a-project"
    assert iter_repo_files(root, limits=limits) == []

    rendered, coverage = build_repo_map_report(root, "anything", limits=limits)

    assert rendered.startswith("(broad scan skipped:")
    assert coverage["truncated"] is True
    assert coverage["truncated_reasons"]["not_a_project"] == 1
