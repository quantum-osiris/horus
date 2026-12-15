# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus dataset ...` CLI subcommand registration via horus.cli modular hook."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from horus.datasets.exporter import VALID_EXPORT_MODES, export_dataset
from horus.db import connect, init_db


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_export(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            summary = export_dataset(
                conn,
                args.out,
                mode=args.mode,
                include_fixtures=args.include_fixtures,
            )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        if args.json:
            _emit(summary)
        else:
            print(
                f"Exported {summary['exported_count']}/{summary['total_candidates']} "
                f"record(s) [{summary['mode']} / {summary['learning_paradigm']}] -> {summary['out_path']} "
                f"(excluded={summary['excluded_count']}, include_fixtures={summary['include_fixtures']})"
            )
        return 0
    finally:
        conn.close()


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus dataset ...` subcommands onto the root HORUS parser."""
    p_ds = subparsers.add_parser(
        "dataset",
        help="Experience extraction and JSONL dataset preparation (contextual vs SFT/RL)",
    )
    ds_sub = p_ds.add_subparsers(dest="dataset_command", required=True)

    p_exp = ds_sub.add_parser(
        "export",
        help="Export institutional memory (contextual) or NeMo-aligned SFT/RL rollouts (JSONL)",
    )
    p_exp.add_argument("--out", required=True, help="Output JSONL file path")
    p_exp.add_argument(
        "--mode",
        choices=VALID_EXPORT_MODES,
        default="contextual",
        help="contextual = prompt injection; sft_rl = parameter adaptation trajectories",
    )
    p_exp.add_argument(
        "--include-fixtures",
        action="store_true",
        help="Include fixture_driven / unverified rows (excluded by default in sft_rl)",
    )
    p_exp.add_argument("--db", default=None, help="Path to SQLite database")
    p_exp.add_argument("--json", action="store_true", help="Emit JSON summary")
    p_exp.set_defaults(func=_cmd_export)
