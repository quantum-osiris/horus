"""Backlog items (dev logs, prompts, specs) that can be dispatched through the agent pipeline."""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Dict, List

TEXT_SUFFIXES = {".md", ".txt", ".py", ".patch", ".diff", ".json", ".yaml", ".yml", ".toml"}
MAX_ITEM_BYTES = 30_000


def backlog_dirs() -> List[Path]:
    env = os.environ.get("HORUS_BACKLOG_DIRS")
    if env:
        return [Path(p).expanduser() for p in env.split(os.pathsep) if p]
    home = Path.home()
    dirs = [home / "src" / "quantum-osiris" / "horus" / "AGILE" / "Backlog"]
    attic = home / "_osiris_attic"
    if attic.is_dir():
        dirs += sorted(attic.glob("*/AGILE/Backlog"))
    return dirs


def list_items() -> List[Dict[str, object]]:
    items: List[Dict[str, object]] = []
    seen: set = set()
    for d in backlog_dirs():
        if not d.is_dir():
            continue
        for f in sorted(d.iterdir()):
            if not f.is_file() or f.suffix.lower() not in TEXT_SUFFIXES or ":Zone.Identifier" in f.name:
                continue
            digest = hashlib.sha256(f.read_bytes()).hexdigest()
            if digest in seen:  # the same file copied into several attic snapshots
                continue
            seen.add(digest)
            items.append({"n": len(items) + 1, "id": digest[:12], "name": f.name,
                          "dir": str(d), "bytes": f.stat().st_size})
    return items


def resolve_item(ref: str) -> Path:
    """Find an item by number, short id or exact file name."""
    for it in list_items():
        if ref in (str(it["n"]), it["id"], it["name"]):
            return Path(str(it["dir"])) / str(it["name"])
    raise KeyError(ref)


def item_prompt(path: Path) -> str:
    text = path.read_bytes()[:MAX_ITEM_BYTES].decode("utf-8", errors="replace")
    return (f"Implement the following backlog item ({path.name}) in this repository. "
            "Make the smallest complete change, add or update tests, and do not push.\n\n" + text)
