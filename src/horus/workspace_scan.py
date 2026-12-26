# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""One bounded, descriptor-relative traversal per repository operation.

A discovery caller may report truncation. A digest, backup, test-protection list or
candidate must fail closed instead. Never sort a directory until its size is bounded.
"""
from __future__ import annotations

import os
import selectors
import stat
import subprocess
import time
from collections.abc import Callable, Collection, Iterator
from contextlib import contextmanager
from fnmatch import fnmatchcase
from pathlib import Path

from horus.security import is_forbidden_secret_name

INCOMPLETE_TREE = "incomplete"
MAX_ENTRIES = 40_000  # all names, including skipped entries
MAX_FILES = 20_000
MAX_DIRS = 4_096
MAX_DEPTH = 64
_FD_SCANDIR = os.scandir in os.supports_fd
MAX_FILE_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
PROJECT_EXCLUDES = frozenset({
    ".git", ".hg", ".svn", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache",
    ".horus", ".cache", ".gradle", ".tox", ".nox", ".next", ".npm", ".yarn", ".mypy_cache",
    ".ruff_cache", "site-packages", ".ssh", ".gnupg", "build", "dist",
})


class ScanError(RuntimeError):
    """The operation cannot safely claim a complete file set."""


class ScanLimit(ScanError):
    """A work, memory or input limit was reached."""


def _version(info: os.stat_result) -> tuple[int, ...]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    # Reopen each component without following links. A previously validated directory
    # can have been exchanged for a symlink between enumeration and the actual read.
    if not hasattr(os, "O_NOFOLLOW") or not _FD_SCANDIR:
        raise ScanError("descriptor-relative workspace scanning unavailable")
    read_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    traverse_flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
    path = path.absolute()
    if ".." in path.parts:
        raise ScanError("invalid workspace directory")
    parts = path.parts
    fd, start = _open_top(path, read_flags)
    try:
        for idx, name in enumerate(parts[start:], start):
            child = os.open(name, read_flags if idx == len(parts) - 1 else traverse_flags, dir_fd=fd)
            os.close(fd)
            fd = child
        yield fd
    finally:
        os.close(fd)


def _open_top(path: Path, flags: int) -> tuple[int, int]:
    """Open the highest ancestor of `path` this process may open, returning (fd, next part index).

    Android denies apps `open("/")` (and other system directories), so the walk starts at the
    first ancestor that opens. Ancestors opened directly must be symlink-free (realpath check);
    every component below is still opened with O_NOFOLLOW relative to its parent.
    """
    parts = path.parts
    for i in range(1, len(parts) + 1):
        top = Path(*parts[:i])
        try:
            fd = os.open(top, flags)
        except PermissionError:
            continue
        if os.path.realpath(top) != str(top):
            os.close(fd)
            raise ScanError("workspace ancestor is a symlink")
        return fd, i
    raise ScanError("workspace enumeration failed: Permission denied")


class WorkspaceScan:
    def __init__(self, root: Path, *, max_bytes: int | None = None):
        self.root = Path(root)
        self.remaining = MAX_TOTAL_BYTES if max_bytes is None else min(MAX_TOTAL_BYTES, max_bytes)
        self.entries = 0
        self.info: dict[Path, os.stat_result] = {}
        self.directories: list[Path] = []

    def files(
        self, *, skip_dirs: Collection[str] = (), project: bool = False, recursive: bool = True,
        ignore: tuple[str, ...] = (), on_skip: Callable[[Path, str], None] | None = None,
    ) -> Iterator[Path]:
        """Ordered root files, then ordered subtrees. Never return a partial oversized folder."""
        stack = [(self.root, 0, None)]
        seen: set[tuple[int, int]] = set()
        try:
            while stack:
                folder, depth, expected = stack.pop()
                if depth > MAX_DEPTH or len(seen) >= MAX_DIRS:
                    raise ScanLimit("workspace directory/depth budget exceeded")
                with _directory(folder) as fd:
                    current = os.fstat(fd)
                    identity = (current.st_dev, current.st_ino)
                    if expected is not None and not os.path.samestat(current, expected):
                        raise ScanError("workspace directory replaced during traversal")
                    if identity in seen:
                        raise ScanError("workspace directory cycle")
                    seen.add(identity)
                    if project and depth:
                        try:
                            os.stat("pyvenv.cfg", dir_fd=fd, follow_symlinks=False)
                        except FileNotFoundError:
                            pass
                        else:
                            continue
                    self.directories.append(folder)
                    children = []
                    with os.scandir(fd) as stream:
                        for entry in stream:
                            self.entries += 1
                            if self.entries > MAX_ENTRIES:
                                raise ScanLimit("workspace entry budget exceeded")
                            children.append((entry.name, entry.stat(follow_symlinks=False)))
                    if _version(os.fstat(fd)) != _version(current):
                        raise ScanError("workspace directory changed during enumeration")

                subdirs = []
                for name, info in sorted(children):
                    path = folder / name
                    mode = info.st_mode
                    if stat.S_ISLNK(mode):
                        reason = "skipped_symlink"
                    elif any(fnmatchcase(name, pat) for pat in ignore):
                        reason = "skipped_vcs_or_cache_dir"
                    elif project and is_forbidden_secret_name(name):
                        reason = "forbidden_secret_or_credential"
                    elif stat.S_ISDIR(mode):
                        if name not in skip_dirs and not (project and name in PROJECT_EXCLUDES):
                            subdirs.append((path, depth + 1, info))
                            continue
                        reason = "skipped_vcs_or_cache_dir"
                    elif stat.S_ISREG(mode):
                        if len(self.info) >= MAX_FILES:
                            raise ScanLimit("workspace file budget exceeded")
                        self.info[path] = info
                        yield path
                        continue
                    else:
                        reason = "skipped_special_file"
                    if on_skip:
                        on_skip(path, reason)
                if recursive:
                    stack.extend(reversed(subdirs))
        except OSError as error:
            raise ScanError(f"workspace enumeration failed: {error.strerror}") from error

    def read(self, path: Path, *, limit: int | None = None) -> bytes:
        """Charge before allocation. Never open an enumerated file through a new link."""
        if not path.is_relative_to(self.root) or ".." in path.parts or path == self.root:
            raise ScanError("read outside workspace")
        cap = min(self.remaining, MAX_FILE_BYTES, limit if limit is not None else MAX_FILE_BYTES)
        expected = self.info.get(path)
        if expected and expected.st_size > cap:
            raise ScanLimit("workspace byte budget exceeded")
        try:
            with _directory(path.parent) as parent:
                fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                with os.fdopen(fd, "rb", buffering=0) as handle:
                    before = os.fstat(fd)
                    if not stat.S_ISREG(before.st_mode) or (expected and _version(before) != _version(expected)):
                        raise ScanError("workspace file replaced during traversal")
                    if before.st_size > cap:
                        raise ScanLimit("workspace byte budget exceeded")
                    self.remaining -= before.st_size
                    data = handle.read(before.st_size + 1)
                    if len(data) != before.st_size or _version(os.fstat(fd)) != _version(before):
                        raise ScanError("workspace file changed during read")
                    return data
        except OSError as error:
            raise ScanError(f"workspace read failed: {error.strerror}") from error


def copy_workspace(source: Path, destination: Path, *, ignore: tuple[str, ...]) -> None:
    """Preflight before publishing a fresh candidate. Never delete an existing workspace."""
    scan = WorkspaceScan(source)
    paths = list(scan.files(ignore=ignore))
    sizes = [metadata.st_size for metadata in scan.info.values()]
    if max(sizes, default=0) > MAX_FILE_BYTES or sum(sizes) > scan.remaining:
        raise ScanLimit("workspace copy byte budget exceeded")
    destination.mkdir(parents=True, mode=0o700)
    for folder in scan.directories[1:]:
        target = destination / folder.relative_to(source)
        with _directory(target.parent) as fd:
            os.mkdir(target.name, mode=0o700, dir_fd=fd)
    for path in paths:
        data = scan.read(path)
        target = destination / path.relative_to(source)
        with _directory(target.parent) as fd:
            mode = scan.info[path].st_mode & 0o777
            out = os.open(target.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode, dir_fd=fd)
            with os.fdopen(out, "wb") as handle:
                handle.write(data)


def git_read(
    root: Path, *args: str, binary: bool = False, timeout: float = 30,
    max_bytes: int | None = None,
) -> subprocess.CompletedProcess:
    """Bound Git output before decoding it or splitting a list of paths.

    Truncating stdout would make an incomplete snapshot look valid. Stop and reap
    the child instead. Git's stderr is unused by the callers and may include paths.
    """
    cap = MAX_FILE_BYTES if max_bytes is None else min(MAX_FILE_BYTES, max_bytes)
    names = args[0] in {"ls-tree", "ls-files", "status"} or "--name-only" in args
    separator = b"\0" if "-z" in args else b"\n"
    count = 0
    output = bytearray()
    deadline = time.monotonic() + timeout
    argv = ["git", "-C", str(root), *args]
    with subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL, env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"}) as child:
        try:
            with selectors.DefaultSelector() as selector:
                selector.register(child.stdout, selectors.EVENT_READ)
                while True:
                    left = deadline - time.monotonic()
                    if left <= 0 or not selector.select(left):
                        raise ScanLimit("git workspace scan timed out")
                    part = os.read(child.stdout.fileno(), min(65536, cap - len(output) + 1))
                    if not part:
                        break
                    if names:
                        count += part.count(separator)
                    if count > MAX_FILES or len(output) + len(part) > cap:
                        raise ScanLimit("git workspace scan exceeded file or byte budget")
                    output.extend(part)
            code = child.wait(timeout=max(0, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise ScanLimit("git workspace scan timed out") from exc
        finally:
            if child.poll() is None:
                child.kill()
    value = bytes(output) if binary else output.decode("utf-8")
    return subprocess.CompletedProcess(argv, code, value, b"" if binary else "")
