# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Secret-free, TTL-cached discovery of hardware, Ollama models, toolchains, browsers, and repos."""

from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.inference.base import ProviderUnavailableError
from horus.inference.ollama import OllamaInferenceProvider, verify_local_ollama_process
from horus.self_state.snapshot import resolve_repo_root


def _read_meminfo_mb() -> tuple[int | None, int | None]:
    meminfo = Path("/proc/meminfo")
    if not meminfo.is_file():
        return None, None
    total_kb = None
    avail_kb = None
    try:
        for line in meminfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("MemTotal:"):
                total_kb = int(line.split()[1])
            elif line.startswith("MemAvailable:"):
                avail_kb = int(line.split()[1])
    except (OSError, ValueError, IndexError):
        return None, None
    return (
        (total_kb // 1024 if total_kb is not None else None),
        (avail_kb // 1024 if avail_kb is not None else None),
    )


def _probe_gpu() -> list[dict[str, Any]]:
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        return []
    try:
        proc = subprocess.run(
            [
                nvsmi,
                "--query-gpu=name,memory.total,memory.used,memory.free",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    gpus: list[dict[str, Any]] = []
    for line in proc.stdout.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 4:
            continue
        try:
            gpus.append(
                {
                    "name": parts[0],
                    "vram_total_mib": int(parts[1]),
                    "vram_used_mib": int(parts[2]),
                    "vram_free_mib": int(parts[3]),
                }
            )
        except ValueError:
            gpus.append({"name": parts[0]})
    return gpus


def _probe_hardware(root: Path) -> dict[str, Any]:
    proc_ver = ""
    pv_path = Path("/proc/version")
    if pv_path.is_file():
        try:
            proc_ver = pv_path.read_text(encoding="utf-8", errors="replace").lower()
        except OSError:
            proc_ver = ""
    ram_total, ram_avail = _read_meminfo_mb()
    try:
        disk = shutil.disk_usage(root)
        disk_total_gb = round(disk.total / (1024**3), 2)
        disk_free_gb = round(disk.free / (1024**3), 2)
    except OSError:
        disk_total_gb, disk_free_gb = None, None
    return {
        "system": platform.system(),
        "machine": platform.machine(),
        "is_wsl2": "microsoft" in proc_ver or "wsl" in proc_ver,
        "cpu_count": os.cpu_count(),
        "ram_total_mib": ram_total,
        "ram_available_mib": ram_avail,
        "disk_total_gib": disk_total_gb,
        "disk_free_gib": disk_free_gb,
        "gpus": _probe_gpu(),
    }


def _probe_tool_version(exe: str, args: list[str]) -> dict[str, Any]:
    found = shutil.which(exe)
    if not found:
        return {"available": False, "path": None, "version": None}
    version = None
    try:
        proc = subprocess.run([found, *args], capture_output=True, text=True, timeout=5, check=False)
        if proc.returncode == 0:
            raw = (proc.stdout or proc.stderr or "").strip()
            version = raw.splitlines()[0] if raw else None
    except (OSError, subprocess.TimeoutExpired):
        pass
    return {"available": True, "path": found, "version": version}


def _probe_toolchains() -> dict[str, Any]:
    return {
        "python3": {
            "available": True,
            "path": sys.executable,
            "version": platform.python_version(),
        },
        "git": _probe_tool_version("git", ["--version"]),
        "gh": _probe_tool_version("gh", ["--version"]),
        "bwrap": _probe_tool_version("bwrap", ["--version"]),
        "node": _probe_tool_version("node", ["--version"]),
        "npm": _probe_tool_version("npm", ["--version"]),
        "pnpm": _probe_tool_version("pnpm", ["--version"]),
        "bun": _probe_tool_version("bun", ["--version"]),
        "uv": _probe_tool_version("uv", ["--version"]),
        "cargo": _probe_tool_version("cargo", ["--version"]),
        "rustc": _probe_tool_version("rustc", ["--version"]),
        "go": _probe_tool_version("go", ["version"]),
        "powershell.exe": {
            "available": bool(shutil.which("powershell.exe")),
            "path": shutil.which("powershell.exe"),
            "version": None,
        },
    }


def _probe_browsers() -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    seen_paths: set[str] = set()

    def _add(kind: str, path_str: str) -> None:
        if path_str in seen_paths:
            return
        seen_paths.add(path_str)
        found.append({"kind": kind, "path": path_str})

    pw_cache = Path.home() / ".cache" / "ms-playwright"
    if pw_cache.is_dir():
        for exe in sorted(pw_cache.glob("chromium-*/chrome-linux*/chrome")):
            if exe.is_file():
                _add("playwright_chromium", str(exe))

    for exe_name in ("chromium", "chromium-browser", "google-chrome"):
        w = shutil.which(exe_name)
        if w:
            _add(exe_name, w)

    win_candidates = (
        ("windows_chrome", "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"),
        ("windows_edge", "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
    )
    for kind, wpath in win_candidates:
        if Path(wpath).is_file():
            _add(kind, wpath)

    return found


def _probe_inference() -> dict[str, Any]:
    prov = OllamaInferenceProvider(timeout_s=3.0)
    proc_ver = verify_local_ollama_process(prov.base_url)
    reachable = False
    version = None
    models: list[dict[str, Any]] = []
    resident: list[str] = []
    try:
        version, _ = prov.probe_version()
        if version is not None:
            reachable = True
            tags_map, _ = prov.probe_tags_detailed()
            resident = prov.probe_ps()
            for name, meta in sorted(tags_map.items()):
                details = meta.get("details") or {}
                models.append(
                    {
                        "name": name,
                        "digest": meta.get("digest"),
                        "size": meta.get("size"),
                        "family": details.get("family"),
                        "parameter_size": details.get("parameter_size"),
                        "quantization_level": details.get("quantization_level"),
                        "capabilities": list(meta.get("capabilities") or []),
                    }
                )
    except ProviderUnavailableError:
        pass
    return {
        "ollama": {
            "base_url": prov.base_url,
            "reachable": reachable,
            "version": version,
            "process_verification": proc_ver,
            "installed_models": models,
            "resident_models": resident,
        },
        "node_alpha": {
            "connected": False,
            "status": "disconnected_or_unprobed",
        },
    }


def _probe_repositories(root: Path, *, max_repos: int = 25) -> list[dict[str, Any]]:
    parent = root.parent
    if not parent.is_dir():
        return []
    repos: list[dict[str, Any]] = []
    for child in sorted(parent.iterdir()):
        if not child.is_dir() or not (child / ".git").exists():
            continue
        rc_b = subprocess.run(
            ["git", "-C", str(child), "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        rc_h = subprocess.run(
            ["git", "-C", str(child), "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=False,
        )
        rc_s = subprocess.run(
            ["git", "-C", str(child), "status", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
        )
        dirty = sum(1 for ln in (rc_s.stdout or "").splitlines() if ln.strip())
        repos.append(
            {
                "name": child.name,
                "path": str(child),
                "branch": rc_b.stdout.strip() if rc_b.returncode == 0 else None,
                "head_short": rc_h.stdout.strip() if rc_h.returncode == 0 else None,
                "dirty_count": dirty,
            }
        )
        if len(repos) >= max_repos:
            break
    return repos


def discover_resources(
    *,
    refresh: bool = False,
    cache_ttl_s: int = 300,
    workspace_root: Path | None = None,
) -> dict[str, Any]:
    """Discover local hardware, inference runtime, toolchains, browsers, and sibling repos."""
    root = resolve_repo_root(workspace_root)
    cache_path = get_horus_home() / "cache" / "resources.json"
    if not refresh and cache_ttl_s > 0 and cache_path.is_file():
        try:
            age_s = time.time() - cache_path.stat().st_mtime
            if age_s <= cache_ttl_s:
                cached_data = json.loads(cache_path.read_text(encoding="utf-8"))
                if isinstance(cached_data, dict):
                    cached_data["cached"] = True
                    cached_data["cache_age_s"] = round(age_s, 2)
                    return cached_data
        except (OSError, json.JSONDecodeError):
            pass

    from horus.engines.registry import discover_all_engines

    payload: dict[str, Any] = {
        "discovered_at": datetime.now(timezone.utc).isoformat(),
        "workspace_root": str(root),
        "cached": False,
        "hardware": _probe_hardware(root),
        "inference": _probe_inference(),
        "toolchains": _probe_toolchains(),
        "engineering_engines": discover_all_engines(),
        "browsers": _probe_browsers(),
        "repositories": _probe_repositories(root),
        "credentials_exposed": False,
    }
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
    return payload
