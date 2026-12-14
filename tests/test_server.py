# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for self-contained loopback `horus serve` HTTP API."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from horus.db import connect, init_db, utc_now_iso
from horus.server import create_server, validate_loopback_host


def _http_json(method: str, url: str, payload: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=5.0) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_server_rejects_non_loopback() -> None:
    with pytest.raises(ValueError, match="non-loopback"):
        validate_loopback_host("0.0.0.0")


def test_server_endpoints_ephemeral_port(tmp_path: Path) -> None:
    db_path = init_db(tmp_path / "server.db")
    conn = connect(db_path)
    try:
        ts = utc_now_iso()
        conn.execute(
            "INSERT INTO thoth_courses VALUES ('c1','py-101','Python 101','Intro','digest1','{}',?)",
            (ts,),
        )
        conn.execute(
            """
            INSERT INTO workforce_agents
            VALUES ('a1','Ada','engineer','gemma3:1b','ollama','{}','recruited','sha_a1',?,?)
            """,
            (ts, ts),
        )
        conn.execute(
            """
            INSERT INTO memory_entries
            (id, category, title, content, source_ref, tags_json, confidence, status, created_at, updated_at)
            VALUES
            ('m1','repository_architecture','Horus Loopback Server','horus serve listens on 127.0.0.1:8775','server.py','["http"]',1.0,'active',?,?)
            """,
            (ts, ts),
        )
        conn.commit()
    finally:
        conn.close()

    server = create_server(host="127.0.0.1", port=0, db_path=db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        host, port = server.server_address[:2]
        base = f"http://{host}:{port}"

        code, health = _http_json("GET", f"{base}/healthz")
        assert code == 200
        assert health["status"] == "ok"
        assert health["counts"]["courses"] == 1
        assert health["counts"]["agents"] == 1
        assert health["counts"]["memory_entries"] == 1

        code, courses = _http_json("GET", f"{base}/api/thoth/courses")
        assert code == 200
        assert [c["slug"] for c in courses["courses"]] == ["py-101"]

        code, agents = _http_json("GET", f"{base}/api/workforce/agents")
        assert code == 200
        assert [a["name"] for a in agents["agents"]] == ["Ada"]

        code, mem = _http_json("POST", f"{base}/api/memory/search", {"query": "loopback 8775"})
        assert code == 200
        assert [h["id"] for h in mem["hits"]] == ["m1"]

        code, infer_auto = _http_json(
            "POST", f"{base}/api/infer", {"prompt": "test", "provider": "auto"}
        )
        assert code == 503
        assert infer_auto["capability_class"] == "unverified"

        code, infer_fix = _http_json(
            "POST",
            f"{base}/api/infer",
            {"prompt": "hello horus", "provider": "fixture", "with_memory": True},
        )
        assert code == 200
        assert infer_fix["provider"] == "fixture"
        assert infer_fix["capability_class"] == "fixture_driven"
        assert infer_fix["is_fixture"] is True
        assert infer_fix["receipt_id"].startswith("rcpt_")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
