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


@contextmanager
def repo_work_lock(repo: str | Path) -> Iterator[bool]:
    """Yield True when this process may change `repo`, False when other HORUS work holds it.

    The system releases the lock when its process ends, so a killed job never leaves it behind.
    """
    if fcntl is None:
        yield True
        return
    locks = get_horus_home() / "locks"
    locks.mkdir(mode=0o700, parents=True, exist_ok=True)
    name = hashlib.sha256(str(Path(repo).resolve()).encode()).hexdigest()[:24]
    fd = os.open(locks / f"{name}.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True
    finally:
        os.close(fd)
