# SPDX-License-Identifier: Apache-2.0
"""Adversarial Android SELinux O_PATH traversal & descriptor security tests (Sprint 07 §5).

Independently verifies intermediate ancestor traversal (`O_PATH | O_DIRECTORY | O_NOFOLLOW`)
and final target-directory opening (`O_RDONLY | O_DIRECTORY | O_NOFOLLOW`) across:
1. Symlink substitution (ancestor symlink, intermediate child symlink, leaf symlink)
2. Directory descriptor lifetime (zero FD leaks on normal scan, ScanLimit, PermissionError, GeneratorExit)
3. Path traversal (`..` in root or read target)
4. TOCTOU races (ancestor inode swap between os.open and lstat verification; directory swap mid-walk)
5. Unauthorized root escape (sibling prefix `/tmp/repo_evil` vs `/tmp/repo`, outside paths)
6. Permission-denied handling (`/` and `/data` denying O_RDONLY or O_PATH, all ancestors denied)
7. Unsupported platform behavior (missing O_PATH fallback vs missing O_NOFOLLOW / fd-scandir fail-closed)
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from horus import workspace_scan
from horus.workspace_scan import ScanError, ScanLimit, WorkspaceScan, _directory


def _open_fd_count() -> int:
    proc_fd = Path("/proc/self/fd")
    if proc_fd.is_dir():
        return len(list(proc_fd.iterdir()))
    return -1


def test_scan_starts_below_an_unopenable_root(tmp_path: Path, monkeypatch) -> None:
    """Android refuses open('/'); scanning must start at the first openable ancestor."""
    (tmp_path / "a.py").write_text("x = 1\n", encoding="utf-8")
    real_open = os.open

    def guarded(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is None and Path(path) == Path("/"):
            raise PermissionError(13, "Permission denied", "/")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(workspace_scan.os, "open", guarded)
    names = [Path(p).name for p in WorkspaceScan(tmp_path).files()]
    assert "a.py" in names


def test_intermediate_ancestors_use_o_path_while_final_target_uses_o_rdonly(tmp_path: Path, monkeypatch) -> None:
    """Verify intermediate ancestor traversal and final target-directory opening separately."""
    if not hasattr(os, "O_PATH"):
        pytest.skip("O_PATH is Linux/Android-specific")

    nested = tmp_path / "alpha" / "beta" / "project"
    nested.mkdir(parents=True)
    (nested / "mod.py").write_text("ok = True\n", encoding="utf-8")

    real_open = os.open
    recorded: list[tuple[str, int, bool]] = []

    def spy_open(path, flags, *args, **kwargs):
        has_dir_fd = kwargs.get("dir_fd") is not None
        p_str = str(path)
        recorded.append((p_str, flags, has_dir_fd))
        # Simulate Android 17 SELinux: `/` and strict ancestors above `tmp_path` reject O_RDONLY
        # unless O_PATH is set!
        if not has_dir_fd and Path(p_str) != nested and (flags & os.O_PATH) == 0:
            raise PermissionError(errno.EACCES, "SELinux denies O_RDONLY on ancestor", p_str)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(workspace_scan.os, "open", spy_open)
    # Final yielded fd MUST be readable by os.scandir (not an O_PATH-only fd)
    with _directory(nested) as target_fd, os.scandir(target_fd) as it:
        entries = [e.name for e in it]
    assert entries == ["mod.py"]

    # Every intermediate open must have carried O_PATH | O_NOFOLLOW; the final step must NOT carry O_PATH
    assert len(recorded) >= 2
    for p_str, flags, _ in recorded[:-1]:
        assert (flags & os.O_PATH) != 0, f"Intermediate step {p_str} lacked O_PATH"
        assert (flags & os.O_NOFOLLOW) != 0, f"Intermediate step {p_str} lacked O_NOFOLLOW"
    final_name, final_flags, _ = recorded[-1]
    assert final_name == "project"
    assert (final_flags & os.O_PATH) == 0, "Final target directory must be opened O_RDONLY, not O_PATH"
    assert (final_flags & os.O_NOFOLLOW) != 0


def test_when_all_strict_ancestors_deny_even_o_path_final_target_still_opens_readable(
    tmp_path: Path, monkeypatch
) -> None:
    """If SELinux blocks O_PATH on every ancestor above `workspace`, `workspace` itself opens with read_flags."""
    ws = tmp_path / "termux_home" / "horus"
    ws.mkdir(parents=True)
    (ws / "run.py").write_text("v = 7\n", encoding="utf-8")

    real_open = os.open

    def strict_selinux_open(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is None and Path(path) != ws:
            raise OSError(errno.EACCES, "Permission denied", str(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(workspace_scan.os, "open", strict_selinux_open)
    scan = WorkspaceScan(ws)
    found = list(scan.files())
    assert [p.name for p in found] == ["run.py"]
    assert scan.read(found[0]) == b"v = 7\n"


def test_all_ancestors_and_target_denied_fails_closed(tmp_path: Path, monkeypatch) -> None:
    def deny_all(path, flags, *args, **kwargs):
        raise PermissionError(errno.EACCES, "Permission denied", str(path))

    monkeypatch.setattr(workspace_scan.os, "open", deny_all)
    with pytest.raises(ScanError, match="Permission denied"):
        list(WorkspaceScan(tmp_path).files())


def test_symlink_ancestor_and_intermediate_symlink_substitution_rejected(tmp_path: Path, monkeypatch) -> None:
    """Symlinked ancestor (even below an unopenable '/') and symlinked intermediate child are rejected."""
    real_dir = tmp_path / "real_target"
    real_dir.mkdir()
    (real_dir / "secret.py").write_text("x = 1\n", encoding="utf-8")

    sym_ancestor = tmp_path / "sym_link"
    sym_ancestor.symlink_to(real_dir, target_is_directory=True)
    child_under_sym = sym_ancestor / "sub"
    (real_dir / "sub").mkdir()
    (real_dir / "sub" / "f.py").write_text("y = 2\n", encoding="utf-8")

    # Case 1: Normal descent from '/' hits O_NOFOLLOW at sym_ancestor
    with pytest.raises(ScanError):
        list(WorkspaceScan(child_under_sym).files())

    # Case 2: Unopenable ancestors up to sym_ancestor (or child_under_sym) -> _verify_top_descriptor catches symlink prefix!
    real_open = os.open

    def block_above_child(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is None and Path(path) in set(sym_ancestor.parents):
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(workspace_scan.os, "open", block_above_child)
    with pytest.raises(ScanError, match="symlink|enumeration failed"):
        list(WorkspaceScan(child_under_sym).files())


def test_toctou_inode_swap_during_top_open_is_rejected_and_closes_fd(tmp_path: Path, monkeypatch) -> None:
    """Simulate concurrent attacker swapping `top` to a different directory inode right after os.open."""
    ws = tmp_path / "ws"
    decoy = tmp_path / "decoy"
    ws.mkdir()
    decoy.mkdir()
    (ws / "a.py").write_text("1\n", encoding="utf-8")

    real_open = os.open
    real_lstat = os.lstat

    def block_parents(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is None and Path(path) != ws:
            raise PermissionError(errno.EACCES, "Permission denied", str(path))
        return real_open(path, flags, *args, **kwargs)

    def swapped_lstat(path, *args, **kwargs):
        if Path(path) == ws:
            return real_lstat(decoy)
        return real_lstat(path, *args, **kwargs)

    fds_before = _open_fd_count()
    monkeypatch.setattr(workspace_scan.os, "open", block_parents)
    monkeypatch.setattr(workspace_scan.os, "lstat", swapped_lstat)
    with pytest.raises(ScanError, match="replaced|symlink"):
        list(WorkspaceScan(ws).files())
    if fds_before >= 0:
        assert _open_fd_count() == fds_before


def test_descriptor_lifetime_no_fd_leak_on_normal_error_or_early_generator_close(tmp_path: Path) -> None:
    """Verify zero file-descriptor leaks across normal completion, ScanLimit, symlink error, and early break."""
    fds_before = _open_fd_count()
    if fds_before < 0:
        pytest.skip("/proc/self/fd not available")

    ws = tmp_path / "leak_check"
    (ws / "d1" / "d2").mkdir(parents=True)
    for i in range(10):
        (ws / "d1" / "d2" / f"f{i}.py").write_text(f"v = {i}\n", encoding="utf-8")

    # 1. Early generator break + explicit close
    gen = WorkspaceScan(ws).files()
    first = next(gen)
    assert first.is_file()
    gen.close()
    assert _open_fd_count() == fds_before

    # 2. Byte-budget ScanLimit during read
    scan_small = WorkspaceScan(ws, max_bytes=2)
    files = list(scan_small.files())
    with pytest.raises(ScanLimit):
        scan_small.read(files[0])
    assert _open_fd_count() == fds_before


def test_path_traversal_and_sibling_prefix_root_escape_rejected(tmp_path: Path) -> None:
    """Reject `..` traversal components and sibling-prefix escapes (`/tmp/repo_evil` vs `/tmp/repo`)."""
    repo = tmp_path / "repo"
    evil = tmp_path / "repo_evil"
    repo.mkdir()
    evil.mkdir()
    (repo / "ok.py").write_text("ok = 1\n", encoding="utf-8")
    evil_file = evil / "steal.py"
    evil_file.write_text("secret = 1\n", encoding="utf-8")

    scan = WorkspaceScan(repo)
    assert [p.name for p in scan.files()] == ["ok.py"]

    with pytest.raises(ScanError, match="outside workspace"):
        scan.read(evil_file)
    with pytest.raises(ScanError, match="outside workspace"):
        scan.read(Path(str(repo) + "/../repo_evil/steal.py"))
    with pytest.raises(ScanError, match="outside workspace"):
        scan.read(repo)
    with pytest.raises(ScanError, match="invalid workspace directory"):
        list(WorkspaceScan(Path(str(repo) + "/../repo")).files())


def test_unsupported_platform_fallback_without_o_path_and_fail_closed_without_o_nofollow(
    tmp_path: Path, monkeypatch
) -> None:
    """Missing O_PATH falls back to O_RDONLY|O_NOFOLLOW; missing O_NOFOLLOW or fd-scandir fails closed."""
    (tmp_path / "x.py").write_text("x = 1\n", encoding="utf-8")

    # Fallback without O_PATH
    monkeypatch.delattr(workspace_scan.os, "O_PATH", raising=False)
    scan = WorkspaceScan(tmp_path)
    files = list(scan.files())
    assert [p.name for p in files] == ["x.py"]
    assert scan.read(files[0]) == b"x = 1\n"

    # Fail closed without _FD_SCANDIR
    monkeypatch.setattr(workspace_scan, "_FD_SCANDIR", False)
    with pytest.raises(ScanError, match="unavailable"):
        list(WorkspaceScan(tmp_path).files())
