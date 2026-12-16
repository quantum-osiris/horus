# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real OpenAI Codex EngineProvider adapter (openai/codex, Apache-2.0, v0.177.4)."""

from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from pathlib import Path
from typing import Callable

from horus.engines.base import (
    EngineCapabilities,
    EngineEvent,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
    build_worker_prompt,
    run_contained_external_engine,
    sha256_file,
)

DEFAULT_CODEX_BIN = "/home/osiris/.local/share/horus-engines/codex/node_modules/.bin/codex"
DEFAULT_CODEX_NATIVE_ELF = (
    "/home/osiris/.local/share/horus-engines/codex/node_modules/@openai/"
    "codex-linux-x64/vendor/x86_64-unknown-linux-musl/codex/codex"
)


def _parse_codex_tokens(stdout: str, _stderr: str = "") -> tuple[int, int]:
    ptok, ctok = 0, 0
    for line in (stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        usage = obj.get("usage") if isinstance(obj, dict) else None
        if isinstance(usage, dict):
            ptok += int(usage.get("input_tokens") or 0)
            ctok += int(usage.get("output_tokens") or 0)
    return ptok, ctok


def _codex_provider_err(stdout: str, stderr: str, rc: int | None) -> str:
    combined = (stderr or "") + "\n" + (stdout or "")
    for pat in ("unexpected argument", "Error loading config.toml", "not supported", "wire_api"):
        if pat in combined:
            return f"Codex local provider incompatibility: {combined[-400:]}"
    return ""


class CodexEngine(EngineProvider):
    engine_id = "codex"
    display_name = "Codex CLI (Apache-2.0, v0.177.4)"

    def __init__(self, binary_path: str | None = None) -> None:
        self.binary_path = binary_path or os.environ.get("HORUS_CODEX_BIN") or (
            DEFAULT_CODEX_BIN if Path(DEFAULT_CODEX_BIN).is_file() else (shutil.which("codex") or "")
        )

    def probe_capabilities(self) -> EngineCapabilities:
        p = Path(self.binary_path) if self.binary_path else Path("/nonexistent")
        avail = p.is_file()
        elf = Path(DEFAULT_CODEX_NATIVE_ELF)
        hash_target = elf if elf.is_file() else p
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=str(p) if avail else None,
            version="0.177.4" if avail else None,
            license_spdx="Apache-2.0",
            binary_sha256=sha256_file(hash_target) if avail else None,
            runtime="Node CLI + Linux x86_64 Rust binary (built-in --oss --local-provider ollama)",
            supports_local_ollama=True,  # built-in ollama provider present; small-model latency/timeout observed
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=False,
            supported_languages=("python", "typescript", "javascript", "rust"),
            unavailable_reason="" if avail else "codex binary not installed",
        )

    def execute(
        self,
        spec: EngineTaskSpec,
        *,
        on_event: Callable[[EngineEvent], None] | None = None,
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
        prompt = build_worker_prompt(spec)
        # Codex warns/fails PATH alias helper creation if CODEX_HOME is inside /tmp
        codex_home = Path.home() / ".cache" / "horus-codex-runs" / f"run_{uuid.uuid4().hex[:10]}"
        codex_home.mkdir(parents=True, exist_ok=True)
        try:
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(codex_home),
                "CODEX_HOME": str(codex_home),
                "LANG": "C.UTF-8",
            }
            argv = [
                caps.binary_path,
                "exec",
                "--oss",
                "--local-provider", "ollama",
                "-m", spec.model,
                "-s", "workspace-write",
                "--dangerously-bypass-approvals-and-sandbox",
                "--json",
                prompt,
            ]
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=argv,
                env=env,
                parse_tokens_fn=_parse_codex_tokens,
                provider_error_fn=_codex_provider_err,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
        finally:
            shutil.rmtree(codex_home, ignore_errors=True)
