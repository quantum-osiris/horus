# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus github` CLI subcommand group (S2.1)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from horus.github_ops.service import (
    compare_local_vs_remote,
    get_workflow_run_logs,
    inspect_repo,
    list_branches,
    list_commits,
    list_issues,
    list_pull_requests,
    list_workflow_runs,
    verify_github_identity,
)


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p_gh = subparsers.add_parser("github", help="Native scoped GitHub inspection (`gh` CLI)")
    sub = p_gh.add_subparsers(dest="github_action", required=True)

    p_who = sub.add_parser("whoami", help="Verify authenticated GitHub identity via gh api user")
    p_who.add_argument("--json", action="store_true")

    p_repo = sub.add_parser("repo", help="Inspect repository metadata and permissions")
    p_repo.add_argument("--repo", default="quantum-osiris/horus")
    p_repo.add_argument("--json", action="store_true")

    p_br = sub.add_parser("branches", help="List branches on remote repository")
    p_br.add_argument("--repo", default="quantum-osiris/horus")
    p_br.add_argument("--limit", type=int, default=30)
    p_br.add_argument("--json", action="store_true")

    p_cm = sub.add_parser("commits", help="List recent commits on remote repository")
    p_cm.add_argument("--repo", default="quantum-osiris/horus")
    p_cm.add_argument("--branch", default=None)
    p_cm.add_argument("--limit", type=int, default=20)
    p_cm.add_argument("--json", action="store_true")

    p_pr = sub.add_parser("prs", help="List pull requests (untrusted-data wrapped)")
    p_pr.add_argument("--repo", default="quantum-osiris/horus")
    p_pr.add_argument("--state", choices=("open", "closed", "all"), default="open")
    p_pr.add_argument("--limit", type=int, default=20)
    p_pr.add_argument("--json", action="store_true")

    p_iss = sub.add_parser("issues", help="List issues (untrusted-data wrapped)")
    p_iss.add_argument("--repo", default="quantum-osiris/horus")
    p_iss.add_argument("--state", choices=("open", "closed", "all"), default="open")
    p_iss.add_argument("--limit", type=int, default=20)
    p_iss.add_argument("--json", action="store_true")

    p_wf = sub.add_parser("workflows", help="List CI workflow runs (and optional run logs)")
    p_wf.add_argument("--repo", default="quantum-osiris/horus")
    p_wf.add_argument("--limit", type=int, default=15)
    p_wf.add_argument("--run-id", type=int, default=None)
    p_wf.add_argument("--all-logs", action="store_true")
    p_wf.add_argument("--json", action="store_true")

    p_cmp = sub.add_parser("compare", help="Compare local checkout vs remote default branch & CI")
    p_cmp.add_argument("--repo", default="quantum-osiris/horus")
    p_cmp.add_argument("--repo-root", default=None)
    p_cmp.add_argument("--json", action="store_true")

    p_gh.set_defaults(func=_handle_github)


def _handle_github(args: argparse.Namespace) -> int:
    act = args.github_action
    if act == "whoami":
        res = verify_github_identity()
    elif act == "repo":
        res = inspect_repo(args.repo)
    elif act == "branches":
        res = list_branches(args.repo, limit=args.limit)
    elif act == "commits":
        res = list_commits(args.repo, branch=args.branch, limit=args.limit)
    elif act == "prs":
        res = list_pull_requests(args.repo, state=args.state, limit=args.limit)
    elif act == "issues":
        res = list_issues(args.repo, state=args.state, limit=args.limit)
    elif act == "workflows":
        if args.run_id is not None:
            res = get_workflow_run_logs(args.repo, args.run_id, failed_only=not args.all_logs)
        else:
            res = list_workflow_runs(args.repo, limit=args.limit)
    elif act == "compare":
        root = Path(args.repo_root).expanduser().resolve() if args.repo_root else Path.cwd()
        res = compare_local_vs_remote(root, args.repo)
    else:
        raise ValueError(f"Unsupported github action: {act!r}")

    print(json.dumps(res, indent=2, sort_keys=True))
    return 0
