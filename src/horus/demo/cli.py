# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus demo ...` CLI subcommand registration via horus.cli modular hook."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from horus.demo.e2e import run_section15_demo


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_section15(args: argparse.Namespace) -> int:
    try:
        report = run_section15_demo(
            db_path=args.db,
            provider=args.provider,
            verify_fixture_guard=args.verify_fixture_guard,
            keep_db=args.keep_db,
            allow_gpu_contend=args.allow_gpu_contend,
        )
    except Exception as exc:
        if args.json:
            _emit({"status": "failed", "error": str(exc)})
        else:
            print(f"ERROR: Section 15 demo failed: {exc}", file=sys.stderr)
        return 2

    if args.json:
        _emit(report)
    else:
        print(
            f"HORUS Section 15 Demo PASSED (provider={report['provider']}, "
            f"subprocesses={report['subprocess_count']}, db={report['db_path']})"
        )
        print(
            f"  THOTH: course={report['thoth']['course_slug']} degree={report['thoth']['degree_id']} "
            f"({report['thoth']['degree_tier']})"
        )
        print(
            f"  Credentials: earned={report['credentials_earned']} "
            f"authorship={report['submission_authorship']} grading={report['grading']}"
        )
        if not report["credentials_earned"]:
            print(f"  NOTE: {report['credential_note']}")
        print(
            f"  Workforce: agent={report['workforce']['agent_id']} "
            f"stage={report['workforce']['final_lifecycle_stage']} "
            f"hire_tier={report['workforce']['hire_tier']} "
            f"eval_link={report['workforce']['professional_experience_eval_id']}"
        )
        print(
            f"  Memory & Datasets: seeded={report['memory']['seeded_count']} "
            f"pre_work_hits={len(report['memory']['pre_work_retrieved_ids'])} "
            f"contextual={report['datasets']['contextual']['exported_count']} "
            f"sft_rl={report['datasets']['sft_rl']['exported_count']} "
            f"(excluded={report['datasets']['sft_rl']['excluded_count']})"
        )
        if report["fixture_guard"].get("executed"):
            print(
                f"  Fixture Guard: qualify_blocked_rc={report['fixture_guard']['qualify_blocked_rc']}, "
                f"hire_blocked_rc={report['fixture_guard']['hire_blocked_rc']}"
            )
    return 0


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus demo ...` subcommands onto the root HORUS parser."""
    p_demo = subparsers.add_parser(
        "demo",
        help="End-to-end HORUS vertical slice demonstrations",
    )
    demo_sub = p_demo.add_subparsers(dest="demo_command", required=True)

    p_sec15 = demo_sub.add_parser(
        "section15",
        help="Run Section 15 multi-subprocess E2E demo (THOTH + Workforce + Memory + Datasets + Fixture Guard)",
    )
    p_sec15.add_argument("--db", default=None, help="Path to SQLite database")
    p_sec15.add_argument(
        "--provider",
        choices=("deterministic", "ollama"),
        default="deterministic",
        help=(
            "deterministic: CPU-only, grades reference solutions labelled as test fixtures "
            "(no credentials); ollama: model-authored submissions (can earn credentials)"
        ),
    )
    p_sec15.add_argument(
        "--verify-fixture-guard",
        dest="verify_fixture_guard",
        action="store_true",
        default=True,
        help="Verify fixture_driven outputs cannot earn verified credentials or production hires (default: enabled)",
    )
    p_sec15.add_argument(
        "--skip-fixture-guard",
        dest="verify_fixture_guard",
        action="store_false",
        help="Skip negative fixture-guard verification",
    )
    p_sec15.add_argument(
        "--keep-db",
        action="store_true",
        help="Retain auto-created temporary SQLite database after demo completes",
    )
    p_sec15.add_argument(
        "--allow-gpu-contend",
        action="store_true",
        help="Allow Ollama GPU contention when --provider ollama is used",
    )
    p_sec15.add_argument("--json", action="store_true", help="Emit JSON summary report")
    p_sec15.set_defaults(func=_cmd_section15)
