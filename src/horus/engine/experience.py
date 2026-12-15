# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Experience publication: write a structured, reviewable experience record.

Records are candidates only — promotion to trusted knowledge is a separate,
human/THOTH-governed step (per HORUS spec: never auto-promote conversations).
"""

from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any


def git_patch(repo: Path) -> str:
    try:
        out = subprocess.run(["git", "-C", str(repo), "diff"], capture_output=True, text=True, timeout=30)
        return out.stdout
    except Exception:
        return ""


def publish(
    experience_dir: Path,
    *,
    objective: str,
    repo: Path,
    model: str,
    provider: str,
    stats: Any,
    verification: dict[str, Any],
    session_path: Path | None = None,
    notes: str = "",
) -> Path:
    experience_dir = Path(experience_dir)
    experience_dir.mkdir(parents=True, exist_ok=True)
    record = {
        "schema": "horus.experience.v1",
        "ts": time.time(),
        "objective": objective,
        "repo": str(repo),
        "model": model,
        "provider": provider,
        "harness": "horus-engine",
        "failure_class": getattr(stats, "failure_class", ""),
        "stats": stats.__dict__ if hasattr(stats, "__dict__") else dict(stats),
        "patch": git_patch(repo),
        "verification": verification,
        "session": str(session_path) if session_path else None,
        "notes": notes,
        "trusted": False,  # candidate only; promotion is governed elsewhere
    }
    name = f"exp-{time.strftime('%Y%m%dT%H%M%S')}-{abs(hash(objective)) % 10**8:08x}.json"
    path = experience_dir / name
    path.write_text(json.dumps(record, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return path
