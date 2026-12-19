# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""One job at a time per repository, across every HORUS process on this machine."""

from __future__ import annotations

import hashlib
import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from horus.config import get_horus_home

try:
    import fcntl
except ImportError:  # no advisory locks on native Windows, where HORUS runs under WSL
    fcntl = None  # type: ignore[assignment]


def _lock_path(repo: str | Path) -> Path:
    name = hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:24]
    return get_horus_home() / "locks" / f"{name}.lock"


def repo_work_held(repo: str | Path) -> bool:
    """True when some process holds `repo`'s work lock right now.

    Reads /proc/locks instead of trying the lock, because a probe that took the lock, even for a
    moment, could make a job starting at that instant report the repository as busy.
    """
    if fcntl is None:
        return False
    try:
        st = os.stat(_lock_path(repo))
        table = Path("/proc/locks").read_text(encoding="ascii", errors="replace")
    except OSError:
        return False
    key = f"{os.major(st.st_dev):02x}:{os.minor(st.st_dev):02x}:{st.st_ino}"
    return any(key in line.split() and "->" not in line for line in table.splitlines())


@contextmanager
def repo_work_lock(repo: str | Path) -> Iterator[bool]:
    """Yield True when this process may change `repo`, False when other HORUS work holds it.

    The system releases the lock when its process ends, so a killed job never leaves it behind.
    """
    if fcntl is None:
        yield True
        return
    path = _lock_path(repo)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)
