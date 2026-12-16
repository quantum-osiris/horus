# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""Google Antigravity (agy) engine adapter — native HORUS engine registry entry.

Probes at runtime only: the official SDK / `agy` binary is an operator-approved
install (HORUS_ANTIGRAVITY_BIN, or `agy`/`antigravity` on PATH, or an importable
antigravity SDK module). When absent the adapter reports ENGINE_UNAVAILABLE and
fails closed — it never fabricates availability. Local inference goes through
the existing Ollama configuration; no cloud credentials required.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import threading
from pathlib import Path
from typing import Any, Callable

from horus.engines.base import (
    EngineCapabilities,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
    build_worker_prompt,
    run_contained_external_engine,
    sha256_file,
)

_TOKEN_RE = re.compile(r"(\d+)\s*(?:prompt|input|completion|output)\s*tokens?", re.IGNORECASE)


def _find_antigravity_binary() -> str | None:
    env_bin = os.environ.get("HORUS_ANTIGRAVITY_BIN")
    if env_bin:
        return env_bin
    for name in ("agy", "antigravity"):
        found = shutil.which(name)
        if found:
            return found
    return None


def _find_sdk_module() -> str | None:
    # Require the real SDK surface (LocalOpenAIAgentConfig); a bare module named
    # "antigravity" without it is not the Google Antigravity SDK.
    for mod in ("antigravity_sdk", "antigravity"):
        try:
            spec = importlib.util.find_spec(mod)
            if spec is None:
                continue
            module = importlib.import_module(mod)
            if hasattr(module, "LocalOpenAIAgentConfig"):
                return mod
        except (ImportError, ValueError):
            continue
    return None


def _parse_agy_tokens(stdout: str, _stderr: str = "") -> tuple[int, int]:
    nums = [int(n) for n in _TOKEN_RE.findall(stdout or "")]
    if not nums:
        return 0, 0
    if len(nums) == 1:
        return nums[0], 0
    return nums[0], nums[-1]


class AntigravityEngine(EngineProvider):
    engine_id = "antigravity"
    display_name = "Google Antigravity (agy, local Ollama inference)"

    def __init__(self, binary_path: str | None = None) -> None:
        self.binary_path = binary_path or _find_antigravity_binary()

    def probe_capabilities(self) -> EngineCapabilities:
        bin_path = self.binary_path
        sdk = _find_sdk_module()
        avail = bin_path is not None or sdk is not None
        resolved = str(Path(bin_path).resolve()) if bin_path and Path(bin_path).is_file() else None
        reason = ""
        if not avail:
            reason = ("antigravity engine not found: set HORUS_ANTIGRAVITY_BIN, install the agy binary "
                      "on PATH, or install the approved SDK (horus[antigravity])")
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=resolved,
            version=None,
            license_spdx="Proprietary",
            binary_sha256=sha256_file(resolved) if resolved else None,
            runtime=f"sdk_module={sdk}" if sdk else "agy CLI",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=True,
            supported_languages=("python", "typescript", "kotlin", "go"),
            unavailable_reason=reason,
        )

    def execute(
        self,
        spec: EngineTaskSpec,
        *,
        on_event: Callable[[Any], None] | None = None,
        cancel_event: threading.Event | None = None,
        run_id: str | None = None,
    ) -> EngineRunResult:
        caps = self.probe_capabilities()
        if not caps.available or not caps.binary_path:
            return EngineRunResult(
                engine_id=self.engine_id,
                model=spec.model,
                outcome=EngineOutcome.ENGINE_UNAVAILABLE,
                error=caps.unavailable_reason,
            )
        ollama = (os.environ.get("HORUS_OLLAMA_HOST") or os.environ.get("OLLAMA_HOST")
                  or "http://127.0.0.1:11434").rstrip("/")
        prompt = build_worker_prompt(spec)
        env = {
            **os.environ,
            "OLLAMA_HOST": ollama,
            "HORUS_OLLAMA_HOST": ollama,
            "HORUS_ANTIGRAVITY_MODEL": spec.model,
            "AGY_TELEMETRY": "0",
            "AGY_UPDATE_CHECK": "0",
        }
        argv = [caps.binary_path, "run", "--headless", "--model", spec.model, prompt]
        return run_contained_external_engine(
            engine_id=self.engine_id,
            caps=caps,
            spec=spec,
            argv=argv,
            env=env,
            parse_tokens_fn=_parse_agy_tokens,
            on_event=on_event,
            cancel_event=cancel_event,
            run_id=run_id,
        )
