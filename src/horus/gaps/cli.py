# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus inspect` and `horus gaps` CLI subcommands (S2.3)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from horus.db import connect, init_db
from horus.gaps.analyzer import assess_capabilities, list_gaps, scan_and_record_gaps


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p_insp = subparsers.add_parser("inspect", help="Evidence-backed HORUS capability self-assessment")
    p_insp.add_argument("--repo-root", default=None)
    p_insp.add_argument("--db", default=None)
    p_insp.add_argument("--github", action="store_true")
    p_insp.add_argument("--repo", default="quantum-osiris/horus")
    p_insp.add_argument("--json", action="store_true")
    p_insp.set_defaults(func=_handle_inspect)

    p_gaps = subparsers.add_parser("gaps", help="Dynamic deduplicated gap analysis & proposals")
    sub = p_gaps.add_subparsers(dest="gaps_action", required=True)

    p_scan = sub.add_parser("scan", help="Scan live operational evidence and update gap_proposals")
    p_scan.add_argument("--repo-root", default=None)
    p_scan.add_argument("--db", default=None)
    p_scan.add_argument("--github", action="store_true")
    p_scan.add_argument("--repo", default="quantum-osiris/horus")
    p_scan.add_argument("--json", action="store_true")

    p_list = sub.add_parser("list", help="List stored gap proposals")
    p_list.add_argument("--db", default=None)
    p_list.add_argument("--status", choices=("open", "resolved", "in_progress", "dismissed", "all"), default="open")
    p_list.add_argument("--json", action="store_true")

    p_gaps.set_defaults(func=_handle_gaps)


def _handle_inspect(args: argparse.Namespace) -> int:
    root = Path(args.repo_root).expanduser().resolve() if args.repo_root else None
    db_path = init_db(args.db) if args.db else None
    res = assess_capabilities(
        root,
        db_path=db_path,
        include_github=bool(args.github),
        repo_slug=args.repo,
    )
    print(json.dumps(res, indent=2, sort_keys=True))
    return 0


def _handle_gaps(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        if args.gaps_action == "scan":
            root = Path(args.repo_root).expanduser().resolve() if args.repo_root else None
            out = scan_and_record_gaps(
                conn,
                root,
                include_github=bool(args.github),
                repo_slug=args.repo,
            )
        elif args.gaps_action == "list":
            out = {"gaps": list_gaps(conn, status=args.status)}
        else:
            raise ValueError(f"Unsupported gaps action: {args.gaps_action!r}")
    finally:
        conn.close()
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0
