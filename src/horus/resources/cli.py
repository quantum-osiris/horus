# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus resources` CLI subcommand group (S2.2)."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from horus.resources.discovery import discover_resources


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p_res = subparsers.add_parser("resources", help="Discover local compute, models, tools, browsers, and repos")
    sub = p_res.add_subparsers(dest="resources_action", required=True)

    for name, help_text in (
        ("discover", "Full local substrate resource inventory"),
        ("models", "List discovered local inference runtime and models"),
        ("repos", "List local git repositories under workspace parent"),
    ):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("--refresh", action="store_true")
        sp.add_argument("--workspace-root", default=None)
        sp.add_argument("--json", action="store_true")

    p_res.set_defaults(func=_handle_resources)


def _handle_resources(args: argparse.Namespace) -> int:
    ws = Path(args.workspace_root).expanduser().resolve() if args.workspace_root else None
    full = discover_resources(refresh=bool(args.refresh), workspace_root=ws)
    act = args.resources_action
    if act == "discover":
        out = full
    elif act == "models":
        out = full["inference"]
    elif act == "repos":
        out = full["repositories"]
    else:
        raise ValueError(f"Unsupported resources action: {act!r}")

    print(json.dumps(out, indent=2, sort_keys=True))
    return 0
