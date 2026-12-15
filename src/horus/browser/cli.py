# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus browser` CLI subcommand group (S3.1)."""

from __future__ import annotations

import argparse
import json

from horus.browser.cdp import discover_runnable_browser
from horus.browser.service import BrowserPolicy, BrowserSession


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p_br = subparsers.add_parser("browser", help="Real Chromium CDP browser control (scoped)")
    sub = p_br.add_subparsers(dest="browser_action", required=True)

    p_probe = sub.add_parser("probe", help="Probe runnable local/Windows CDP browser binaries")
    p_probe.add_argument("--json", action="store_true")

    p_insp = sub.add_parser("inspect", help="Navigate to an authorized URL and return text + AX summary")
    p_insp.add_argument("--url", required=True)
    p_insp.add_argument("--allow-host", action="append", default=[])
    p_insp.add_argument("--json", action="store_true")

    p_shot = sub.add_parser("screenshot", help="Capture a PNG screenshot of an authorized URL")
    p_shot.add_argument("--url", required=True)
    p_shot.add_argument("--out", required=True)
    p_shot.add_argument("--allow-host", action="append", default=[])
    p_shot.add_argument("--json", action="store_true")

    p_br.set_defaults(func=_handle_browser)


def _handle_browser(args: argparse.Namespace) -> int:
    act = args.browser_action
    if act == "probe":
        out = discover_runnable_browser()
        print(json.dumps(out, indent=2, sort_keys=True))
        return 0

    hosts = tuple(dict.fromkeys(["127.0.0.1", "localhost", *(args.allow_host or [])]))
    policy = BrowserPolicy(allowed_hosts=hosts)
    with BrowserSession(policy) as sess:
        nav = sess.navigate(args.url)
        if act == "inspect":
            out = {
                "navigation": nav,
                "text": sess.get_text(),
                "accessibility": sess.get_accessibility_tree(max_nodes=50),
                "console": sess.get_console_messages(),
            }
        elif act == "screenshot":
            out = {
                "navigation": nav,
                "screenshot": sess.screenshot(args.out),
            }
        else:
            raise ValueError(f"Unsupported browser action: {act!r}")

    print(json.dumps(out, indent=2, sort_keys=True))
    return 0
