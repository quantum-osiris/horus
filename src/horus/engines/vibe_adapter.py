# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real Mistral Vibe v3.2.3 EngineProvider adapter (mistralai/mistral-vibe, Apache-2.0)."""

from __future__ import annotations

import os
import shutil
import tempfile
import threading
from pathlib import Path
from typing import Callable

from horus.benchmarks.competitive import _parse_vibe_tokens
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

DEFAULT_VIBE_BIN = shutil.which("vibe") or "/home/osiris/.local/bin/vibe"


def _parse_vibe_toks(stdout: str, _stderr: str = "") -> tuple[int, int]:
    return _parse_vibe_tokens(stdout)


class MistralVibeEngine(EngineProvider):
    engine_id = "vibe"
    display_name = "Mistral Vibe (Apache-2.0, v3.2.3)"

    def __init__(self, binary_path: str | None = None) -> None:
        self.binary_path = binary_path or os.environ.get("HORUS_VIBE_BIN") or DEFAULT_VIBE_BIN

    def probe_capabilities(self) -> EngineCapabilities:
        p = Path(self.binary_path)
        avail = p.is_file()
        resolved = str(p.resolve()) if avail else None
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=str(p) if avail else None,
            version="3.2.3" if avail else None,
            license_spdx="Apache-2.0",
            binary_sha256=sha256_file(resolved) if resolved else None,
            runtime="Isolated uv tool venv (/home/osiris/.local/share/uv/tools/mistral-vibe)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=False,
            supported_languages=("python", "typescript", "javascript"),
            unavailable_reason="" if avail else f"vibe binary not found: {p}",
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
        with tempfile.TemporaryDirectory(prefix="horus_vibe_") as hdir:
            vhome = Path(hdir) / "vibe_home"
            vhome.mkdir(parents=True, exist_ok=True)
            (vhome / "config.toml").write_text(
                f'active_model = "local"\n'
                f'enable_telemetry = false\n'
                f'enable_update_checks = false\n'
                f'disable_welcome_banner_animation = true\n\n'
                f'[[providers]]\nname = "ollama"\napi_base = "{base}/v1"\napi_style = "openai"\n'
                f'backend = "generic"\napi_key_env_var = "OLLAMA_API_KEY"\n\n'
                f'[[models]]\nname = "{spec.model}"\nprovider = "ollama"\nalias = "local"\n'
                f'temperature = 0.1\ninput_price = 0.0\noutput_price = 0.0\n',
                encoding="utf-8",
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": hdir,
                "VIBE_HOME": str(vhome),
                "USER": os.environ.get("USER", "horus"),
                "LANG": "C.UTF-8",
                "OLLAMA_API_KEY": "ollama",
                "NO_COLOR": "1",
            }
            argv = [
                caps.binary_path,
                "--workdir", str(Path(spec.workspace).resolve()),
                "-p", prompt,
                "--output", "json",
                "--max-turns", str(max(1, int(spec.max_turns))),
                "--time-limit", str(max(30, int(spec.timeout_s))),
            ]
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=argv,
                env=env,
                parse_tokens_fn=_parse_vibe_toks,
                timeout_exit_codes=(3,),
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
