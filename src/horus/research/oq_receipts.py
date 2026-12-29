# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Commit one minimal Open Quantum receipt in Neon before returning its digest."""

import hashlib
import os
import re

from horus.engine.bridge_receipts import SHA256_RE, jcs_dumps
from horus.research.backends import _UUID

_DIGESTS = {"approvedBySha256", "sourceSha256", "qasmSha256", "quoteSha256"}
_FIELDS = _DIGESTS | {
    "schema",
    "requestId",
    "stage",
    "backend",
    "shots",
    "credits",
    "createdAt",
    "parentSha256",
    "jobId",
}


def _valid(event: dict) -> bool:
    if event.keys() != _FIELDS or event["schema"] != "horus.open-quantum/1":
        return False
    if any(not isinstance(event[k], str) or not _UUID.fullmatch(event[k]) for k in ("requestId", "backend")):
        return False
    if any(not isinstance(event[k], str) or not SHA256_RE.fullmatch(event[k]) for k in _DIGESTS):
        return False
    for key, low, high in (("shots", 1, 4096), ("credits", 0, 2**53 - 1), ("createdAt", 0, 2**53 - 1)):
        if type(event[key]) is not int or not low <= event[key] <= high:
            return False
    parent, job, stage = event["parentSha256"], event["jobId"], event["stage"]
    if stage == "APPROVED":
        return parent is None and job is None
    if not isinstance(parent, str) or not SHA256_RE.fullmatch(parent):
        return False
    if stage == "UNKNOWN":
        return job is None
    return stage in ("SUBMITTED", "RECONCILED") and isinstance(job, str) and bool(_UUID.fullmatch(job))


def _connect():
    import psycopg
    from psycopg.conninfo import conninfo_to_dict

    # Never fall back to the application's general database or libpq's local socket.
    config = conninfo_to_dict(os.environ["HORUS_OQ_NEON_URL"])
    if (
        not re.fullmatch(r"[a-zA-Z0-9.-]+\.neon\.tech", config.get("host", ""))
        or not all(config.get(k) for k in ("user", "password", "dbname"))
        or config.keys() - {"user", "password", "host", "port", "dbname", "sslmode", "channel_binding"}
    ):
        raise ValueError("Expected Neon application connection string")
    config.update(
        sslmode="verify-full", sslrootcert="system", gssencmode="disable", channel_binding="require"
    )
    return psycopg.connect(**config, connect_timeout=8, prepare_threshold=None)


def record(event: dict) -> str:
    """Only an identical terminal event may be retried. An approval failure blocks dispatch."""
    if not isinstance(event, dict) or not _valid(event):
        raise ValueError("Invalid Open Quantum receipt")
    body = jcs_dumps(event)
    digest = hashlib.sha256(body).hexdigest()
    try:
        with _connect() as conn:
            conn.execute("SET LOCAL statement_timeout = '8s'")
            row = conn.execute("SELECT horus_oq.append_receipt(%s::jsonb)", (body.decode(),)).fetchone()
            if row != (digest,):
                raise ValueError("Receipt digest mismatch")
    except Exception:  # noqa: BLE001 - keep driver diagnostics inside the storage boundary
        # Neither driver diagnostics nor SQL errors can be returned to the client.
        raise RuntimeError("Open Quantum receipt commit unconfirmed") from None
    return digest
