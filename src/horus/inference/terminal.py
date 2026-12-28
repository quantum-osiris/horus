# SPDX-License-Identifier: Apache-2.0
"""The QAL terminal's one-turn, browser-reviewed OSIRIS text channel.

The sandbox never receives a browser credential, provider token, model choice
or executable action. No loopback HTTP requests and no retry on a lost reply.
"""

from __future__ import annotations

import json
import os
import socket
import struct
import threading
import time
import unicodedata

from horus.inference.base import ProviderUnavailableError

SOCKET_PATH = "/tmp/horus-assist.sock"
MODEL = "qwen/qwen3-0.6b-q4_k_m"
NOTICE = ("OSIRIS CPU chat · Review each prompt in Quantum Agent Lab. "
          "Only this message is shared. Replies cannot run tools or edit files.")
_BRIDGE_UID = 0
MAX_FRAME = 64 * 1024
TIMEOUT = 150
_UNAVAILABLE = "The OSIRIS connection is unavailable. Reconnect the Quantum Agent Lab terminal."


def enabled() -> bool:
    return os.environ.get("HORUS_QAL_TERMINAL") == "1"


def _trusted_peer(connection: socket.socket) -> bool:
    # The Linux guest's root-owned bridge is the only legitimate listener.
    peer = connection.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", peer)[1] == _BRIDGE_UID


def _read_reply(connection: socket.socket, cancel: threading.Event, deadline: float) -> str:
    data = bytearray()
    while not cancel.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise ProviderUnavailableError("Timed out waiting for OSIRIS approval or a reply.")
        connection.settimeout(min(0.1, remaining))
        try:
            chunk = connection.recv(4096)
        except TimeoutError:
            continue
        if not chunk or len(data) + len(chunk) > MAX_FRAME:
            raise ProviderUnavailableError(_UNAVAILABLE)
        data.extend(chunk)
        if b"\n" in chunk:
            if data.count(b"\n") != 1 or not data.endswith(b"\n"):
                raise ProviderUnavailableError(_UNAVAILABLE)
            # Reject duplicate fields as well as tools, commands and extra metadata.
            fields = json.loads(data.decode("utf-8"), object_pairs_hook=tuple)
            if type(fields) is not tuple or len(fields) != 1:
                raise ProviderUnavailableError(_UNAVAILABLE)
            key, value = fields[0]
            if not isinstance(value, str) or not value.strip():
                raise ProviderUnavailableError(_UNAVAILABLE)
            value.encode("utf-8")  # reject escaped lone surrogates
            if key == "error":
                raise ProviderUnavailableError(value[:240])
            if key != "answer":
                raise ProviderUnavailableError(_UNAVAILABLE)
            return value.strip()
    raise ProviderUnavailableError("Stopped waiting for OSIRIS.")


def ask(prompt: str, cancel: threading.Event) -> str:
    if not enabled() or not hasattr(socket, "SO_PEERCRED"):
        raise ProviderUnavailableError(_UNAVAILABLE)
    if not prompt.strip() or any(c not in "\n\t" and unicodedata.category(c) in {"Cc", "Cf", "Cs"} for c in prompt):
        raise ProviderUnavailableError("Enter plain text without hidden control characters.")
    if len(prompt.encode("utf-16-le")) > 6000:  # same 3,000 UTF-16 units as the browser
        raise ProviderUnavailableError("Shorten your message to 3,000 characters.")
    deadline = time.monotonic() + TIMEOUT
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
            connection.settimeout(1)
            connection.connect(SOCKET_PATH)
            if not _trusted_peer(connection) or cancel.is_set():
                raise ProviderUnavailableError(_UNAVAILABLE)
            connection.sendall(json.dumps({"request": prompt}, ensure_ascii=False).encode("utf-8") + b"\n")
            return _read_reply(connection, cancel, deadline)
    except (OSError, ValueError, RecursionError) as exc:
        raise ProviderUnavailableError(_UNAVAILABLE) from exc
