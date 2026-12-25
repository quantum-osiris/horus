# SPDX-License-Identifier: Apache-2.0
"""Read-only project planning shared by the console, workbench and agent briefs."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from . import plan


def build_board(repo: Path, *, db: sqlite3.Connection | None = None, snapshot: Path | None = None) -> dict:
    """Count only exact, linked story evidence, independent of human task notes."""
    if db is not None and snapshot is not None:
        raise ValueError("choose one evidence source")
    cards, lock, names, digest = plan.load_project(Path(repo) / "AGILE")
    if snapshot is not None:
        result = plan.inspect(cards, lock, snapshot)
    elif db is not None:
        # All status and evidence reads must agree on one SQLite snapshot.
        # Never commit or roll back a caller-owned transaction.
        own = not db.in_transaction
        if own:
            db.execute("BEGIN")
        try:
            result = plan.report(cards, lock, db)
            result["source"] = "project database"
        finally:
            if own and db.in_transaction:
                db.execute("ROLLBACK")
    else:
        result = plan.report(cards, lock)
    rows = result.pop("rows")
    stories = [dict(card, story_key=plan.story_key(card), **rows[key]) for key, card in cards.items()]
    unknown = sum(s["signal"] == "INSPECT" for s in stories)
    sprints = []
    for index, name in enumerate(names, 1):
        group = [s for s in stories if s["sprint"] == index]
        sprints.append(
            {
                "sprint": index,
                "name": name,
                "story_count": len(group),
                "done_count": sum(s["signal"] == "RECORDED" for s in group),
            }
        )
    return dict(
        result,
        observed_count=len(stories) - unknown,
        unknown_count=unknown,
        schema="horus.agile.board.v1",
        roadmap_sha256=digest,
        policy_sha256=plan.LOCK_SHA,
        dna_source_sha256=lock["source_sha256"],
        total_count=len(stories),
        done_count=sum(s["done_count"] for s in sprints),
        sprints=sprints,
        stories=stories,
    )
