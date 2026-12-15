# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Minimal-mount OS-enforced sandbox using bubblewrap (`bwrap`) when available.

Never masks unsandboxed fallback as OS-isolated: callers receive explicit
``sandbox_mode`` metadata (``bwrap_isolated`` vs ``unsandboxed_host_fallback``)
and may fail closed with ``require_os_sandbox=True``.
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path
from typing import Any


class SandboxUnavailableError(RuntimeError):
    """Raised when strict OS sandbox isolation is required but unavailable."""


_BWRAP_PROBE_CACHE: dict[str, Any] | None = None


def probe_bwrap_sandbox(*, force: bool = False) -> dict[str, Any]:
    """Probe whether `bwrap --unshare-net --unshare-pid --die-with-parent` works."""
    global _BWRAP_PROBE_CACHE
    if _BWRAP_PROBE_CACHE is not None and not force:
        return dict(_BWRAP_PROBE_CACHE)

    bwrap_bin = shutil.which("bwrap")
    if not bwrap_bin:
        res = {"available": False, "bwrap_bin": None, "reason": "bwrap binary not found"}
        _BWRAP_PROBE_CACHE = res
        return dict(res)

    cmd = [
        bwrap_bin,
        "--unshare-net",
        "--unshare-pid",
        "--die-with-parent",
        "--ro-bind",
        "/usr",
        "/usr",
        "--ro-bind-try",
        "/lib",
        "/lib",
        "--ro-bind-try",
        "/lib64",
        "/lib64",
        "--symlink",
        "usr/bin",
        "/bin",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
        "--tmpfs",
        "/tmp",
        "/bin/sh",
        "-c",
        "echo ok",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
        ok = proc.returncode == 0 and "ok" in (proc.stdout or "")
        reason = "bwrap net+pid namespace isolation verified" if ok else (
            (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()
        )
        res = {"available": ok, "bwrap_bin": bwrap_bin, "reason": reason}
    except (OSError, subprocess.TimeoutExpired) as exc:
        res = {"available": False, "bwrap_bin": bwrap_bin, "reason": str(exc)}

    _BWRAP_PROBE_CACHE = res
    return dict(res)


def _runtime_ro_binds(workspace: Path, extra_ro_binds: list[Path] | None = None) -> list[Path]:
    """Return read-only runtime directories required for Python/tooling inside bwrap."""
    candidates: list[Path] = []
    for raw_prefix in (sys.prefix, sys.base_prefix):
        if raw_prefix:
            p = Path(raw_prefix).resolve()
            if p != Path("/usr") and p != Path("/") and not p.is_relative_to(Path("/usr")):
                candidates.append(p)
    exe_parent = Path(sys.executable).resolve().parent.parent
    if exe_parent != Path("/usr") and exe_parent != Path("/") and not exe_parent.is_relative_to(Path("/usr")):
        candidates.append(exe_parent)
    for item in extra_ro_binds or []:
        p = Path(item).expanduser().resolve()
        if p.exists() and not p.is_relative_to(workspace):
            candidates.append(p)

    deduped: list[Path] = []
    seen: set[Path] = set()
    for p in candidates:
        if p.exists() and p not in seen and p != workspace:
            seen.add(p)
            deduped.append(p)
    return deduped


def _build_bwrap_argv(
    target_argv: list[str],
    workspace: Path,
    *,
    bwrap_bin: str,
    allow_network: bool,
    extra_ro_binds: list[Path] | None,
) -> list[str]:
    ws = str(workspace.resolve())
    cmd: list[str] = [
        bwrap_bin,
        "--unshare-pid",
        "--die-with-parent",
        "--new-session",
    ]
    if not allow_network:
        cmd.append("--unshare-net")
    cmd.extend(
        [
            "--ro-bind",
            "/usr",
            "/usr",
            "--ro-bind-try",
            "/lib",
            "/lib",
            "--ro-bind-try",
            "/lib64",
            "/lib64",
            "--ro-bind-try",
            "/etc/alternatives",
            "/etc/alternatives",
            "--ro-bind-try",
            "/etc/ld.so.cache",
            "/etc/ld.so.cache",
            "--ro-bind-try",
            "/etc/ssl",
            "/etc/ssl",
            "--symlink",
            "usr/bin",
            "/bin",
            "--proc",
            "/proc",
            "--dev",
            "/dev",
            "--tmpfs",
            "/tmp",
            "--dir",
            "/home/sandbox",
            "--setenv",
            "HOME",
            "/home/sandbox",
            "--setenv",
            "TMPDIR",
            "/tmp",
        ]
    )
    for ro_path in _runtime_ro_binds(workspace, extra_ro_binds):
        cmd.extend(["--ro-bind", str(ro_path), str(ro_path)])
    cmd.extend(["--bind", ws, ws, "--chdir", ws, "--"])
    cmd.extend(target_argv)
    return cmd


def run_in_os_sandbox(
    argv_or_cmd: list[str] | str,
    workspace: Path,
    *,
    shell: bool = False,
    timeout_s: int = 120,
    env: dict[str, str] | None = None,
    allow_network: bool = False,
    extra_ro_binds: list[Path] | None = None,
    require_os_sandbox: bool = False,
) -> tuple[int, str, str, dict[str, Any]]:
    """Run a command inside a minimal `bwrap` sandbox when supported; report honest metadata."""
    ws = Path(workspace).resolve()
    probe = probe_bwrap_sandbox()
    use_bwrap = bool(probe.get("available"))
    if require_os_sandbox and not use_bwrap:
        raise SandboxUnavailableError(
            f"OS sandbox required but unavailable: {probe.get('reason')}"
        )

    exec_env = dict(env if env is not None else os.environ)
    exec_env.setdefault("PYTHONDONTWRITEBYTECODE", "1")
    exec_env.setdefault("PYTHONNOUSERSITE", "1")

    if use_bwrap:
        if isinstance(argv_or_cmd, str):
            inner_argv = ["/bin/sh", "-c", argv_or_cmd]
        else:
            inner_argv = [str(x) for x in argv_or_cmd]
        run_argv = _build_bwrap_argv(
            inner_argv,
            ws,
            bwrap_bin=str(probe["bwrap_bin"]),
            allow_network=allow_network,
            extra_ro_binds=extra_ro_binds,
        )
        run_shell = False
        sandbox_mode = "bwrap_isolated"
    else:
        if isinstance(argv_or_cmd, str) and not shell:
            raise ValueError("String command requires shell=True when bwrap is unavailable")
        run_argv = argv_or_cmd if shell else [str(x) for x in argv_or_cmd]  # type: ignore[assignment]
        run_shell = shell
        sandbox_mode = "unsandboxed_host_fallback"

    proc = subprocess.Popen(
        run_argv,
        shell=run_shell,
        cwd=str(ws),
        env=exec_env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    timed_out = False
    signal_num: int | None = None
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        stdout, stderr = proc.communicate()
    rc = proc.returncode if proc.returncode is not None else -1
    if rc < 0:
        signal_num = -rc
    meta = {
        "sandbox_mode": sandbox_mode,
        "bwrap_available": use_bwrap,
        "bwrap_reason": probe.get("reason"),
        "network_isolated": bool(use_bwrap and not allow_network),
        "pid_isolated": bool(use_bwrap),
        "timed_out": timed_out,
        "signal_num": signal_num,
    }
    return rc, (stdout or ""), (stderr or ""), meta
