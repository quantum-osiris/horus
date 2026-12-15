# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Canonical operational source snapshot, divergence detection, and reconstruction."""

from __future__ import annotations

import hashlib
import importlib.metadata as importlib_metadata
import json
import os
import platform
import shutil
import subprocess
import sys
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus import __version__
from horus.config import get_horus_home
from horus.security import is_forbidden_secret_name

_SKIP_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "node_modules",
        "build",
        "dist",
    }
)

_EXCLUDED_SUFFIXES: tuple[str, ...] = (
    ".pyc",
    ".pyo",
    ".db",
    ".db-wal",
    ".db-shm",
    ".sqlite",
    ".sqlite3",
    ".gguf",
    ".safetensors",
    ".bin",
    ".pt",
    ".pth",
    ".onnx",
    ".pem",
    ".key",
    ".age",
    ".p12",
)


class SnapshotDivergenceError(RuntimeError):
    """Raised when live source mutates mid-capture or fails canonical verification."""


@dataclass(frozen=True)
class OperationalSnapshot:
    snapshot_id: str
    captured_at: str
    repo_root: str
    source_revision: str
    active_branch: str
    tree_hash: str
    remote_revision: str | None
    deployed_revision: str | None
    candidate_revision: str | None
    runtime: dict[str, Any]
    loaded_modules: dict[str, dict[str, str]]
    dirty_files: list[str]
    dirty_diff_sha256: str
    submodules: list[dict[str, str]]
    dependency_fingerprint: str
    config_fingerprint: str
    enabled_tools: list[str]
    file_manifest: dict[str, str]
    exclusions: list[dict[str, str]]
    prior_snapshot_id: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _run_git(repo_root: Path, *args: str) -> tuple[int, str, str]:
    proc = subprocess.run(
        ["git", "-C", str(repo_root), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, (proc.stdout or "").strip(), (proc.stderr or "").strip()


def resolve_repo_root(start: str | Path | None = None) -> Path:
    """Resolve the canonical HORUS git repository root."""
    if start is not None:
        return Path(start).expanduser().resolve()
    env_root = os.environ.get("HORUS_REPO_ROOT")
    if env_root:
        return Path(env_root).expanduser().resolve()
    import horus

    pkg_path = Path(horus.__file__).resolve()
    for parent in pkg_path.parents:
        if (parent / ".git").exists() and (parent / "pyproject.toml").is_file():
            return parent
    return Path.cwd().resolve()


def _classify_exclusion(rel_posix: str, path: Path) -> str | None:
    name = path.name
    if is_forbidden_secret_name(name) or is_forbidden_secret_name(rel_posix):
        return "forbidden_secret_or_credential"
    low = rel_posix.lower()
    if any(low.endswith(sfx) for sfx in _EXCLUDED_SUFFIXES):
        return f"excluded_artifact_or_binary:{Path(low).suffix}"
    if low.startswith("raw_private") or "/raw_private" in low or ".egg-info/" in low:
        return "excluded_private_or_build_metadata"
    return None


def _collect_manifest_and_exclusions(
    repo_root: Path,
) -> tuple[dict[str, str], list[dict[str, str]]]:
    manifest: dict[str, str] = {}
    exclusions: list[dict[str, str]] = []

    for cur_root, dirnames, filenames in os.walk(repo_root, topdown=True, followlinks=False):
        cur_path = Path(cur_root)
        kept_dirs: list[str] = []
        for dname in sorted(dirnames):
            dpath = cur_path / dname
            rel_dir = dpath.relative_to(repo_root).as_posix()
            if dname in _SKIP_DIRS or dname.endswith(".egg-info"):
                exclusions.append({"path": rel_dir, "reason": "skipped_vcs_or_cache_dir"})
                continue
            if dpath.is_symlink():
                exclusions.append({"path": rel_dir, "reason": "skipped_symlink_dir"})
                continue
            kept_dirs.append(dname)
        dirnames[:] = kept_dirs

        for fname in sorted(filenames):
            fpath = cur_path / fname
            rel_posix = fpath.relative_to(repo_root).as_posix()
            if fpath.is_symlink():
                exclusions.append({"path": rel_posix, "reason": "skipped_symlink_file"})
                continue
            reason = _classify_exclusion(rel_posix, fpath)
            if reason is not None:
                exclusions.append({"path": rel_posix, "reason": reason})
                continue
            manifest[rel_posix] = _sha256_file(fpath)

    manifest = dict(sorted(manifest.items()))
    exclusions.sort(key=lambda item: item["path"])
    return manifest, exclusions


def _detect_git_state(repo_root: Path) -> dict[str, Any]:
    rc_head, head_sha, _ = _run_git(repo_root, "rev-parse", "HEAD")
    rc_branch, branch, _ = _run_git(repo_root, "rev-parse", "--abbrev-ref", "HEAD")
    rc_tree, tree_hash, _ = _run_git(repo_root, "rev-parse", "HEAD^{tree}")
    rc_rem, rem_sha, _ = _run_git(repo_root, "rev-parse", "origin/main")
    rc_stat, status_raw, _ = _run_git(repo_root, "status", "--porcelain", "--untracked-files=all")
    rc_diff, diff_out, _ = _run_git(repo_root, "diff", "HEAD")
    rc_sub, sub_raw, _ = _run_git(repo_root, "submodule", "status")

    dirty_files: list[str] = []
    if rc_stat == 0 and status_raw:
        for line in status_raw.splitlines():
            clean = line.strip()
            if not clean:
                continue
            path_part = clean.split()[-1]
            if _classify_exclusion(path_part, repo_root / path_part) is not None:
                continue
            dirty_files.append(clean)

    submodules: list[dict[str, str]] = []
    if rc_sub == 0 and sub_raw:
        for line in sub_raw.splitlines():
            parts = line.strip().lstrip("+-U ").split()
            if len(parts) >= 2:
                submodules.append({"commit": parts[0], "path": parts[1]})

    return {
        "is_git_repo": rc_head == 0,
        "source_revision": head_sha if rc_head == 0 else "NO_GIT",
        "active_branch": branch if rc_branch == 0 else "NO_GIT",
        "tree_hash": tree_hash if rc_tree == 0 else "NO_GIT",
        "remote_revision": rem_sha if rc_rem == 0 else None,
        "dirty_files": dirty_files,
        "dirty_diff_sha256": _sha256_bytes((diff_out if rc_diff == 0 else "").encode("utf-8")),
        "submodules": submodules,
    }


def detect_runtime_identity(repo_root: Path | None = None) -> dict[str, Any]:
    """Inspect executing Python, loaded `horus` package path, distribution origin, and mismatch."""
    import horus

    resolved_root = resolve_repo_root(repo_root)
    horus_file = Path(horus.__file__).resolve()
    expected_src = (resolved_root / "src" / "horus").resolve()
    loaded_from_repo = horus_file.is_relative_to(expected_src)

    package_origin = "sys_path_or_unknown"
    deployed_source_dir: str | None = None
    deployed_revision: str | None = None

    try:
        dist = importlib_metadata.distribution("horus")
        direct_url_raw = dist.read_text("direct_url.json")
        if direct_url_raw:
            du = json.loads(direct_url_raw)
            url = str(du.get("url") or "")
            editable = bool((du.get("dir_info") or {}).get("editable"))
            if url.startswith("file://"):
                deployed_path = Path(url[len("file://") :]).resolve()
                deployed_source_dir = str(deployed_path)
                package_origin = "editable_source" if editable else "local_archive_or_wheel"
                rc, dep_rev, _ = _run_git(deployed_path, "rev-parse", "HEAD")
                if rc == 0:
                    deployed_revision = dep_rev
            else:
                package_origin = "remote_or_wheel"
        else:
            package_origin = "wheel_no_direct_url"
    except importlib_metadata.PackageNotFoundError:
        package_origin = "uninstalled_sys_path"

    if loaded_from_repo and deployed_revision is None:
        rc, rev, _ = _run_git(resolved_root, "rev-parse", "HEAD")
        if rc == 0:
            deployed_revision = rev
            deployed_source_dir = str(resolved_root)

    rc_src, source_rev, _ = _run_git(resolved_root, "rev-parse", "HEAD")
    mismatch = (not loaded_from_repo) or (
        package_origin in ("wheel_no_direct_url", "remote_or_wheel") and not loaded_from_repo
    )
    if (
        not loaded_from_repo
        and deployed_revision is not None
        and rc_src == 0
        and deployed_revision != source_rev
    ):
        mismatch = True

    return {
        "executable": sys.executable,
        "python_version": platform.python_version(),
        "horus_version": __version__,
        "horus_file": str(horus_file),
        "expected_src_dir": str(expected_src),
        "loaded_from_repo": loaded_from_repo,
        "package_origin": package_origin,
        "deployed_source_dir": deployed_source_dir,
        "deployed_revision": deployed_revision,
        "installed_artifact_mismatch": mismatch,
    }


def _collect_loaded_horus_modules() -> dict[str, dict[str, str]]:
    mods: dict[str, dict[str, str]] = {}
    for name in sorted(sys.modules):
        if name != "horus" and not name.startswith("horus."):
            continue
        mod = sys.modules.get(name)
        fpath = getattr(mod, "__file__", None)
        if not fpath:
            continue
        p = Path(fpath)
        if p.is_file():
            mods[name] = {"path": str(p.resolve()), "sha256": _sha256_file(p)}
        else:
            mods[name] = {"path": str(fpath), "sha256": ""}
    return mods


def _dependency_fingerprint(repo_root: Path) -> str:
    dists = sorted(
        f"{(d.metadata.get('Name') or '').lower()}=={d.version}"
        for d in importlib_metadata.distributions()
    )
    pyproj = repo_root / "pyproject.toml"
    pyproj_hash = _sha256_file(pyproj) if pyproj.is_file() else ""
    return _sha256_bytes(json.dumps({"distributions": dists, "pyproject": pyproj_hash}, sort_keys=True).encode("utf-8"))


def _config_and_tools(repo_root: Path) -> tuple[str, list[str]]:
    from horus.engine.tools import Toolbox

    box = Toolbox(repo_root)
    tool_names = [
        s["function"]["name"]
        for s in box.schemas()
        if isinstance(s, dict) and isinstance(s.get("function"), dict) and s["function"].get("name")
    ]
    nonsecret_cfg = {
        "horus_home": str(get_horus_home()),
        "horus_version": __version__,
        "repo_root": str(repo_root),
        "providers": ["ollama", "litert_lm", "fixture"],
        "engine_tools": sorted(tool_names),
    }
    cfg_fp = _sha256_bytes(json.dumps(nonsecret_cfg, sort_keys=True).encode("utf-8"))
    return cfg_fp, sorted(tool_names)


def capture_operational_snapshot(
    repo_root: str | Path | None = None,
    *,
    candidate_root: str | Path | None = None,
    prior_snapshot_id: str | None = None,
) -> OperationalSnapshot:
    """Capture a quiescent canonical snapshot of the operational source and runtime."""
    resolved_root = resolve_repo_root(repo_root)
    if not resolved_root.is_dir():
        raise FileNotFoundError(f"Repository root does not exist: {resolved_root}")

    git_before = _detect_git_state(resolved_root)
    manifest_before, exclusions = _collect_manifest_and_exclusions(resolved_root)
    runtime = detect_runtime_identity(resolved_root)
    loaded_mods = _collect_loaded_horus_modules()
    dep_fp = _dependency_fingerprint(resolved_root)
    cfg_fp, enabled_tools = _config_and_tools(resolved_root)

    candidate_rev: str | None = None
    if candidate_root is not None:
        cpath = Path(candidate_root).expanduser().resolve()
        rc_cand, c_rev, _ = _run_git(cpath, "rev-parse", "HEAD")
        if rc_cand == 0:
            candidate_rev = c_rev

    # Quiescent re-check: refuse snapshot if workspace changed mid-read.
    git_after = _detect_git_state(resolved_root)
    manifest_after, _ = _collect_manifest_and_exclusions(resolved_root)
    if (
        manifest_before != manifest_after
        or git_before["source_revision"] != git_after["source_revision"]
        or git_before["dirty_diff_sha256"] != git_after["dirty_diff_sha256"]
    ):
        raise SnapshotDivergenceError(
            f"Workspace {resolved_root} changed during snapshot capture; retry in quiescent state"
        )

    return OperationalSnapshot(
        snapshot_id=f"snap_{uuid.uuid4().hex[:14]}",
        captured_at=datetime.now(timezone.utc).isoformat(),
        repo_root=str(resolved_root),
        source_revision=git_after["source_revision"],
        active_branch=git_after["active_branch"],
        tree_hash=git_after["tree_hash"],
        remote_revision=git_after["remote_revision"],
        deployed_revision=runtime.get("deployed_revision"),
        candidate_revision=candidate_rev,
        runtime=runtime,
        loaded_modules=loaded_mods,
        dirty_files=git_after["dirty_files"],
        dirty_diff_sha256=git_after["dirty_diff_sha256"],
        submodules=git_after["submodules"],
        dependency_fingerprint=dep_fp,
        config_fingerprint=cfg_fp,
        enabled_tools=enabled_tools,
        file_manifest=manifest_after,
        exclusions=exclusions,
        prior_snapshot_id=prior_snapshot_id,
    )


def verify_snapshot(
    snapshot: OperationalSnapshot | dict[str, Any],
    repo_root: str | Path | None = None,
) -> dict[str, Any]:
    """Compare a recorded OperationalSnapshot against the live repository and runtime."""
    snap_dict = snapshot.to_dict() if isinstance(snapshot, OperationalSnapshot) else dict(snapshot)
    resolved_root = resolve_repo_root(repo_root or snap_dict.get("repo_root"))
    live_git = _detect_git_state(resolved_root)
    live_manifest, _ = _collect_manifest_and_exclusions(resolved_root)
    live_runtime = detect_runtime_identity(resolved_root)

    issues: list[str] = []
    if live_git["source_revision"] != snap_dict.get("source_revision"):
        issues.append(
            f"stale_commit:live={live_git['source_revision']}!=snapshot={snap_dict.get('source_revision')}"
        )
    if live_git["tree_hash"] != snap_dict.get("tree_hash"):
        issues.append(
            f"stale_tree_hash:live={live_git['tree_hash']}!=snapshot={snap_dict.get('tree_hash')}"
        )
    if live_git["dirty_diff_sha256"] != snap_dict.get("dirty_diff_sha256"):
        issues.append("dirty_diff_divergence")
    if live_git["dirty_files"] != snap_dict.get("dirty_files"):
        issues.append("dirty_file_list_changed")

    snap_manifest = dict(snap_dict.get("file_manifest") or {})
    missing = sorted(set(snap_manifest) - set(live_manifest))
    extra = sorted(set(live_manifest) - set(snap_manifest))
    modified = sorted(
        k for k in (set(snap_manifest) & set(live_manifest)) if snap_manifest[k] != live_manifest[k]
    )
    if missing:
        issues.append(f"missing_manifest_files:{len(missing)}")
    if extra:
        issues.append(f"extra_untracked_files:{len(extra)}")
    if modified:
        issues.append(f"modified_manifest_files:{len(modified)}")
    if live_runtime.get("installed_artifact_mismatch"):
        issues.append("installed_artifact_mismatch")

    return {
        "verified": len(issues) == 0,
        "snapshot_id": snap_dict.get("snapshot_id"),
        "repo_root": str(resolved_root),
        "issues": issues,
        "missing_files": missing,
        "extra_files": extra,
        "modified_files": modified,
        "live_source_revision": live_git["source_revision"],
        "snapshot_source_revision": snap_dict.get("source_revision"),
        "installed_artifact_mismatch": bool(live_runtime.get("installed_artifact_mismatch")),
    }


def reconstruct_snapshot_workspace(
    snapshot_path: str | Path,
    source_root: str | Path,
    target_dir: str | Path,
) -> dict[str, Any]:
    """Materialize a verified, secret-free writable copy from a snapshot manifest."""
    snap = json.loads(Path(snapshot_path).expanduser().resolve().read_text(encoding="utf-8"))
    manifest = dict(snap.get("file_manifest") or {})
    if not manifest:
        raise ValueError(f"Snapshot {snapshot_path} has an empty file_manifest")

    src = Path(source_root).expanduser().resolve()
    dst = Path(target_dir).expanduser().resolve()
    if dst.exists() and any(dst.iterdir()):
        raise FileExistsError(f"Target reconstruction directory is non-empty: {dst}")
    dst.mkdir(parents=True, exist_ok=True)

    copied = 0
    for rel, expected_sha in sorted(manifest.items()):
        rel_path = Path(rel)
        if rel_path.is_absolute() or ".." in rel_path.parts:
            raise SnapshotDivergenceError(f"Unsafe manifest path: {rel!r}")
        if _classify_exclusion(rel, rel_path) is not None:
            raise SnapshotDivergenceError(f"Secret/excluded path found in manifest: {rel!r}")
        src_file = (src / rel_path).resolve()
        if not src_file.is_relative_to(src) or not src_file.is_file():
            raise SnapshotDivergenceError(f"Source file missing for snapshot reconstruction: {rel!r}")
        actual_sha = _sha256_file(src_file)
        if actual_sha != expected_sha:
            raise SnapshotDivergenceError(
                f"Snapshot hash mismatch for {rel!r}: expected {expected_sha}, got {actual_sha}"
            )
        dst_file = (dst / rel_path).resolve()
        if not dst_file.is_relative_to(dst):
            raise SnapshotDivergenceError(f"Destination escape blocked: {rel!r}")
        dst_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dst_file)
        if _sha256_file(dst_file) != expected_sha:
            raise SnapshotDivergenceError(f"Copy integrity check failed for {rel!r}")
        copied += 1

    return {
        "reconstructed": True,
        "snapshot_id": snap.get("snapshot_id"),
        "source_revision": snap.get("source_revision"),
        "target_dir": str(dst),
        "files_copied": copied,
        "exclusions_count": len(snap.get("exclusions") or []),
    }


def create_candidate_worktree(
    repo_root: str | Path,
    target_dir: str | Path,
    branch: str,
    *,
    base_ref: str = "HEAD",
) -> dict[str, Any]:
    """Create an isolated git worktree non-destructively from a verified ref."""
    repo = resolve_repo_root(repo_root)
    dst = Path(target_dir).expanduser().resolve()
    if dst.exists():
        raise FileExistsError(f"Worktree target directory already exists: {dst}")
    rc_br, _, _ = _run_git(repo, "show-ref", "--verify", "--quiet", f"refs/heads/{branch}")
    if rc_br == 0:
        raise ValueError(f"Branch {branch!r} already exists in {repo}")
    proc = subprocess.run(
        ["git", "-C", str(repo), "worktree", "add", "-b", branch, str(dst), base_ref],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git worktree add failed: {proc.stderr.strip()}")
    rc_h, head_sha, _ = _run_git(dst, "rev-parse", "HEAD")
    return {
        "created": True,
        "repo_root": str(repo),
        "worktree_dir": str(dst),
        "branch": branch,
        "head_revision": head_sha if rc_h == 0 else None,
    }
