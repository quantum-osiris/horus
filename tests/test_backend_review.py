# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Exercise the real CLI, request handlers and optional SDK without opening a socket."""

import hashlib
import io
import json
import subprocess
import sys
from types import SimpleNamespace

import pytest

from horus.server import HorusHTTPServer, HorusRequestHandler

DRAFT = {"provider": "ibm_quantum", "target": "ibm_fez", "sourceSha256": "a" * 64,
         "qasmSha256": "b" * 64, "shots": 1024}


def request(method="GET", payload=None, *, auth=True, sessions=True, host="localhost:8775"):
    handler = object.__new__(HorusRequestHandler)
    service = SimpleNamespace(authorized=lambda token: token == "Bearer local")
    handler.server = object.__new__(HorusHTTPServer)
    handler.server.sessions = service if sessions else None
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    handler.rfile = io.BytesIO(raw)
    handler.headers = {"Content-Type": "application/json", "Host": host, "Content-Length": str(len(raw))}
    if auth:
        handler.headers["Authorization"] = "Bearer local"
    handler.path = "/api/research/backends"
    replies = []
    handler._send_json = lambda status, body: replies.append((status, body))
    assert hasattr(handler, "_handle_backends"), "Missing protected backend review endpoint"
    getattr(handler, "do_" + method)()
    assert len(replies) == 1
    return replies[0]


def test_backend_policy_is_bearer_only_and_never_probes(monkeypatch):
    monkeypatch.setenv("BLUEQUBIT_API_TOKEN", "private-local-bluequbit")
    monkeypatch.delenv("IBM_QUANTUM_TOKEN", raising=False)
    monkeypatch.delenv("OPENQUANTUM_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENQUANTUM_CLIENT_SECRET", raising=False)
    monkeypatch.delenv("OPENQUANTUM_SDK_KEY_JSON", raising=False)
    assert request(auth=False)[0] == 401
    assert request(sessions=False)[0] == 404
    assert request(host="foreign.invalid")[0] == 403
    assert request("POST", DRAFT, auth=False)[0] == 401
    status, view = request()
    assert status == 200 and not view["executionEnabled"] and not view["hardware"]
    assert "private-local-bluequbit" not in json.dumps(view)
    providers = {v["id"]: v for v in view["providers"]}
    assert providers["bluequbit"]["status"] == "present"
    assert providers["bluequbit"]["targets"] == ["cpu"]
    assert providers["ibm_quantum"]["status"] == "missing"
    assert providers["open_quantum"]["status"] == "missing"


@pytest.mark.parametrize("patch", [
    {"provider": "open_quantum"}, {"provider": "bluequbit", "target": "quantum"},
    {"provider": "bluequbit", "target": "gpu"}, {"target": "simulator"},
    {"paid": True}, {"apiKey": "private"}, {"shots": True}, {"shots": 0}, {"shots": 4097},
    {"qasmSha256": ""}, {"sourceSha256": "x" * 64}, {"executionEnabled": True},
])
def test_no_submission_or_billing_fields_and_no_unknown_targets(patch):
    assert request("POST", DRAFT | patch)[0] == 400


def test_review_is_digest_bound_and_offline_cli_rechecks_it(tmp_path):
    assert request("POST", b'{"shots":0,' + json.dumps(DRAFT).encode()[1:])[0] == 400
    assert request("POST", b" " * 4097)[0] == 400
    assert request("POST", DRAFT | {"provider": "bluequbit", "target": "cpu"})[0] == 200
    status, review = request("POST", DRAFT)
    assert status == 200 and review["stage"] == "REVIEW_ONLY"
    assert not (review["hardware"] or review["executionEnabled"] or review["submitted"])
    assert review["scope"] == {"kind": "local"}
    assert request("POST", DRAFT | {"shots": 2048})[1]["reviewSha256"] != review["reviewSha256"]
    # A portable IDE review has a Neon workspace scope. Check independently
    # against canonical JSON for these ASCII fields and bounded integers.
    review.pop("reviewSha256")
    review["scope"] = {"kind": "workspace", "owner": "11111111-1111-4111-8111-111111111111",
                       "orgId": "22222222-2222-4222-8222-222222222222",
                       "workspaceId": "33333333-3333-4333-8333-333333333333"}
    review["reviewSha256"] = hashlib.sha256(json.dumps(review, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    # Same portable fixture as quantum-ide/tests/horus-backends.test.mjs.
    assert review["reviewSha256"] == "e5c3e245ddb9a8ca99fe3fc2ebd5bce878ce708cf8b098a9bbe1f134b448bd53"
    path = tmp_path / "download.json"
    for doc, code in [(review, 0), (review | {"shots": 1000}, 1), (review | {"submitted": True}, 1)]:
        path.write_text(json.dumps(doc))
        result = subprocess.run([sys.executable, "-B", "-m", "horus", "backends", "--inspect", str(path)],
                                capture_output=True, timeout=20, cwd=tmp_path)
        assert result.returncode == code, result.stderr
        if not code:
            assert json.loads(result.stdout) == review


def test_open_quantum_is_opt_in_even_with_credentials(monkeypatch, capsys):
    from horus.research import backends

    monkeypatch.setenv("OPENQUANTUM_CLIENT_ID", "s_11111111-1111-4111-8111-111111111111")
    monkeypatch.setenv("OPENQUANTUM_CLIENT_SECRET", "synthetic-test-only")
    monkeypatch.delenv("HORUS_BACKEND_CHECKS", raising=False)
    state = backends.inventory()
    assert state["providers"][2]["status"] == "present"
    assert backends._run(SimpleNamespace(check="open_quantum")) == 1
    out = capsys.readouterr()
    assert not out.out and "HORUS_BACKEND_CHECKS" in out.err
    assert "synthetic-" not in json.dumps(state) + out.err


def test_open_quantum_sdk_catalog_uses_only_fixed_metadata_calls(monkeypatch, capsys):
    pytest.importorskip("openquantum_sdk")
    import requests
    from horus.research import backends

    monkeypatch.delenv("OPENQUANTUM_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENQUANTUM_CLIENT_SECRET", raising=False)
    monkeypatch.setenv("OPENQUANTUM_SDK_KEY_JSON", json.dumps({
        "client_id": "s_" + "1" * 32, "client_secret": "synthetic-test-only",
    }))
    monkeypatch.setenv("HORUS_BACKEND_CHECKS", "1")
    monkeypatch.setenv("OPENQUANTUM_MANAGEMENT_URL", "https://invalid.example")
    calls = []

    def mock_send(session, request, **kwargs):
        calls.append((request.method, request.url))
        assert not kwargs["allow_redirects"] and kwargs["stream"] and not session.trust_env
        response = requests.Response()
        response.status_code = 200
        if request.method == "POST":
            assert "grant_type=client_credentials" in request.body
            response.raw = io.BytesIO(b'{"access_token":"synthetic-bearer","expires_in":300}')
        else:
            assert request.headers["Authorization"] == "Bearer synthetic-bearer"
            data = {"id": "test", "name": "private-name", "description": "", "provider_id": "private-provider"}
            response.raw = io.BytesIO(json.dumps({"backend_classes": [
                data | {"type": "QPU", "status": "Online", "accepting_jobs": True},
                data | {"type": "Simulator", "status": "offline", "accepting_jobs": False},
            ]}).encode())
        return response

    monkeypatch.setattr(requests.Session, "send", mock_send)
    result = backends._open_quantum()
    assert calls == [
        ("POST", "https://id.openquantum.com/realms/platform/protocol/openid-connect/token"),
        ("GET", "https://management.openquantum.com/v1/backends/classes?limit=20"),
    ]
    assert result["counts"] == {"qpu": 1, "simulator": 1, "other": 0, "onlineAndAccepting": 1}
    assert not result["hardware"] and not result["executionEnabled"]
    assert "private-" not in json.dumps(result) and "synthetic-" not in json.dumps(result)

    def oversized(*args, **kwargs):
        response = requests.Response()
        response.status_code = 200
        response.raw = io.BytesIO(b" " * 32769 + b'{"access_token":"synthetic-bearer"}')
        return response

    monkeypatch.setattr(requests.Session, "send", oversized)
    with pytest.raises(ValueError, match="Response too large"):
        backends._open_quantum()

    def refuse(*args, **kwargs):
        raise RuntimeError("synthetic-private-error")

    monkeypatch.setattr(requests.Session, "send", refuse)
    assert backends._run(SimpleNamespace(check="open_quantum")) == 1
    out = capsys.readouterr()
    assert not out.out and "synthetic-" not in out.err


def test_open_quantum_json_fallback_requires_exact_fields_and_cannot_mix_keys(monkeypatch):
    from horus.research import backends

    monkeypatch.delenv("OPENQUANTUM_CLIENT_ID", raising=False)
    monkeypatch.delenv("OPENQUANTUM_CLIENT_SECRET", raising=False)
    key = {"client_id": "s_" + "2" * 32, "client_secret": "synthetic-test-only"}
    raw = json.dumps(key)
    monkeypatch.setenv("OPENQUANTUM_SDK_KEY_JSON", json.dumps(
        key | {"created_at": "2026-01-01", "warning": "fixture metadata"}))
    assert backends.inventory()["providers"][2]["status"] == "present"
    for invalid in [
        json.dumps(key | {"warning": {}}), json.dumps(key | {"realm": "other"}), json.dumps(key | {"client_secret": None}),
        '{"client_id":"bad",' + raw[1:], '{"client_id":', " " * 8193 + raw,
        json.dumps(key | {"client_id": "s_bad"}), "/local/file.json",
    ]:
        monkeypatch.setenv("OPENQUANTUM_SDK_KEY_JSON", invalid)
        assert backends.inventory()["providers"][2]["status"] == "missing"
    monkeypatch.setenv("OPENQUANTUM_SDK_KEY_JSON", raw)
    assert backends.inventory()["providers"][2]["status"] == "present"
    monkeypatch.setenv("OPENQUANTUM_CLIENT_ID", "s_" + "3" * 32)
    assert backends.inventory()["providers"][2]["status"] == "missing"
