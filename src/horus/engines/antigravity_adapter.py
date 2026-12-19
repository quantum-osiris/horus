# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Official Google Antigravity SDK (`google-antigravity`) on local Ollama models.

Never the commercial `agy` program, which has no local-model setting. The SDK's harness is a static
binary, so blocking its network with LD_PRELOAD would do nothing; it runs in a namespace without a
network instead, and reaches one model through `model_gate`.
"""

from __future__ import annotations

import contextlib
import http.client
import itertools
import json
import os
import socket
import socketserver
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from horus.engines.base import (
    EngineCapabilities,
    EngineEvent,
    EngineOutcome,
    EngineProvider,
    EngineRunResult,
    EngineTaskSpec,
    build_worker_prompt,
    run_contained_external_engine,
)
from horus.inference.ollama import LOOPBACK_HOSTS
from horus.sandbox_os import SOURCE_ONLY_PYTHON_ENV, _build_bwrap_argv, probe_bwrap_sandbox

WORKER = Path(__file__).with_name("antigravity_worker.py")
MAX_REQUEST_BYTES = 16 * 1024 * 1024
MAX_REPLY_TOKENS = 4096  # the SDK asks for 65535, which lets a looping local model run for an hour
TURN_LIMIT = "HORUS turn limit reached"


def find_sdk() -> tuple[Path, Path, str] | None:
    """(python, environment root, SDK version) of an installed SDK, found without importing it."""
    named = os.environ.get("HORUS_ANTIGRAVITY_PYTHON")
    pythons = [Path(named)] if named else [Path(sys.executable), Path.home() / ".venvs/agy-local/bin/python"]
    for python in pythons:
        root = python.parent.parent
        for harness in root.glob("lib/python3*/site-packages/google/antigravity/bin/localharness"):
            info = next(harness.parents[3].glob("google_antigravity-*.dist-info"), None)
            if info is not None and python.is_file():
                return python, root, info.name.removeprefix("google_antigravity-").removesuffix(".dist-info")
    return None


def _local_ollama() -> tuple[str, int]:
    raw = os.environ.get("HORUS_OLLAMA_HOST") or "http://127.0.0.1:11434"
    url = urlsplit(raw if "://" in raw else f"http://{raw}")
    if url.scheme != "http" or (url.hostname or "") not in LOOPBACK_HOSTS:
        raise ValueError(f"Ollama must be on this machine, not {url.hostname!r}")
    return url.hostname or "127.0.0.1", url.port or 11434


def refuse_model(model: str) -> str:
    """Why this name cannot be used, or an empty string. Ollama runs `cloud` tags on its own servers."""
    if not model.strip() or "://" in model:
        return "not a local model name"
    return "this tag runs on Ollama's servers, not on this machine" if model.lower().endswith("cloud") else ""


class _Gate(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path: str, model: str, max_turns: int) -> None:
        self.model = model
        self.max_turns = max_turns
        self.turns = itertools.count(1)
        self.open: set[http.client.HTTPConnection] = set()
        self.upstream = _local_ollama()
        super().__init__(path, _GateHandler)

    def drop_requests(self) -> None:
        """Hang up on Ollama, so a stopped agent does not leave the GPU generating."""
        for upstream in list(self.open):
            if upstream.sock is not None:
                with contextlib.suppress(OSError):
                    upstream.sock.shutdown(socket.SHUT_RDWR)


class _GateHandler(BaseHTTPRequestHandler):
    server: _Gate
    _body_read = False

    def log_message(self, *_args: Any) -> None:
        pass

    def address_string(self) -> str:
        return "sandbox"

    def _discard_body(self) -> None:
        """Read a request body nobody has read yet, so that answering cannot reset the connection.

        The gate answers and then hangs up. If the client is still sending a body that was never
        read, the hang-up resets the connection and the client gets a broken pipe, not the answer.
        A body without a usable Content-Length, or over MAX_REQUEST_BYTES, stays unread.
        """
        if self._body_read:
            return
        self._body_read = True
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return
        if 0 < length <= MAX_REQUEST_BYTES:
            with contextlib.suppress(OSError):
                self.rfile.read(length)

    def _refuse(self, status: int, why: str) -> None:
        self._discard_body()
        body = json.dumps({"error": {"message": why}}).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        self._body_read = False
        self._refuse(403, "only chat completions are available")

    def do_POST(self) -> None:  # noqa: N802
        self._body_read = False
        if self.path != "/v1/chat/completions":
            return self._refuse(403, "only chat completions are available")
        try:
            length = int(self.headers.get("Content-Length") or "")
            if not 0 < length <= MAX_REQUEST_BYTES:
                raise ValueError
            raw = self.rfile.read(length)
            self._body_read = True
            body = json.loads(raw)
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            return self._refuse(400, "expected a JSON object with a Content-Length")
        if next(self.server.turns) > self.server.max_turns:
            return self._refuse(400, f"{TURN_LIMIT} ({self.server.max_turns})")
        # Send on what was parsed, so that a duplicate "model" key cannot name a second model.
        body["model"] = self.server.model
        body.pop("max_completion_tokens", None)
        body["max_tokens"] = MAX_REPLY_TOKENS
        body.setdefault("temperature", 0.0)  # what native HORUS uses
        started = False
        upstream = http.client.HTTPConnection(*self.server.upstream, timeout=600)
        self.server.open.add(upstream)
        try:
            upstream.request(
                "POST", self.path, json.dumps(body).encode(), {"Content-Type": "application/json"}
            )
            reply = upstream.getresponse()
            started = True
            self.send_response(reply.status)
            self.send_header("Content-Type", reply.getheader("Content-Type") or "application/json")
            self.end_headers()  # HTTP/1.0: the reply ends when the connection closes
            while data := reply.read1(65536):
                self.wfile.write(data)
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass  # the agent was stopped
        except (OSError, http.client.HTTPException) as exc:
            if not started:  # otherwise the cut-off reply already tells the agent
                self._refuse(502, f"Ollama did not answer: {exc}")
        finally:
            self.server.open.discard(upstream)
            upstream.close()


@contextmanager
def model_gate(model: str, max_turns: int = 14) -> Iterator[Path]:
    """Serve chat completions for one model on a private unix socket. Yields the socket's folder."""
    with tempfile.TemporaryDirectory(prefix="horus_gate_") as folder:
        gate = _Gate(str(Path(folder) / "model.sock"), model, max_turns)
        thread = threading.Thread(target=gate.serve_forever, daemon=True)
        thread.start()
        try:
            yield Path(folder)
        finally:
            gate.shutdown()
            gate.drop_requests()
            gate.server_close()


def _events(stdout: str) -> list[dict[str, Any]]:
    events = []
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict):
            events.append(event)
    return events


def _tokens(stdout: str, _stderr: str) -> tuple[int, int]:
    done = next((e for e in _events(stdout) if e.get("event") == "done"), {})
    return int(done.get("prompt_tokens") or 0), int(done.get("completion_tokens") or 0)


def _provider_error(stdout: str, _stderr: str, _rc: int | None) -> str:
    message = next((str(e.get("message")) for e in _events(stdout) if e.get("event") == "error"), "")
    # Running out of turns is the agent's failure, not an incompatible model.
    return "" if TURN_LIMIT in message else message


class AntigravityEngine(EngineProvider):
    engine_id = "antigravity"
    display_name = "Antigravity SDK (local Ollama, no network)"

    def probe_capabilities(self) -> EngineCapabilities:
        sdk = find_sdk()
        reason = ""
        if sdk is None:
            reason = "google-antigravity SDK not found; set HORUS_ANTIGRAVITY_PYTHON to the Python that has it"
        elif not probe_bwrap_sandbox().get("available"):
            reason = "the bwrap sandbox is required: without it the SDK could reach the internet"
        return EngineCapabilities(
            engine_id=self.engine_id,
            display_name=self.display_name,
            available=not reason,
            status="ENGINE_UNAVAILABLE" if reason else "AVAILABLE",
            binary_path=str(sdk[0]) if sdk else None,
            version=sdk[2] if sdk else None,
            license_spdx="Apache-2.0",
            runtime="google-antigravity SDK",
            supports_local_ollama=True,
            supports_streaming=True,
            supports_cancellation=True,
            supports_session_persistence=False,
            supports_bwrap_isolation=True,
            unavailable_reason=reason,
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
        sdk = find_sdk()
        refused = refuse_model(spec.model)
        if not caps.available or sdk is None or refused:
            return EngineRunResult(
                engine_id=self.engine_id,
                model=spec.model,
                outcome=EngineOutcome.PROVIDER_INCOMPATIBLE if refused else EngineOutcome.ENGINE_UNAVAILABLE,
                error=refused or caps.unavailable_reason,
            )
        python, root, _version = sdk
        workspace = Path(spec.workspace).expanduser().resolve()
        probe = probe_bwrap_sandbox()
        with model_gate(spec.model, max(1, int(spec.max_turns))) as folder:
            task = {
                "prompt": build_worker_prompt(spec),
                "model": spec.model,
                "socket": str(folder / "model.sock"),
                "workspace": str(workspace),
            }
            (folder / "task.json").write_text(json.dumps(task), encoding="utf-8")
            argv = _build_bwrap_argv(
                ["/bin/sh", "-c", 'exec "$0" "$1" < "$2"', str(python), str(WORKER), str(folder / "task.json")],
                workspace,
                bwrap_bin=str(probe["bwrap_bin"]),
                allow_network=False,
                extra_ro_binds=[root, WORKER, folder],
                ro_subpaths=[*map(Path, spec.protected_tests), workspace / ".git"],
                supports_unshare_ipc=bool(probe.get("supports_unshare_ipc")),
                supports_cap_drop_all=bool(probe.get("supports_cap_drop_all")),
            )
            return run_contained_external_engine(
                engine_id=self.engine_id,
                caps=caps,
                spec=spec,
                argv=argv,
                # Nothing is inherited, so no credential can reach the agent.
                env={"PATH": f"{Path(sys.prefix).resolve()}/bin:/usr/bin:/bin", "LANG": "C.UTF-8", "PYTHONNOUSERSITE": "1", **SOURCE_ONLY_PYTHON_ENV},
                parse_tokens_fn=_tokens,
                provider_error_fn=_provider_error,
                on_event=on_event,
                cancel_event=cancel_event,
                run_id=run_id,
            )
