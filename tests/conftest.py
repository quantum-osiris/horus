# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Shared pytest fixtures ensuring zero network, zero GPU contention, and isolated HORUS_HOME."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from horus.config import register_pre_work_retriever


@pytest.fixture(autouse=True)
def isolated_horus_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Isolate HORUS_HOME and inference env vars for every test."""
    horus_home = tmp_path / "horus_home"
    monkeypatch.setenv("HORUS_HOME", str(horus_home))
    monkeypatch.setenv("HORUS_OLLAMA_HOST", "http://127.0.0.1:9")
    monkeypatch.delenv("HORUS_OLLAMA_MODEL", raising=False)
    monkeypatch.delenv("HORUS_LITERT_MODEL_PATH", raising=False)
    monkeypatch.delenv("HORUS_ALLOW_GPU_CONTEND", raising=False)
    register_pre_work_retriever(None)
    return horus_home


class MockOllamaServer:
    """Thread-safe local mock Ollama HTTP server for deterministic CPU tests."""

    def __init__(
        self,
        *,
        tags: list[str] | None = None,
        resident: list[str] | None = None,
        redirect_to: str | None = None,
        generate_text: str = "def two_fer(name='you'):\n    return f'One for {name}, one for me.'",
    ) -> None:
        self.tags = tags if tags is not None else ["gemma3:1b"]
        self.resident = resident if resident is not None else []
        self.redirect_to = redirect_to
        self.generate_text = generate_text
        self.requests_seen: list[tuple[str, str]] = []
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    @property
    def base_url(self) -> str:
        assert self._server is not None
        host, port = self._server.server_address[:2]
        return f"http://{host}:{port}"

    def __enter__(self) -> "MockOllamaServer":
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                return

            def _send(self, code: int, payload: dict[str, Any]) -> None:
                body = json.dumps(payload).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                outer.requests_seen.append(("GET", self.path))
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                if self.path == "/api/tags":
                    self._send(200, {"models": [{"name": m} for m in outer.tags]})
                    return
                if self.path == "/api/ps":
                    self._send(200, {"models": [{"name": m} for m in outer.resident]})
                    return
                self._send(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                outer.requests_seen.append(("POST", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                _ = self.rfile.read(length) if length > 0 else b""
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                if self.path == "/api/generate":
                    self._send(200, {"response": outer.generate_text, "eval_count": 12})
                    return
                self._send(404, {"error": "not found"})

        self._server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *args: Any) -> None:
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=2.0)


@pytest.fixture
def mock_ollama_factory():
    return MockOllamaServer
