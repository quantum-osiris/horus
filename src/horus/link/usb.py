# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Keep the phone link reachable over a USB cable.

`adb reverse` lets a plugged-in phone reach a port on this PC. The tunnel ends when the cable is
pulled or the adb server restarts, so this watches the server and opens it again. It speaks to the
server directly instead of running `adb`, which would start a second server if none were running:
under WSL that one cannot see USB, and it holds the port the Windows server needs.
"""

from __future__ import annotations

import os
import select
import socket
import subprocess
import threading
from collections.abc import Callable, Mapping
from pathlib import Path

ADB_SERVER = ("127.0.0.1", 5037)
REOPEN_S = 30.0  # put the tunnel back if something else removed it
RETRY_S = 5.0  # the adb server is not there yet


def _discover_windows_adb_exe() -> Path | None:
    """Under WSL2 mirrored networking, locate Windows adb.exe (never Linux adb) so USB is visible."""
    if not os.environ.get("WSL_DISTRO_NAME") and not Path("/proc/sys/fs/binfmt_misc/WSLInterop").exists():
        return None
    users_dir = Path("/mnt/c/Users")
    if not users_dir.is_dir():
        return None
    patterns = (
        "*/AppData/Local/Microsoft/WinGet/Packages/Google.PlatformTools_*/platform-tools/adb.exe",
        "*/AppData/Local/Android/Sdk/platform-tools/adb.exe",
    )
    for pat in patterns:
        for cand in sorted(users_dir.glob(pat)):
            if cand.is_file():
                return cand
    fallback = Path("/mnt/c/Android/Sdk/platform-tools/adb.exe")
    return fallback if fallback.is_file() else None


def _try_autostart_windows_adb() -> bool:
    """Start Windows adb.exe on 127.0.0.1:5037 if no server is listening yet."""
    adb_exe = _discover_windows_adb_exe()
    if adb_exe is None:
        return False
    try:
        proc = subprocess.run(
            [str(adb_exe), "start-server"],
            capture_output=True,
            timeout=10,
            check=False,
        )
        return proc.returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def _send(sock: socket.socket, request: str) -> None:
    data = request.encode()
    sock.sendall(f"{len(data):04x}".encode() + data)


def _exact(sock: socket.socket, size: int) -> bytes:
    data = b""
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ConnectionError("the adb server closed the connection")
        data += chunk
    return data


def _block(sock: socket.socket) -> str:
    return _exact(sock, int(_exact(sock, 4), 16)).decode(errors="replace")


def _okay(sock: socket.socket) -> None:
    status = _exact(sock, 4)
    if status != b"OKAY":
        raise ConnectionError(_block(sock) if status == b"FAIL" else f"unexpected adb reply {status!r}")


def reverse(serial: str, phone_port: int, pc_port: int, server: tuple[str, int] = ADB_SERVER) -> None:
    """What `adb -s SERIAL reverse tcp:phone_port tcp:pc_port` does."""
    with socket.create_connection(server, timeout=10) as sock:
        _send(sock, f"host:transport:{serial}")
        _okay(sock)
        _send(sock, f"reverse:forward:tcp:{phone_port};tcp:{pc_port}")
        _okay(sock)  # the phone took the request
        _okay(sock)  # the tunnel is in place


def ready_devices(listing: str) -> list[str]:
    """Serials of the devices that are connected and have authorized this PC."""
    return [parts[0] for parts in (line.split("\t") for line in listing.splitlines()) if parts[1:] == ["device"]]


class UsbTunnel(threading.Thread):
    """Opens `ports` (phone port → PC port) on every authorized device, for as long as it runs."""

    def __init__(
        self,
        ports: Mapping[int, int],
        *,
        server: tuple[str, int] = ADB_SERVER,
        reopen_s: float = REOPEN_S,
        retry_s: float = RETRY_S,
        report: Callable[[str], None] = lambda message: print(message, flush=True),
    ) -> None:
        super().__init__(name="horus-usb", daemon=True)
        self.ports = dict(ports)
        self.server = server
        self.reopen_s = reopen_s
        self.retry_s = retry_s
        self.report = report
        self._stopping = threading.Event()
        self._last = ""

    def stop(self) -> None:
        self._stopping.set()

    def _say(self, message: str) -> None:
        if message != self._last:  # once per change, not every few seconds
            self._last = message
            self.report(message)

    def _open(self, serials: list[str]) -> None:
        if not serials:
            self._say("USB: no phone connected.")
            return
        for serial in serials:
            try:
                for phone_port, pc_port in self.ports.items():
                    reverse(serial, phone_port, pc_port, self.server)
            except (OSError, ValueError) as exc:
                reason = str(exc).replace(serial, "<serial>")  # the serial stays out of logs
                self._say(f"USB: could not open the tunnel ({reason}); trying again.")
                return
        ports = ", ".join(f"{a}→{b}" for a, b in self.ports.items())
        self._say(f"USB: tunnel open to {len(serials)} device(s), phone→PC ports {ports}.")

    def run(self) -> None:
        while not self._stopping.is_set():
            try:
                with socket.create_connection(self.server, timeout=10) as sock:
                    _send(sock, "host:track-devices")
                    _okay(sock)
                    serials: list[str] = []
                    while not self._stopping.is_set():
                        if select.select([sock], [], [], self.reopen_s)[0]:
                            serials = ready_devices(_block(sock))
                        self._open(serials)
            except (OSError, ValueError) as exc:
                if self.server == ADB_SERVER and _try_autostart_windows_adb():
                    continue
                self._say(f"USB: waiting for the adb server ({exc}).")
            self._stopping.wait(self.retry_s)
