# SPDX-License-Identifier: Apache-2.0
"""Unified runtime identity contract and worker tailnet deferred-bind tests (Sprint 07 §3)."""

from __future__ import annotations

import errno
import json
import threading
import urllib.request
from pathlib import Path

from horus.self_state import snapshot as snap
from horus.server import create_server


def test_unified_runtime_identity_contract_exposes_all_required_fields(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    contract = snap.build_unified_runtime_identity(
        session_id="hsess_test123",
        active_model="qwen25c-7b-16k:latest",
        model_digest="sha256:deadbeef",
        execution_policy="team",
        interaction_mode="swarm",
        engine_id="native_horus",
        acceptance_state="VERIFIED_SUCCESS",
        latest_receipt_id="vrcpt_abc123",
        ollama_health={"available": True, "models": ["qwen25c-7b-16k:latest"], "resident_models": ["qwen25c-7b-16k:latest"]},
        litert_available=False,
        include_file_hashes=True,
    )
    assert contract["schema"] == snap.RUNTIME_IDENTITY_CONTRACT_SCHEMA
    required = {
        "product_version",
        "git_revision",
        "source_digest",
        "package_origin",
        "python_executable",
        "node_identity",
        "session_identity",
        "active_model",
        "model_digest",
        "execution_policy",
        "available_capabilities",
        "verification_state",
    }
    assert required <= set(contract)
    assert len(contract["source_digest"]) == 64
    assert contract["source_tree"]["file_count"] > 40
    assert "self_state/snapshot.py" in contract["source_tree"]["file_hashes"]
    assert contract["available_capabilities"]["canonical_language"] == "dna::}{::lang"
    assert contract["session_identity"]["session_id"] == "hsess_test123"
    assert contract["active_model"] == "qwen25c-7b-16k:latest"
    assert contract["model_digest"] == "sha256:deadbeef"
    assert contract["execution_policy"]["policy"] == "team"
    assert contract["verification_state"]["acceptance_state"] == "VERIFIED_SUCCESS"
    assert contract["verification_state"]["latest_verification_receipt_id"] == "vrcpt_abc123"


def test_stale_loaded_code_detected_when_boot_digest_diverges(monkeypatch) -> None:
    live = snap.compute_package_source_digest()
    assert len(live["source_digest"]) == 64
    monkeypatch.setattr(snap, "_BOOT_PACKAGE_SOURCE_DIGEST", "0" * 64)
    checked = snap.compute_package_source_digest()
    assert checked["stale_loaded_code"] is True


def test_server_exposes_runtime_identity_endpoint_and_healthz_summary(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    repo = tmp_path / "repo"
    repo.mkdir()
    srv = create_server(host="127.0.0.1", port=0, db_path=tmp_path / "horus.db", repos=[repo])
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    try:
        port = srv.server_address[1]
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=5) as r:
            hz = json.loads(r.read().decode("utf-8"))
        assert hz["status"] == "ok"
        assert len(hz["runtime_identity"]["source_digest"]) == 64
        assert "stale_loaded_code" in hz["runtime_identity"]

        token = (tmp_path / "home" / "serve.token").read_text(encoding="ascii").strip()
        req = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/runtime/identity",
            headers={"Authorization": f"Bearer {token}"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            ident = json.loads(r.read().decode("utf-8"))
        assert ident["schema"] == snap.RUNTIME_IDENTITY_CONTRACT_SCHEMA
        assert ident["available_capabilities"]["canonical_language"] == "dna::}{::lang"
        assert ident["node_identity"]["node_id"] in {"node_alpha", "node_beta"}
    finally:
        srv.shutdown()
        srv.server_close()
        if srv.sessions is not None:
            srv.sessions.close()


def test_worker_defers_unavailable_tailnet_bind_without_crashing(tmp_path: Path, monkeypatch) -> None:
    import pytest

    pytest.importorskip("cryptography")
    from horus.worker import server as worker_server

    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "whome"))
    monkeypatch.setenv("HORUS_WORKER_TOKEN", "tok-not-a-secret")

    real_http_server = worker_server.ThreadingHTTPServer
    attempts = {"count": 0}

    def fake_http_server(addr, handler):
        host, _port = addr
        if host == "100.116.225.71":
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address")
            return real_http_server(("127.0.0.1", 0), handler)
        return real_http_server(addr, handler)

    monkeypatch.setattr(worker_server, "ThreadingHTTPServer", fake_http_server)
    stop_ev = threading.Event()
    servers = worker_server.serve(
        ["127.0.0.1", "100.116.225.71"],
        0,
        tailnet_retry_s=0.05,
        stop_event=stop_ev,
    )
    try:
        deadline = snap.time.monotonic() + 2.0
        while len(servers) < 2 and snap.time.monotonic() < deadline:
            snap.time.sleep(0.03)
        assert attempts["count"] >= 2
        assert len(servers) == 2
    finally:
        stop_ev.set()
        for s in list(servers):
            s.shutdown()
            s.server_close()
