# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""SYS-021, SYS-024, SYS-025, JCS hash-chain, and HTTP 411/413/401/403 tests for /api/inbox/captures."""

from __future__ import annotations

import http.client
import json
import subprocess
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from horus.server import create_server


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("# Test Repo\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)


def _req(url: str, *, token: str | None = None, body: dict[str, Any] | None = None) -> tuple[int, dict[str, Any]]:
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers: dict[str, str] = {"Connection": "close"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
        headers["Content-Length"] = str(len(data))
    r = urllib.request.Request(url, data=data, headers=headers, method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8") or "{}")


def test_inbox_captures_sys021_jcs_chain_replay_and_sys024_025_qualification(
    tmp_path: Path, monkeypatch: Any
) -> None:
    horus_home = tmp_path / "horus_home"
    horus_home.mkdir()
    monkeypatch.setenv("HORUS_HOME", str(horus_home))
    repo = tmp_path / "repo"
    _init_repo(repo)

    srv = create_server(host="127.0.0.1", port=0, db_path=horus_home / "horus.db", repos=[repo])
    assert srv.sessions is not None
    token = srv.sessions.token
    port = srv.server_address[1]
    base = f"http://127.0.0.1:{port}"

    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        # 1. Chunked Transfer-Encoding rejected with HTTP 411; >65536 Content-Length rejected with HTTP 413
        conn411 = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn411.putrequest("POST", "/api/inbox/captures")
        conn411.putheader("Authorization", f"Bearer {token}")
        conn411.putheader("Transfer-Encoding", "chunked")
        conn411.endheaders()
        conn411.send(b"2\r\n{}\r\n0\r\n\r\n")
        resp411 = conn411.getresponse()
        assert resp411.status == 411
        conn411.close()

        big_payload = json.dumps({"text": "A" * 70_000}).encode("utf-8")
        req413 = urllib.request.Request(
            f"{base}/api/inbox/captures",
            data=big_payload,
            headers={
                "Authorization": f"Bearer {token}",
                "Content-Type": "application/json",
                "Content-Length": str(len(big_payload)),
            },
            method="POST",
        )
        try:
            urllib.request.urlopen(req413, timeout=5)
            raise AssertionError("Expected 413")
        except urllib.error.HTTPError as exc:
            assert exc.code == 413

        # 2. UNTRUSTED_EXTERNAL surface requesting advance or mutates_governance -> HTTP 403
        code, _ = _req(
            f"{base}/api/inbox/captures",
            token=token,
            body={"text": "hello", "source_surface": "webhook_external", "mode": "advance"},
        )
        assert code == 403

        # 3. SYS-021 sanitization + decimal timestamp_ns/monotonic_nonce + separate device IDs + JCS chain
        dirty_text = "Prepare a 4-qubit GHZ state\u202e\u200b\x07\u2028in dna::}{::lang"
        code, c1 = _req(
            f"{base}/api/inbox/captures",
            token=token,
            body={
                "text": dirty_text,
                "source_surface": "nexus_keyboard",
                "stable_device_id": "android:RFGLA2L296N",
                "device_class_id": "node_alpha_fold8",
                "client_nonce": "fold8-nonce-001",
                "mode": "dna_circuit",
            },
        )
        assert code == 200
        assert c1["surface_trust"] == "SOVEREIGN_LOCAL"
        assert c1["content_trust"] == "UNTRUSTED_SOURCE_TEXT"
        assert isinstance(c1["timestamp_ns"], str) and c1["timestamp_ns"].isdigit()
        assert c1["monotonic_nonce"] == "1"
        assert c1["stable_device_id"] == "android:RFGLA2L296N"
        assert c1["device_class_id"] == "node_alpha_fold8"
        assert "\u202e" not in c1["sanitized_text"] and "\u2028" not in c1["sanitized_text"]

        # 4. Replayed client_nonce rejected with HTTP 401
        code, _ = _req(
            f"{base}/api/inbox/captures",
            token=token,
            body={
                "text": "Replay attempt",
                "source_surface": "nexus_keyboard",
                "stable_device_id": "android:RFGLA2L296N",
                "client_nonce": "fold8-nonce-001",
            },
        )
        assert code == 401

        # 5. Out-of-model qualification strips <think>, verifies .dna, and catches SYS-024 + SYS-025
        cid = c1["capture_id"]
        code, q_ok = _req(
            f"{base}/api/inbox/captures/{cid}/qualify",
            token=token,
            body={"use_llm": False},
        )
        assert code == 200
        if q_ok["compile"].get("code") != "UNAVAILABLE":
            assert q_ok["classification"] == "COMPILER_VERIFIED_DNA"
            assert q_ok["lcid_sha256"] and q_ok["pcid_sha256"]

        code, q_bad = _req(
            f"{base}/api/inbox/captures/{cid}/qualify",
            token=token,
            body={
                "candidate_dna": "<think>secret</think>// angle 51.843 retracted\norganism Bad { }",
                "candidate_python": "res = eval('1+1')",
            },
        )
        assert code == 200
        assert q_bad["classification"] == "PROPOSED_UNVERIFIED_DRAFT"
        assert "51.843" in q_bad["sys024"]["proposal_retracted_hits"]
        assert "eval" in q_bad["sys025"]["forbidden_calls"]

        # 6. Verify ledger JSONL has 1 single line per capture and chain_valid == True
        ledger_lines = (horus_home / "inbox" / "captures.jsonl").read_text(encoding="utf-8").splitlines()
        assert len(ledger_lines) == 1
        code, listed = _req(f"{base}/api/inbox/captures", token=token)
        assert code == 200 and listed["chain_valid"] is True and listed["count"] == 1
    finally:
        srv.shutdown()
        srv.server_close()
