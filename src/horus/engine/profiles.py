# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Empirically measured local-model operating profiles for HORUS S9 heterogeneous routing.

Measured on Node Beta (RTX 5070 Ti 12 GiB VRAM, ~9.4 GiB free VRAM, 9.7 GiB WSL2 RAM)
using controlled sequential Ollama probes (`docs/artifacts/s9_model_qualification.json`).
Profiles guide context sizing, edit format, and capability routing — never substituted
for independent deterministic verification or held-out grading.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

from horus.inference.ollama import normalize_model_name

PROFILES: dict[str, dict[str, Any]] = {
    "qwen3-8b-16k": {
        "runtime": "ollama",
        "digest": "f6aba21a1ed56a51a9a9a3f5fcf67045389dfd8942bc4fa41bb036d0c964daa5",
        "parameter_size": "8.2B",
        "quantization": "Q4_K_M",
        "min_free_vram_mib": 7400,
        "recommended_roles": ["implementer", "tool_agent"],
        "task_types": [
            "software_repair",
            "feature_implementation_small",
            "repository_analysis",
            "computer_use_tool_selection",
        ],
        "context": {
            "num_ctx": 4096,
            "repository_budget_chars": 4000,
            "repo_map_max_chars": 2000,
        },
        "generation": {"temperature": 0.1, "num_predict": 768, "think": False},
        "tools": {"invocation": "native+json-fallback", "native_tool_call_ok": True, "max_turns": 14},
        "editing": {"preferred": "fenced_file_or_search_replace", "fallback": "apply_edit"},
        "execution": {"cmd_timeout_s": 120, "retry_nudges": 3},
        "measured": {
            "gpu_offload_pct": 100.0,
            "vram_used_mib": 7188,
            "prompt_tok_s": 252.0,
            "gen_tok_s": 43.0,
            "cal_score": "1/3",
            "s8_diagnostic_pass2": "2/6 (100% required tests, 0 timeouts)",
        },
    },
    "qwen25c-7b-16k": {
        "runtime": "ollama",
        "digest": "a9e0914660fbb802d7a07ba71dafa787c88f2847557fe048a290de467bccd78c",
        "parameter_size": "7.6B",
        "quantization": "Q4_K_M",
        "min_free_vram_mib": 5500,
        "recommended_roles": ["implementer", "qca_reviewer", "test_author"],
        "task_types": [
            "software_repair",
            "code_generation",
            "test_writing",
            "qca_defect_review",
        ],
        "context": {
            "num_ctx": 16384,
            "repository_budget_chars": 14000,
            "repo_map_max_chars": 6000,
        },
        "generation": {"temperature": 0.0, "num_predict": 2048, "think": False},
        "tools": {"invocation": "fenced_or_json_blocks", "native_tool_call_ok": False, "max_turns": 14},
        "editing": {"preferred": "fenced_file_or_search_replace", "fallback": "apply_edit"},
        "execution": {"cmd_timeout_s": 120, "retry_nudges": 2},
        "measured": {
            "gpu_offload_pct": 100.0,
            "vram_used_mib": 5374,
            "prompt_tok_s": 853.9,
            "gen_tok_s": 72.5,
            "cal_score": "2/3 (passed deep-merge AND QCA defect/accept audit)",
        },
    },
    "mistral:7b": {
        "runtime": "ollama",
        "digest": "6577803aa9a036369e481d648a2baebb381ebc6e897f2bb9a766a2aa7bfbc1cf",
        "parameter_size": "7.2B",
        "quantization": "Q4_K_M",
        "min_free_vram_mib": 5500,
        "recommended_roles": ["tool_agent"],
        "task_types": ["repository_analysis", "tool_calling"],
        "context": {"num_ctx": 8192, "repository_budget_chars": 8000, "repo_map_max_chars": 4000},
        "generation": {"temperature": 0.1, "num_predict": 2048, "think": False},
        "tools": {"invocation": "native+json-fallback", "native_tool_call_ok": True, "max_turns": 12},
        "measured": {
            "gpu_offload_pct": 100.0,
            "vram_used_mib": 5369,
            "prompt_tok_s": 115.8,
            "gen_tok_s": 68.6,
            "cal_score": "1/3",
        },
    },
    "qiskit-coder:14b": {
        "runtime": "ollama",
        "digest": "a9d7a32dbcb71d953f2d434e94492d6e7d0e6de3e9989600fd17d0fe97477fb5",
        "parameter_size": "14.8B",
        "quantization": "Q3_K_M",
        "min_free_vram_mib": 10800,
        "recommended_roles": [],
        "task_types": ["software_repair", "telemetry_parsing", "test_authoring"],
        "context": {"num_ctx": 8192},
        "generation": {"temperature": 0.1, "num_predict": 2048, "think": False},
        "tools": {"invocation": "native+json-fallback", "native_tool_call_ok": True, "max_turns": 14},
        "measured": {
            "status": "ENVIRONMENT_FAILURE on Node Beta <=9.4 GiB free VRAM",
            "note": "Requires >=10.8 GiB free VRAM to avoid WSL2 CPU swap thrash (>140s timeout at ctx=8192/16384).",
        },
    },
    "agy-bonsai-2-27b:4k": {
        "runtime": "ollama",
        "digest": "f3c4f42086593225d8be9bb4270658d0e05f5232fb2b5e8faa49ef74d2cc843a",
        "parameter_size": "26.9B",
        "quantization": "Q2_0",
        "min_free_vram_mib": 7200,
        "recommended_roles": ["implementer", "qca_reviewer", "test_author", "tool_agent"],
        "task_types": [
            "software_repair",
            "code_generation",
            "test_writing",
            "repository_analysis",
            "qca_defect_review",
        ],
        "context": {
            "num_ctx": 4096,
            "repository_budget_chars": 4000,
            "repo_map_max_chars": 2000,
        },
        "generation": {"temperature": 0.1, "num_predict": 768, "think": False},
        "tools": {"invocation": "native+json-fallback", "native_tool_call_ok": True, "max_turns": 14},
        "editing": {"preferred": "fenced_file_or_search_replace", "fallback": "apply_edit"},
        "execution": {"cmd_timeout_s": 120, "retry_nudges": 3},
        "measured": {
            "gpu_offload_pct": 100.0,
            "vram_used_mib": 7875,
            "prompt_tok_s": 420.0,
            "gen_tok_s": 72.2,
            "cal_score": "3/3",
        },
    },
    "bonsai-2:27b": {
        "runtime": "ollama",
        "digest": "f3c4f42086593225d8be9bb4270658d0e05f5232fb2b5e8faa49ef74d2cc843a",
        "parameter_size": "26.9B",
        "quantization": "Q2_0",
        "min_free_vram_mib": 7200,
        "recommended_roles": ["implementer", "qca_reviewer", "test_author", "tool_agent"],
        "context": {"num_ctx": 4096},
        "generation": {"temperature": 0.1, "num_predict": 768, "think": False},
        "tools": {"invocation": "native+json-fallback", "native_tool_call_ok": True, "max_turns": 14},
        "measured": {
            "gpu_offload_pct": 100.0,
            "vram_used_mib": 7875,
            "gen_tok_s": 72.2,
            "cal_score": "3/3",
        },
    },
    "codestral:22b": {
        "runtime": "ollama",
        "digest": "0898a8b286d56d8105587049fec69634fce83c957230fc13f0acfe03b7b11909",
        "parameter_size": "22.2B",
        "quantization": "Q4_0",
        "min_free_vram_mib": 13500,
        "recommended_roles": [],
        "context": {"num_ctx": 4096},
        "generation": {"temperature": 0.1, "num_predict": 1024},
        "tools": {"invocation": "fenced_text_only", "native_tool_call_ok": False},
        "measured": {
            "status": "ENVIRONMENT_FAILURE on Node Beta <=9.4 GiB free VRAM",
            "note": "12.57 GB weights exceed total 12 GiB GPU VRAM + trigger WSL2 swap timeouts; also rejects think=False / native tools.",
        },
    },
}

DEFAULT_PROFILE: dict[str, Any] = {
    "temperature": 0.1,
    "num_ctx": 16384,
    "num_predict": 2048,
    "think": False,
    "max_turns": 14,
}


def get_profile(model: str, profiles_path: Path | None = None) -> dict[str, Any]:
    """Return merged operating profile for `model` (handles optional ':latest' suffix)."""
    merged = dict(DEFAULT_PROFILE)
    norm = normalize_model_name(model)
    matched_key = model if model in PROFILES else (norm if norm in PROFILES else None)
    if matched_key is not None:
        entry = PROFILES[matched_key]
        merged.update({k: v for k, v in (entry.get("generation") or {}).items()})
        if "tools" in entry and isinstance(entry["tools"], dict):
            if "max_turns" in entry["tools"]:
                merged["max_turns"] = entry["tools"]["max_turns"]
            merged["native_tool_call_ok"] = bool(entry["tools"].get("native_tool_call_ok", True))
        merged["context"] = dict(entry.get("context") or {})
        merged["min_free_vram_mib"] = entry.get("min_free_vram_mib", 4096)
        merged["recommended_roles"] = list(entry.get("recommended_roles") or [])
        merged["measured"] = dict(entry.get("measured") or {})
        merged["profile_key"] = matched_key
    if profiles_path and Path(profiles_path).exists():
        data = json.loads(Path(profiles_path).read_text(encoding="utf-8"))
        if isinstance(data, dict):
            override = data.get(model) or data.get(norm)
            if isinstance(override, dict):
                merged.update(override)
    return merged


def select_qualified_models(
    available_models: Sequence[str],
    *,
    free_vram_mib: int | None = None,
    role: str | None = None,
    require_native_tools: bool = False,
) -> list[str]:
    """Rank installed Ollama models matching free VRAM headroom, role, and tool compatibility."""
    scored: list[tuple[tuple[int, int, float], str]] = []
    for raw in available_models:
        prof = get_profile(raw)
        if require_native_tools and not prof.get("native_tool_call_ok", False):
            continue
        min_vram = int(prof.get("min_free_vram_mib") or 4096)
        if free_vram_mib is not None and min_vram > free_vram_mib:
            continue
        measured = prof.get("measured") or {}
        if str(measured.get("status", "")).startswith("ENVIRONMENT_FAILURE"):
            continue
        role_bonus = 1 if (role and role in (prof.get("recommended_roles") or ())) else 0
        cal_raw = str(measured.get("cal_score") or "0/3").split()[0]
        try:
            cal_num = int(cal_raw.split("/")[0])
        except ValueError:
            cal_num = 0
        speed = float(measured.get("gen_tok_s") or 10.0)
        scored.append(((role_bonus, cal_num, speed), raw))
    scored.sort(key=lambda item: item[0], reverse=True)
    return [name for _, name in scored]
