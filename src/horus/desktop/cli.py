# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus computer` CLI subcommand group (S3.2)."""

from __future__ import annotations

import argparse
import json

from horus.desktop.bridge import DesktopPolicy, WindowsDesktopBridge


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p_comp = subparsers.add_parser("computer", help="Native Windows UIA desktop computer-use bridge")
    sub = p_comp.add_subparsers(dest="computer_action", required=True)

    p_probe = sub.add_parser("probe", help="Probe Windows host UIA & display geometry")
    p_probe.add_argument("--json", action="store_true")

    p_wins = sub.add_parser("windows", help="List visible Windows top-level windows")
    p_wins.add_argument("--limit", type=int, default=40)
    p_wins.add_argument("--json", action="store_true")

    p_shot = sub.add_parser("screenshot", help="Capture Windows desktop PNG screenshot")
    p_shot.add_argument("--out", required=True)
    p_shot.add_argument("--json", action="store_true")

    p_tree = sub.add_parser("tree", help="Inspect UI Automation tree for an allowlisted PID")
    p_tree.add_argument("--pid", type=int, required=True)
    p_tree.add_argument("--allow-process", action="append", default=[])
    p_tree.add_argument("--json", action="store_true")

    p_comp.set_defaults(func=_handle_computer)


def _handle_computer(args: argparse.Namespace) -> int:
    act = args.computer_action
    procs = tuple(dict.fromkeys(["notepad", "notepad.exe", *(getattr(args, "allow_process", None) or [])]))
    policy = DesktopPolicy(allowed_processes=procs)
    with WindowsDesktopBridge(policy) as bridge:
        if act == "probe":
            out = bridge.probe_windows_host()
        elif act == "windows":
            out = {"windows": bridge.list_windows(limit=args.limit)}
        elif act == "screenshot":
            out = bridge.screenshot_desktop(args.out)
        elif act == "tree":
            out = bridge.inspect_accessibility_tree(args.pid)
        else:
            raise ValueError(f"Unsupported computer action: {act!r}")
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0
