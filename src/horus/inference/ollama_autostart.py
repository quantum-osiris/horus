# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Start the local Ollama server when the configured loopback address is not answering.

HORUS talks only to a loopback Ollama. On a machine where Ollama runs as its own service
(Node Beta) it is already answering and nothing here acts. On Termux there is no service
manager, so `horus`, `horus run` and `horus serve` start `ollama serve` themselves.

It never starts a second server: nothing happens when the address answers, when anything
else listens on that port, or when an `ollama serve` process is already running. It only
ever binds the configured loopback address, and never a remote one.
"""

from __future__ import annotations

import errno
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from horus.config import get_horus_home
from horus.inference.ollama import (
    DEFAULT_OLLAMA_HOST,
    LOOPBACK_HOSTS,
    _find_active_ollama_serve_pid,
)

LOG_NAME = "ollama-serve.log"
CONNECT_TIMEOUT_S = 1.0
POLL_INTERVAL_S = 0.25


@dataclass(frozen=True)
class AutostartResult:
    """What happened. `status` is one of the values documented on `ensure_local_ollama`."""

    status: str
    base_url: str
    message: str = ""
    pid: int | None = None
    log_path: str | None = None

    @property
    def answering(self) -> bool:
        return self.status in ("already_running", "started")


def _which_ollama() -> str | None:
    return shutil.which("ollama")


def _endpoint(base_url: str) -> tuple[str, int]:
    parsed = urllib.parse.urlsplit(base_url.strip())
    host = (parsed.hostname or "").lower()
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, port


def _port_state(host: str, port: int) -> str:
    """"refused" when nothing listens on host:port, "open" when something accepts, else "unknown"."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError:
        return "unknown"
    states: set[str] = set()
    for family, kind, proto, _canon, addr in infos:
        sock = socket.socket(family, kind, proto)
        sock.settimeout(CONNECT_TIMEOUT_S)
        try:
            sock.connect(addr)
            return "open"
        except ConnectionRefusedError:
            states.add("refused")
        except OSError as exc:
            states.add("refused" if exc.errno in (errno.ECONNREFUSED, errno.EADDRNOTAVAIL) else "unknown")
        finally:
            sock.close()
    return "refused" if states == {"refused"} else "unknown"


def _answers_as_ollama(base_url: str, timeout_s: float = CONNECT_TIMEOUT_S) -> bool:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{base_url}/api/version", timeout=timeout_s) as resp:
            return 200 <= resp.status < 300
    except (urllib.error.URLError, OSError, ValueError):
        return False


def _ollama_host_env(host: str, port: int) -> str:
    """OLLAMA_HOST that makes `ollama serve` listen on exactly the configured loopback address."""
    if host == "localhost":
        host = "127.0.0.1"
    if ":" in host:
        return f"[{host}]:{port}"
    return f"{host}:{port}"


def _log_tail(path: Path, lines: int = 5) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    return "\n".join(text.strip().splitlines()[-lines:])


def ensure_local_ollama(base_url: str | None = None, *, wait_s: float = 20.0) -> AutostartResult:
    """Make sure Ollama answers at the loopback `base_url`, starting `ollama serve` if nothing is there.

    Status values:
      already_running  the address answers; nothing was started
      started          `ollama serve` was started and answers
      launched         `ollama serve` was started and wait_s=0, so nobody waited for it to answer
      not_answering    `ollama serve` was started but did not answer within wait_s
      failed           `ollama serve` exited at once (see the log)
      not_loopback     the address is not loopback; HORUS never starts a remote server
      port_busy        something else listens on that port; nothing was started
      other_server     an `ollama serve` process is already running; no second one was started
      not_installed    the `ollama` command is not on PATH
      unsupported      this platform cannot start a detached process here
    """
    raw = (base_url or os.environ.get("HORUS_OLLAMA_HOST") or DEFAULT_OLLAMA_HOST).strip()
    url = raw.rstrip("/").removesuffix("/v1")
    host, port = _endpoint(url)
    if host not in LOOPBACK_HOSTS:
        return AutostartResult("not_loopback", url)

    state = _port_state(host, port)
    if state != "refused":
        if _answers_as_ollama(url):
            return AutostartResult("already_running", url)
        if state == "open":
            return AutostartResult(
                "port_busy", url,
                f"Ollama isn't answering at {url}, and something else is using port {port}, "
                "so horus didn't start one.",
            )
        return AutostartResult("not_answering", url, f"Ollama isn't answering at {url}.")

    running_pid = _find_active_ollama_serve_pid()
    if running_pid is not None:
        return AutostartResult(
            "other_server", url,
            f"Ollama isn't answering at {url}, but `ollama serve` is already running (pid {running_pid}), "
            "so horus didn't start a second one.",
            pid=running_pid,
        )

    binary = _which_ollama()
    if not binary:
        return AutostartResult(
            "not_installed", url,
            f"Ollama isn't answering at {url}, and the `ollama` command isn't installed here, "
            "so horus can't start it.",
        )
    if os.name != "posix":
        return AutostartResult("unsupported", url)

    log_dir = get_horus_home() / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / LOG_NAME
    env = dict(os.environ)
    env["OLLAMA_HOST"] = _ollama_host_env(host, port)
    with open(log_path, "ab") as log:
        log.write(f"\n--- horus started `ollama serve` on {env['OLLAMA_HOST']} at {time.ctime()} ---\n".encode())
        log.flush()
        try:
            proc = subprocess.Popen(  # noqa: S603 - fixed argv, binary from PATH
                [binary, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                env=env,
                close_fds=True,
                start_new_session=True,  # survives the terminal closing and horus exiting
            )
        except OSError as exc:
            return AutostartResult(
                "failed", url, f"Could not start `ollama serve`: {exc}", log_path=str(log_path)
            )

    deadline = time.monotonic() + max(0.0, float(wait_s))
    while True:
        code = proc.poll()
        if code is not None:
            tail = _log_tail(log_path)
            detail = f"\n{tail}" if tail else ""
            return AutostartResult(
                "failed", url,
                f"`ollama serve` exited with code {code} before answering at {url}. Log: {log_path}{detail}",
                pid=proc.pid, log_path=str(log_path),
            )
        if wait_s <= 0:
            return AutostartResult(
                "launched", url,
                f"Started `ollama serve` (pid {proc.pid}) for {url}. It keeps running after horus exits. "
                f"Log: {log_path}",
                pid=proc.pid, log_path=str(log_path),
            )
        if _answers_as_ollama(url):
            return AutostartResult(
                "started", url,
                f"Started `ollama serve` (pid {proc.pid}); it's answering at {url}. "
                f"It keeps running after horus exits. Log: {log_path}",
                pid=proc.pid, log_path=str(log_path),
            )
        if time.monotonic() >= deadline:
            return AutostartResult(
                "not_answering", url,
                f"Started `ollama serve` (pid {proc.pid}), but it hasn't answered at {url} after "
                f"{wait_s:g} s. Log: {log_path}",
                pid=proc.pid, log_path=str(log_path),
            )
        time.sleep(POLL_INTERVAL_S)
