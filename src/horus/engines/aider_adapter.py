# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real Aider EngineProvider adapter wrapping upstream Aider-AI/aider (5dc9490bb35f)."""

from __future__ import annotations

import os
import re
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
    confine_external_argv,
    probe_binary_version,
    run_contained_external_engine,
    sha256_file,
)
from horus.workspace_scan import WorkspaceScan

DEFAULT_AIDER_BIN = "/home/osiris/src/upstream-agents/aider-venv/bin/aider"


def _parse_aider_tokens(stdout: str, _stderr: str = "") -> tuple[int, int]:
    sent, recv = 0, 0
    for m in re.finditer(r"Tokens:\s*([0-9.]+)(k?)\s*sent,\s*([0-9.]+)(k?)\s*received", stdout or "", re.I):
        sent += int(round(float(m.group(1)) * (1000.0 if m.group(2).lower() == "k" else 1.0)))
        recv += int(round(float(m.group(3)) * (1000.0 if m.group(4).lower() == "k" else 1.0)))
    return sent, recv


class AiderEngine(EngineProvider):
    engine_id = "aider"
    display_name = "Aider (Apache-2.0, 5dc9490bb35f)"

    def __init__(self, binary_path: str | None = None) -> None:
        self.binary_path = binary_path or os.environ.get("HORUS_AIDER_BIN") or DEFAULT_AIDER_BIN

    def probe_capabilities(self) -> EngineCapabilities:
        p = Path(self.binary_path)
        avail = p.is_file()
        ver = probe_binary_version([str(p), "--version"], fallback="0.86.3.dev+5dc9490bb35f") if avail else None
        bwrap_ok = avail and bool(shutil.which("bwrap"))
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=str(p) if avail else None,
            version=ver,
            license_spdx="Apache-2.0",
            binary_sha256=sha256_file(p) if avail else None,
            runtime="Isolated Python venv (/home/osiris/src/upstream-agents/aider-venv)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=False,
            supports_bwrap_isolation=bwrap_ok,
            supported_languages=("python", "typescript", "javascript", "rust", "markdown"),
            unavailable_reason="" if avail else f"aider binary not found: {p}",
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
        if not caps.available:
            return EngineRunResult(
                engine_id=self.engine_id,
                model=spec.model,
                outcome=EngineOutcome.ENGINE_UNAVAILABLE,
                error=caps.unavailable_reason,
            )
        ws = Path(spec.workspace).expanduser().resolve()
        all_py_files = sorted(
            p.relative_to(ws).as_posix()
            for p in WorkspaceScan(ws).files(project=True)
            if p.suffix == ".py" and "__pycache__" not in p.parts
        )
        src_files = [f for f in all_py_files if not f.startswith("tests/") and not Path(f).name.startswith("test_")]
        prompt = build_worker_prompt(spec)
        ro = bool(spec.expect_no_change)
        read_only_files: list[str] = []
        if ro:
            target_files = []
            read_only_files = all_py_files[:16]
        elif spec.permitted_files is not None:
            target_files = sorted({*spec.permitted_files, *spec.required_new_tests})
            editable_set = set(target_files)
            read_only_files = [f for f in all_py_files if f not in editable_set][:16]
        else:
            target_files = list(src_files[:12])
            for req_test in spec.required_new_tests:
                if req_test not in target_files:
                    target_files.append(req_test)
        with tempfile.TemporaryDirectory(prefix="horus_aider_") as hdir:
            hpath = Path(hdir)
            cache_dir = hpath / "cache"
            cache_dir.mkdir(parents=True, exist_ok=True)
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": hdir,
                "XDG_CACHE_HOME": str(cache_dir),
                "AIDER_CACHE_DIR": str(cache_dir),
                "USER": os.environ.get("USER", "horus"),
                "LANG": "C.UTF-8",
                "OLLAMA_API_BASE": os.environ.get("HORUS_OLLAMA_HOST") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434",
                "GIT_TERMINAL_PROMPT": "0",
            }
            argv = [
                str(self.binary_path),
                "--model", f"ollama_chat/{spec.model}",
                "--yes-always",
                "--no-suggest-shell-commands",
                "--no-auto-commits",
                "--no-gitignore",
                "--no-show-model-warnings",
                "--no-check-update",
                "--analytics-disable",
                "--no-stream",
                "--chat-history-file", str(hpath / "aider.chat.history.md"),
                "--input-history-file", str(hpath / "aider.input.history"),
                "--llm-history-file", str(hpath / "aider.llm.history"),
                "--map-tokens", "1024",
                "--message", prompt,
            ]
            if not (ws / ".git").exists():
                argv.append("--no-git")
            if ro:
                argv.extend(["--chat-mode", "ask"])
            for ro_path in read_only_files:
                argv.extend(["--read", ro_path])
            argv.extend(target_files)
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=confine_external_argv(argv, ws, hpath, read_only=ro),
                env=env,
                parse_tokens_fn=_parse_aider_tokens,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
