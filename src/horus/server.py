# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Self-contained loopback HTTP API (`horus serve`) reading M1 SQLite tables directly."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from horus import __version__
from horus.config import DEFAULT_SERVE_HOST, DEFAULT_SERVE_PORT, retrieve_pre_work_context
from horus.db import connect, init_db, resolve_db_path
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import LOOPBACK_HOSTS, OllamaInferenceProvider
from horus.inference.router import InferenceRouter

logger = logging.getLogger("horus.server")

MAX_REQUEST_BYTES = 1024 * 1024  # 1 MiB


def validate_loopback_host(host: str) -> str:
    """Enforce loopback-only binding for horus serve."""
    normalized = host.strip().lower()
    if normalized not in LOOPBACK_HOSTS:
        raise ValueError(
            f"Refusing non-loopback bind host {host!r}; allowed hosts: {sorted(LOOPBACK_HOSTS)}"
        )
    return host.strip()


class HorusHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying HORUS DB path and inference config."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: tuple[str, int],
        RequestHandlerClass: type[BaseHTTPRequestHandler],
        *,
        db_path: Path | str,
        allow_gpu_contend: bool = False,
        ollama_provider: OllamaInferenceProvider | None = None,
        litert_provider: LiteRTLMProvider | None = None,
    ) -> None:
        self.db_path = db_path
        self.allow_gpu_contend = allow_gpu_contend
        self.ollama_provider = ollama_provider
        self.litert_provider = litert_provider
        super().__init__(server_address, RequestHandlerClass)


class HorusRequestHandler(BaseHTTPRequestHandler):
    """Minimal JSON HTTP handler reading M1 SQLite tables directly."""

    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: Any) -> None:
        logger.debug("horus.server: " + format, *args)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, sort_keys=True).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self) -> dict[str, Any]:
        raw_len = self.headers.get("Content-Length", "0")
        try:
            length = int(raw_len)
        except ValueError as exc:
            raise ValueError("Invalid Content-Length header") from exc
        if length < 0 or length > MAX_REQUEST_BYTES:
            raise ValueError(f"Request body size {length} out of allowed bounds")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        try:
            parsed = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON body: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError("JSON request body must be an object")
        return parsed

    @property
    def _horus_server(self) -> HorusHTTPServer:
        assert isinstance(self.server, HorusHTTPServer)
        return self.server

    def do_GET(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        srv = self._horus_server
        conn = connect(srv.db_path)
        try:
            if path == "/healthz":
                counts = {
                    "courses": conn.execute("SELECT COUNT(*) FROM thoth_courses").fetchone()[0],
                    "agents": conn.execute("SELECT COUNT(*) FROM workforce_agents").fetchone()[0],
                    "memory_entries": conn.execute("SELECT COUNT(*) FROM memory_entries").fetchone()[0],
                    "inference_receipts": conn.execute(
                        "SELECT COUNT(*) FROM inference_receipts"
                    ).fetchone()[0],
                }
                ollama = srv.ollama_provider or OllamaInferenceProvider(
                    allow_gpu_contend=srv.allow_gpu_contend,
                    timeout_s=1.5,
                )
                litert = srv.litert_provider or LiteRTLMProvider()
                self._send_json(
                    HTTPStatus.OK,
                    {
                        "status": "ok",
                        "service": "horus",
                        "version": __version__,
                        "db_path": str(srv.db_path),
                        "counts": counts,
                        "providers": {
                            "ollama": asdict(ollama.health()),
                            "litert_lm": asdict(litert.health()),
                        },
                    },
                )
                return

            if path == "/api/thoth/courses":
                rows = conn.execute(
                    """
                    SELECT id, slug, title, description, compiled_digest, created_at
                    FROM thoth_courses
                    ORDER BY created_at DESC, slug ASC
                    """
                ).fetchall()
                self._send_json(
                    HTTPStatus.OK,
                    {"courses": [dict(row) for row in rows]},
                )
                return

            if path == "/api/workforce/agents":
                rows = conn.execute(
                    """
                    SELECT agent_id, name, role_specialization, base_model, provider_hint,
                           lifecycle_stage, identity_sha256, created_at, updated_at
                    FROM workforce_agents
                    ORDER BY created_at DESC, name ASC
                    """
                ).fetchall()
                self._send_json(
                    HTTPStatus.OK,
                    {"agents": [dict(row) for row in rows]},
                )
                return

            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"Unknown GET endpoint: {path}"},
            )
        finally:
            conn.close()

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        srv = self._horus_server

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        conn = connect(srv.db_path)
        try:
            if path == "/api/memory/search":
                query = str(body.get("query", "")).strip()
                if not query:
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "'query' must be a non-empty string"},
                    )
                    return
                raw_cats = body.get("categories")
                categories: list[str] | None = None
                if raw_cats is not None:
                    if not isinstance(raw_cats, list) or not all(isinstance(c, str) for c in raw_cats):
                        self._send_json(
                            HTTPStatus.BAD_REQUEST,
                            {"error": "'categories' must be a list of strings"},
                        )
                        return
                    categories = raw_cats
                limit = int(body.get("limit", 5))
                token_budget = int(body.get("token_budget", 1200))
                hits = retrieve_pre_work_context(
                    conn,
                    query,
                    categories=categories,
                    limit=limit,
                    token_budget=token_budget,
                )
                self._send_json(HTTPStatus.OK, {"hits": hits})
                return

            if path == "/api/infer":
                prompt = body.get("prompt")
                if not isinstance(prompt, str) or not prompt.strip():
                    self._send_json(
                        HTTPStatus.BAD_REQUEST,
                        {"error": "'prompt' must be a non-empty string"},
                    )
                    return
                provider = str(body.get("provider", "auto"))
                model = body.get("model")
                system_prompt = body.get("system_prompt")
                with_memory = bool(body.get("with_memory", False))
                allow_gpu_contend = bool(body.get("allow_gpu_contend", srv.allow_gpu_contend))
                temperature = float(body.get("temperature", 0.0))
                max_tokens = int(body.get("max_tokens", 512))

                ollama = srv.ollama_provider or OllamaInferenceProvider(
                    allow_gpu_contend=allow_gpu_contend
                )
                litert = srv.litert_provider or LiteRTLMProvider()
                router = InferenceRouter(
                    conn,
                    ollama_provider=ollama,
                    litert_provider=litert,
                    allow_gpu_contend=allow_gpu_contend,
                )
                req = InferenceRequest(
                    prompt=prompt,
                    model=str(model) if model is not None else None,
                    system_prompt=str(system_prompt) if system_prompt is not None else None,
                    temperature=temperature,
                    max_tokens=max_tokens,
                )
                try:
                    resp = router.infer(req, provider=provider, with_memory=with_memory)
                except ProviderUnavailableError as exc:
                    self._send_json(
                        HTTPStatus.SERVICE_UNAVAILABLE,
                        {"error": str(exc), "capability_class": "unverified"},
                    )
                    return
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
                    return

                self._send_json(
                    HTTPStatus.OK,
                    {
                        "receipt_id": resp.receipt_id,
                        "provider": resp.provider,
                        "model": resp.model,
                        "capability_class": resp.capability_class,
                        "is_fixture": resp.is_fixture,
                        "text": resp.text,
                        "latency_ms": resp.latency_ms,
                        "metadata": resp.metadata,
                    },
                )
                return

            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"Unknown POST endpoint: {path}"},
            )
        finally:
            conn.close()


def create_server(
    *,
    host: str = DEFAULT_SERVE_HOST,
    port: int = DEFAULT_SERVE_PORT,
    db_path: str | Path | None = None,
    allow_gpu_contend: bool = False,
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
) -> HorusHTTPServer:
    """Create and initialize a loopback-bound HORUS ThreadingHTTPServer."""
    safe_host = validate_loopback_host(host)
    resolved_db = resolve_db_path(db_path)
    init_db(resolved_db)
    handler = partial(HorusRequestHandler)
    return HorusHTTPServer(
        (safe_host, int(port)),
        handler,
        db_path=resolved_db,
        allow_gpu_contend=allow_gpu_contend,
        ollama_provider=ollama_provider,
        litert_provider=litert_provider,
    )


def run_server(
    *,
    host: str = DEFAULT_SERVE_HOST,
    port: int = DEFAULT_SERVE_PORT,
    db_path: str | Path | None = None,
    allow_gpu_contend: bool = False,
) -> None:
    """Start horus serve and block until interrupted."""
    server = create_server(
        host=host,
        port=port,
        db_path=db_path,
        allow_gpu_contend=allow_gpu_contend,
    )
    bound_host, bound_port = server.server_address[:2]
    print(f"HORUS loopback server listening on http://{bound_host}:{bound_port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
