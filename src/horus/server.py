# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Self-contained loopback HTTP API (`horus serve`) reading M1 SQLite tables directly."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import sqlite3
from collections.abc import Sequence
from dataclasses import asdict
from functools import partial
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from horus import __version__
from horus.config import DEFAULT_SERVE_HOST, DEFAULT_SERVE_PORT, retrieve_pre_work_context
from horus.db import connect, init_db, resolve_db_path
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import LOOPBACK_HOSTS, OllamaInferenceProvider
from horus.inference.router import InferenceRouter
from horus.sessions import SessionError, SessionService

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
        allow_gpu_contend: bool | None = None,
        ollama_provider: OllamaInferenceProvider | None = None,
        litert_provider: LiteRTLMProvider | None = None,
        sessions: SessionService | None = None,
    ) -> None:
        self.sessions = sessions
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

    def _handle_sessions(self, method: str) -> bool:
        """Serve `/api/sessions...`. Returns False for any other path."""
        url = urlsplit(self.path)
        parts = url.path.strip("/").split("/")
        if parts[:2] != ["api", "sessions"]:
            return False
        try:
            # Read the body first: the connection is reused, so leftover bytes would corrupt the next request.
            body = self._read_json_body() if method == "POST" else {}
            self._send_json(HTTPStatus.OK, self._session_reply(method, parts[2:], parse_qs(url.query), body))
        except SessionError as exc:
            self._send_json(exc.status, {"error": str(exc), "code": exc.code})
        except ValueError as exc:
            self.close_connection = True
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "INVALID_REQUEST"})
        return True

    def _check_caller(self, service: SessionService) -> None:
        # A web page that points its own hostname at this port still sends that hostname.
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in LOOPBACK_HOSTS:
            raise SessionError(403, "BAD_HOST", "Use a loopback address.")
        if not service.authorized(self.headers.get("Authorization")):
            raise SessionError(401, "UNAUTHORIZED", "Send the token from HORUS_HOME/serve.token as a bearer token.")
    def _session_reply(
        self, method: str, parts: list[str], query: dict[str, list[str]], body: dict[str, Any]
    ) -> dict[str, Any]:
        service = self._horus_server.sessions
        if service is None:
            raise SessionError(404, "SESSIONS_OFF", "Start the server with --repo to allow engineering sessions.")
        self._check_caller(service)
        match (method, *parts):
            case ("GET",):
                return service.list_sessions()
            case ("POST",):
                return service.create_session(body)
            case ("GET", sid):
                return service.get_session(sid)
            case ("GET", sid, "events"):
                def number(name: str) -> float:
                    return float(query.get(name, ["0"])[0])

                return service.events(
                    sid, after=int(number("after")), live=int(number("live")), wait_s=number("wait")
                )
            case ("GET", sid, "diff"):
                return service.diff(sid)
            case ("POST", sid, "messages"):
                return service.submit(sid, body)
            case ("POST", sid, "cancel"):
                return service.cancel(sid)
            case ("POST", sid, "resume"):
                return service.resume(sid, body)
            case ("POST", sid, "checkpoint"):
                return service.checkpoint(sid, body)
        raise SessionError(404, "UNKNOWN_ENDPOINT", "Unknown session endpoint.")

    def _require_workspace_auth(self) -> list[Path]:
        srv = self._horus_server
        if srv.sessions is not None:
            self._check_caller(srv.sessions)
            return list(srv.sessions.repos)
        host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in LOOPBACK_HOSTS:
            raise SessionError(403, "BAD_HOST", "Use a loopback address.")
        return []

    def _handle_open_quantum(self, method: str) -> bool:
        """Clients may list, prepare and inspect their own requests. No dispatch route."""
        url = urlsplit(self.path)
        if not url.path.startswith("/api/research/open-quantum"):
            return False
        from horus.research import backends, oq_lab

        self.close_connection = True
        try:
            service = self._horus_server.sessions
            if service is None:
                raise SessionError(404, "SESSIONS_OFF", "Start HORUS with --repo.")
            self._check_caller(service)
            # The TLS link authenticates each paired phone before calling this handler.
            owner = hashlib.sha256(self.headers["Authorization"].encode()).hexdigest()
            if method == "POST":
                length = int(self.headers.get("Content-Length", "0"))
                if (not 0 < length <= 2 * oq_lab.MAX_QASM + 1024
                        or len(self.headers.get_all("Content-Length")) != 1
                        or "Transfer-Encoding" in self.headers or "Content-Encoding" in self.headers
                        or self.headers.get_content_type() != "application/json"):
                    raise ValueError
                raw = self.rfile.read(length)
            if url.query or url.fragment or self.headers.get("Origin"):
                raise ValueError
            if method == "GET" and url.path == oq_lab.API:
                payload = oq_lab.catalog()
            elif method == "GET" and url.path.startswith(oq_lab.API + "/"):
                key = url.path[len(oq_lab.API) + 1:]
                if not backends._UUID.fullmatch(key):
                    raise ValueError
                payload = oq_lab.status(key, owner)
            elif method == "POST" and url.path == oq_lab.API:
                data = json.loads(raw.decode(), object_pairs_hook=backends._unique)
                if len(raw) != length or not isinstance(data, dict):
                    raise ValueError
                payload = oq_lab.preview(data, owner)
            else:
                raise SessionError(404, "UNKNOWN_ENDPOINT", "No such Open Quantum route.")
        except (SessionError, oq_lab.LabError) as exc:
            self._send_json(exc.status, {"code": exc.code, "error": str(exc)})
        except (ValueError, RecursionError):
            self._send_json(400, {"code": "INVALID_REQUEST", "error": "Invalid Open Quantum request."})
        except (OSError, sqlite3.Error):
            self._send_json(503, {"code": "OQ_STORAGE", "error": "Workstation journal unavailable."})
        else:
            self._send_json(200, payload)
        return True

    def _handle_backends(self, method: str) -> bool:
        url = urlsplit(self.path)
        if url.path != "/api/research/backends":
            return False
        from horus.research import backends

        # The general workspace routes allow unauthenticated loopback if sessions
        # are disabled. Provider configuration always requires a session token.
        try:
            service = self._horus_server.sessions
            if service is None:
                raise SessionError(404, "SESSIONS_OFF", "Start HORUS with --repo.")
            self._check_caller(service)
            if url.query:
                raise ValueError
            if method == "GET":
                payload = backends.inventory()
            else:
                length = int(self.headers.get("Content-Length", "0"))
                if (not 0 < length <= backends.LIMIT or self.headers.get("Transfer-Encoding")
                        or self.headers.get("Content-Encoding")
                        or self.headers.get("Content-Type", "").partition(";")[0].strip() != "application/json"):
                    raise ValueError
                raw = self.rfile.read(length)
                if len(raw) != length:
                    raise ValueError
                payload = backends.local_review(backends.decode(raw))
            self._send_json(HTTPStatus.OK, payload)
        except SessionError as exc:
            self.close_connection = True
            self._send_json(exc.status, {"code": exc.code, "error": str(exc)})
        except (ValueError, RecursionError):
            self.close_connection = True
            self._send_json(HTTPStatus.BAD_REQUEST, {"code": "INVALID_REVIEW"})
        return True

    def do_GET(self) -> None:  # noqa: N802
        if self._handle_sessions("GET") or self._handle_backends("GET") or self._handle_open_quantum("GET"):
            return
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

            # --- Read-only runtime records for the Quantum IDE HORUS review surface ---
            # All endpoints below are GET-only, serve real rows from the actual db, and
            # never fabricate operational data. Nothing here grants admission or execution.

            if path == "/api/thoth/examinations":
                exams = conn.execute(
                    """
                    SELECT e.slug, e.title, e.pass_threshold, c.slug AS course_slug
                    FROM thoth_examinations e JOIN thoth_courses c ON c.id = e.course_id
                    ORDER BY e.slug ASC
                    """
                ).fetchall()
                attempts = conn.execute(
                    """
                    SELECT a.id, e.slug AS exam_slug, a.subject_id, a.score, a.passed,
                           a.capability_class, a.is_fixture, a.receipt_id, a.created_at
                    FROM thoth_exam_attempts a JOIN thoth_examinations e ON e.id = a.exam_id
                    ORDER BY a.created_at DESC
                    """
                ).fetchall()
                self._send_json(HTTPStatus.OK, {
                    "examinations": [dict(r) for r in exams],
                    "attempts": [dict(r) for r in attempts],
                })
                return

            if path == "/api/thoth/qualifications":
                rows = conn.execute(
                    """
                    SELECT id, subject_id, skill_id, exam_attempt_id, credential_tier,
                           capability_class, is_fixture, score, awarded_at
                    FROM thoth_qualifications ORDER BY awarded_at DESC
                    """
                ).fetchall()
                self._send_json(HTTPStatus.OK, {"qualifications": [dict(r) for r in rows]})
                return

            if path == "/api/workforce/competencies":
                rows = conn.execute(
                    """
                    SELECT id, agent_id, skill_slug, proficiency, qualification_id,
                           credential_tier, capability_class, is_fixture, established_at
                    FROM workforce_competencies ORDER BY established_at DESC
                    """
                ).fetchall()
                self._send_json(HTTPStatus.OK, {"competencies": [dict(r) for r in rows]})
                return

            if path == "/api/workforce/assignments":
                rows = conn.execute(
                    """
                    SELECT assignment_id, hire_id, agent_id, project_slug, task_description,
                           task_id, status, assigned_at, completed_at
                    FROM workforce_assignments ORDER BY assigned_at DESC
                    """
                ).fetchall()
                self._send_json(HTTPStatus.OK, {"assignments": [dict(r) for r in rows]})
                return

            if path == "/api/memory/experience":
                # Verified engineering lessons only: active, non-fixture, qualified
                # capability classes. Mirrors horus.memory.experience retrieval gating.
                rows = conn.execute(
                    """
                    SELECT id, category, title, content, source_ref, tags_json, confidence,
                           capability_class, created_at
                    FROM memory_entries
                    WHERE status = 'active' AND is_fixture = 0
                      AND capability_class IN ('deterministic_verification','live_inference')
                      AND instr(tags_json, 'engineering-lesson') > 0
                    ORDER BY created_at DESC
                    """
                ).fetchall()
                lessons = []
                for r in rows:
                    try:
                        lesson = json.loads(str(r["content"]))
                    except (json.JSONDecodeError, TypeError):
                        continue
                    if lesson.get("schema") != "horus.engineering-lesson.v1":
                        continue
                    lessons.append({
                        "entry_id": r["id"],
                        "lesson_id": lesson.get("lesson_id"),
                        "task_family": lesson.get("task_family"),
                        "failure_signature": lesson.get("failure_signature"),
                        "corrected_engineering_principle": lesson.get("corrected_engineering_principle"),
                        "applicable_constraints": lesson.get("applicable_constraints"),
                        "reproducible_validation": lesson.get("reproducible_validation"),
                        "source_provenance": lesson.get("source_provenance"),
                        "evidence_digest": lesson.get("evidence_digest"),
                        "capability_class": r["capability_class"],
                        "confidence": r["confidence"],
                    })
                self._send_json(HTTPStatus.OK, {"lessons": lessons, "count": len(lessons)})
                return

            if path == "/api/benchmarks/reviews":
                # Component admission evidence: real review-export files (horus.component-review.v1)
                # with their canonical SHA-256. Read-only; the IDE performs the review client-side.
                reviews_dir = getattr(srv, "reviews_dir", None) or os.environ.get("HORUS_REVIEW_DIR")
                exports = []
                if reviews_dir:
                    rdir = Path(reviews_dir)
                    if rdir.is_dir():
                        for f in sorted(rdir.glob("*.json")):
                            raw = f.read_bytes()
                            try:
                                doc = json.loads(raw.decode("utf-8"))
                            except (json.JSONDecodeError, UnicodeDecodeError):
                                continue
                            exports.append({
                                "file": f.name,
                                "sha256": hashlib.sha256(raw).hexdigest(),
                                "schema": doc.get("schema"),
                                "component": doc.get("component"),
                                "primary": doc.get("primary"),
                                "pairs": len(doc.get("pairs", [])),
                                "suite_sha256": doc.get("suite_sha256"),
                            })
                self._send_json(HTTPStatus.OK, {
                    "reviews": exports,
                    "admission": "none",  # this surface never admits; admission is an operator/HORUS act
                    "count": len(exports),
                })
                return

            if path == "/api/evidence/receipts":
                receipts = conn.execute(
                    """
                    SELECT receipt_id, provider, model, capability_class, is_fixture,
                           response_sha256, prompt_sha256, created_at
                    FROM inference_receipts ORDER BY created_at DESC LIMIT 500
                    """
                ).fetchall()
                vcount = conn.execute("SELECT COUNT(*) FROM verification_receipts").fetchone()[0]
                self._send_json(HTTPStatus.OK, {
                    "inference_receipts": [dict(r) for r in receipts],
                    "verification_receipts_count": vcount,
                })
                return

            if path in (
                "/api/brief",
                "/api/capture/list",
                "/api/inbox/captures",
                "/api/models",
                "/api/missions",
                "/api/repos/tree",
                "/api/repos/file",
                "/api/research/experiments",
                "/api/workforce/overview",
            ):
                query = parse_qs(urlsplit(self.path).query)
                try:
                    from horus import inbox_captures as ic
                    from horus import workbench_api as wb
                    from horus.research.experiments import ExperimentError

                    repos = self._require_workspace_auth()
                    if path == "/api/brief":
                        period = (query.get("period") or [None])[0]
                        self._send_json(HTTPStatus.OK, wb.build_daily_brief(
                            conn,
                            repos=repos,
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                            period=period,
                            session_service=srv.sessions,
                        ))
                    elif path == "/api/capture/list":
                        lim = int((query.get("limit") or ["30"])[0])
                        self._send_json(HTTPStatus.OK, wb.list_captures(limit=lim))
                    elif path == "/api/inbox/captures":
                        lim = int((query.get("limit") or ["30"])[0])
                        self._send_json(HTTPStatus.OK, ic.list_inbox_captures(limit=lim))
                    elif path == "/api/models":
                        self._send_json(HTTPStatus.OK, wb.list_models_overview(
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                        ))
                    elif path == "/api/missions":
                        inc_arch = ((query.get("include_archived") or ["0"])[0]).lower() in ("1", "true", "yes")
                        self._send_json(HTTPStatus.OK, {
                            "missions": wb.list_missions(
                                conn,
                                repos=repos,
                                session_service=srv.sessions,
                                include_archived=inc_arch,
                            )
                        })
                    elif path == "/api/repos/tree":
                        raw_repo = (query.get("repo") or [None])[0]
                        rel_dir = (query.get("dir") or [""])[0]
                        self._send_json(HTTPStatus.OK, wb.inspect_repo_tree(repos, raw_repo=raw_repo, rel_dir=rel_dir))
                    elif path == "/api/repos/file":
                        raw_repo = (query.get("repo") or [None])[0]
                        rel_path = (query.get("path") or [""])[0]
                        self._send_json(HTTPStatus.OK, wb.inspect_repo_file(repos, raw_repo=raw_repo, rel_path=rel_path))
                    elif path == "/api/research/experiments":
                        exp_id = (query.get("id") or [None])[0]
                        self._send_json(HTTPStatus.OK, wb.list_research_experiments(exp_id))
                    elif path == "/api/workforce/overview":
                        self._send_json(HTTPStatus.OK, wb.workforce_overview(conn))
                except SessionError as exc:
                    self._send_json(exc.status, {"error": str(exc), "code": exc.code})
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc), "code": "FORBIDDEN"})
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc), "code": "NOT_FOUND"})
                except (ValueError, ExperimentError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "INVALID_REQUEST"})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc), "code": "INTERNAL_ERROR"})
                return

            self._send_json(
                HTTPStatus.NOT_FOUND,
                {"error": f"Unknown GET endpoint: {path}"},
            )
        finally:
            conn.close()

    def do_POST(self) -> None:  # noqa: N802
        if self._handle_sessions("POST") or self._handle_backends("POST") or self._handle_open_quantum("POST"):
            return
        path = urlsplit(self.path).path
        srv = self._horus_server

        if path.startswith("/api/inbox/captures"):
            te = (self.headers.get("Transfer-Encoding") or "").lower()
            cl_raw = self.headers.get("Content-Length")
            if "chunked" in te or cl_raw is None:
                self._send_json(HTTPStatus.LENGTH_REQUIRED, {"error": "Content-Length required; chunked encoding refused", "code": "LENGTH_REQUIRED"})
                return
            try:
                cl_int = int(cl_raw)
            except ValueError:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid Content-Length header"})
                return
            if cl_int > 65_536:
                self._send_json(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, {"error": "Capture payload exceeds 65536 bytes", "code": "PAYLOAD_TOO_LARGE"})
                return

        try:
            body = self._read_json_body()
        except ValueError as exc:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
            return

        conn = connect(srv.db_path)
        try:
            if path == "/api/inbox/captures" or (path.startswith("/api/inbox/captures/") and path.endswith("/qualify")):
                from horus import inbox_captures as ic

                try:
                    repos = self._require_workspace_auth()
                    if path == "/api/inbox/captures":
                        self._send_json(HTTPStatus.OK, ic.ingest_inbox_capture(body))
                    else:
                        cap_id = path[len("/api/inbox/captures/") : -len("/qualify")].strip("/")
                        self._send_json(
                            HTTPStatus.OK,
                            ic.qualify_inbox_capture(
                                conn,
                                capture_id=cap_id,
                                repos=repos,
                                body=body,
                                ollama_provider=srv.ollama_provider,
                                litert_provider=srv.litert_provider,
                            ),
                        )
                except SessionError as exc:
                    self._send_json(exc.status, {"error": str(exc), "code": exc.code})
                except ic.InboxReplayError as exc:
                    self._send_json(HTTPStatus.UNAUTHORIZED, {"error": str(exc), "code": "NONCE_REPLAY"})
                except ic.InboxForbiddenError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc), "code": "FORBIDDEN_SURFACE"})
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc), "code": "NOT_FOUND"})
                except ValueError as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "INVALID_REQUEST"})
                return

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
                raw_contend = body.get("allow_gpu_contend", srv.allow_gpu_contend)
                # None leaves the decision to HORUS_ALLOW_GPU_CONTEND in OllamaInferenceProvider.
                allow_gpu_contend = None if raw_contend is None else bool(raw_contend)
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
                from horus import workbench_api as wb

                raw_model_str = str(model).strip() if model is not None else ""
                if raw_model_str and not wb.is_plausible_model_tag(raw_model_str):
                    # Heal poisoned multi-line/prose clipboard pastes sent as model tag; default to top ranked model.
                    oh_local = ollama.health()
                    safe_model, _ = wb.sanitize_and_resolve_model(None, oh_local.models or [], oh_local.resident_models or [])
                elif not raw_model_str:
                    oh_local = ollama.health()
                    safe_model, _ = wb.sanitize_and_resolve_model(None, oh_local.models or [], oh_local.resident_models or [])
                else:
                    safe_model = raw_model_str

                req = InferenceRequest(
                    prompt=prompt,
                    model=safe_model,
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
                        "text": wb.clean_model_reply(resp.text),
                        "latency_ms": resp.latency_ms,
                        "metadata": resp.metadata,
                    },
                )
                return

            if path in (
                "/api/brief/summarize",
                "/api/brief/notes",
                "/api/capture/resolve",
                "/api/dual-infer",
                "/api/missions/promote",
                "/api/missions/action",
                "/api/research/circuit",
                "/api/research/simulate",
                "/api/research/rerun",
                "/api/workforce/action",
                "/api/terminal/exec",
            ):
                try:
                    from horus import workbench_api as wb
                    from horus.research.experiments import ExperimentError

                    repos = self._require_workspace_auth()
                    if path == "/api/brief/summarize":
                        brief_payload = wb.build_daily_brief(
                            conn,
                            repos=repos,
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                            period=str(body.get("period") or "") or None,
                            session_service=srv.sessions,
                        )
                        self._send_json(HTTPStatus.OK, wb.summarize_daily_brief(
                            conn,
                            brief_payload,
                            model=str(body.get("model") or "") or None,
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                        ))
                    elif path == "/api/brief/notes":
                        self._send_json(HTTPStatus.OK, wb.upsert_brief_note(body))
                    elif path == "/api/capture/resolve":
                        self._send_json(HTTPStatus.OK, wb.resolve_capture(
                            conn,
                            repos=repos,
                            session_service=srv.sessions,
                            body=body,
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                        ))
                    elif path == "/api/dual-infer":
                        self._send_json(HTTPStatus.OK, wb.dual_intelligence_compare(
                            conn,
                            prompt=str(body.get("prompt") or ""),
                            model_a=str(body.get("model_a") or "") or None,
                            model_b=str(body.get("model_b") or "") or None,
                            system_prompt=str(body.get("system_prompt") or "") or None,
                            ollama_provider=srv.ollama_provider,
                            litert_provider=srv.litert_provider,
                            allow_gpu_contend=srv.allow_gpu_contend,
                        ))
                    elif path == "/api/missions/promote":
                        self._send_json(HTTPStatus.OK, wb.promote_to_mission(
                            conn,
                            session_service=srv.sessions,
                            body=body,
                        ))
                    elif path == "/api/missions/action":
                        self._send_json(HTTPStatus.OK, wb.mission_action(
                            conn,
                            repos=repos,
                            session_service=srv.sessions,
                            body=body,
                        ))
                    elif path == "/api/research/circuit":
                        self._send_json(HTTPStatus.OK, wb.compile_dna_circuit(repos, body))
                    elif path == "/api/research/simulate":
                        self._send_json(HTTPStatus.OK, wb.simulate_dna_circuit(repos, body))
                    elif path == "/api/research/rerun":
                        self._send_json(HTTPStatus.OK, wb.rerun_dna_experiment(body))
                    elif path == "/api/workforce/action":
                        self._send_json(HTTPStatus.OK, wb.workforce_action(
                            conn,
                            repos=repos,
                            body=body,
                            ollama_provider=srv.ollama_provider,
                        ))
                    elif path == "/api/terminal/exec":
                        self._send_json(HTTPStatus.OK, wb.execute_workbench_terminal(
                            repos,
                            session_service=srv.sessions,
                            body=body,
                        ))
                except SessionError as exc:
                    self._send_json(exc.status, {"error": str(exc), "code": exc.code})
                except ProviderUnavailableError as exc:
                    self._send_json(HTTPStatus.SERVICE_UNAVAILABLE, {"error": str(exc), "capability_class": "unverified"})
                except PermissionError as exc:
                    self._send_json(HTTPStatus.FORBIDDEN, {"error": str(exc), "code": "FORBIDDEN"})
                except FileNotFoundError as exc:
                    self._send_json(HTTPStatus.NOT_FOUND, {"error": str(exc), "code": "NOT_FOUND"})
                except (ValueError, ExperimentError) as exc:
                    self._send_json(HTTPStatus.BAD_REQUEST, {"error": str(exc), "code": "INVALID_REQUEST"})
                except Exception as exc:
                    self._send_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc), "code": "INTERNAL_ERROR"})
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
    allow_gpu_contend: bool | None = None,
    ollama_provider: OllamaInferenceProvider | None = None,
    litert_provider: LiteRTLMProvider | None = None,
    repos: Sequence[str | Path] = (),
    worker_env: dict[str, str] | None = None,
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
        sessions=SessionService(repos, db_path=db_path, worker_env=worker_env) if repos else None,
    )


def run_server(
    *,
    host: str = DEFAULT_SERVE_HOST,
    port: int = DEFAULT_SERVE_PORT,
    db_path: str | Path | None = None,
    allow_gpu_contend: bool | None = None,
    repos: Sequence[str | Path] = (),
) -> None:
    """Start horus serve and block until interrupted."""
    server = create_server(
        host=host,
        port=port,
        db_path=db_path,
        allow_gpu_contend=allow_gpu_contend,
        repos=repos,
    )
    bound_host, bound_port = server.server_address[:2]
    if server.sessions is not None:
        for item in server.sessions.recover_interrupted():
            print(f"Recorded as interrupted (resume available): {item['session_id']} {item['text'][:80]!r}", flush=True)
    print(f"HORUS loopback server listening on http://{bound_host}:{bound_port}", flush=True)

    import signal
    import threading

    def _stop(_sig: int, _frame: Any) -> None:  # systemd stop / kill: shut down like Ctrl-C
        raise KeyboardInterrupt

    previous = signal.signal(signal.SIGTERM, _stop) if threading.current_thread() is threading.main_thread() else None
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        # Workers get SIGINT first, so each records its own cancellation before it exits.
        if server.sessions is not None:
            server.sessions.close()
        server.server_close()
        if previous is not None:
            signal.signal(signal.SIGTERM, previous)
        print("HORUS loopback server stopped", flush=True)
