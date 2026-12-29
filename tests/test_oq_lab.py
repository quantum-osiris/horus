# SPDX-License-Identifier: Apache-2.0
"""Admission, one-time approval and recovery at the HORUS Lab boundary."""

import subprocess
import sys
from contextlib import closing

import pytest


def test_lab_has_a_separate_operator_command():
    result = subprocess.run(
        [sys.executable, "-B", "-m", "horus", "open-quantum", "--help"],
        text=True,
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode == 0 and "approve" in result.stdout, result.stderr
    assert "--yes" not in result.stdout


def test_loopback_requires_session_bearer_and_opt_in(tmp_path, monkeypatch):
    import json
    from http.client import HTTPConnection
    from threading import Thread
    from types import SimpleNamespace

    from horus.research import oq_lab
    from horus.server import HorusHTTPServer, HorusRequestHandler

    monkeypatch.delenv("HORUS_OPEN_QUANTUM", raising=False)
    srv = HorusHTTPServer(("127.0.0.1", 0), HorusRequestHandler, db_path=tmp_path / "db")
    thread = Thread(target=srv.serve_forever, daemon=True)
    thread.start()

    def call(path=oq_lab.API, host="localhost", token="Bearer local"):
        with closing(HTTPConnection("127.0.0.1", srv.server_port, timeout=5)) as client:
            client.request("GET", path, headers={"Authorization": token, "Host": host})
            res = client.getresponse()
            return res.status, json.loads(res.read())["code"]

    try:
        assert call() == (404, "SESSIONS_OFF")
        srv.sessions = SimpleNamespace(authorized=lambda value: value == "Bearer local")
        assert call(host="example.org") == (403, "BAD_HOST")
        assert call(token="Bearer foreign") == (401, "UNAUTHORIZED")
        assert call() == (403, "OQ_DISABLED")
        assert call(path=oq_lab.API + "?submit=true") == (400, "INVALID_REQUEST")
        assert call(path=oq_lab.API + "/approve") == (400, "INVALID_REQUEST")
    finally:
        srv.shutdown()
        srv.server_close()
        thread.join(5)


@pytest.mark.parametrize(
    "replacement",
    [
        {"shots": True},
        {"shots": 0},
        {"shots": 4097},
        {"backend": "auto"},
        {"sourceSha256": "abcd"},
        {"qasm": "not OpenQASM"},
        {"qasm": "OPENQASM 3.0;\x00"},
        {"qasm": "OPENQASM 3.0;" + " " * 65536},
        {"upload": 1},
        {"upload": False},
        {"approved": True},
        {"credits": 0},
    ],
)
def test_untrusted_fields_blocked_before_provider(replacement, monkeypatch):
    from horus.research import oq_lab, oq_provider

    monkeypatch.setenv("HORUS_OPEN_QUANTUM", "1")
    monkeypatch.setattr(oq_provider, "quote", lambda *_: pytest.fail("unexpected network call"))
    data = {
        "shots": 1,
        "backend": "11111111-1111-4111-8111-111111111111",
        "sourceSha256": "a" * 64,
        "qasm": "OPENQASM 3.0;",
        "upload": True,
    }
    with pytest.raises(oq_lab.LabError):
        oq_lab.preview(data | replacement, "client")
