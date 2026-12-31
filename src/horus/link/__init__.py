# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The paired-phone door to HORUS sessions.

TLS with a certificate the phone pins, one token per paired device, and only the session and
inference endpoints. It binds to loopback like the rest of HORUS; `scripts/windows-link.ps1`
is what lets the phone's network reach it.

Pairing: the console shows a one-time code. Each side proves it knows the code over the
certificate it actually saw, so something in the middle cannot pass either proof on.
"""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import socket
import ssl
import subprocess
import threading
import time
from collections.abc import Sequence
from http import HTTPStatus
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from horus.config import get_horus_home
from horus.db import init_db, resolve_db_path
from horus.server import HorusHTTPServer, HorusRequestHandler
from horus.sessions import SessionError, SessionService

logger = logging.getLogger("horus.link")

PHONE_PORT = 8776  # what the phone dials; Windows forwards it
LINK_PORT = 8777  # where HORUS listens inside WSL; the two cannot share a port
_TAILSCALE_CGNAT = ipaddress.ip_network("100.64.0.0/10")


def validate_link_bind_host(host: str) -> str:
    """Allow only loopback or private WireGuard Tailscale CGNAT (100.64.0.0/10); refuse public/LAN/wildcard."""
    clean = (host or "").strip()
    low = clean.lower().strip("[]")
    if low in ("127.0.0.1", "::1", "localhost"):
        return clean
    try:
        addr = ipaddress.ip_address(low)
    except ValueError as exc:
        raise ValueError(f"Refusing non-loopback/non-Tailscale link bind host {host!r}") from exc
    if isinstance(addr, ipaddress.IPv4Address) and addr in _TAILSCALE_CGNAT:
        return str(addr)
    raise ValueError(
        f"Refusing unrestricted link bind host {host!r}; only loopback or private Tailscale 100.64.0.0/10 is allowed"
    )


def discover_tailscale_ipv4() -> list[str]:
    """Return active local IPv4 addresses inside Tailscale 100.64.0.0/10 on this node."""
    try:
        out = subprocess.run(
            ["ip", "-4", "-o", "addr", "show"],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        ).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    addrs: list[str] = []
    for line in (out or "").splitlines():
        parts = line.split()
        if "inet" not in parts:
            continue
        idx = parts.index("inet")
        if idx + 1 >= len(parts):
            continue
        ip_part = parts[idx + 1].split("/", 1)[0].strip()
        try:
            ip_obj = ipaddress.ip_address(ip_part)
        except ValueError:
            continue
        if isinstance(ip_obj, ipaddress.IPv4Address) and ip_obj in _TAILSCALE_CGNAT and ip_part not in addrs:
            addrs.append(ip_part)
    return addrs
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"  # nothing that reads as something else
CODE_LENGTH = 12  # about 59 bits: too many to work through while a code lives
CODE_LIFETIME_S = 300
CODE_ATTEMPTS = 5
MAX_PAIR_BYTES = 4096


def link_home() -> Path:
    path = get_horus_home() / "link"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def _write_private(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    os.replace(tmp, path)


def _read(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def certificate() -> tuple[Path, Path, str]:
    """This machine's certificate, key and SHA-256 fingerprint, made on first use."""
    cert, key = link_home() / "cert.pem", link_home() / "key.pem"
    if not (cert.is_file() and key.is_file()):
        subprocess.run(
            ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-days", "3650", "-subj", "/CN=horus-link", "-keyout", str(key), "-out", str(cert)],
            check=True, capture_output=True, timeout=30,
        )
        key.chmod(0o600)
    der = ssl.PEM_cert_to_DER_cert(cert.read_text(encoding="ascii"))
    return cert, key, hashlib.sha256(der).hexdigest()


# -- devices


def devices() -> dict[str, dict[str, Any]]:
    return _read(link_home() / "devices.json") or {}


def unpair(device_id: str) -> bool:
    known = devices()
    if known.pop(device_id, None) is None:
        return False
    _write_private(link_home() / "devices.json", known)
    return True


def _add_device(name: str) -> str:
    token = secrets.token_hex(32)
    known = devices()
    known[secrets.token_hex(4)] = {
        "name": name[:60] or "phone",
        "token_sha256": hashlib.sha256(token.encode()).hexdigest(),
        "paired_at": time.strftime("%Y-%m-%d %H:%M"),
    }
    _write_private(link_home() / "devices.json", known)
    return token


def device_allowed(header: str | None) -> bool:
    scheme, _, value = (header or "").partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return False
    given = hashlib.sha256(value.strip().encode()).hexdigest()
    return any(hmac.compare_digest(given, d.get("token_sha256", "")) for d in devices().values())


# -- pairing


def new_code() -> str:
    """A fresh one-time code. Kept in a file so whichever HORUS process serves the link can use it."""
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    _write_private(link_home() / "pairing.json",
                   {"code": code, "expires": time.time() + CODE_LIFETIME_S, "attempts": CODE_ATTEMPTS})
    return "-".join(code[i : i + 4] for i in range(0, CODE_LENGTH, 4))


def proof(code: str, side: str, nonce: str, fingerprint: str) -> str:
    plain = "".join(c for c in code.upper() if c.isalnum())
    return hmac.new(plain.encode(), f"{side}|{nonce}|{fingerprint}".encode(), hashlib.sha256).hexdigest()


_pair_lock = threading.Lock()


def redeem(nonce: str, client_proof: str, name: str, fingerprint: str) -> dict[str, str]:
    path = link_home() / "pairing.json"
    with _pair_lock:
        pending = _read(path)
        if not pending or time.time() > pending["expires"] or pending["attempts"] <= 0:
            path.unlink(missing_ok=True)
            raise SessionError(403, "NO_CODE", "No pairing code is active. Run /pair on the PC.")
        expected = proof(pending["code"], "client", nonce, fingerprint)
        if not hmac.compare_digest(expected.encode(), client_proof.encode()):
            pending["attempts"] -= 1
            _write_private(path, pending)
            raise SessionError(403, "BAD_CODE", "That code does not match.")
        path.unlink(missing_ok=True)  # one use
        return {"token": _add_device(name), "proof": proof(pending["code"], "server", nonce, fingerprint)}


# -- server


class LinkHandler(HorusRequestHandler):
    """Only pairing, sessions and inference; everything but pairing needs a device token."""

    def _check_caller(self, service: SessionService) -> None:
        pass  # done in _admit, before any request reaches the shared handler

    def _refuse(self, status: int, code: str, message: str) -> None:
        self.close_connection = True  # an unread body must not be parsed as the next request
        self._send_json(status, {"error": message, "code": code})

    def _discard_body(self) -> None:
        """Read a refused request's body: closing on unread data resets the connection and loses the reply."""
        length = self.headers.get("Content-Length", "0")
        if length.isdigit():
            self.rfile.read(min(int(length), 65536))

    def _admit(self, method: str) -> bool:
        path = urlsplit(self.path).path
        allowed_get = path in (
            "/api/sessions",
            "/api/runtime/identity",
            "/api/brief",
            "/api/capture/list",
            "/api/inbox/captures",
            "/api/models",
            "/api/missions",
            "/api/repos/tree",
            "/api/repos/file",
            "/api/research/experiments",
            "/api/workforce/overview",
        ) or path.startswith("/api/sessions/")
        allowed_post = (
            path in (
                "/api/sessions",
                "/api/infer",
                "/api/dual-infer",
                "/api/brief/summarize",
                "/api/brief/notes",
                "/api/capture/resolve",
                "/api/inbox/captures",
                "/api/missions/promote",
                "/api/missions/action",
                "/api/research/circuit",
                "/api/research/simulate",
                "/api/research/rerun",
                "/api/workforce/action",
                "/api/terminal/exec",
            )
            or path.startswith("/api/sessions/")
            or (path.startswith("/api/inbox/captures/") and path.endswith("/qualify"))
        )
        allowed = (method == "GET" and allowed_get) or (method == "POST" and allowed_post)
        if not (allowed and device_allowed(self.headers.get("Authorization"))):
            self._discard_body()
        if not allowed:
            self._refuse(HTTPStatus.NOT_FOUND, "UNKNOWN_ENDPOINT", "Not available to paired devices.")
            return False
        if not device_allowed(self.headers.get("Authorization")):
            self._refuse(HTTPStatus.UNAUTHORIZED, "UNAUTHORIZED", "This device is not paired.")
            return False
        return True

    def do_GET(self) -> None:  # noqa: N802
        if self._admit("GET"):
            super().do_GET()

    def do_POST(self) -> None:  # noqa: N802
        if urlsplit(self.path).path != "/pair":
            if self._admit("POST"):
                super().do_POST()
            return
        try:
            if int(self.headers.get("Content-Length", "0")) > MAX_PAIR_BYTES:
                raise ValueError("too large")
            body = self._read_json_body()
            reply = redeem(str(body.get("nonce", "")), str(body.get("proof", "")), str(body.get("name", "")),
                           self.server.fingerprint)  # type: ignore[attr-defined]
            self._send_json(HTTPStatus.OK, reply)
        except SessionError as exc:
            self._refuse(exc.status, exc.code, str(exc))
        except ValueError as exc:
            self._refuse(HTTPStatus.BAD_REQUEST, "INVALID_REQUEST", str(exc))


class LinkServer(HorusHTTPServer):
    def __init__(self, repos: Sequence[str | Path], *, db_path: str | Path | None = None,
                 port: int = LINK_PORT, host: str = "127.0.0.1") -> None:
        safe_host = validate_link_bind_host(host)
        cert, key, self.fingerprint = certificate()
        self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self._tls.minimum_version = ssl.TLSVersion.TLSv1_2
        self._tls.load_cert_chain(cert, key)
        db = resolve_db_path(db_path)
        init_db(db)
        super().__init__((safe_host, port), LinkHandler, db_path=db,
                         sessions=SessionService(repos, db_path=db))

    def finish_request(self, request: Any, client_address: Any) -> None:
        # Handshake here, in the connection's own thread: a silent client must not block the others.
        request.settimeout(40)
        with self._tls.wrap_socket(request, server_side=True) as tls:
            super().finish_request(tls, client_address)

    def handle_error(self, request: Any, client_address: Any) -> None:
        logger.debug("link connection from %s failed", client_address, exc_info=True)

    def start(self) -> LinkServer:
        threading.Thread(target=self.serve_forever, name="horus-link", daemon=True).start()
        return self

    def stop(self) -> None:
        self.shutdown()
        self.server_close()
        if self.sessions is not None:
            self.sessions.close()


def serving(port: int = LINK_PORT, timeout: float = 3.0) -> bool:
    """Is this PC's phone link what answers on `port`? Only our certificate counts."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # checked by fingerprint below
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as raw, context.wrap_socket(raw) as tls:
            presented = hashlib.sha256(tls.getpeercert(binary_form=True)).hexdigest()
    except OSError:
        return False
    return presented == certificate()[2]


def pc_addresses() -> list[str]:
    """Addresses a phone might reach this PC on. Under WSL these belong to Windows."""
    try:
        out = subprocess.run(["/mnt/c/Windows/System32/ipconfig.exe"], capture_output=True, text=True,
                             errors="replace", timeout=10, check=False).stdout
    except (OSError, subprocess.TimeoutExpired):
        out = ""
    found, virtual = [], False
    for line in out.splitlines():
        if line and not line[0].isspace():
            virtual = "vEthernet" in line
        elif "IPv4" in line and not virtual:
            found.append(line.rsplit(":", 1)[1].strip())
    return found


def pairing_text() -> str:
    code = new_code()
    where = ", ".join(pc_addresses()) or "this PC's Wi-Fi address"
    return (
        f"\n   ┌──────────────────────┐\n   │   {code}   │\n   └──────────────────────┘\n"
        f"On the phone: HORUS app → enter this code → Pair with my PC.\n"
        f"Works once, for {CODE_LIFETIME_S // 60} minutes. PC address if asked: {where} (port {PHONE_PORT})."
    )
