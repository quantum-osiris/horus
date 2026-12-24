"""`horus worker` (serve :8790) and `horus backlog` (list / dispatch backlog items)."""
from __future__ import annotations

import argparse
import json

from horus.worker import backlog, dispatch


def _worker(args: argparse.Namespace) -> int:
    from horus.worker.server import main
    argv = [x for h in (args.host or []) for x in ("--host", h)] + ["--port", str(args.port)]
    return main(argv)


def _backlog(args: argparse.Namespace) -> int:
    if args.backlog_cmd in (None, "list"):
        for it in backlog.list_items():
            print(f"{it['n']:>3}. {it['name']}  ({it['id']}, {it['bytes']} B)  {it['dir']}")
        return 0
    item = backlog.resolve_item(args.item)
    d = dispatch.Dispatcher()
    t = d.submit(args.agent, args.repo, backlog.item_prompt(item), source=f"backlog:{item.name}", wait=args.wait)
    print(dispatch.receipt_text(t) if args.wait else json.dumps({"task_id": t.task_id, "state": t.state}))
    return 0 if t.state in ("queued", "running", "done") else 1


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    w = subparsers.add_parser("worker", help="Serve the phone/keyboard :8790 worker (loopback + Tailscale)")
    w.add_argument("--host", action="append", help="127.0.0.1 or a Tailscale 100.x IP (repeatable)")
    w.add_argument("--port", type=int, default=8790)
    w.set_defaults(func=_worker)

    b = subparsers.add_parser("backlog", help="List or dispatch backlog items through the agent worktree pipeline")
    bs = b.add_subparsers(dest="backlog_cmd")
    bs.add_parser("list", help="List backlog items")
    r = bs.add_parser("dispatch", help="Run one item with a coding agent in an isolated worktree")
    r.add_argument("item", help="number, short id or file name from `horus backlog list`")
    r.add_argument("--agent", default="claude", choices=dispatch.AGENTS)
    r.add_argument("--repo", default="horus")
    r.add_argument("--wait", action="store_true", help="Block until the receipt is ready")
    b.set_defaults(func=_backlog)
