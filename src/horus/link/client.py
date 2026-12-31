# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Pinned-TLS client for Alpha–Beta HORUS session synchronization over cellular/Tailscale or tunnel.

Verifies the peer's EC P-256 certificate SHA-256 fingerprint on every connection, authenticates
with a paired per-device bearer token, persists per-session event sequence cursors to disk
(`0o600`), and guarantees ordered, duplicate-free replay across disconnects and app backgrounding.
"""

from __future__ import annotations

import hashlib
import hmac
import http.client
import json
import os
import secrets
import socket
import ssl
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlsplit

from horus.config import get_horus_home
from horus.link import proof as compute_pair_proof


class LinkPinMismatchError(PermissionError):
    """Raised when the TLS server certificate fingerprint does not match the pinned SHA-256."""


class LinkTransportError(RuntimeError):
    """Raised when the remote HORUS link rejects or fails a request."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"HTTP {status} ({code}): {message}")
        self.status = status
        self.code = code


def _default_cursor_file() -> Path:
    folder = get_horus_home() / "link"
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder / "sync_cursors.json"


def _open_pinned_tls(host: str, port: int, pinned_sha256: str, timeout_s: float) -> ssl.SSLSocket:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    raw = socket.create_connection((host, port), timeout=timeout_s)
    try:
        tls = ctx.wrap_socket(raw, server_hostname=host)
    except Exception:
        raw.close()
        raise
    der = tls.getpeercert(binary_form=True)
    if not der:
        tls.close()
        raise LinkPinMismatchError("Peer did not present a TLS certificate")
    actual = hashlib.sha256(der).hexdigest().lower()
    expected = (pinned_sha256 or "").strip().lower()
    if not expected or not hmac.compare_digest(actual, expected):
        tls.close()
        raise LinkPinMismatchError(
            f"Pinned TLS certificate mismatch: expected {expected[:16]}..., got {actual[:16]}..."
        )
    return tls


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host: str, port: int, *, pinned_sha256: str, timeout_s: float) -> None:
        super().__init__(host, port, timeout=timeout_s)
        self._pinned_sha256 = pinned_sha256
        self._timeout_s = timeout_s

    def connect(self) -> None:
        self.sock = _open_pinned_tls(self.host, self.port, self._pinned_sha256, self._timeout_s)


def pair_with_code(
    base_url: str,
    *,
    code: str,
    pinned_cert_sha256: str,
    device_name: str = "Node Alpha Fold 8",
    timeout_s: float = 10.0,
) -> str:
    """Redeem a one-time `/pair` code over pinned TLS and verify the server's mutual proof."""
    parsed = urlsplit(base_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError(f"Pairing requires an https:// URL; got {base_url!r}")
    port = parsed.port or 8777
    nonce = secrets.token_hex(16)
    fp = pinned_cert_sha256.strip().lower()
    c_proof = compute_pair_proof(code, "client", nonce, fp)
    payload = json.dumps({"nonce": nonce, "proof": c_proof, "name": device_name}).encode("utf-8")

    conn = _PinnedHTTPSConnection(parsed.hostname, port, pinned_sha256=fp, timeout_s=timeout_s)
    try:
        conn.request(
            "POST",
            "/pair",
            body=payload,
            headers={"Content-Type": "application/json", "Content-Length": str(len(payload))},
        )
        resp = conn.getresponse()
        raw = resp.read(65536)
    finally:
        conn.close()
    doc = json.loads(raw.decode("utf-8", errors="replace") or "{}")
    if resp.status != 200:
        raise LinkTransportError(resp.status, str(doc.get("code") or "PAIR_FAILED"), str(doc.get("error") or resp.reason))
    expected_server = compute_pair_proof(code, "server", nonce, fp)
    if not hmac.compare_digest(str(doc.get("proof") or ""), expected_server):
        raise LinkPinMismatchError("Server mutual pairing proof failed verification")
    token = str(doc.get("token") or "").strip()
    if not token:
        raise LinkTransportError(502, "EMPTY_TOKEN", "Server returned empty device token")
    return token


class HorusLinkClient:
    """Authenticated pinned-TLS HORUS session synchronization client."""

    def __init__(
        self,
        base_url: str,
        *,
        device_token: str,
        pinned_cert_sha256: str,
        cursor_path: Path | None = None,
        timeout_s: float = 15.0,
    ) -> None:
        parsed = urlsplit(base_url)
        if parsed.scheme != "https" or not parsed.hostname:
            raise ValueError(f"HorusLinkClient requires an https:// endpoint; got {base_url!r}")
        if not (device_token or "").strip():
            raise ValueError("device_token must be non-empty")
        if not (pinned_cert_sha256 or "").strip():
            raise ValueError("pinned_cert_sha256 must be non-empty")
        self.host = parsed.hostname
        self.port = parsed.port or 8777
        self._token = device_token.strip()
        self._pinned = pinned_cert_sha256.strip().lower()
        self._cursor_path = Path(cursor_path) if cursor_path is not None else _default_cursor_file()
        self._timeout_s = timeout_s
        self._cursors: dict[str, int] = self._load_cursors()
        self._seen_seqs: dict[str, set[int]] = {}

    def _load_cursors(self) -> dict[str, int]:
        if not self._cursor_path.is_file():
            return {}
        try:
            doc = json.loads(self._cursor_path.read_text(encoding="utf-8"))
            if isinstance(doc, dict):
                return {str(k): int(v) for k, v in doc.items() if isinstance(v, int) and v >= 0}
        except (OSError, ValueError):
            pass
        return {}

    def _save_cursors(self) -> None:
        self._cursor_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self._cursor_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self._cursors, fh, sort_keys=True)
        os.replace(tmp, self._cursor_path)

    def cursor_for(self, session_id: str) -> int:
        return int(self._cursors.get(session_id, 0))

    def _request(self, method: str, path: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        raw_body = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self._token}"}
        if raw_body is not None:
            headers["Content-Type"] = "application/json"
            headers["Content-Length"] = str(len(raw_body))
        conn = _PinnedHTTPSConnection(self.host, self.port, pinned_sha256=self._pinned, timeout_s=self._timeout_s)
        try:
            conn.request(method, path, body=raw_body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(2_000_000)
        finally:
            conn.close()
        doc = json.loads(raw.decode("utf-8", errors="replace") or "{}")
        if resp.status >= 400:
            raise LinkTransportError(
                resp.status,
                str(doc.get("code") or "HTTP_ERROR"),
                str(doc.get("error") or resp.reason),
            )
        return doc if isinstance(doc, dict) else {"value": doc}

    def runtime_identity(self) -> dict[str, Any]:
        return self._request("GET", "/api/runtime/identity")

    def list_sessions(self) -> dict[str, Any]:
        return self._request("GET", "/api/sessions")

    def create_session(self, *, repo: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {}
        if repo:
            payload["repo"] = repo
        return self._request("POST", "/api/sessions", payload)

    def get_session(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/sessions/{session_id}")

    def submit_message(self, session_id: str, text: str, *, request_id: str | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"text": text}
        if request_id:
            payload["request_id"] = request_id
        return self._request("POST", f"/api/sessions/{session_id}/messages", payload)

    def resume_session(
        self,
        session_id: str,
        *,
        request_id: str | None = None,
        accept_current_files: bool = False,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {"accept_current_files": accept_current_files}
        if request_id:
            payload["request_id"] = request_id
        return self._request("POST", f"/api/sessions/{session_id}/resume", payload)

    def sync_events(self, session_id: str, *, wait_s: float = 0.0) -> list[dict[str, Any]]:
        """Pull new journal events after the persisted cursor in strict ascending order without duplicates."""
        after = self.cursor_for(session_id)
        qs = urlencode({"after": after, "wait": max(0.0, float(wait_s))})
        reply = self._request("GET", f"/api/sessions/{session_id}/events?{qs}")
        raw_events = reply.get("events") if isinstance(reply.get("events"), list) else []
        seen = self._seen_seqs.setdefault(session_id, set())
        ordered: list[dict[str, Any]] = []
        max_seq = after
        for ev in sorted(
            (e for e in raw_events if isinstance(e, dict) and isinstance(e.get("seq"), int)),
            key=lambda item: int(item["seq"]),
        ):
            seq = int(ev["seq"])
            if seq <= after or seq in seen:
                continue
            seen.add(seq)
            ordered.append(ev)
            max_seq = max(max_seq, seq)
        srv_after = reply.get("after")
        if isinstance(srv_after, int):
            max_seq = max(max_seq, srv_after)
        if max_seq > after:
            self._cursors[session_id] = max_seq
            self._save_cursors()
        return ordered

    def get_diff(self, session_id: str) -> dict[str, Any]:
        return self._request("GET", f"/api/sessions/{session_id}/diff")

    def workforce_overview(self) -> dict[str, Any]:
        return self._request("GET", "/api/workforce/overview")
