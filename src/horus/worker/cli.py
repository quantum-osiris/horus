"""`horus worker` (serve :8790, approve phones) and `horus backlog` (list / dispatch backlog items)."""
from __future__ import annotations

import argparse
import json
import time

from horus.worker import backlog, dispatch


def _worker(args: argparse.Namespace) -> int:
    if getattr(args, "worker_cmd", None):
        return _clients(args)
    from horus.worker.server import main
    argv = [x for h in (args.host or []) for x in ("--host", h)] + ["--port", str(args.port)]
    return main(argv)


def _clients(args: argparse.Namespace) -> int:
    """`horus worker clients | allow | remove`: which phones may send requests to the worker."""
    from horus.worker.clients import ClientKeyError, ClientKeyStore, grouped
    store = ClientKeyStore()
    try:
        if args.worker_cmd == "allow":
            key_id = store.allow(args.code, args.pubkey or "")
            print(f"Allowed {grouped(key_id)}. A running worker with this HORUS version accepts it now; "
                  "an older one needs a restart.")
            return 0
        if args.worker_cmd == "remove":
            if store.remove(args.code):
                print("Removed. That phone's requests are refused from now on.")
                return 0
            print("No phone with that code is allowed or waiting.")
            return 1
    except ClientKeyError as exc:
        print(str(exc))
        return 1
    approved, waiting = store.approved(), store.waiting()
    print(f"Allowed phones ({store.trusted_path}):")
    for key_id in sorted(approved) or ["  none"]:
        print(f"  {grouped(key_id)}" if key_id in approved else key_id)
    print("Waiting for your approval:")
    for row in waiting:
        seen = time.strftime("%Y-%m-%d %H:%M", time.localtime(row["last_seen_s"]))
        print(f"  {grouped(row['key_id'])}   last asked {seen}")
    if waiting:
        print("If a code matches the one your phone shows, run: horus worker allow <code>")
    else:
        print("  none")
    return 0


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
    ws = w.add_subparsers(dest="worker_cmd", metavar="{clients,allow,remove}")
    ws.add_parser("clients", help="List the phones that are allowed, and those waiting for approval")
    allow = ws.add_parser("allow", help="Allow a waiting phone, after comparing its code with the phone's screen")
    allow.add_argument("code", help="the 16-digit code the phone shows (quote it if you keep the spaces)")
    allow.add_argument("--pubkey", help="the phone's public key, if it is not in the waiting list")
    remove = ws.add_parser("remove", help="Stop allowing a phone, or drop it from the waiting list")
    remove.add_argument("code")

    b = subparsers.add_parser("backlog", help="List or dispatch backlog items through the agent worktree pipeline")
    bs = b.add_subparsers(dest="backlog_cmd")
    bs.add_parser("list", help="List backlog items")
    r = bs.add_parser("dispatch", help="Run one item with a coding agent in an isolated worktree")
    r.add_argument("item", help="number, short id or file name from `horus backlog list`")
    r.add_argument("--agent", default="claude", choices=dispatch.AGENTS)
    r.add_argument("--repo", default="horus")
    r.add_argument("--wait", action="store_true", help="Block until the receipt is ready")
    b.set_defaults(func=_backlog)
