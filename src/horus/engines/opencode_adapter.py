# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real native Linux OpenCode EngineProvider adapter (anomalyco/opencode, MIT)."""

from __future__ import annotations

import contextlib
import http.client
import http.server
import json
import os
import shutil
import tempfile
import threading
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Iterator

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
    """Run ``argv`` with the filesystem read-only except the repository and a scratch folder."""
    return confine_external_argv(argv, workspace, scratch, read_only=False)


@contextlib.contextmanager
def _ollama_no_think_proxy(upstream_base: str, *, read_only: bool = False) -> Iterator[str]:
    """Forward local HTTP requests to Ollama with `reasoning_effort='none'`, bounded `max_tokens`, and scoped tools."""
    parsed = urllib.parse.urlsplit(upstream_base.rstrip("/"))
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    prefix = parsed.path.rstrip("/")
    allowed_tools = (
        {"read", "grep", "glob", "list"}
        if read_only
        else {"read", "edit", "write", "patch", "multiedit", "grep", "glob", "list"}
    )

    class _ProxyHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format: str, *args: Any) -> None:
            return

        def _forward(self) -> None:
            self.close_connection = True
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length) if length > 0 else b""
            if (
                self.command == "POST"
                and self.path.rstrip("/").endswith("/chat/completions")
                and body
            ):
                try:
                    payload = json.loads(body.decode("utf-8"))
                    if isinstance(payload, dict):
                        if "qwen3" in str(payload.get("model") or "").lower():
                            payload["reasoning_effort"] = "none"
                        if isinstance(payload.get("max_tokens"), int) and payload["max_tokens"] > 2048:
                            payload["max_tokens"] = 2048
                        if isinstance(payload.get("tools"), list):
                            filtered = [
                                t
                                for t in payload["tools"]
                                if isinstance(t, dict)
                                and str((t.get("function") or {}).get("name") or "") in allowed_tools
                            ]
                            if filtered:
                                payload["tools"] = filtered
                        body = json.dumps(payload).encode("utf-8")
                except (UnicodeDecodeError, ValueError):
                    pass

            fwd_headers = {
                k: v
                for k, v in self.headers.items()
                if k.lower() not in {"host", "content-length", "connection", "accept-encoding"}
            }
            if body:
                fwd_headers["Content-Length"] = str(len(body))
            target_path = f"{prefix}{self.path}" if prefix and not self.path.startswith(prefix) else self.path
            conn = http.client.HTTPConnection(host, port, timeout=180)
            try:
                conn.request(self.command, target_path, body=body or None, headers=fwd_headers)
                resp = conn.getresponse()
                self.send_response(resp.status, resp.reason)
                raw_len = resp.getheader("Content-Length")
                ctype = (resp.getheader("Content-Type") or "").lower()
                stream_sse = "text/event-stream" in ctype or raw_len is None
                for k, v in resp.getheaders():
                    if k.lower() in {"transfer-encoding", "connection", "content-length", "content-encoding"}:
                        continue
                    self.send_header(k, v)
                if stream_sse:
                    self.send_header("Transfer-Encoding", "chunked")
                elif raw_len is not None:
                    self.send_header("Content-Length", raw_len)
                self.send_header("Connection", "close")
                self.end_headers()
                if stream_sse:
                    while True:
                        chunk = resp.read1(4096) if hasattr(resp, "read1") else resp.readline()
                        if not chunk:
                            break
                        self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                        self.wfile.flush()
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                else:
                    data = resp.read()
                    if data:
                        self.wfile.write(data)
                    self.wfile.flush()
            except OSError:
                pass
            finally:
                conn.close()

        do_GET = _forward
        do_POST = _forward
        do_PUT = _forward
        do_DELETE = _forward
        do_OPTIONS = _forward

    class _ReusableThreadingServer(http.server.ThreadingHTTPServer):
        daemon_threads = True
        allow_reuse_address = True

    srv = _ReusableThreadingServer(("127.0.0.1", 0), _ProxyHandler)
    th = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True)
    th.start()
    try:
        yield f"http://127.0.0.1:{srv.server_port}"
    finally:
        srv.shutdown()
        srv.server_close()
        th.join(timeout=2)


class OpenCodeEngine(EngineProvider):
    engine_id = "opencode"
    display_name = "OpenCode Linux ELF (MIT)"

    def __init__(self, binary_path: str | None = None) -> None:
        self._explicit = binary_path

    def probe_capabilities(self) -> EngineCapabilities:
        bin_path = _find_native_linux_opencode(self._explicit)
        avail = bool(bin_path)
        ver = probe_binary_version([str(bin_path), "--version"], fallback="1.19.6") if avail else None
        bwrap_ok = avail and bool(shutil.which("bwrap"))
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=f"OpenCode Linux ELF (MIT, v{ver})" if ver else self.display_name,
            available=avail,
            status="AVAILABLE" if avail else "ENGINE_UNAVAILABLE",
            binary_path=bin_path,
            version=ver,
            license_spdx="MIT",
            binary_sha256=sha256_file(bin_path) if avail else None,
            runtime="Native Linux x86_64 ELF binary (WSL2 9p lock issue eliminated)",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=True,
            supports_bwrap_isolation=bwrap_ok,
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
        ro = bool(spec.expect_no_change)
        with tempfile.TemporaryDirectory(prefix="horus_opencode_") as tmp, _ollama_no_think_proxy(base, read_only=ro) as proxy_base:
            troot = Path(tmp)
            home = troot / "home"
            xdg_cfg = troot / "xdg_cfg"
            xdg_data = troot / "xdg_data"
            home.mkdir(parents=True, exist_ok=True)
            (xdg_cfg / "opencode").mkdir(parents=True, exist_ok=True)
            xdg_data.mkdir(parents=True, exist_ok=True)
            perms = (
                {"*": "deny", "read": "allow", "grep": "allow", "glob": "allow", "list": "allow"}
                if ro
                else {"*": "allow"}
            )
            (xdg_cfg / "opencode" / "opencode.json").write_text(
                json.dumps(
                    {
                        "$schema": "https://opencode.ai/config.json",
                        "permission": perms,
                        "provider": {
                            "ollama": {
                                "npm": "@ai-sdk/openai-compatible",
                                "name": "Ollama (local)",
                                "options": {"baseURL": f"{proxy_base}/v1", "apiKey": "ollama"},
                                "models": {spec.model: {"name": spec.model, "tool_call": True}},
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
                "--auto",
                "--title", "horus-task",
                "--format", "json",
                "-m", f"ollama/{spec.model}",
                prompt,
            ]
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=confine_external_argv(argv, Path(spec.workspace).expanduser().resolve(), troot, read_only=ro),
                env=env,
                parse_tokens_fn=_parse_opencode_tokens,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
