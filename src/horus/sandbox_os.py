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
import threading
import time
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


def _profile_read_masks(workspace: Path, restrictions: Any) -> list[str]:
    """Hide protected bytes even from indirect reads by an allowed script.

    Scan metadata only. Apply masks last, including every hard link to each
    protected file. Symlinks to a masked file reach the same empty mount.
    """
    from horus.security import is_forbidden_secret_name
    from horus.workspace_scan import ScanError, WorkspaceScan

    if refusal := restrictions.refusal(tool="read_file"):
        raise SandboxUnavailableError(refusal)
    mounts: list[str] = []
    hidden: set[tuple[int, int]] = set()
    scan = WorkspaceScan(workspace)

    def protected(path: Path) -> bool:
        rel = path.relative_to(workspace)
        return (any(is_forbidden_secret_name(p) or p == ".git" for p in rel.parts)
                or bool(restrictions.refusal(tool="read_file", path=rel.as_posix())))

    def check_skipped(path: Path, reason: str) -> None:
        if reason == "skipped_vcs_or_cache_dir" and path.name == ".git":
            # History can contain older versions of protected files.
            mounts.extend(["--tmpfs", str(path), "--remount-ro", str(path)])
        elif protected(path):
            raise ScanError("cannot safely mask a protected link or special file")

    try:
        for path in scan.files(skip_dirs={".git"}, on_skip=check_skipped):
            if protected(path):
                info = scan.info[path]
                hidden.add((info.st_dev, info.st_ino))
    except ScanError as exc:
        raise SandboxUnavailableError(f"restrictions profile workspace scan failed: {exc}") from exc
    for path, info in scan.info.items():
        if (info.st_dev, info.st_ino) in hidden:
            mounts.extend(["--ro-bind", "/dev/null", str(path)])
    return mounts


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
    profile_masks: Sequence[str] = (),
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
    cmd.extend(profile_masks)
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


DEFAULT_MAX_OUTPUT_BYTES = 4 * 1024 * 1024


def _kill_process_group(proc: subprocess.Popen[bytes]) -> bool:
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
        return True
    except ProcessLookupError:
        return False


_ACTIVE: set[subprocess.Popen[bytes]] = set()
_ACTIVE_LOCK = threading.Lock()


def stop_active_processes() -> int:
    """Kill every bounded command this process is waiting on (the operator pressed stop)."""
    with _ACTIVE_LOCK:
        running = [p for p in _ACTIVE if p.poll() is None]
    return sum(_kill_process_group(p) for p in running)


def run_process_bounded(
    argv_or_cmd: list[str] | str,
    workspace: Path,
    *,
    shell: bool = False,
    timeout_s: float = 120,
    env: dict[str, str] | None = None,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
) -> tuple[int, str, str, dict[str, Any]]:
    """Run with bounded retained output, deadline, and process-group cleanup."""
    if max_output_bytes <= 0:
        raise ValueError("max_output_bytes must be positive")
    if timeout_s < 0:
        raise ValueError("timeout_s must be non-negative")
    proc = subprocess.Popen(
        argv_or_cmd,
        shell=shell,
        cwd=str(workspace),
        env=dict(env if env is not None else os.environ),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=(os.name == "posix"),
    )
    with _ACTIVE_LOCK:
        _ACTIVE.add(proc)
    try:
        return _supervise(proc, timeout_s=timeout_s, max_output_bytes=max_output_bytes)
    finally:
        with _ACTIVE_LOCK:
            _ACTIVE.discard(proc)


def _supervise(
    proc: subprocess.Popen[bytes], *, timeout_s: float, max_output_bytes: int
) -> tuple[int, str, str, dict[str, Any]]:
    stdout_data = bytearray()
    stderr_data = bytearray()
    lock = threading.Lock()
    output_overflow = threading.Event()
    observed_bytes = 0

    def drain(stream: Any, target: bytearray, owner: subprocess.Popen[bytes]) -> None:
        nonlocal observed_bytes
        # The owner reference keeps Popen alive until this thread releases it.
        _owner = owner
        try:
            while True:
                chunk = stream.read1(65_536)
                if not chunk:
                    break
                with lock:
                    observed_bytes += len(chunk)
                    remaining = max_output_bytes - len(stdout_data) - len(stderr_data)
                    if remaining > 0:
                        target.extend(chunk[:remaining])
                    if len(chunk) > max(0, remaining):
                        output_overflow.set()
        except (OSError, ValueError):
            pass
        finally:
            try:
                stream.close()
            except OSError:
                pass

    threads = [
        threading.Thread(target=drain, args=(proc.stdout, stdout_data, proc), daemon=True),
        threading.Thread(target=drain, args=(proc.stderr, stderr_data, proc), daemon=True),
    ]
    for thread in threads:
        thread.start()
    deadline = time.monotonic() + timeout_s
    cleanup_deadline: float | None = None
    timed_out = False
    kill_initiated = False
    group_kill_observed = False
    pipe_cleanup_incomplete = False
    process_cleanup_incomplete = False
    while True:
        leader_done = proc.poll() is not None
        drains_done = all(not thread.is_alive() for thread in threads)
        if leader_done and drains_done:
            break
        now = time.monotonic()
        if not kill_initiated and output_overflow.is_set():
            kill_initiated = True
            group_kill_observed = _kill_process_group(proc) or group_kill_observed
            cleanup_deadline = now + 2.0
        elif not kill_initiated and now >= deadline:
            timed_out = True
            kill_initiated = True
            group_kill_observed = _kill_process_group(proc) or group_kill_observed
            cleanup_deadline = now + 2.0
        elif kill_initiated and cleanup_deadline is not None and now >= cleanup_deadline:
            pipe_cleanup_incomplete = True
            break
        if proc.poll() is None:
            try:
                proc.wait(timeout=0.05)
                continue
            except subprocess.TimeoutExpired:
                pass
        else:
            # The leader exited but a descendant still holds a pipe.  Keep the
            # deadline active instead of declaring completion and leaking it.
            time.sleep(0.01)
    if proc.poll() is None:
        group_kill_observed = _kill_process_group(proc) or group_kill_observed
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            process_cleanup_incomplete = True
    if any(thread.is_alive() for thread in threads):
        # Streams are owned and closed only by their drain threads.  Closing
        # them here could close a reused descriptor after a racing close.
        pipe_cleanup_incomplete = True
    rc = proc.returncode if proc.returncode is not None else -1
    truncated = output_overflow.is_set()
    with lock:
        stdout_bytes = bytes(stdout_data)
        stderr_bytes = bytes(stderr_data)
        observed_snapshot = observed_bytes
        retained_snapshot = len(stdout_data) + len(stderr_data)
    if truncated:
        stderr_bytes += (
            f"\n[process output exceeded {max_output_bytes} bytes; "
            "retained output is truncated; output cap reached]\n"
        ).encode("utf-8")
    meta = {
        "timed_out": timed_out,
        "signal_num": -rc if rc < 0 and proc.returncode is not None else None,
        "output_truncated": truncated,
        "output_limit_bytes": max_output_bytes,
        "observed_output_bytes": observed_snapshot,
        "retained_output_bytes": retained_snapshot,
        "process_group_killed": group_kill_observed,
        "pipe_cleanup_incomplete": pipe_cleanup_incomplete,
        "process_cleanup_incomplete": process_cleanup_incomplete,
    }
    return (
        rc,
        stdout_bytes.decode("utf-8", errors="replace"),
        stderr_bytes.decode("utf-8", errors="replace"),
        meta,
    )


def run_in_os_sandbox(
    argv_or_cmd: list[str] | str,
    workspace: Path,
    *,
    shell: bool = False,
    timeout_s: float = 120,
    env: dict[str, str] | None = None,
    max_output_bytes: int = DEFAULT_MAX_OUTPUT_BYTES,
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

    from horus.configuration.enforcement import active_restrictions

    restrictions = active_restrictions()
    if restrictions.active:
        workspace_read_only = True
        allow_network = False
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
            profile_masks=_profile_read_masks(ws, restrictions) if restrictions.active else (),
        )
        run_shell = False
        sandbox_mode = "bwrap_isolated"
    else:
        run_argv = argv_or_cmd if shell else [str(x) for x in argv_or_cmd]  # type: ignore[assignment]
        run_shell = shell
        sandbox_mode = "unsandboxed_host_fallback"

    rc, stdout, stderr, process_meta = run_process_bounded(
        run_argv,
        ws,
        shell=run_shell,
        timeout_s=timeout_s,
        env=exec_env,
        max_output_bytes=max_output_bytes,
    )
    meta = {
        "sandbox_mode": sandbox_mode,
        "bwrap_available": use_bwrap,
        "bwrap_reason": probe.get("reason"),
        "network_isolated": bool(use_bwrap and not allow_network),
        "pid_isolated": bool(use_bwrap),
        "ipc_isolated": bool(use_bwrap and probe.get("supports_unshare_ipc")),
        "cap_dropped": bool(use_bwrap and probe.get("supports_cap_drop_all")),
        "ro_subpaths_count": len(list(ro_subpaths or ())),
        **process_meta,
    }
    return rc, stdout, stderr, meta
