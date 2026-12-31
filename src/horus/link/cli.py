# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus link`: serve paired phones without the console."""

from __future__ import annotations

import argparse
import errno
import sys

from horus import link
from horus.link.usb import UsbTunnel


def _run(args: argparse.Namespace) -> int:
    if args.list:
        for device_id, d in link.devices().items():
            print(f"{device_id}  {d['name']}  paired {d['paired_at']}")
        return 0
    if args.unpair:
        print("Removed." if link.unpair(args.unpair) else "No such device.")
        return 0
    repos = args.repo or ["."]
    bind_host = str(getattr(args, "host", None) or "127.0.0.1")
    use_tailscale = bool(getattr(args, "tailscale", False))
    try:
        server = link.LinkServer(repos, port=args.port, host=bind_host)
    except OSError as exc:
        if args.pair and exc.errno == errno.EADDRINUSE and link.serving(args.port):
            print(link.pairing_text())  # the link already running reads the code from its file
            return 0
        print(f"Cannot serve {bind_host}:{args.port}: {exc}", file=sys.stderr)
        return 1
    extra_servers: list[link.LinkServer] = []
    if use_tailscale:
        for ts_ip in link.discover_tailscale_ipv4():
            if ts_ip == bind_host:
                continue
            try:
                ts_srv = link.LinkServer(repos, port=args.port, host=ts_ip).start()
                extra_servers.append(ts_srv)
                print(f"HORUS link also bound on private Tailscale {ts_ip}:{args.port}.", flush=True)
            except OSError as exc:
                print(f"Tailscale bind {ts_ip}:{args.port} skipped: {exc}", file=sys.stderr)
    if args.pair or (not link.devices() and sys.stdout.isatty()):  # a service has no one to show a code to
        print(link.pairing_text())
    print(f"HORUS link ready on {bind_host}:{args.port}. Ctrl+C stops it.", flush=True)
    if args.usb or args.usb_port:
        UsbTunnel({link.PHONE_PORT: args.port, **{p: p for p in args.usb_port or []}}).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for extra in extra_servers:
            extra.stop()
        server.server_close()
        if server.sessions is not None:
            server.sessions.close()
    return 0


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("link", help="Serve your paired phone over an encrypted link")
    p.add_argument("--repo", action="append", help="Repository the phone may work in (repeatable)")
    p.add_argument("--host", default="127.0.0.1", help="Loopback or Tailscale 100.64.0.0/10 bind address")
    p.add_argument("--port", type=int, default=link.LINK_PORT)
    p.add_argument("--tailscale", action="store_true", help="Also bind detected private Tailscale 100.64.0.0/10 interface for cellular sync")
    p.add_argument("--pair", action="store_true", help="Show a new pairing code")
    p.add_argument("--list", action="store_true", help="List paired devices")
    p.add_argument("--unpair", metavar="ID", help="Remove a paired device")
    p.add_argument("--usb", action="store_true", help="Also reach a plugged-in phone over its USB cable")
    p.add_argument("--usb-port", type=int, action="append", metavar="PORT",
                   help="Another local port the plugged-in phone may reach (repeatable; implies --usb)")
    p.set_defaults(func=_run)
