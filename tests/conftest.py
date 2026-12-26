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
    # Never launch a real `ollama serve` from a test; tests that exercise the start point it at a fake.
    from horus.inference import ollama_autostart

    monkeypatch.setattr(ollama_autostart, "_which_ollama", lambda: None)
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
        send_mock_header: bool = True,
        version: str | None = "0.40.21-mock",
        digest: str | None = "a" * 64,
        done: bool = True,
        total_duration: int = 12_000_000,
        response_model: str | None = None,
    ) -> None:
        self.tags = tags if tags is not None else ["gemma3:1b"]
        self.resident = resident if resident is not None else []
        self.redirect_to = redirect_to
        self.generate_text = generate_text
        self.send_mock_header = send_mock_header
        self.version = version
        self.digest = digest
        self.done = done
        self.total_duration = total_duration
        self.response_model = response_model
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
                if outer.send_mock_header:
                    self.send_header("X-Horus-Mock-Server", "true")
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self) -> None:  # noqa: N802
                outer.requests_seen.append(("GET", self.path))
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                if self.path == "/api/version":
                    if outer.version is None:
                        self._send(404, {"error": "not found"})
                    else:
                        self._send(200, {"version": outer.version})
                    return
                if self.path == "/api/tags":
                    models_list = []
                    for m in outer.tags:
                        entry: dict[str, Any] = {"name": m}
                        if outer.digest is not None:
                            entry["digest"] = outer.digest
                        models_list.append(entry)
                    self._send(200, {"models": models_list})
                    return
                if self.path == "/api/ps":
                    self._send(200, {"models": [{"name": m} for m in outer.resident]})
                    return
                self._send(404, {"error": "not found"})

            def do_POST(self) -> None:  # noqa: N802
                outer.requests_seen.append(("POST", self.path))
                length = int(self.headers.get("Content-Length", "0"))
                raw_body = self.rfile.read(length) if length > 0 else b""
                req_data = {}
                if raw_body:
                    try:
                        req_data = json.loads(raw_body.decode("utf-8"))
                    except json.JSONDecodeError:
                        req_data = {}
                if outer.redirect_to:
                    self.send_response(302)
                    self.send_header("Location", outer.redirect_to)
                    self.end_headers()
                    return
                if self.path == "/api/generate":
                    model_name = outer.response_model or req_data.get("model") or (outer.tags[0] if outer.tags else "gemma3:1b")
                    self._send(
                        200,
                        {
                            "model": model_name,
                            "response": outer.generate_text,
                            "done": outer.done,
                            "total_duration": outer.total_duration,
                            "eval_count": 12,
                            "prompt_eval_count": 20,
                        },
                    )
                    return
                if self.path == "/api/chat":
                    model_name = outer.response_model or req_data.get("model") or (outer.tags[0] if outer.tags else "gemma3:1b")
                    self._send(
                        200,
                        {
                            "model": model_name,
                            "message": {"role": "assistant", "content": outer.generate_text, "tool_calls": []},
                            "done": outer.done,
                            "total_duration": outer.total_duration,
                            "eval_count": 12,
                            "prompt_eval_count": 20,
                        },
                    )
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
