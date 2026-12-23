# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real Pi EngineProvider adapter (earendil-works/pi, MIT, v1.10.0)."""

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
    confine_external_argv,
    probe_binary_version,
    run_contained_external_engine,
    sha256_file,
)

DEFAULT_PI_CLI = "/home/osiris/src/upstream-agents/pi/packages/coding-agent/dist/cli.js"


def _parse_pi_tokens(stdout: str, _stderr: str = "") -> tuple[int, int]:
    ptok, ctok = 0, 0
    for line in (stdout or "").splitlines():
        s = line.strip()
        if not s.startswith("{"):
            continue
        try:
            obj = json.loads(s)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict):
            continue
        usage = obj.get("usage")
        if isinstance(usage, dict):
            ptok += int(usage.get("input") or 0)
            ctok += int(usage.get("output") or 0)
        msg = obj.get("message")
        if isinstance(msg, dict) and isinstance(msg.get("usage"), dict):
            u2 = msg["usage"]
            ptok = max(ptok, int(u2.get("input") or 0))
            ctok = max(ctok, int(u2.get("output") or 0))
    return ptok, ctok


class PiEngine(EngineProvider):
    engine_id = "pi"
    display_name = "Pi Coding Agent (MIT, v1.10.0)"

    def __init__(self, cli_path: str | None = None, node_bin: str | None = None) -> None:
        self.cli_path = cli_path or os.environ.get("HORUS_PI_CLI") or DEFAULT_PI_CLI
        self.node_bin = node_bin or shutil.which("node") or "/usr/bin/node"

    def probe_capabilities(self) -> EngineCapabilities:
        p = Path(self.cli_path)
        n = Path(self.node_bin)
        avail = p.is_file() and n.is_file()
        ver = probe_binary_version([str(n), str(p), "--version"], fallback="1.10.0") if avail else None
        bwrap_ok = avail and bool(shutil.which("bwrap"))
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=f"Pi Coding Agent (MIT, v{ver})" if ver else self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=str(p) if avail else None,
            version=ver,
            license_spdx="MIT",
            binary_sha256=sha256_file(p) if avail else None,
            runtime=f"Node.js ({n}) + built dist/cli.js (0799481f2d4e)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=bwrap_ok,
            supported_languages=("python", "typescript", "javascript"),
            unavailable_reason="" if avail else f"pi cli ({p}) or node ({n}) missing",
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
        base = (os.environ.get("HORUS_OLLAMA_HOST") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434").rstrip("/")
        prompt = build_worker_prompt(spec)
        with tempfile.TemporaryDirectory(prefix="horus_pi_") as tdir:
            agent_dir = Path(tdir) / "pi_agent"
            agent_dir.mkdir(parents=True, exist_ok=True)
            (agent_dir / "models.json").write_text(
                json.dumps(
                    {
                        "providers": {
                            "ollama": {
                                "baseUrl": f"{base}/v1",
                                "api": "openai-completions",
                                "apiKey": "ollama",
                                "models": [
                                    {
                                        "id": spec.model,
                                        "name": spec.model,
                                        "reasoning": False,
                                        "input": ["text"],
                                        "contextWindow": spec.num_ctx,
                                        "maxTokens": 4096,
                                    }
                                ],
                            }
                        }
                    },
                    indent=2,
                ),
                encoding="utf-8",
            )
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "HOME": tdir,
                "PI_CODING_AGENT_DIR": str(agent_dir),
                "LANG": "C.UTF-8",
            }
            ro = bool(spec.expect_no_change)
            ws_resolved = Path(spec.workspace).expanduser().resolve()
            argv = [
                str(self.node_bin),
                str(self.cli_path),
                "--provider", "ollama",
                "--model", spec.model,
                "-p",
                "--no-session",
                "--mode", "json",
                "--thinking", "off",
            ]
            if ro:
                argv.extend(["--tools", "read,grep,find,ls"])
            argv.append(prompt)
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=confine_external_argv(argv, ws_resolved, Path(tdir), read_only=ro),
                env=env,
                parse_tokens_fn=_parse_pi_tokens,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
