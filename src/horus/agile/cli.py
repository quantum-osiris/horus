# SPDX-License-Identifier: Apache-2.0
"""Read-only Agile CLI. No DB bootstrap, scheduler writes or implicit approvals."""

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from . import build_board, handoff


def _status(doc: dict) -> list[str]:
    lines = [f"Evidence source — {doc['source']}. Planning only. No execution authority."]
    if doc["source"] == "roadmap only":
        lines.append("Operational progress unknown. Inspect the project and existing work first.")
    if doc["observed_busy"]:
        lines.append("Existing writer observed. Confirm ownership before any new assignment.")
    lines.append(f"Board-wide review focus — {doc['focus'] or 'none'}")
    return lines


def _story(s: dict) -> str:
    needs = ", ".join(s["missing"])
    return f"{s['id']}  {s['priority']}  {s['signal']}  {s['title']} [{s['repo']}]" + (
        f"  | needs {needs}" if needs else ""
    )


def render(doc: dict) -> str:
    """Portable plain Markdown for any coding agent."""
    kind = doc["schema"].split(".")[2]
    if kind == "practice":
        lines = [
            "# DNA-Lang triage practice",
            "Offline only. No qualification or access is awarded.",
            "Signal choices — " + ", ".join(doc["choices"]),
        ]
        for n, item in enumerate(doc["cases"], 1):
            lines.append(f"{n}. {item['scenario']}")
            if doc["scored"]:
                lines.append(f"   Your signal {item['answer']} | policy {item['expected']}")
        lines.append(
            f"Score {doc['correct']}/{len(doc['cases'])}"
            if doc["scored"]
            else "Run horus agile practice --answers with one comma-separated signal per case."
        )
    elif kind == "board":
        lines = ["# HORUS sprint board", *_status(doc)]
        for group in doc["sprints"]:
            count = (
                f"{group['done_count']} recorded" if doc["source"] != "roadmap only" else "unknown progress"
            )
            lines.extend(["", f"## Sprint {group['sprint']} — {group['name']} ({count})"])
            lines.extend("- " + _story(s) for s in doc["stories"] if s["sprint"] == group["sprint"])
    elif kind == "sprint":
        lines = [
            f"# Sprint {doc['sprint']} — {doc['name']}",
            *_status(doc),
            "",
            "## Exit demonstration",
            doc["demo"],
        ]
        for s in doc["stories"]:
            lines.extend(
                [
                    "",
                    "## " + _story(s),
                    s["user_story"],
                    "",
                    f"**{s['assessment']}** — {s['observed']}",
                    "",
                    s["next_check"],
                    "",
                    f"Agent brief — `horus agile onboard {s['id']}`",
                ]
            )
    else:
        s = doc["story"]
        lines = [
            f"# {s['id']} — {s['title']} / {doc['role']}",
            *_status(doc),
            "",
            _story(s),
            f"Sprint {s['sprint']} | Owner — {s['owner']} | Dependencies — {', '.join(s['depends']) or 'none'}",
            "",
            s["user_story"],
            s["outcome"],
            "",
            "## Assignment",
            doc["assignment"],
            *["- " + line for line in doc["rules"]],
            "",
            "## Inspection areas only",
            *[f"- `{p}`" for p in s["scope"]],
            "",
            "## Local assessment",
            s["observed"],
            "",
            "## First check",
            s["entry"],
            "",
            "## Next independent check",
            s["next_check"],
            "",
            "## Required evidence",
            *[f"- {r['id']} — {r['behavior']}" for r in s["requirements"]],
            "",
            "## Rollback",
            s["rollback"],
            "",
            "## Sprint demonstration",
            doc["demo"],
            "",
            "## Planning references",
            f"Story key `{s['story_key']}`",
            f"Roadmap SHA-256 `{doc['roadmap_sha256']}`",
            f"DNA policy lock SHA-256 `{doc['policy_sha256']}`",
            f"Guide SHA-256 `{doc['guide_sha256']}`",
        ]
    return "\n".join(lines)


def run(args: argparse.Namespace) -> int:
    try:
        if args.action == "practice":
            answers = None if args.answers is None else [a.strip().upper() for a in args.answers.split(",")]
            doc = handoff.practice(args.repo, answers)
        else:
            doc = build_board(args.repo, snapshot=args.snapshot)
            if args.action == "sprint":
                doc = handoff.sprint(doc, handoff.guide(args.repo, doc), args.number)
            elif args.action == "onboard":
                doc = handoff.onboard(doc, handoff.guide(args.repo, doc), args.key, args.role)
        print(json.dumps(doc, indent=2, ensure_ascii=False) if args.json else render(doc))
        return int(doc.get("scored", False) and doc["correct"] < len(doc["cases"]))
    except (ValueError, TypeError, KeyError, AttributeError, OSError, RecursionError, sqlite3.Error) as exc:
        print("BLOCKED", ascii(str(exc)), file=sys.stderr)
        return 2


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    parent = subparsers.add_parser(
        "agile", help="Inspect sprints, prepare agent handoffs and practice DNA-Lang triage"
    )
    commands = parent.add_subparsers(dest="action", required=True)
    for action, help_text in (
        ("board", "Show story signals and dependencies"),
        ("sprint", "Review sprint goals"),
        ("onboard", "Brief an agent for one role"),
        ("practice", "Practice offline triage"),
    ):
        sub = commands.add_parser(action, help=help_text)
        sub.add_argument(
            "--repo", type=Path, default=Path.cwd(), help="Checkout containing AGILE (defaults to cwd)"
        )
        sub.add_argument("--json", action="store_true")
        if action != "practice":
            sub.add_argument("--snapshot", type=Path, help="Trusted, standalone, closed SQLite backup only")
        if action == "sprint":
            sub.add_argument("number", type=int)
        elif action == "onboard":
            sub.add_argument("key")
            sub.add_argument("--role", choices=handoff.ROLES, default="implementer")
        elif action == "practice":
            sub.add_argument("--answers", help="Comma-separated signals in exercise order")
        sub.set_defaults(func=run)
