# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""`horus logrecords`: reconstruct intent from saved chat and development logs. Reads files; runs nothing in them."""

from __future__ import annotations

import argparse
import json
import sys
from importlib import resources
from pathlib import Path


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    p = subparsers.add_parser("logrecords", help="Reconstruct intent, decisions and reusable prompts from saved chat logs")
    sub = p.add_subparsers(dest="logrecords_action", required=True)
    a = sub.add_parser("analyze", help="Read logs and write records, refined prompts and a manifest")
    a.add_argument("files", nargs="+")
    a.add_argument("--out", required=True, help="New or empty folder for the result")
    a.add_argument("--notes", help="JSON with breaks, intents and capabilities a person has read")
    a.add_argument("--json", action="store_true")
    v = sub.add_parser("verify", help="Recheck a written result: digests, stage chain, schema, line accounting")
    v.add_argument("folder")
    t = sub.add_parser("template", help="Print the blank analysis template")
    t.set_defaults(logrecords_action="template")
    p.set_defaults(func=_handle)


def _handle(args: argparse.Namespace) -> int:
    from horus.logrecords import bundle, source

    if args.logrecords_action == "template":
        print(resources.files("horus.logrecords").joinpath("template.md").read_text(encoding="utf-8"), end="")
        return 0
    if args.logrecords_action == "verify":
        problems = bundle.verify(args.folder)
        print("\n".join(problems) if problems else "OK: digests, stage chain, schema and line accounting all match")
        return 1 if problems else 0
    try:
        notes = json.loads(Path(args.notes).read_text(encoding="utf-8")) if args.notes else None
        result = bundle.analyze([source.read(f) for f in args.files], notes)
        manifest = bundle.write(result, args.out)
    except (OSError, ValueError) as exc:
        print(f"horus logrecords: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(manifest, indent=2, sort_keys=True))
    else:
        for s in result["stages"]:
            print(f"{s['status']:9} {s['stage']:22} {s['detail']}")
        print(f"Wrote {args.out}")
    return 1 if result["schema_errors"] or any(c["unaccounted"] for c in result["coverage"]) else 0
