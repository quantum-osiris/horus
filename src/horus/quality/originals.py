# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""How a repository looked when a request started, kept until the request ends.

A resumed request continues from files an interrupted run already changed, so its own starting
snapshot is not the original. Acceptance still has to show that a requested regression test fails
on the *original* code, so the original is recorded once, when the request first starts, and read
again when it is resumed.

In a Git repository only the commit and the files that differed from it are stored; the rest is
read back from Git. Elsewhere the files are stored when they total at most `MAX_STORED_BYTES`.
Secret-named files are never copied. Records live under `$HORUS_HOME/request_originals` (0600).
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
from collections.abc import Iterator, Mapping
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.security import is_forbidden_secret_name

MAX_STORED_BYTES = 16 * 1024 * 1024
KEEP_DAYS = 14
_SAFE_ID = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")


def _store() -> Path:
    path = get_horus_home() / "request_originals"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _record_path(request_id: str) -> Path | None:
    return _store() / f"{request_id}.json" if _SAFE_ID.match(request_id or "") else None


def _git(ws: Path, *args: str, binary: bool = False) -> subprocess.CompletedProcess[Any]:
    return subprocess.run(
        ["git", "-C", str(ws), *args], capture_output=True, text=not binary, timeout=60, check=False,
        env={**os.environ, "GIT_OPTIONAL_LOCKS": "0"},
    )


def _git_dirty_paths(ws: Path) -> list[str] | None:
    res = _git(ws, "status", "--porcelain=v1", "-z", "--untracked-files=all", "--no-renames")
    if res.returncode != 0:
        return None
    return [entry[3:] for entry in res.stdout.split("\0") if len(entry) > 3]


def _walk_files(ws: Path) -> Iterator[str]:
    from horus.quality.verifier import _SKIP_DIRS

    for root, dirs, files in os.walk(ws, topdown=True, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in _SKIP_DIRS and not (Path(root) / d).is_symlink())
        for name in sorted(files):
            path = Path(root) / name
            if not path.is_symlink():
                yield path.relative_to(ws).as_posix()


def record_request_original(workspace: str | Path, request_id: str) -> Path | None:
    """Record the workspace as it is now for `request_id`. Returns the record, or None when it
    cannot be kept (no safe id, or too much uncommitted content to store)."""
    target = _record_path(request_id)
    if target is None:
        return None
    if target.exists():
        return target  # recorded when the request first started; a resume keeps that one
    ws = Path(workspace).expanduser().resolve()
    from horus.quality.procedures import not_a_project

    if not_a_project(ws):
        return None
    _prune()
    head = _git(ws, "rev-parse", "--verify", "HEAD^{commit}")
    top = _git(ws, "rev-parse", "--show-toplevel")
    at_top = top.returncode == 0 and Path(top.stdout.strip()).resolve() == ws
    dirty = _git_dirty_paths(ws) if head.returncode == 0 and at_top else None
    if dirty is not None:
        record: dict[str, Any] = {"kind": "git", "head": head.stdout.strip(), "files": {}}
        paths = dirty
    else:
        record = {"kind": "files", "files": {}}
        paths = list(_walk_files(ws))
    total = 0
    for rel in paths:
        if is_forbidden_secret_name(rel) or Path(rel).name.startswith(".horus_"):
            continue
        path = ws / rel
        if path.is_file() and not path.is_symlink():
            st_size = path.stat().st_size
            if total + st_size > MAX_STORED_BYTES:
                return None
            data = path.read_bytes()
            total += len(data)
            if total > MAX_STORED_BYTES:
                return None
            record["files"][rel] = base64.b64encode(data).decode("ascii")
        else:
            record["files"][rel] = None  # did not exist when the request started
    record.update(workspace=str(ws), request_id=request_id, recorded_at=time.time())
    tmp = target.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(record, fh)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, target)
    return target


class OriginalFiles(Mapping[str, bytes]):
    """Read-only view of the files as they were when the request started (missing = did not exist)."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.kind = str(record.get("kind"))
        self.head = str(record.get("head") or "")
        self.workspace = Path(str(record.get("workspace") or "."))
        self.request_id = str(record.get("request_id") or "")
        self._files: dict[str, str | None] = dict(record.get("files") or {})

    def __getitem__(self, rel: str) -> bytes:
        if rel in self._files:
            stored = self._files[rel]
            if stored is None:
                raise KeyError(rel)
            return base64.b64decode(stored)
        if self.kind == "git" and not is_forbidden_secret_name(rel):
            res = _git(self.workspace, "cat-file", "blob", f"{self.head}:{rel}", binary=True)
            if res.returncode == 0:
                return bytes(res.stdout)
        raise KeyError(rel)

    def __iter__(self) -> Iterator[str]:
        names = {k for k, v in self._files.items() if v is not None}
        if self.kind == "git":
            res = _git(self.workspace, "ls-tree", "-r", "-z", "--name-only", self.head)
            gone = {k for k, v in self._files.items() if v is None}
            names |= {n for n in res.stdout.split("\0") if n and n not in gone} if res.returncode == 0 else set()
        return iter(sorted(names))

    def __len__(self) -> int:
        return sum(1 for _ in self)

    def changed_since(self, workspace: str | Path) -> list[str]:
        """Files that may differ now from when the request started (a superset; compare bytes to be sure)."""
        ws = Path(workspace).expanduser().resolve()
        names = set(self._files)
        if self.kind == "git":
            names |= set(_git_dirty_paths(ws) or [])
            moved = _git(ws, "diff", "--name-only", "-z", self.head, "HEAD")
            names |= {n for n in moved.stdout.split("\0") if n} if moved.returncode == 0 else set()
        else:
            names |= set(_walk_files(ws))
        return sorted(n for n in names if not is_forbidden_secret_name(n))


def load_request_original(request_id: str) -> OriginalFiles | None:
    path = _record_path(request_id)
    if path is None or not path.is_file():
        return None
    try:
        return OriginalFiles(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return None


def discard_request_original(*request_ids: str) -> None:
    for rid in request_ids:
        path = _record_path(rid) if rid else None
        if path is not None:
            path.unlink(missing_ok=True)


def _prune() -> None:
    cutoff = time.time() - KEEP_DAYS * 86400
    for path in _store().glob("*.json"):
        try:
            if path.stat().st_mtime < cutoff:
                path.unlink()
        except OSError:
            continue
