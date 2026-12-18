"""The phone link: who gets in, and what they can reach."""

from __future__ import annotations

import hashlib
import json
import ssl
import subprocess
from http.client import HTTPSConnection

import pytest

from horus import link


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    srv = link.LinkServer([repo], db_path=tmp_path / "horus.db", port=0).start()
    yield srv
    srv.stop()


def call(srv, method, path, body=None, token=None):
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    conn = HTTPSConnection("127.0.0.1", srv.server_address[1], context=ctx, timeout=10)
    conn.connect()
    assert hashlib.sha256(conn.sock.getpeercert(True)).hexdigest() == srv.fingerprint  # what the phone pins
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    conn.request(method, path, json.dumps(body) if body is not None else None, headers)
    reply = conn.getresponse()
    status, data = reply.status, json.loads(reply.read() or b"{}")
    conn.close()
    return status, data


def pair(srv, code, seen=None):
    nonce = "n1"
    fp = seen or srv.fingerprint
    status, data = call(srv, "POST", "/pair", {"nonce": nonce, "name": "Fold", "proof": link.proof(code, "client", nonce, fp)})
    if status == 200:
        assert data["proof"] == link.proof(code, "server", nonce, fp)
    return status, data


def test_pair_then_use_sessions(server):
    status, data = pair(server, link.new_code())
    assert status == 200
    token = data["token"]
    assert token not in (link.link_home() / "devices.json").read_text()
    status, listed = call(server, "GET", "/api/sessions", token=token)
    assert status == 200 and listed["repos"]
    status, made = call(server, "POST", "/api/sessions", {}, token=token)
    assert status == 200 and made["session_id"]


def test_code_works_once(server):
    code = link.new_code()
    assert pair(server, code)[0] == 200
    assert pair(server, code)[0] == 403


def test_wrong_codes_use_up_the_code(server):
    code = link.new_code()
    for _ in range(link.CODE_ATTEMPTS):
        assert pair(server, "AAAA-AAAA-AAAA")[0] == 403
    assert pair(server, code)[0] == 403


def test_expired_code(server, monkeypatch):
    code = link.new_code()
    now = link.time.time()
    monkeypatch.setattr(link.time, "time", lambda: now + link.CODE_LIFETIME_S + 1)
    assert pair(server, code)[0] == 403


def test_a_middleman_certificate_fails(server):
    # The phone would compute its proof over the middleman's certificate, not this one.
    assert pair(server, link.new_code(), seen="0" * 64)[0] == 403


@pytest.mark.parametrize("method,path", [("GET", "/api/sessions"), ("POST", "/api/infer"), ("POST", "/api/sessions")])
def test_unpaired_is_refused(server, method, path):
    assert call(server, method, path, {} if method == "POST" else None)[0] == 401
    assert call(server, method, path, {} if method == "POST" else None, token="f" * 64)[0] == 401


@pytest.mark.parametrize("path", ["/healthz", "/api/workforce/agents", "/api/evidence/receipts", "/"])
def test_other_endpoints_do_not_exist(server, path):
    token = pair(server, link.new_code())[1]["token"]
    assert call(server, "GET", path, token=token)[0] == 404


def test_removed_device_is_locked_out(server):
    token = pair(server, link.new_code())[1]["token"]
    [device_id] = link.devices()
    assert link.unpair(device_id)
    assert call(server, "GET", "/api/sessions", token=token)[0] == 401
