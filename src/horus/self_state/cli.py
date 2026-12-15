# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus self` CLI commands for canonical source inspection, snapshots, and worktrees."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from horus.self_state.snapshot import (
    capture_operational_snapshot,
    create_candidate_worktree,
    detect_runtime_identity,
    reconstruct_snapshot_workspace,
    resolve_repo_root,
    verify_snapshot,
)


def _emit(payload: dict[str, Any], as_json: bool) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for k, v in payload.items():
            if isinstance(v, (dict, list)) and len(json.dumps(v)) > 120:
                print(f"{k}: <{type(v).__name__} len={len(v)}>")
            else:
                print(f"{k}: {v}")


def _cmd_self_status(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo)
    snap = capture_operational_snapshot(repo)
    summary = {
        "repo_root": snap.repo_root,
        "source_revision": snap.source_revision,
        "active_branch": snap.active_branch,
        "tree_hash": snap.tree_hash,
        "remote_revision": snap.remote_revision,
        "deployed_revision": snap.deployed_revision,
        "dirty_file_count": len(snap.dirty_files),
        "dirty_diff_sha256": snap.dirty_diff_sha256,
        "manifest_file_count": len(snap.file_manifest),
        "excluded_count": len(snap.exclusions),
        "runtime": snap.runtime,
        "enabled_tools": snap.enabled_tools,
        "dependency_fingerprint": snap.dependency_fingerprint,
        "config_fingerprint": snap.config_fingerprint,
    }
    _emit(summary, args.json)
    return 0


def _cmd_self_snapshot(args: argparse.Namespace) -> int:
    repo = resolve_repo_root(args.repo)
    snap = capture_operational_snapshot(
        repo,
        candidate_root=args.candidate,
        prior_snapshot_id=args.prior,
    )
    payload = snap.to_dict()
    if args.out:
        out_path = Path(args.out).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    if args.json or not args.out:
        print(json.dumps(payload if args.json else {"snapshot_id": snap.snapshot_id, "source_revision": snap.source_revision, "manifest_files": len(snap.file_manifest)}, indent=2, sort_keys=True))
    return 0


def _cmd_self_verify(args: argparse.Namespace) -> int:
    snap_data = json.loads(Path(args.snapshot).expanduser().resolve().read_text(encoding="utf-8"))
    res = verify_snapshot(snap_data, repo_root=args.repo)
    _emit(res, args.json)
    return 0 if res["verified"] else 2


def _cmd_self_reconstruct(args: argparse.Namespace) -> int:
    res = reconstruct_snapshot_workspace(
        args.snapshot,
        args.source or resolve_repo_root(None),
        args.target,
    )
    _emit(res, args.json)
    return 0


def _cmd_self_worktree(args: argparse.Namespace) -> int:
    res = create_candidate_worktree(
        resolve_repo_root(args.repo),
        args.target,
        args.branch,
        base_ref=args.base,
    )
    _emit(res, args.json)
    return 0


def _cmd_self_upgrade_prepare(args: argparse.Namespace) -> int:
    from horus.db import connect, init_db
    from horus.self_state.upgrade import (
        inspect_and_select_self_deficiency,
        prepare_recoverable_candidate_upgrade,
    )

    conn = connect(init_db(args.db))
    try:
        if args.inspect_only:
            res = inspect_and_select_self_deficiency(args.repo, conn)
            _emit(res, args.json)
            return 0
        target_files = [t for t in (args.target_file or []) if str(t).strip()]
        if not target_files:
            raise ValueError("--target-file is required unless --inspect-only is specified")
        if not (args.objective or "").strip():
            raise ValueError("--objective is required unless --inspect-only is specified")
        reqs = [{"id": "R1", "behavior": args.objective, "mandatory": True}]
        if args.require_test:
            reqs.append({"id": "R2", "behavior": f"Required regression tests pass: {', '.join(args.require_test)}", "mandatory": True})
        if args.protect_test:
            reqs.append({"id": "R3", "behavior": f"Protected tests unchanged: {', '.join(args.protect_test)}", "mandatory": True})
        res = prepare_recoverable_candidate_upgrade(
            args.repo,
            conn,
            objective=args.objective,
            target_files=target_files,
            requirements=reqs,
            protected_tests=args.protect_test or None,
            required_new_tests=args.require_test or None,
            model=args.model,
            branch_name=args.branch,
            upgrade_dir=args.upgrade_dir,
            require_os_sandbox=not args.no_require_sandbox,
            max_iterations=args.max_iterations,
            max_turns_per_step=args.max_turns,
        )
        _emit(res, args.json)
        return 0 if res["accepted"] else 1
    finally:
        conn.close()


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p_self = subparsers.add_parser("self", help="Canonical operational source representation & snapshots")
    sub = p_self.add_subparsers(dest="self_cmd")

    p_st = sub.add_parser("status", help="Inspect canonical running vs repository revision state")
    p_st.add_argument("--repo", default=None, help="Repository root path override")
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=_cmd_self_status)

    p_snap = sub.add_parser("snapshot", help="Capture reproducible secret-free OperationalSnapshot")
    p_snap.add_argument("--repo", default=None)
    p_snap.add_argument("--candidate", default=None)
    p_snap.add_argument("--prior", default=None)
    p_snap.add_argument("--out", default=None, help="Output JSON file path")
    p_snap.add_argument("--json", action="store_true")
    p_snap.set_defaults(func=_cmd_self_snapshot)

    p_ver = sub.add_parser("verify-snapshot", help="Verify OperationalSnapshot against live workspace/runtime")
    p_ver.add_argument("snapshot", help="Path to snapshot JSON")
    p_ver.add_argument("--repo", default=None)
    p_ver.add_argument("--json", action="store_true")
    p_ver.set_defaults(func=_cmd_self_verify)

    p_rec = sub.add_parser("reconstruct", help="Reconstruct secret-free writable copy from snapshot")
    p_rec.add_argument("snapshot", help="Path to snapshot JSON")
    p_rec.add_argument("--source", default=None)
    p_rec.add_argument("--target", required=True)
    p_rec.add_argument("--json", action="store_true")
    p_rec.set_defaults(func=_cmd_self_reconstruct)

    p_wt = sub.add_parser("worktree-create", help="Create isolated git worktree for candidate development")
    p_wt.add_argument("--repo", default=None)
    p_wt.add_argument("--target", required=True)
    p_wt.add_argument("--branch", required=True)
    p_wt.add_argument("--base", default="HEAD")
    p_wt.add_argument("--json", action="store_true")
    p_wt.set_defaults(func=_cmd_self_worktree)

    p_up = sub.add_parser("upgrade-prepare", help="Prepare a recoverable candidate self-upgrade in an isolated worktree")
    p_up.add_argument("--repo", default=None)
    p_up.add_argument("--db", default=None)
    p_up.add_argument("--inspect-only", action="store_true")
    p_up.add_argument("--objective", default="")
    p_up.add_argument("--target-file", action="append", default=[])
    p_up.add_argument("--protect-test", action="append", default=[])
    p_up.add_argument("--require-test", action="append", default=[])
    p_up.add_argument("--model", default="qwen3-8b-16k:latest")
    p_up.add_argument("--branch", default=None)
    p_up.add_argument("--upgrade-dir", default=None)
    p_up.add_argument("--max-iterations", type=int, default=2)
    p_up.add_argument("--max-turns", type=int, default=6)
    p_up.add_argument("--no-require-sandbox", action="store_true")
    p_up.add_argument("--json", action="store_true")
    p_up.set_defaults(func=_cmd_self_upgrade_prepare)

    p_self.set_defaults(func=lambda a: (p_self.print_help() or 0))
