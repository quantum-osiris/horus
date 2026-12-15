# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Measured model operating profiles (VE4).

Values below are MEASURED on Node Beta (RTX 5070 12GB, 24-core Ultra 9 290HX) during the
2026-12-14/15 qualification campaign — not fabricated. Each profile records the settings
that produced verified task completions. Profiles are configuration only: no weights were
modified (Modelfile num_ctx/temperature changes are runtime config, not fine-tuning).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

# Measured 2026-12-14 campaign (see upstream-agents/campaign/VE0-RECOVERY.md and
# qualification/results2/). success = visible+hidden held-out tests pass, tests unmodified.
PROFILES: dict[str, dict[str, Any]] = {
    "qwen3-8b-16k": {
        "runtime": "ollama",
        "digest": "f6aba21a1ed5",
        "task_types": ["software_repair", "feature_implementation_small", "repository_analysis"],
        "context": {"num_ctx": 16384, "repository_budget_chars": 12000, "repo_map_max_chars": 6000},
        "generation": {"temperature": 0.1, "num_predict": 4096, "think": False},
        "tools": {"invocation": "native+json-fallback", "max_turns": 25},
        "editing": {"preferred": "apply_edit (SEARCH/REPLACE fuzzy)", "fallback": "write_file (guarded)"},
        "execution": {"cmd_timeout_s": 120, "retry_nudges": 3},
        "measured": {
            "engine_with_files": "5/5 tasks pass (stats 98s, slug 52s, pager 45s, refactor 369s, nochange 28s)",
            "engine_no_files": "2/3 (pager fail)",
            "known_limit": "multi-hunk edits on files >150 lines thrash (VE5 real-repo attempts)",
        },
    },
    "qwen25c-7b-16k": {
        "runtime": "ollama",
        "digest": "a9e0914660fb",
        "task_types": ["code_generation", "test_writing"],
        "context": {"num_ctx": 16384},
        "generation": {"temperature": 0.1, "think": False},
        "tools": {"invocation": "fenced-json-blocks (parsed by engine fallback)"},
        "measured": {"note": "emits tool calls as ```json blocks; native tool_calls unused; weaker at multi-step repair"},
    },
    "qiskit-coder:14b": {
        "runtime": "ollama",
        "digest": "a9d7a32dbcb7",
        "context": {"num_ctx": 16384},
        "generation": {"temperature": 0.1, "think": False},
        "measured": {"note": "14B edits on >150-line files produced syntactically broken hunks (VE5 attempt); not better than qwen3-8b at this size"},
    },
}

DEFAULT_PROFILE: dict[str, Any] = {
    "temperature": 0.1, "num_ctx": 16384, "num_predict": 4096, "think": False, "max_turns": 25,
}


def get_profile(model: str, profiles_path: Path | None = None) -> dict[str, Any]:
    """Return merged profile for `model` (defaults + built-in + optional profiles.json)."""
    merged = dict(DEFAULT_PROFILE)
    merged.update({k: v for k, v in PROFILES.get(model, {}).get("generation", {}).items()})
    if model in PROFILES:
        merged["context"] = PROFILES[model].get("context", {})
    if profiles_path and Path(profiles_path).exists():
        data = json.loads(Path(profiles_path).read_text(encoding="utf-8"))
        merged.update(data.get(model, {}))
    return merged
