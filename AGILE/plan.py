"""Compatibility entry point for the installed HORUS planning engine."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

HOME = Path(__file__).resolve().parent
sys.path.insert(0, str(HOME.parent / "src"))
from horus.agile.plan import (  # noqa: F401 - preserve the standalone planner API
    FIELDS,
    LOCK_SHA,
    advise,
    brief,
    check,
    complete_links,
    decode,
    digest,
    flags_for,
    inspect,
    load,
    report,
    require,
    story_key,
)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    commands = ap.add_subparsers(dest="cmd", required=True)
    commands.add_parser("check", help="Validate the roadmap and DNA policy lock")
    commands.add_parser("list", help="Show the planned sequence only")
    b = commands.add_parser("brief", help="Print one proposed handoff in JSON")
    b.add_argument("story")
    n = commands.add_parser("next", help="Find a review focus, never dispatch")
    n.add_argument("--snapshot", type=Path, help="Trusted offline SQLite backup, never a running database")
    n.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    cards, lock = load()
    if args.cmd == "check":
        print(
            f"PASS {len(cards)} cards, {len({c['sprint'] for c in cards.values()})} sprints, "
            "acyclic dependencies and pinned DNA policy. Product checks NOT_RUN."
        )
    elif args.cmd == "list":
        for k, c in cards.items():
            print(f"{k}  S{c['sprint']}  {c['priority']}  {c['title']}  [{c['repo']}]")
    elif args.cmd == "brief":
        require(args.story in cards, "unknown story")
        print(json.dumps(brief(cards[args.story]), ensure_ascii=False, indent=2))
    else:
        r = inspect(cards, lock, args.snapshot) if args.snapshot else report(cards, lock)
        if args.json:
            print(json.dumps(r, indent=2))
        else:
            print(r["source"] + " | planning only | no execution authority")
            if not args.snapshot:
                print("No live progress inferred. Reconcile TASKS.md and active assignments first.")
            if r["observed_busy"]:
                print("Existing writer observed. Check ownership and lease before any work.")
            if r["focus"]:
                key = r["focus"]
                print(r["rows"][key]["signal"], key, cards[key]["title"])
                print(cards[key]["entry"])
            else:
                print("No new focus. Inspect holds, existing work and recorded evidence.")
            for key, row in r["rows"].items():
                deps = ",".join(row["missing"])
                print(key, row["signal"], "needs " + deps if deps else "")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, OSError, RecursionError) as exc:
        sys.exit("BLOCKED " + str(exc))
