# SPDX-License-Identifier: Apache-2.0
"""Controlled activation with backup and rollback (deployment Phases 2/4 tools).

These are *library* primitives for the operator-gated activation phases.
Nothing in the configuration package calls them automatically: activation is
an explicit, operator-authorized step (HORUS-CONFIG-001 §7: "No activation
is authorized by this plan").

Rollback contract: ``backup_active_config`` copies the current active file
and records its digest; ``restore_backup`` puts the recorded bytes back and
verifies the digest. A verification failure raises — rollback never
silently produces a different configuration.
"""

from __future__ import annotations

import hashlib
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any


class ActivationError(RuntimeError):
    pass


@dataclass(frozen=True)
class ConfigBackup:
    path: Path
    digest: str


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    h.update(path.read_bytes())
    return h.hexdigest()


def backup_active_config(active_path: str | Path) -> ConfigBackup:
    """Copy the current active configuration and record its digest."""
    src = Path(active_path)
    if not src.is_file():
        raise ActivationError(f"no active configuration to back up at {src}")
    backup_path = src.with_name(src.name + ".backup")
    shutil.copyfile(src, backup_path)
    return ConfigBackup(path=backup_path, digest=_sha256_file(backup_path))


def activate_config(
    normalized: dict[str, Any],
    active_path: str | Path,
    *,
    backup: ConfigBackup | None = None,
) -> dict[str, Any]:
    """Atomically write a validated, normalized configuration.

    The write is atomic (temp file + rename) so an interrupted activation
    never leaves a half-written active profile. When a ``backup`` is
    supplied it must match the *current* active file; otherwise the
    caller lost track of the state and activation refuses to proceed.
    """
    dst = Path(active_path)
    if backup is not None:
        if not dst.is_file():
            raise ActivationError(
                "active configuration disappeared since backup; refusing to activate"
            )
        if _sha256_file(dst) != backup.digest:
            raise ActivationError(
                "active configuration changed since backup; refusing to activate over it"
            )
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")
    payload = json.dumps(normalized, indent=2, sort_keys=False) + "\n"
    tmp.write_text(payload, encoding="utf-8")
    tmp.replace(dst)
    return {"active_path": str(dst), "digest": _sha256_file(dst)}


def restore_backup(backup: ConfigBackup, active_path: str | Path) -> dict[str, Any]:
    """Restore the backed-up configuration and verify its digest."""
    dst = Path(active_path)
    if not backup.path.is_file():
        raise ActivationError(f"backup file missing: {backup.path}")
    if _sha256_file(backup.path) != backup.digest:
        raise ActivationError("backup digest mismatch; refusing to restore altered bytes")
    shutil.copyfile(backup.path, dst)
    restored = _sha256_file(dst)
    if restored != backup.digest:
        raise ActivationError("restore verification failed: restored file digest differs")
    return {"active_path": str(dst), "digest": restored}
