# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Storage only. No operator credential, network connection or shared database."""

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from importlib.util import find_spec
from pathlib import Path
from uuid import uuid4

import pytest


def approval():
    return {
        "schema": "horus.open-quantum/1",
        "requestId": str(uuid4()),
        "stage": "APPROVED",
        "approvedBySha256": "a" * 64,
        "sourceSha256": "b" * 64,
        "qasmSha256": "c" * 64,
        "quoteSha256": "d" * 64,
        "backend": str(uuid4()),
        "shots": 800,
        "credits": 22,
        "createdAt": 100,
        "parentSha256": None,
        "jobId": None,
    }


def test_reject_extra_receipt_fields_before_connecting(monkeypatch):
    assert find_spec("horus.research.oq_receipts"), "Missing Open Quantum receipt writer"
    from horus.research import oq_receipts

    monkeypatch.setattr(oq_receipts, "_connect", lambda: pytest.fail("Unexpected database access"))
    for patch in [
        {"qasm": "unapproved"},
        {"privateKey": "unapproved"},
        {"schema": "other"},
        {"createdAt": 1.5},
        {"approvedBySha256": "bogus"},
        {"credits": True},
        {"shots": 0},
        {"backend": "invalid id"},
        {"backend": "secret/path"},
        {"stage": "SUBMITTED"},
        {"jobId": str(uuid4())},
        {"stage": "UNKNOWN", "parentSha256": "bad"},
    ]:
        with pytest.raises(ValueError):
            oq_receipts.record(approval() | patch)


def test_connection_pins_tls_and_hides_failures(monkeypatch):
    psycopg = pytest.importorskip("psycopg")
    from horus.research import oq_receipts

    calls = []

    def fail(**kwargs):
        calls.append(kwargs)
        raise RuntimeError("synthetic-secret")

    monkeypatch.setattr(psycopg, "connect", fail)
    monkeypatch.delenv("HORUS_OQ_NEON_URL", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://shared")
    with pytest.raises(RuntimeError):
        oq_receipts.record(approval())
    assert not calls
    url = "postgresql://writer:synthetic-secret@ep-test-pooler.us-east-2.aws.neon.tech/db?sslmode=disable"
    monkeypatch.setenv("HORUS_OQ_NEON_URL", url)
    with pytest.raises(RuntimeError) as exc:
        oq_receipts.record(approval())
    assert "synthetic" not in str(exc.value)
    assert len(calls) == 1
    assert calls[0]["sslmode"] == "verify-full" and calls[0]["sslrootcert"] == "system"
    assert calls[0]["channel_binding"] == "require"
    assert calls[0]["prepare_threshold"] is None
    monkeypatch.setenv("HORUS_OQ_NEON_URL", url + "&hostaddr=127.0.0.1")
    with pytest.raises(RuntimeError):
        oq_receipts.record(approval())
    assert len(calls) == 1


@pytest.fixture
def oq_postgres(tmp_path, monkeypatch):
    """Use only an isolated, disposable Unix socket cluster. No real connection strings."""
    from horus.research import oq_receipts

    psycopg = pytest.importorskip("psycopg")
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    pgserver = pytest.importorskip("pgserver")
    pg = pgserver.get_server(tmp_path / "postgres")
    try:
        with psycopg.connect(pg.get_uri(), autocommit=True) as admin:
            script = Path(__file__).resolve().parents[1] / "scripts/open-quantum-receipts.sql"
            admin.execute(script.read_text())
            admin.execute("CREATE ROLE test_writer LOGIN IN ROLE horus_oq_writer")
            monkeypatch.setattr(
                oq_receipts, "_connect", lambda: psycopg.connect(pg.get_uri(), user="test_writer")
            )
            yield admin
    finally:
        pg.cleanup()


def test_postgres_approval_chain_and_duplicate_dispatch_race(oq_postgres):
    import psycopg

    from horus.research import oq_receipts

    first = approval()

    def attempt(event):
        try:
            return oq_receipts.record(event)
        except RuntimeError:
            return None

    def expected(event):
        # Independent canonicalization for this ASCII / bounded integer subset.
        return hashlib.sha256(json.dumps(event, sort_keys=True, separators=(",", ":")).encode()).hexdigest()

    with ThreadPoolExecutor(max_workers=4) as pool:
        winners = list(filter(None, pool.map(attempt, [first] * 4)))
    assert winners == [expected(first)]
    assert not attempt(first | {"createdAt": 105})
    last = first | {"stage": "SUBMITTED", "parentSha256": winners[0], "jobId": str(uuid4()), "createdAt": 101}
    for patch in [
        {"parentSha256": "0" * 64},
        {"createdAt": 99},
        {"credits": 23},
        {"backend": str(uuid4())},
        {"quoteSha256": "b" * 64},
        {"requestId": str(uuid4())},
    ]:
        assert not attempt(last | patch)
    assert not attempt(last | {"stage": "RECONCILED"})  # requires an UNKNOWN parent
    unknown = last | {"stage": "UNKNOWN", "jobId": None}
    with ThreadPoolExecutor(max_workers=2) as pool:
        result = list(pool.map(attempt, [last, unknown]))
    assert result in ([expected(last), None], [None, expected(unknown)])
    # A lost terminal COMMIT response can be retried without new evidence or spending authority.
    winner, loser = (last, unknown) if result[0] else (unknown, last)
    assert oq_receipts.record(winner) == expected(winner)
    assert not attempt(winner | {"createdAt": 106})
    assert not attempt(loser)
    assert not attempt(first)
    records = oq_postgres.execute(
        "SELECT event, receipt_sha256 FROM horus_oq.receipts ORDER BY recorded_at"
    ).fetchall()
    assert records == [(first, expected(first)), (winner, expected(winner))]
    # Exercise both terminal values and boundary numbers regardless of race order.
    for outcome in (last, unknown):
        event = approval() | {"shots": 4096, "credits": 2**53 - 1}
        assert oq_receipts.record(event) == expected(event)
        final = event | {
            "parentSha256": expected(event),
            "jobId": outcome["jobId"],
            "stage": outcome["stage"],
            "createdAt": 2**53 - 1,
        }
        assert oq_receipts.record(final) == expected(final)
        assert oq_receipts.record(final) == expected(final)
        assert not attempt(final | {"jobId": str(uuid4()), "stage": "SUBMITTED"})
    assert oq_postgres.execute("SELECT count(*) FROM horus_oq.receipts").fetchone() == (6,)
    with oq_receipts._connect() as writer:
        writer.autocommit = True
        for sql in [
            "SELECT * FROM horus_oq.receipts",
            "DELETE FROM horus_oq.receipts",
            "TRUNCATE horus_oq.receipts",
            "INSERT INTO horus_oq.receipts DEFAULT VALUES",
            "UPDATE horus_oq.receipts SET event = '{}'",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                writer.execute(sql)
        for patch in [
            {"qasm": "hidden"},
            {"jobId": str(uuid4())},
            {"credits": None},
            {"stage": None},
            {"backend": "token/path"},
            {"backend": "private-note"},
            {"credits": True},
        ]:
            with pytest.raises(psycopg.errors.RaiseException):
                writer.execute("SELECT horus_oq.append_receipt(%s::jsonb)", (json.dumps(approval() | patch),))
