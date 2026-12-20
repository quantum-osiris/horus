"""The phone link over USB: the tunnel opens only on authorized devices, and the service unit is opt-in."""

from __future__ import annotations

import argparse
import socket
import socketserver
import threading
import time
from pathlib import Path

import pytest

from horus import link
from horus.link.cli import _run
from horus.link.usb import UsbTunnel, ready_devices, reverse
from horus.service import ServiceError, ServicePlan, _print_status
from tests.test_link import server  # noqa: F401 - fixture
from tests.test_sessions import repo  # noqa: F401 - fixture

SERIAL = "TESTSERIAL0001"


def _read(sock: socket.socket) -> str:
    def exact(n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError
            data += chunk
        return data

    return exact(int(exact(4), 16)).decode()


def _frame(text: str) -> bytes:
    return f"{len(text):04x}{text}".encode()


class FakeAdbServer(socketserver.ThreadingTCPServer):
    daemon_threads = True

    def __init__(self, listing: str, *, refuse: str = "") -> None:
        super().__init__(("127.0.0.1", 0), FakeAdbHandler)
        self.listing, self.refuse = listing, refuse
        self.forwards: list[tuple[str, str]] = []
        threading.Thread(target=self.serve_forever, daemon=True).start()


class FakeAdbHandler(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            request = _read(self.request)
            if request == "host:track-devices":
                self.request.sendall(b"OKAY" + _frame(self.server.listing))
                self.request.recv(1)  # held open until the client goes
                return
            serial = request.removeprefix("host:transport:")
            self.request.sendall(b"OKAY")
            command = _read(self.request)
            if self.server.refuse:
                self.request.sendall(b"OKAYFAIL" + _frame(self.server.refuse.format(serial=serial)))
                return
            self.server.forwards.append((serial, command))
            self.request.sendall(b"OKAYOKAY")
        except (ConnectionError, OSError):
            pass


def _until(check, seconds: float = 5.0) -> bool:
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if check():
            return True
        time.sleep(0.02)
    return False


def test_only_authorized_devices_count() -> None:
    assert ready_devices(f"{SERIAL}\tdevice\nR2\tunauthorized\nR3\toffline\n") == [SERIAL]
    assert ready_devices("") == []


def test_the_tunnel_opens_on_the_authorized_phone_and_is_put_back() -> None:
    adb = FakeAdbServer(f"{SERIAL}\tdevice\nR2\tunauthorized\n")
    said: list[str] = []
    tunnel = UsbTunnel({8776: 8777, 8790: 8790}, server=adb.server_address, reopen_s=0.05, report=said.append)
    tunnel.start()
    try:
        assert _until(lambda: len(adb.forwards) >= 4)  # both ports, then again
    finally:
        tunnel.stop()
        adb.shutdown()
        adb.server_close()
    assert set(adb.forwards) == {
        (SERIAL, "reverse:forward:tcp:8776;tcp:8777"),
        (SERIAL, "reverse:forward:tcp:8790;tcp:8790"),
    }
    assert [m for m in said if "tunnel open" in m] and len([m for m in said if "tunnel open" in m]) == 1
    assert not any(SERIAL in m for m in said)


def test_a_refused_tunnel_says_why_without_the_serial() -> None:
    adb = FakeAdbServer(f"{SERIAL}\tdevice\n", refuse="device '{serial}' not found")
    try:
        with pytest.raises(ConnectionError, match="not found"):
            reverse(SERIAL, 8776, 8777, adb.server_address)
        said: list[str] = []
        tunnel = UsbTunnel({8776: 8777}, server=adb.server_address, report=said.append)
        tunnel._open([SERIAL])
    finally:
        adb.shutdown()
        adb.server_close()
    assert said and "<serial>" in said[0] and SERIAL not in said[0]


def test_serving_means_this_pcs_link(server: link.LinkServer) -> None:  # noqa: F811
    assert link.serving(server.server_address[1])
    with socket.create_server(("127.0.0.1", 0)) as other:
        threading.Thread(target=lambda: other.accept()[0].close(), daemon=True).start()
        assert not link.serving(other.getsockname()[1], timeout=1)


def test_pairing_while_the_link_runs_gives_a_code(server: link.LinkServer, capsys) -> None:  # noqa: F811
    args = argparse.Namespace(list=False, unpair=None, repo=["."], port=server.server_address[1], pair=True,
                              usb=False, usb_port=None)
    assert _run(args) == 0
    assert "enter this code" in capsys.readouterr().out


def test_the_phone_link_runs_only_when_turned_on(repo: Path, isolated_horus_env: Path) -> None:  # noqa: F811
    from horus.configuration.settings import load_settings

    flags = {"service.repos": [str(repo)], "ide.path": ""}
    assert ServicePlan.from_settings(load_settings(flags=flags, environ={})).link_unit() is None
    on = load_settings(flags={**flags, "link.enabled": True, "link.usb_ports": "8790"}, environ={})
    plan = ServicePlan.from_settings(on)
    argv = plan.link_unit().argv
    assert argv[1:5] == ("-m", "horus", "link", "--port") and argv[-3:] == ("--usb", "--usb-port", "8790")
    assert [u.name for u in plan.units()] == ["horus", "horus-link"]
    with pytest.raises(ServiceError, match="link.usb_ports"):
        ServicePlan.from_settings(load_settings(flags={**flags, "link.usb_ports": "adb"}, environ={}))


def test_status_shows_the_phone_link_next_to_the_web_ide(capsys) -> None:
    _print_status({
        "horus": {"healthy": True, "port": 8775},
        "link": {"healthy": True, "port": 8777, "devices": 1},
        "ide": {"healthy": True, "linked": True, "port": 3000},
    })
    out = capsys.readouterr().out
    assert "Phone link" in out and "port 8777" in out and "1 paired device" in out
    assert "linked to HORUS" in out
