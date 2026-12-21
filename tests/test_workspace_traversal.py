# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Bounded repository traversal and complete-or-refuse snapshots."""

import os
from pathlib import Path

import pytest

from horus.engine.repomap import iter_repo_files
from horus.projects.service import _clone_candidate_workspace
from horus.quality import originals, procedures


def test_cycles_and_forged_sources_never_enter_the_index(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "ok.py").write_text("ok = 1")
    (repo / "self").symlink_to(repo, target_is_directory=True)
    (repo / "alias.py").symlink_to("ok.py")
    (repo / "outside.py").symlink_to(tmp_path / "outside.py")
    (tmp_path / "outside.py").write_text("external = 1")
    os.mkfifo(repo / "pipe.txt")
    files, cut = procedures.list_project_files(repo)
    assert [name for name, _ in files] == ["ok.py"]
    assert cut is False
    assert iter_repo_files(repo) == [repo / "ok.py"]


def test_nonstandard_virtualenv_pruned_before_descent(tmp_path):
    (tmp_path / "env43").mkdir()
    (tmp_path / "env43/pyvenv.cfg").touch()
    (tmp_path / "env43/vendor.py").touch()
    (tmp_path / "project.py").touch()
    assert iter_repo_files(tmp_path) == [tmp_path / "project.py"]


def test_candidate_must_be_fresh(tmp_path):
    source = tmp_path / "source"
    source.mkdir()
    destination = tmp_path / "candidate"
    destination.mkdir()
    (destination / "keep").write_text("newer assignment")
    with pytest.raises(FileExistsError):
        _clone_candidate_workspace(source, destination)
    assert (destination / "keep").read_text() == "newer assignment"


def test_original_refuses_size_before_open(tmp_path, monkeypatch):
    source = tmp_path / "source"
    source.mkdir()
    oversized = source / "oversized"
    oversized.write_bytes(b"abcdefgh")
    monkeypatch.setattr(originals, "MAX_STORED_BYTES", 7)
    old = Path.read_bytes

    def guarded(path):
        assert path != oversized, "size must be enforced before allocating the whole file"
        return old(path)

    monkeypatch.setattr(Path, "read_bytes", guarded)
    assert originals.record_request_original(source, "oversize") is None
    assert not originals._record_path("oversize").exists()


def test_large_directory_stops_scandir_before_sorting(tmp_path, monkeypatch):
    from horus import workspace_scan as scan

    monkeypatch.setattr(scan, "MAX_ENTRIES", 8)
    real = os.scandir
    count = 0

    class Stream:
        def __init__(self, path):
            self.inner = real(path)

        def __enter__(self):
            def entries():
                nonlocal count
                for entry in self.inner:
                    count += 1
                    assert count <= 9, "read past the first excess entry"
                    yield entry
            return entries()

        def __exit__(self, *args):
            self.inner.close()

    for i in range(200):
        (tmp_path / f"unused{i:03}.py").touch()
    monkeypatch.setattr(os, "scandir", Stream)
    idx = procedures.index_repository(tmp_path)
    assert count == 9
    assert idx["truncated"] and idx["files"] == []


def test_entry_budget_counts_ignored_names_and_empty_directories(tmp_path, monkeypatch):
    from horus import workspace_scan as scan

    monkeypatch.setattr(scan, "MAX_ENTRIES", 3)
    for name in ["node_modules", "build", "ignored", "dist"]:
        (tmp_path / name).mkdir()
    assert procedures.list_project_files(tmp_path) == ([], True)
    with pytest.raises(scan.ScanLimit, match="entry"):
        procedures._snapshot_workspace_bytes(tmp_path)


@pytest.mark.parametrize("cap", ["MAX_DIRS", "MAX_DEPTH"])
def test_empty_subtree_depth_is_bounded(tmp_path, monkeypatch, cap):
    from horus import workspace_scan as scan

    monkeypatch.setattr(scan, cap, 2)
    (tmp_path / "one/two/three").mkdir(parents=True)
    with pytest.raises(scan.ScanLimit):
        list(scan.WorkspaceScan(tmp_path).files())
    assert procedures.index_repository(tmp_path)["truncated"]


def test_interrupted_scan_refuses_writes_and_partial_digests(tmp_path, monkeypatch):
    from horus import workspace_scan as scan
    from horus.engine.tools import Toolbox, ToolError_
    from horus.projects.service import _compute_repo_state
    from horus.quality.service import _workspace_tree_digest

    monkeypatch.setattr(scan, "MAX_FILES", 1)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "a.py").touch()
    (repo / "test_protected.py").touch()
    assert procedures.list_project_files(repo) == ([("a.py", repo / "a.py")], True)
    box = Toolbox(repo, protect_tests=True, allow_new_tests=True, use_os_sandbox=False)
    with pytest.raises(ToolError_, match="test protections"):
        box.dispatch("write_file", {"path": "new.py", "content": "x = 1"})
    assert not (repo / "new.py").exists()
    assert box._initial_tests is None
    for snapshot in (_compute_repo_state, _workspace_tree_digest, procedures._snapshot_workspace_bytes):
        with pytest.raises(scan.ScanLimit):
            snapshot(repo)
    assert originals.record_request_original(repo, "too-many") is None


def test_byte_bound_precedes_candidate_creation_and_preserves_checkpoint(tmp_path, monkeypatch):
    from horus import workspace_scan as scan
    from horus.assimilated.vibe_checkpoints import (
        FileStateError,
        VibeWorkspaceCheckpointer,
    )

    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(scan, "MAX_TOTAL_BYTES", 6)
    (repo / "a.py").write_bytes(b"x=0")
    (repo / "b.py").write_bytes(b"y=0")
    mgr = VibeWorkspaceCheckpointer(repo)
    mgr.save_checkpoint()
    assert procedures.index_repository(repo)["truncated"] is False
    (repo / "a.py").write_bytes(b"x=10")
    assert procedures.index_repository(repo)["truncated"] is True
    with pytest.raises(scan.ScanLimit):
        _clone_candidate_workspace(repo, tmp_path / "candidate")
    assert not (tmp_path / "candidate").exists()
    for action in (mgr.save_checkpoint, mgr.undo_last):
        with pytest.raises(FileStateError):
            action()
        assert mgr.count == 1
        assert (repo / "a.py").read_bytes() == b"x=10"


@pytest.mark.parametrize("kind", ["leaf", "parent", "regular", "growth", "fifo"])
def test_exchange_between_listing_and_read_refused(tmp_path, kind):
    from horus.workspace_scan import ScanError, WorkspaceScan

    repo = tmp_path / "repo"
    parent = repo / "src"
    parent.mkdir(parents=True)
    path = parent / "code.py"
    path.write_text("original")
    outside = tmp_path / "other"
    outside.mkdir()
    (outside / "code.py").write_text("external")
    scan = WorkspaceScan(repo)
    assert list(scan.files()) == [path]
    if kind == "parent":
        parent.rename(repo / "saved")
        parent.symlink_to(outside)
    elif kind == "growth":
        path.write_text("grew after enumeration")
    else:
        path.rename(parent / "old")
        if kind == "leaf":
            path.symlink_to(outside / "code.py")
        elif kind == "regular":
            path.write_text("sameSize")
        else:
            os.mkfifo(path)
    with pytest.raises(ScanError):
        scan.read(path)


def test_directory_replaced_before_descent_is_refused(tmp_path):
    from horus.workspace_scan import ScanError, WorkspaceScan

    (tmp_path / "a.py").touch()
    (tmp_path / "z").mkdir()
    files = WorkspaceScan(tmp_path).files()
    assert next(files).name == "a.py"
    (tmp_path / "z").rename(tmp_path / "old")
    (tmp_path / "z").mkdir()
    with pytest.raises(ScanError):
        next(files)


def test_content_fingerprint_covers_tail_and_dirty_files(tmp_path):
    from horus.tui.runtime import _fast_workspace_fingerprint

    for i in range(401):
        (tmp_path / f"{i:04}.py").touch()
    before = _fast_workspace_fingerprint(tmp_path)
    assert _fast_workspace_fingerprint(tmp_path, max_files=400) == "incomplete"
    (tmp_path / "0400.py").write_text("changed=1")
    assert _fast_workspace_fingerprint(tmp_path) != before


def test_git_path_and_byte_limits_never_publish_original(tmp_path, monkeypatch):
    import subprocess

    from horus import workspace_scan as scan

    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    for i in range(3):
        (tmp_path / f"f{i}.py").touch()
    monkeypatch.setattr(scan, "MAX_FILES", 2)
    with pytest.raises(scan.ScanLimit):
        scan.git_read(tmp_path, "status", "-z", "--porcelain", "--untracked-files=all")
    with pytest.raises(scan.ScanLimit):
        scan.git_read(tmp_path, "rev-parse", "--show-toplevel", max_bytes=1)
    assert originals.record_request_original(tmp_path, "git-limit") is None


def test_bundle_and_post_checker_refuse_partial_inventory(tmp_path, monkeypatch):
    from horus import workspace_scan as scan
    from horus.assimilated.skill2env_bundle import (
        BundleError,
        TaskPostChecker,
        load_skill_bundle,
    )

    (tmp_path / "SKILL.md").write_text("skill")
    (tmp_path / "data").write_text("data")
    monkeypatch.setattr(scan, "MAX_ENTRIES", 1)
    with pytest.raises(BundleError, match="budget"):
        load_skill_bundle(tmp_path)
    result = TaskPostChecker().check_agent_lab_dir(tmp_path)
    assert not result.ok and not result.checks["structure"]


def test_new_and_existing_session_reject_an_incomplete_scan(tmp_path, monkeypatch):
    from horus import workspace_scan as scan
    from horus.tui.runtime import HorusRuntimeController

    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / "one").touch()
    (repo / "two").touch()
    monkeypatch.setattr(scan, "MAX_ENTRIES", 1)
    kwargs = {"mode": "headless", "db_path": tmp_path / "sessions.db", "session_id": "limited",
                  "chat_fn": lambda **_: {"content": "ok"}, "use_os_sandbox": False}
    for _ in range(2):
        controller = HorusRuntimeController(repo=repo, **kwargs)
        try:
            assert controller.state.reconcile_required
            with pytest.raises(scan.ScanError):
                controller.reconcile_workspace_baseline()
        finally:
            controller.close()
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(ValueError, match="workspace"):
        HorusRuntimeController(repo=other, **kwargs)
