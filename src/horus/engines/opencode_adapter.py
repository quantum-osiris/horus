# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real native Linux OpenCode EngineProvider adapter (anomalyco/opencode, MIT)."""

from __future__ import annotations

import json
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

DEFAULT_LINUX_OPENCODE_BIN = "/home/osiris/.local/share/horus-engines/opencode/node_modules/opencode-linux-x64/bin/opencode"


def _find_native_linux_opencode(override: str | None = None) -> str | None:
    if override:
        p = Path(override)
        return str(p) if p.is_file() else None
    env_bin = os.environ.get("HORUS_OPENCODE_BIN")
    if env_bin and Path(env_bin).is_file() and not env_bin.startswith("/mnt/c/"):
        return env_bin
    if Path(DEFAULT_LINUX_OPENCODE_BIN).is_file():
        return DEFAULT_LINUX_OPENCODE_BIN
    w = shutil.which("opencode")
    if w and not w.startswith("/mnt/"):
        return w
    return None


def _parse_opencode_tokens(stdout: str, _stderr: str = "") -> tuple[int, int]:
    ptok, ctok = 0, 0
    for line in (stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        part = obj.get("part") if isinstance(obj, dict) else None
        toks = (part.get("tokens") if isinstance(part, dict) else None) or (obj.get("tokens") if isinstance(obj, dict) else None)
        if isinstance(toks, dict):
            ptok += int(toks.get("input") or toks.get("prompt") or 0)
            ctok += int(toks.get("output") or toks.get("completion") or 0)
    return ptok, ctok


def confine_writes(argv: list[str], workspace: Path, scratch: Path) -> list[str]:
    """Run ``argv`` with the filesystem read-only except the repository and a scratch folder.

    The network stays up (the local model is reached over loopback); key folders are hidden.
    """
    bwrap = shutil.which("bwrap")
    if not bwrap:
        return argv
    box = [bwrap, "--die-with-parent", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp"]
    for secret in (".ssh", ".config/gh", ".horus"):
        hidden = Path.home() / secret
        if hidden.is_dir() and not workspace.is_relative_to(hidden):
            box += ["--tmpfs", str(hidden)]
    box += ["--bind", str(workspace), str(workspace), "--bind", str(scratch), str(scratch)]
    return box + ["--chdir", str(workspace), "--", *argv]


class OpenCodeEngine(EngineProvider):
    engine_id = "opencode"
    display_name = "OpenCode Linux ELF (MIT, v1.19.6)"

    def __init__(self, binary_path: str | None = None) -> None:
        self._explicit = binary_path

    def probe_capabilities(self) -> EngineCapabilities:
        bin_path = _find_native_linux_opencode(self._explicit)
        avail = bool(bin_path)
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=bin_path,
            version="1.19.6" if avail else None,
            license_spdx="MIT",
            binary_sha256=sha256_file(bin_path) if avail else None,
            runtime="Native Linux x86_64 ELF binary (WSL2 9p lock issue eliminated)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=False,
            supported_languages=("python", "typescript", "javascript", "rust"),
            unavailable_reason="" if avail else "native Linux opencode binary not installed",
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
        with tempfile.TemporaryDirectory(prefix="horus_opencode_") as tmp:
            troot = Path(tmp)
            home = troot / "home"
            xdg_cfg = troot / "xdg_cfg"
            xdg_data = troot / "xdg_data"
            home.mkdir(parents=True, exist_ok=True)
            (xdg_cfg / "opencode").mkdir(parents=True, exist_ok=True)
            xdg_data.mkdir(parents=True, exist_ok=True)
            (xdg_cfg / "opencode" / "opencode.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://opencode.ai/config.json",
                        "provider": {
                            "ollama": {
                                "npm": "@ai-sdk/openai-compatible",
                                "name": "Ollama (local)",
                                "options": {"baseURL": f"{base}/v1", "apiKey": "ollama"},
                                "models": {spec.model: {"name": spec.model}},
                            }
                        },
                        "model": f"ollama/{spec.model}",
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": str(home),
                "XDG_CONFIG_HOME": str(xdg_cfg),
                "XDG_DATA_HOME": str(xdg_data),
                "OPENCODE_DISABLE_LSP_DOWNLOAD": "true",
                "OPENCODE_DISABLE_AUTOUPDATE": "true",
            }
            argv = [
                caps.binary_path,
                "run",
                "--pure",
                "--format", "json",
                "-m", f"ollama/{spec.model}",
                prompt,
            ]
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=confine_writes(argv, Path(spec.workspace).expanduser().resolve(), troot),
                env=env,
                parse_tokens_fn=_parse_opencode_tokens,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
