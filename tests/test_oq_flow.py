# Copyright 2026 Agile Defense Systems LLC
# SPDX-License-Identifier: Apache-2.0
"""Pairing → Lab → provider transport → interactive operator → isolated Postgres."""

from __future__ import annotations

import builtins
import hashlib
import json
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPSConnection
from threading import Barrier

import pytest
from test_link import pair
from test_oq_provider import BACKEND, JOB, JOBS, ORG, PREP, QASM

from horus import link
from horus.research import oq_lab as lab
from horus.research import oq_receipts

pytest_plugins = ("test_link", "test_oq_provider", "test_oq_receipts")

DRAFT = {"backend": BACKEND, "shots": 256, "qasm": QASM, "sourceSha256": "a" * 64, "upload": True}
BALANCE = f"https://management.openquantum.com/v1/organizations/{ORG}/transactions/balance"


def api(server, token, data=None, path=lab.API, **headers):
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    conn = HTTPSConnection("127.0.0.1", server.server_port, context=ctx, timeout=10)
    conn.connect()
    assert hashlib.sha256(conn.sock.getpeercert(True)).hexdigest() == server.fingerprint
    auth = {"Authorization": f"Bearer {token}", "Content-Type": "application/json; charset=utf-8"}
    raw = data if isinstance(data, bytes) else json.dumps(data) if data is not None else None
    conn.request("GET" if data is None else "POST", path, raw, auth | headers)
    res = conn.getresponse()
    body = json.loads(res.read())
    conn.close()
    return res.status, body


@pytest.fixture
def approved(monkeypatch, tmp_path, oq, wire):
    replies, calls = wire
    replies[BALANCE] = {"spark_credits": 99, "full_credits": 100}
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda prompt: prompt.split("type ")[1].split(" (")[0])
    return replies, calls


def test_lab_through_real_paired_link_and_postgres(server, approved, oq_postgres, capsys, monkeypatch):
    _, calls = approved
    # pytest capture replaces stdout after fixture setup.
    monkeypatch.setattr(sys.stdout, "isatty", lambda: True)
    status, device = pair(server, link.new_code())
    assert status == 200
    token = device["token"]
    assert api(server, "invalid")[0] == 401
    assert api(server, token, DRAFT, Origin="https://example.org")[0] == 400
    for data in [DRAFT | {"approve": True}, DRAFT | {"upload": False}, b'{"shots":12,"shots":12}']:
        assert api(server, token, data)[0] == 400
    assert not calls
    assert api(server, token) == (200, {"backends": [{"id": BACKEND, "name": "Test QPU", "type": "qpu"}]})
    code, view = api(server, token, DRAFT)
    assert code == 200 and view["credits"] == 9 and view["stage"] == "PREVIEW"
    assert not {"preparation", "qasm", "token"} & view.keys()
    key = view["requestId"]
    path = lab.API + "/" + key
    assert api(server, token, path=path) == (200, {"requestId": key, "stage": "PREVIEW"})
    _, second = pair(server, link.new_code())
    assert api(server, second["token"], path=path)[0] == 404
    assert api(server, token, {"approve": True}, path + "/approve")[0] == 404
    assert ("POST", JOBS) not in calls
    assert oq_postgres.execute("SELECT count(*) FROM horus_oq.receipts").fetchone() == (0,)

    assert lab.approve(key)["stage"] == "SUBMITTED"
    code, result = api(server, token, path=path)
    assert code == 200 and result["jobId"] == JOB and result["stage"] == "SUBMITTED"
    assert calls.count(("POST", JOBS)) == 1
    rows = oq_postgres.execute(
        "SELECT event,receipt_sha256 FROM horus_oq.receipts ORDER BY recorded_at"
    ).fetchall()
    assert len(rows) == 2
    (approval, digest), (outcome, final) = rows
    assert approval["stage"] == "APPROVED" and approval["quoteSha256"] == view["quoteSha256"]
    assert approval["qasmSha256"] == hashlib.sha256(QASM.encode()).hexdigest()
    assert outcome["stage"] == "SUBMITTED" and outcome["parentSha256"] == digest
    assert outcome["jobId"] == JOB and result["receiptSha256"] == final
    assert "OPENQASM" not in str(rows) and "synthetic" not in str(rows) and token not in str(rows)
    with pytest.raises(lab.LabError, match="consumed"):
        lab.approve(key)
    assert set(result) == {"requestId", "stage", "jobId", "receiptSha256"}
    assert lab.sync(key) == result | {
        "preparation": PREP,
        "approvalSha256": digest,
        "quoteSha256": view["quoteSha256"],
    }
    assert calls.count(("POST", JOBS)) == 1


def test_wrong_phrase_or_nonterminal_cannot_spend(approved, monkeypatch):
    _, calls = approved
    key = lab.preview(DRAFT, "user")["requestId"]
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False)
    with pytest.raises(lab.LabError, match="interactive"):
        lab.approve(key)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(builtins, "input", lambda _: "yes")
    assert lab.approve(key)["stage"] == "DECLINED"
    assert ("POST", JOBS) not in calls


@pytest.mark.parametrize("failure", ["quote", "balance", "approval", "expire", "alter", "disabled"])
def test_stale_or_unfunded_never_dispatches(approved, monkeypatch, failure):
    replies, calls = approved
    preview = lab.preview(DRAFT, "client")
    key = preview["requestId"]
    written = []

    def refuse(event):
        written.append(event)
        raise RuntimeError("synthetic-secret")

    monkeypatch.setattr(oq_receipts, "record", refuse)
    if failure == "quote":
        replies[JOBS + "/prepare/" + PREP]["quote"][0]["price"] += 1
    elif failure == "balance":
        replies[BALANCE]["full_credits"] = 35
    elif failure == "expire":
        monkeypatch.setattr(lab, "_now", lambda: preview["expiresAt"])
    elif failure == "alter":
        with lab._journal() as db:
            db.execute("UPDATE requests SET qasm='modified'")
    elif failure == "disabled":
        monkeypatch.delenv("HORUS_OPEN_QUANTUM")
    with pytest.raises(lab.LabError) as exc:
        lab.approve(key)
    assert "synthetic" not in str(exc.value)
    assert ("POST", JOBS) not in calls and bool(written) == (failure == "approval")
    if failure == "expire":
        assert lab.status(key)["stage"] == "EXPIRED"
    if failure == "quote":
        assert lab.status(key)["stage"] == "CHANGED"


@pytest.mark.parametrize("lost_response", [False, True])
def test_neon_outage_retries_only_the_outcome(approved, monkeypatch, lost_response):
    replies, calls = approved
    key = lab.preview(DRAFT, "client")["requestId"]
    if lost_response:
        replies[JOBS] = TimeoutError("synthetic-secret")
    writes = []

    def lose_second(event):
        writes.append(event)
        if len(writes) == 2:
            raise RuntimeError("no connection")
        return lab.receipt_event_hash(event)

    monkeypatch.setattr(oq_receipts, "record", lose_second)
    result = lab.approve(key)
    assert result["stage"] == ("UNKNOWN" if lost_response else "SUBMITTED")
    assert "receiptSha256" not in result and ("jobId" in result) != lost_response
    assert lab.sync(key)["receiptSha256"] == lab.receipt_event_hash(writes[-1])
    assert writes[1] == writes[2] and len(writes) == 3
    with pytest.raises(lab.LabError):
        lab.approve(key)
    assert calls.count(("POST", JOBS)) == 1


def test_approval_race_one_winner(approved, monkeypatch):
    _, calls = approved
    key = lab.preview(DRAFT, "client")["requestId"]
    gate = Barrier(2)
    monkeypatch.setattr(lab, "_confirm", lambda *_: gate.wait(timeout=5) >= 0)
    monkeypatch.setattr(oq_receipts, "record", lab.receipt_event_hash)

    def race(_):
        try:
            return lab.approve(key)["stage"]
        except lab.LabError as exc:
            return exc.code

    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(race, range(2))) == ["OQ_STALE", "SUBMITTED"]
    assert calls.count(("POST", JOBS)) == 1


@pytest.mark.parametrize(
    "stage,digest,code",
    [
        ("UNKNOWN", "a" * 64, "OQ_PENDING"),
        ("APPROVED", None, "OQ_PENDING"),
        ("SUBMITTED", None, "OQ_PENDING"),
        ("SUBMITTED", "a" * 64, "OQ_BUDGET"),
    ],
)
def test_paid_reconciliation_and_stale_balance(approved, stage, digest, code):
    key = lab.preview(DRAFT, "client")["requestId"]
    with lab._journal() as db:
        db.execute("INSERT INTO budgets VALUES (?,?)", (ORG, 100))
        db.execute("UPDATE requests SET stage=?,receipt=? WHERE id=?", (stage, digest, key))
        # 24 fits a stale 100-credit balance but exceeds 25% of the 91 remaining.
        with pytest.raises(lab.LabError) as exc:
            lab._check_budget(db, {"organization": ORG, "credits": 24}, 100)
        assert exc.value.code == code


def test_lost_job_response_reconciles_only_matching_provider_job(approved, oq_postgres):
    replies, calls = approved
    job = replies[JOBS]
    replies[JOBS] = TimeoutError()
    key = lab.preview(DRAFT, "client")["requestId"]
    unknown = lab.approve(key)
    assert unknown["stage"] == "UNKNOWN"
    lookup = JOBS + "/" + JOB
    replies[lookup] = job | {"job_preparation_id": ORG}
    with pytest.raises(lab.LabError, match="No verified match"):
        lab.reconcile(key, JOB)
    assert lab.status(key) == unknown
    replies[lookup] = job
    linked = lab.reconcile(key, JOB)
    assert linked["stage"] == "SUBMITTED" and linked["jobId"] == JOB
    assert calls.count(("POST", JOBS)) == 1 and calls.count(("GET", lookup)) == 2
    records = oq_postgres.execute(
        "SELECT event, receipt_sha256 FROM horus_oq.receipts ORDER BY recorded_at"
    ).fetchall()
    assert [event["stage"] for event, _ in records] == ["APPROVED", "UNKNOWN", "RECONCILED"]
    assert records[2][0]["parentSha256"] == unknown["receiptSha256"] == records[1][1]
    assert records[2][1] == linked["receiptSha256"]
    with pytest.raises(lab.LabError, match="unresolved"):
        lab.reconcile(key, JOB)
