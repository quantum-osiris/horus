# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""`horus memory ...` CLI subcommand registration via horus.cli modular hook."""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from typing import Any

from horus.db import connect, init_db
from horus.memory.models import MEMORY_CATEGORIES
from horus.memory.service import (
    add_memory,
    get_history,
    list_stale_memories,
    register_memory_pre_work_retriever,
    revalidate_memory,
    search_memory,
)


def _emit(payload: Any) -> None:
    print(json.dumps(payload, indent=2, sort_keys=True))


def _cmd_add(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            entry = add_memory(
                conn,
                category=args.category,
                title=args.title,
                content=args.content,
                source_ref=args.source_ref,
                tags=args.tags,
                confidence=args.confidence,
                status=args.status,
                stale_after_s=args.stale_after_s,
                actor_id=args.actor_id,
            )
        except (ValueError, json.JSONDecodeError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(entry)
        if args.json:
            _emit(payload)
        else:
            print(f"Added memory {entry.id} [{entry.category}] status={entry.status}: {entry.title}")
        return 0
    finally:
        conn.close()


def _cmd_search(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            categories = [args.category] if args.category else None
            hits = search_memory(
                conn,
                args.query,
                categories=categories,
                limit=args.limit,
                token_budget=args.token_budget,
                include_stale=not args.exclude_stale,
                include_fixtures=bool(args.include_fixtures),
            )
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {
            "query": args.query,
            "count": len(hits),
            "hits": [asdict(h) for h in hits],
        }
        if args.json:
            _emit(payload)
        else:
            print(f"Memory search ({len(hits)} hit(s) for {args.query!r}):")
            for h in hits:
                stale_tag = " [STALE]" if h.is_stale else ""
                print(
                    f"  - {h.id} [{h.category}]{stale_tag} score={h.score:.6f} "
                    f"(bm25f={h.bm25f_score:.4f}, rrf={h.rrf_score:.6f}): {h.title}"
                )
        return 0
    finally:
        conn.close()


def _cmd_stale(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            categories = [args.category] if args.category else None
            entries = list_stale_memories(conn, categories=categories)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = {
            "count": len(entries),
            "entries": [asdict(e) for e in entries],
        }
        if args.json:
            _emit(payload)
        else:
            print(f"Stale memory entries ({len(entries)}):")
            for e in entries:
                print(f"  - {e.id} [{e.category}] updated_at={e.updated_at}: {e.title}")
        return 0
    finally:
        conn.close()


def _cmd_revalidate(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        try:
            kwargs: dict[str, Any] = {
                "note": args.note or "",
                "content": args.content,
                "confidence": args.confidence,
                "actor_id": args.actor_id,
            }
            if args.stale_after_s is not None:
                kwargs["stale_after_s"] = args.stale_after_s
            entry = revalidate_memory(conn, args.entry_id, **kwargs)
        except ValueError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

        payload = asdict(entry)
        if args.json:
            _emit(payload)
        else:
            print(
                f"Revalidated memory {entry.id}: status={entry.status} "
                f"revalidated_at={entry.revalidated_at}"
            )
        return 0
    finally:
        conn.close()


def _cmd_history(args: argparse.Namespace) -> int:
    db_path = init_db(args.db)
    conn = connect(db_path)
    try:
        events = get_history(conn, entry_id=args.entry_id, limit=args.limit)
        payload = {
            "entry_id": args.entry_id,
            "count": len(events),
            "events": [ev.to_dict() for ev in events],
        }
        if args.json:
            _emit(payload)
        else:
            print(f"Memory audit history ({len(events)} event(s)):")
            for ev in events:
                print(
                    f"  - {ev.created_at} [{ev.event}] entry={ev.entry_id} "
                    f"actor={ev.actor_id or 'unknown'} deleted={ev.is_deleted}"
                )
        return 0
    finally:
        conn.close()


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    """Register `horus memory ...` subcommands onto the root HORUS parser."""
    register_memory_pre_work_retriever()

    p_mem = subparsers.add_parser(
        "memory",
        help="Persistent 8-category institutional memory, BM25F+FTS5+RRF search, and audit history",
    )
    mem_sub = p_mem.add_subparsers(dest="memory_command", required=True)

    p_add = mem_sub.add_parser("add", help="Add an institutional memory entry")
    p_add.add_argument("--category", required=True, choices=MEMORY_CATEGORIES, help="Memory category")
    p_add.add_argument("--title", required=True, help="Entry title")
    p_add.add_argument("--content", required=True, help="Entry content")
    p_add.add_argument("--source-ref", default="", help="Optional source file or receipt reference")
    p_add.add_argument("--tags", default="", help="Comma-separated tags or JSON array")
    p_add.add_argument("--confidence", type=float, default=1.0, help="Confidence score in [0.0, 1.0]")
    p_add.add_argument(
        "--status",
        choices=("active", "stale"),
        default="active",
        help="Initial status",
    )
    p_add.add_argument("--stale-after-s", type=int, default=None, help="Staleness TTL in seconds")
    p_add.add_argument("--actor-id", default="operator", help="Audit actor identifier")
    p_add.add_argument("--db", default=None, help="Path to SQLite database")
    p_add.add_argument("--json", action="store_true", help="Emit JSON output")
    p_add.set_defaults(func=_cmd_add)

    p_search = mem_sub.add_parser("search", help="Search institutional memory via BM25F + FTS5 + RRF")
    p_search.add_argument("query", help="Search query string")
    p_search.add_argument("--category", default=None, choices=MEMORY_CATEGORIES, help="Filter category")
    p_search.add_argument("--limit", type=int, default=5, help="Max results")
    p_search.add_argument("--token-budget", type=int, default=1200, help="Token budget cap")
    p_search.add_argument("--exclude-stale", action="store_true", help="Exclude stale entries")
    p_search.add_argument(
        "--include-fixtures",
        action="store_true",
        help="Include fixture_driven memory entries (excluded by default)",
    )
    p_search.add_argument("--db", default=None, help="Path to SQLite database")
    p_search.add_argument("--json", action="store_true", help="Emit JSON output")
    p_search.set_defaults(func=_cmd_search)

    p_stale = mem_sub.add_parser("stale", help="List stale institutional memory entries")
    p_stale.add_argument("--category", default=None, choices=MEMORY_CATEGORIES, help="Filter category")
    p_stale.add_argument("--db", default=None, help="Path to SQLite database")
    p_stale.add_argument("--json", action="store_true", help="Emit JSON output")
    p_stale.set_defaults(func=_cmd_stale)

    p_reval = mem_sub.add_parser("revalidate", help="Revalidate a stale memory entry")
    p_reval.add_argument("entry_id", help="Memory entry ID")
    p_reval.add_argument("--note", default="", help="Revalidation audit note")
    p_reval.add_argument("--content", default=None, help="Optional updated content")
    p_reval.add_argument("--confidence", type=float, default=None, help="Optional updated confidence")
    p_reval.add_argument("--stale-after-s", type=int, default=None, help="Optional updated TTL")
    p_reval.add_argument("--actor-id", default="operator", help="Audit actor identifier")
    p_reval.add_argument("--db", default=None, help="Path to SQLite database")
    p_reval.add_argument("--json", action="store_true", help="Emit JSON output")
    p_reval.set_defaults(func=_cmd_revalidate)

    p_hist = mem_sub.add_parser("history", help="Inspect Mem0-style memory mutation audit history")
    p_hist.add_argument("entry_id", nargs="?", default=None, help="Optional memory entry ID")
    p_hist.add_argument("--limit", type=int, default=50, help="Max recent events when entry_id omitted")
    p_hist.add_argument("--db", default=None, help="Path to SQLite database")
    p_hist.add_argument("--json", action="store_true", help="Emit JSON output")
    p_hist.set_defaults(func=_cmd_history)
