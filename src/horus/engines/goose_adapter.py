# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Goose EngineProvider adapter (aaif-goose/goose, Apache-2.0, 6c4ab23bb976)."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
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

DEFAULT_GOOSE_BIN = "/home/osiris/.local/share/horus-engines/goose/goose"


class GooseEngine(EngineProvider):
    engine_id = "goose"
    display_name = "Goose (Apache-2.0, 6c4ab23bb976)"

    def __init__(self, binary_path: str | None = None) -> None:
        self.binary_path = binary_path or os.environ.get("HORUS_GOOSE_BIN") or (
            DEFAULT_GOOSE_BIN if Path(DEFAULT_GOOSE_BIN).is_file() else (shutil.which("goose") or "")
        )

    def probe_capabilities(self) -> EngineCapabilities:
        p = Path(self.binary_path) if self.binary_path else Path("/nonexistent")
        avail = p.is_file()
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=str(p) if avail else None,
            version=None,
            license_spdx="Apache-2.0",
            binary_sha256=sha256_file(p) if avail else None,
            runtime="Rust CLI (requires prebuilt ELF or Rust 1.95.0 toolchain)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=False,
            supports_bwrap_isolation=False,
            supported_languages=("python", "typescript", "javascript", "rust"),
            unavailable_reason="" if avail else (
                "goose binary unavailable; cargo/rustc (Rust 1.95.0) not installed on Node Beta"
            ),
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
        base = (os.environ.get("HORUS_OLLAMA_HOST") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        prompt = build_worker_prompt(spec)
        with tempfile.TemporaryDirectory(prefix="horus_goose_") as hdir:
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": hdir,
                "GOOSE_PROVIDER": "ollama",
                "GOOSE_MODEL": spec.model,
                "OLLAMA_HOST": base,
                "LANG": "C.UTF-8",
            }
            argv = [caps.binary_path, "run", "--no-session", "--text", prompt]
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=argv,
                env=env,
                parse_tokens_fn=lambda _out, _err="": (0, 0),
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
