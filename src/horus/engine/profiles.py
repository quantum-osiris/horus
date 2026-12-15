# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Measured local-model operating profiles for HORUS engine execution.

Adapted from horus-engine (VE4 commit eba2f70, Apache-2.0) and updated with
Post-H7 measurements. Profiles remain empirical configuration hints — never
substituted for independent runtime qualification or held-out grading.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from horus.inference.ollama import normalize_model_name

PROFILES: dict[str, dict[str, Any]] = {
    "qwen3-8b-16k": {
        "runtime": "ollama",
        "digest": "f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5",
        "task_types": [
            "software_repair",
            "feature_implementation_small",
            "repository_analysis",
            "computer_use_tool_selection",
        ],
        "context": {
            "num_ctx": 16384,
            "repository_budget_chars": 12000,
            "repo_map_max_chars": 6000,
        },
        "generation": {"temperature": 0.1, "num_predict": 4096, "think": False},
        "tools": {"invocation": "native+json-fallback", "max_turns": 25},
        "editing": {"preferred": "apply_edit (SEARCH/REPLACE fuzzy)", "fallback": "write_file (guarded)"},
        "execution": {"cmd_timeout_s": 120, "retry_nudges": 3},
        "measured": {
            "engine_with_files": "5/5 VE4 diagnostic tasks pass (stats 98s, slug 52s, pager 45s, refactor 369s, nochange 28s)",
            "engine_no_files": "2/3 (pager fail)",
            "known_limit": "pre-remediation multi-hunk Python edits risked indent drift; AST refusal guard applied in S3",
        },
    },
    "qwen25c-7b-16k": {
        "runtime": "ollama",
        "digest": "a9e0914660fbb802",
        "task_types": ["code_generation", "test_writing"],
        "context": {"num_ctx": 16384},
        "generation": {"temperature": 0.1, "think": False},
        "tools": {"invocation": "fenced-json-blocks (parsed by engine fallback)"},
        "measured": {"note": "emits tool calls as ```json blocks; native tool_calls unused; weaker at multi-step repair"},
    },
    "qiskit-coder:14b": {
        "runtime": "ollama",
        "digest": "a9d7a32dbcb71d953f2d434e94492d6e7d0e6de3e9989600fd17d0fe97477fb5",
        "task_types": ["software_repair", "telemetry_parsing", "test_authoring"],
        "context": {"num_ctx": 16384},
        "generation": {"temperature": 0.1, "num_predict": 4096, "think": False},
        "tools": {"invocation": "native+json-fallback", "max_turns": 25},
        "measured": {
            "h6_h7_exam": "0.9877 (80/81 python-foundations-final); Task 1 parser fixed 6/6 with retrieved memory",
            "known_limit": "~11.5 GiB VRAM residency on 12 GiB GPU; pre-remediation indent drift observed before S3 AST guard",
        },
    },
}

DEFAULT_PROFILE: dict[str, Any] = {
    "temperature": 0.1,
    "num_ctx": 16384,
    "num_predict": 4096,
    "think": False,
    "max_turns": 25,
}


def get_profile(model: str, profiles_path: Path | None = None) -> dict[str, Any]:
    """Return merged operating profile for `model` (handles optional ':latest' suffix)."""
    merged = dict(DEFAULT_PROFILE)
    norm = normalize_model_name(model)
    matched_key = model if model in PROFILES else (norm if norm in PROFILES else None)
    if matched_key is not None:
        entry = PROFILES[matched_key]
        merged.update({k: v for k, v in (entry.get("generation") or {}).items()})
        if "tools" in entry and isinstance(entry["tools"], dict) and "max_turns" in entry["tools"]:
            merged["max_turns"] = entry["tools"]["max_turns"]
        merged["context"] = dict(entry.get("context") or {})
        merged["profile_key"] = matched_key
    if profiles_path and Path(profiles_path).exists():
        data = json.loads(Path(profiles_path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            override = data.get(model) or data.get(norm)
            if isinstance(override, dict):
                merged.update(override)
    return merged
