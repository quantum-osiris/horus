"""Commands run here: no network, no home, everything read-only except the card's files."""

from __future__ import annotations

import shlex
import subprocess
from pathlib import Path

from horus.workspace_scan import WorkspaceScan
from horus.sandbox_os import (
    SOURCE_ONLY_PYTHON_ENV, SandboxUnavailableError, _profile_read_masks, _runtime_ro_binds, probe_bwrap_sandbox,
)
from horus.security import is_forbidden_secret_name


class LockUnavailable(RuntimeError):
    """Without the lock there are no jobs: nothing runs unsandboxed."""


def lock_binary() -> str:
    probe = probe_bwrap_sandbox()
    if not probe.get("available"):
        raise LockUnavailable(f"jobs need bubblewrap: {probe.get('reason')}")
    return str(probe["bwrap_bin"])


def run_locked(command: str, work: Path, writable: tuple[str, ...], *, timeout_s: int = 300) -> tuple[int, str]:
    work = work.resolve()
    argv = [lock_binary(), "--unshare-all", "--die-with-parent", "--new-session", "--cap-drop", "ALL", "--clearenv"]
    argv += ["--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin"]
    for path in ("/lib", "/lib64", "/etc/alternatives", "/etc/ld.so.cache"):
        argv += ["--ro-bind-try", path, path]
    argv += ["--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--dir", "/home/sandbox"]
    runtime = _runtime_ro_binds(work)
    for path in runtime:
        argv += ["--ro-bind", str(path), str(path)]
    argv += ["--ro-bind", str(work), str(work)]
    from horus.configuration.enforcement import active_restrictions

    restrictions = active_restrictions()
    if restrictions.active:
        # As for the toolbox, only the explicit edit path may write.
        try:
            argv += _profile_read_masks(work, restrictions)
        except SandboxUnavailableError as exc:
            raise LockUnavailable(str(exc)) from exc
    else:
        argv += ["--tmpfs", str(work / ".git"), "--remount-ro", str(work / ".git")]
        for rel in writable:
            argv += ["--bind", str(work / rel), str(work / rel)]
        for path in WorkspaceScan(work).files(skip_dirs={".git"}):
            if is_forbidden_secret_name(path.name):
                argv += ["--ro-bind", "/dev/null", str(path)]
    bin_dirs = [str(p / "bin") for p in runtime if (p / "bin").is_dir()]
    env = {
        "PATH": ":".join([*bin_dirs, "/usr/bin"]),
        "HOME": "/home/sandbox",
        "LANG": "C.UTF-8",
        "PYTEST_ADDOPTS": "-p no:cacheprovider",
        **SOURCE_ONLY_PYTHON_ENV,
    }
    for key, value in env.items():
        argv += ["--setenv", key, value]
    argv += ["--chdir", str(work), "--", *shlex.split(command)]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, errors="replace", timeout=timeout_s)
    except subprocess.TimeoutExpired:
        return 124, f"timed out after {timeout_s}s"
    return proc.returncode, (proc.stdout + proc.stderr)[-6000:]
