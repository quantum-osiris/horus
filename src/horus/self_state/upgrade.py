# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Recoverable autonomous self-engineering bootstrap (S6)."""

from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any, Callable, Sequence

from horus.config import get_horus_home
from horus.configuration.enforcement import EffectRefused, governed_effect
from horus.db import utc_now_iso
from horus.gaps.analyzer import list_gaps, scan_and_record_gaps
from horus.projects.service import register_project
from horus.quality.service import list_quality_findings, run_eqd_pipeline
from horus.quality.verifier import _is_path_permitted, _normalize_rel_posix
from horus.self_state.snapshot import (
    capture_operational_snapshot,
    create_candidate_worktree,
    resolve_repo_root,
)

_SEVERITY_RANK = {"P0": 0, "P1": 1, "P2": 2, "P3": 3}


def inspect_and_select_self_deficiency(
    repo_root: str | Path | None,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """Capture canonical operational snapshot, scan gaps/findings, and rank top deficiency."""
    repo = resolve_repo_root(repo_root)
    snapshot = capture_operational_snapshot(repo)
    scan_res = scan_and_record_gaps(conn, repo_root=repo)
    open_gaps = list_gaps(conn, status="open")
    open_findings = list_quality_findings(conn, status="open")

    combined: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in [*open_findings, *open_gaps]:
        gid = str(item.get("gap_id") or "")
        if gid and gid in seen_ids:
            continue
        if gid:
            seen_ids.add(gid)
        sev = str(item.get("severity") or "P2").upper()
        combined.append(
            {
                "gap_id": gid,
                "title": str(item.get("title") or ""),
                "classification": str(item.get("classification") or ""),
                "severity": sev,
                "affected_paths": list(item.get("affected_paths") or []),
                "acceptance_criteria": list(item.get("acceptance_criteria") or []),
                "evidence": dict(item.get("evidence") or {}),
            }
        )

    combined.sort(key=lambda d: (_SEVERITY_RANK.get(d["severity"], 9), d["gap_id"]))
    return {
        "repo_root": str(repo),
        "snapshot_id": snapshot.snapshot_id,
        "source_revision": snapshot.source_revision,
        "active_branch": snapshot.active_branch,
        "snapshot": snapshot.to_dict(),
        "gap_scan": scan_res,
        "deficiencies": combined,
        "highest_priority": combined[0] if combined else None,
    }


def _sync_permitted_candidate_files(
    src_cand: Path,
    dst_worktree: Path,
    target_files: Sequence[str],
    eqd_candidate_diff_paths: Sequence[str],
) -> list[str]:
    synced: list[str] = []
    for raw_rel in eqd_candidate_diff_paths:
        rel = _normalize_rel_posix(raw_rel)
        if not rel or not _is_path_permitted(rel, target_files):
            continue
        src_file = (src_cand / rel).resolve()
        dst_file = (dst_worktree / rel).resolve()
        if not src_file.is_relative_to(src_cand.resolve()) or not dst_file.is_relative_to(dst_worktree.resolve()):
            continue
        if src_file.is_file():
            dst_file.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_file, dst_file)
            synced.append(rel)
    return sorted(set(synced))


def prepare_recoverable_candidate_upgrade(
    repo_root: str | Path | None,
    conn: sqlite3.Connection,
    *,
    objective: str,
    target_files: Sequence[str],
    requirements: Sequence[dict[str, Any]],
    sub_assignments: Sequence[dict[str, Any]] | None = None,
    protected_tests: Sequence[str] | None = None,
    required_new_tests: Sequence[str] | None = None,
    model: str = "qwen3-8b-16k:latest",
    client: Any = None,
    pqe_chat_fn: Callable[..., dict[str, Any]] | None = None,
    qca_chat_fn: Callable[..., dict[str, Any]] | None = None,
    branch_name: str | None = None,
    upgrade_dir: str | Path | None = None,
    require_os_sandbox: bool = True,
    max_iterations: int = 2,
    max_turns_per_step: int = 6,
    verification_targets: Sequence[str] | None = None,
    final_verification_targets: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Prepare a baseline-backed isolated candidate upgrade without mutating the live runtime."""
    perm_targets = [str(p).strip() for p in target_files if str(p).strip()]
    if not perm_targets:
        raise ValueError("target_files must be non-empty for scoped self-upgrade preparation")

    repo = resolve_repo_root(repo_root)
    baseline_snap = capture_operational_snapshot(repo)
    upgrade_id = f"upg_{uuid.uuid4().hex[:12]}"

    base_upg_dir = (
        Path(upgrade_dir).expanduser().resolve()
        if upgrade_dir
        else (get_horus_home() / "upgrades" / upgrade_id).resolve()
    )
    base_upg_dir.mkdir(parents=True, exist_ok=True)

    baseline_path = base_upg_dir / "baseline_snapshot.json"
    baseline_path.write_text(json.dumps(baseline_snap.to_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")

    wt_dir = base_upg_dir / "candidate_worktree"
    branch = (branch_name or f"horus/self-upgrade-{upgrade_id}").strip()
    wt_info = create_candidate_worktree(repo, wt_dir, branch, base_ref="HEAD")

    proj = register_project(
        conn,
        f"self-upg-{upgrade_id}",
        wt_dir,
        required_competencies=["horus-pqe"],
    )
    eqd_res = run_eqd_pipeline(
        conn,
        project_ref=proj["project_id"],
        title=f"HORUS Self-Upgrade {upgrade_id}",
        objective=objective,
        requirements=requirements,
        sub_assignments=sub_assignments,
        protected_tests=protected_tests,
        required_new_tests=required_new_tests,
        model=model,
        client=client,
        pqe_chat_fn=pqe_chat_fn,
        qca_chat_fn=qca_chat_fn,
        max_iterations=max_iterations,
        max_turns_per_step=max_turns_per_step,
        use_os_sandbox=True,
        require_os_sandbox=require_os_sandbox,
        permitted_files=perm_targets,
        verification_targets=verification_targets,
        candidate_base_dir=base_upg_dir / "eqd_candidates",
    )

    eqd_cand_path = Path(str(eqd_res["candidate_worktree"])).resolve()
    final_receipt_id = str(eqd_res.get("verifier_receipt_id") or "")
    final_accepted = bool(eqd_res.get("accepted"))
    if final_accepted and final_verification_targets:
        from horus.db import record_verification_receipt
        from horus.verifier import run_independent_verification

        final_v = run_independent_verification(
            eqd_cand_path,
            task_id=f"{upgrade_id}_final",
            command_argv=[
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                "-v",
                "--tb=short",
                *(str(t) for t in final_verification_targets),
            ],
            protected_tests=list(protected_tests) if protected_tests else None,
            required_new_tests=list(required_new_tests) if required_new_tests else None,
            use_os_sandbox=True,
            require_os_sandbox=require_os_sandbox,
        )
        record_verification_receipt(conn, final_v)
        final_receipt_id = final_v.receipt_id
        final_accepted = final_v.outcome_class == "passed" and not final_v.protected_test_tampered

    synced_files: list[str] = []
    refusal = ""
    if final_accepted:
        from horus.quality.verifier import _detect_workspace_changed_files

        changed = _detect_workspace_changed_files(eqd_cand_path)
        # The one place an upgrade writes and commits outside the engine's own governed tools.
        try:
            with governed_effect(
                "commit",
                {"stage": "self_upgrade", "upgrade_id": upgrade_id, "branch": branch, "paths": sorted(changed)},
                tool="edit",
                paths=tuple(rel for rel in map(_normalize_rel_posix, changed) if _is_path_permitted(rel, perm_targets)),
            ):
                synced_files = _sync_permitted_candidate_files(eqd_cand_path, wt_dir, perm_targets, changed)
                if synced_files:
                    subprocess.run(
                        ["git", "-C", str(wt_dir), "add", "--", *synced_files],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    subprocess.run(
                        ["git", "-C", str(wt_dir), "config", "user.email", "horus-upgrade@horus.local"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    subprocess.run(
                        ["git", "-C", str(wt_dir), "config", "user.name", "HORUS Self-Upgrade"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    subprocess.run(
                        ["git", "-C", str(wt_dir), "commit", "-q", "-m", f"horus(self-upgrade): {upgrade_id}"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
        except EffectRefused as exc:
            synced_files, final_accepted, refusal = [], False, str(exc)
        if synced_files:
            if final_verification_targets:
                from horus.db import record_verification_receipt
                from horus.verifier import run_independent_verification

                wt_final = run_independent_verification(
                    wt_dir,
                    task_id=f"{upgrade_id}_wt_final",
                    command_argv=[
                        sys.executable,
                        "-m",
                        "pytest",
                        "-p",
                        "no:cacheprovider",
                        "-v",
                        "--tb=short",
                        *(str(t) for t in final_verification_targets),
                    ],
                    protected_tests=list(protected_tests) if protected_tests else None,
                    required_new_tests=list(required_new_tests) if required_new_tests else None,
                    use_os_sandbox=True,
                    require_os_sandbox=require_os_sandbox,
                )
                record_verification_receipt(conn, wt_final)
                final_receipt_id = wt_final.receipt_id
                final_accepted = wt_final.outcome_class == "passed" and not wt_final.protected_test_tampered

    base_rev = baseline_snap.source_revision or "HEAD"
    activation_commands = [
        f"git -C {wt_dir} status --short",
        f"git -C {wt_dir} diff {base_rev}..{branch}",
        f"git -C {repo} merge --no-ff {branch}",
        f"horus self status --repo {repo} --json",
    ]
    rollback_commands = [
        f"git -C {repo} reset --hard {base_rev}",
        f"git -C {repo} worktree remove --force {wt_dir}",
        f"git -C {repo} branch -D {branch}",
    ]

    manifest = {
        "upgrade_id": upgrade_id,
        "created_at": utc_now_iso(),
        "repo_root": str(repo),
        "baseline_snapshot_id": baseline_snap.snapshot_id,
        "baseline_snapshot_path": str(baseline_path),
        "baseline_revision": base_rev,
        "candidate_branch": branch,
        "worktree_created_revision": wt_info.get("head_revision"),
        "candidate_worktree": str(wt_dir),
        "eqd_candidate_worktree": str(eqd_cand_path),
        "target_files": perm_targets,
        "synced_files": synced_files,
        "accepted": final_accepted,
        "status": "completed" if final_accepted else "failed",
        "verifier_receipt_id": final_receipt_id,
        "review_id": str(eqd_res.get("review_id") or ""),
        "sandbox_mode": str(eqd_res.get("sandbox_mode") or ""),
        "source_diff_sha256": str(eqd_res.get("source_diff_sha256") or ""),
        "requirements": list(eqd_res.get("requirements") or []),
        "iterations": int(eqd_res.get("iterations") or 0),
        "activation_commands": activation_commands,
        "rollback_commands": rollback_commands,
        **({"refusal": refusal} if refusal else {}),
    }
    manifest_path = base_upg_dir / "upgrade_manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest["manifest_path"] = str(manifest_path)
    return manifest
