# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Minimal-mount OS-enforced sandbox using bubblewrap (`bwrap`) when available.

Incorporates Linux bubblewrap mount-ordering, capability-drop, and WSL2
host-surface guards modeled on ``openai/codex`` (commit ``e9beb27cb011``,
``Apache-2.0``), ``codex-rs/linux-sandbox/src/{bwrap.rs,wslg.rs}``.

Never masks unsandboxed fallback as OS-isolated: callers receive explicit
``sandbox_mode`` metadata (``bwrap_isolated`` vs ``unsandboxed_host_fallback``)
and may fail closed with ``require_os_sandbox=True``.
"""

from __future__ import annotations

import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
from typing import Any, Sequence


class SandboxUnavailableError(RuntimeError):
    """Raised when strict OS sandbox isolation is required but unavailable."""


_BWRAP_PROBE_CACHE: dict[str, Any] | None = None
_WSL_ESCAPE_PREFIXES: tuple[Path, ...] = (Path("/run/WSL"), Path("/mnt/wslg/distro"))


def _is_wsl_escape_path(path: Path) -> bool:
    for raw in (path, path.resolve() if path.exists() else path):
        for prefix in _WSL_ESCAPE_PREFIXES:
            if raw == prefix or raw.is_relative_to(prefix):
                return True
    return False


def _probe_bwrap_flag(bwrap_bin: str, extra_flags: list[str]) -> bool:
    cmd = [
        bwrap_bin,
        "--unshare-net",
        "--unshare-pid",
        "--die-with-parent",
        *extra_flags,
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
        return proc.returncode == 0 and "ok" in (proc.stdout or "")
    except (OSError, subprocess.TimeoutExpired):
        return False


def probe_bwrap_sandbox(*, force: bool = False) -> dict[str, Any]:
    """Probe whether `bwrap --unshare-net --unshare-pid --die-with-parent` and hardening flags work."""
    global _BWRAP_PROBE_CACHE
    if _BWRAP_PROBE_CACHE is not None and not force:
        return dict(_BWRAP_PROBE_CACHE)

    bwrap_bin = shutil.which("bwrap")
    if not bwrap_bin:
        res = {
            "available": False,
            "bwrap_bin": None,
            "reason": "bwrap binary not found",
            "supports_unshare_ipc": False,
            "supports_cap_drop_all": False,
        }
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
    supports_ipc = False
    supports_cap_drop = False
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=5, check=False)
        ok = proc.returncode == 0 and "ok" in (proc.stdout or "")
        reason = "bwrap net+pid namespace isolation verified" if ok else (
            (proc.stderr or proc.stdout or f"exit={proc.returncode}").strip()
        )
        if ok:
            supports_ipc = _probe_bwrap_flag(bwrap_bin, ["--unshare-ipc"])
            supports_cap_drop = _probe_bwrap_flag(bwrap_bin, ["--cap-drop", "ALL"])
        res = {
            "available": ok,
            "bwrap_bin": bwrap_bin,
            "reason": reason,
            "supports_unshare_ipc": supports_ipc,
            "supports_cap_drop_all": supports_cap_drop,
        }
    except (OSError, subprocess.TimeoutExpired) as exc:
        res = {
            "available": False,
            "bwrap_bin": bwrap_bin,
            "reason": str(exc),
            "supports_unshare_ipc": False,
            "supports_cap_drop_all": False,
        }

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
        if p.exists() and not p.is_relative_to(workspace) and not _is_wsl_escape_path(p):
            candidates.append(p)

    deduped: list[Path] = []
    seen: set[Path] = set()
    for p in candidates:
        if p.exists() and p not in seen and p != workspace and not _is_wsl_escape_path(p):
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
    ro_subpaths: Sequence[Path] | None = None,
    supports_unshare_ipc: bool = False,
    supports_cap_drop_all: bool = False,
    workspace_read_only: bool = False,
) -> list[str]:
    ws_resolved = workspace.resolve()
    ws = str(ws_resolved)
    cmd: list[str] = [
        bwrap_bin,
        "--unshare-pid",
        "--die-with-parent",
        "--new-session",
    ]
    if supports_unshare_ipc:
        cmd.append("--unshare-ipc")
    if supports_cap_drop_all:
        cmd.extend(["--cap-drop", "ALL"])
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
    for ro_path in _runtime_ro_binds(ws_resolved, extra_ro_binds):
        cmd.extend(["--ro-bind", str(ro_path), str(ro_path)])
    # A read-only request mounts the whole workspace read-only: what runs cannot change a file.
    cmd.extend(["--ro-bind" if workspace_read_only else "--bind", ws, ws])
    # Codex-style ordered mount layering: re-apply --ro-bind for protected
    # subpaths *after* --bind <ws> <ws> so protected files win inside the writable root.
    seen_subpaths: set[Path] = set()
    for raw_sub in ro_subpaths or ():
        sub = Path(raw_sub)
        if not sub.is_absolute():
            sub = ws_resolved / sub
        sub_resolved = sub.resolve()
        if (
            sub_resolved in seen_subpaths
            or not sub_resolved.exists()
            or sub_resolved == ws_resolved
            or not sub_resolved.is_relative_to(ws_resolved)
            or _is_wsl_escape_path(sub_resolved)
        ):
            continue
        seen_subpaths.add(sub_resolved)
        cmd.extend(["--ro-bind", str(sub_resolved), str(sub_resolved)])
    cmd.extend(["--chdir", ws, "--"])
    cmd.extend(target_argv)
    return cmd


# Python trusts a cached .pyc when the source has the same size and the same modification second.
# An edit can meet both, and the tests would then judge code that is no longer on disk. So write no
# cache, and look for existing ones under /dev/null, where none can exist.
SOURCE_ONLY_PYTHON_ENV = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONPYCACHEPREFIX": os.devnull}


def host_test_env() -> dict[str, str]:
    """Environment for running tests without the OS sandbox."""
    return {**os.environ, **SOURCE_ONLY_PYTHON_ENV}


def run_in_os_sandbox(
    argv_or_cmd: list[str] | str,
    workspace: Path,
    *,
    shell: bool = False,
    timeout_s: int = 120,
    env: dict[str, str] | None = None,
    allow_network: bool = False,
    extra_ro_binds: list[Path] | None = None,
    ro_subpaths: Sequence[Path] | None = None,
    require_os_sandbox: bool = False,
    workspace_read_only: bool = False,
) -> tuple[int, str, str, dict[str, Any]]:
    """Run a command inside a minimal `bwrap` sandbox when supported; report honest metadata.

    `workspace_read_only` mounts the workspace read-only. Only the sandbox can promise that, so it
    implies `require_os_sandbox`: there is no host fallback."""
    if isinstance(argv_or_cmd, str) and not shell:
        raise ValueError("String command requires shell=True")
    ws = Path(workspace).resolve()
    if _is_wsl_escape_path(ws):
        raise ValueError(f"Unsupported WSL host-alias workspace path: {ws}")

    probe = probe_bwrap_sandbox()
    use_bwrap = bool(probe.get("available"))
    if (require_os_sandbox or workspace_read_only) and not use_bwrap:
        raise SandboxUnavailableError(
            f"OS sandbox required but unavailable: {probe.get('reason')}"
        )

    exec_env = dict(env if env is not None else os.environ)
    exec_env.update(SOURCE_ONLY_PYTHON_ENV)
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
            ro_subpaths=ro_subpaths,
            supports_unshare_ipc=bool(probe.get("supports_unshare_ipc")),
            supports_cap_drop_all=bool(probe.get("supports_cap_drop_all")),
            workspace_read_only=workspace_read_only,
        )
        run_shell = False
        sandbox_mode = "bwrap_isolated"
    else:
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
        "ipc_isolated": bool(use_bwrap and probe.get("supports_unshare_ipc")),
        "cap_dropped": bool(use_bwrap and probe.get("supports_cap_drop_all")),
        "ro_subpaths_count": len(list(ro_subpaths or ())),
        "timed_out": timed_out,
        "signal_num": signal_num,
    }
    return rc, (stdout or ""), (stderr or ""), meta
