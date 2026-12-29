# Copyright 2026 Agile Defense Systems LLC
# SPDX-License-Identifier: Apache-2.0
"""Open Quantum Lab. Clients may prepare, only a local operator can dispatch.

The private SQLite file joins the paired service and the operator's terminal.
Neon is a write-ahead approval journal and a sink for final, redacted events.
Neither a preview nor a review file is authority to spend.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import sqlite3
import sys
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from horus.config import get_horus_home
from horus.engine.bridge_receipts import receipt_event_hash
from horus.research import backends

MAX_QASM = 65536
TTL = 300
API = "/api/research/open-quantum"
QUOTE_FIELDS = {
    "backend",
    "name",
    "type",
    "organization",
    "plan",
    "priority",
    "credits",
    "preparation",
    "qasmSha256",
    "shots",
}


class LabError(Exception):
    """Only fixed, operator-safe error messages may cross the service boundary."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code, self.status = code, status


def _enabled() -> None:
    if os.getenv("HORUS_OPEN_QUANTUM") != "1":
        raise LabError("OQ_DISABLED", "Open Quantum is disabled on this workstation.", 403)


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _now() -> int:
    return int(time.time())


@contextmanager
def _journal():
    root = get_horus_home() / "open-quantum"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or (os.name == "posix" and root.stat().st_mode & 0o077):
        raise LabError("OQ_STORAGE", "Use a private Open Quantum directory.", 503)
    with closing(sqlite3.connect(root / "requests.sqlite3", timeout=5)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete=ON")
        db.execute("BEGIN IMMEDIATE")
        db.execute("""CREATE TABLE IF NOT EXISTS requests (
            id TEXT PRIMARY KEY, owner TEXT NOT NULL, source TEXT NOT NULL, qasm TEXT,
            quote TEXT NOT NULL, digest TEXT UNIQUE NOT NULL, expires INTEGER NOT NULL,
            stage TEXT NOT NULL, approval TEXT, outcome TEXT, receipt TEXT,
            preparation TEXT UNIQUE NOT NULL)""")
        db.execute("""CREATE TABLE IF NOT EXISTS budgets (
            organization TEXT PRIMARY KEY, initial INTEGER NOT NULL)""")
        db.execute(
            """UPDATE requests SET stage='EXPIRED', qasm=NULL
                      WHERE stage='PREVIEW' AND expires<=?""",
            (_now(),),
        )
        yield db


def _lookup(db, key: str, owner: str | None = None):
    row = db.execute("SELECT * FROM requests WHERE id=?", (key,)).fetchone()
    if row is None or (owner is not None and row["owner"] != owner):
        raise LabError("OQ_MISSING", "No such preview for this client.", 404)
    return row


def status(key: str, owner: str | None = None) -> dict:
    with _journal() as db:
        row = _lookup(db, key, owner)
    result = {"requestId": key, "stage": row["stage"]}
    if owner is None:
        # Private recovery details stay in the operator's terminal.
        result.update(preparation=row["preparation"], quoteSha256=row["digest"])
        if row["approval"] and row["stage"] != "BLOCKED":
            result["approvalSha256"] = receipt_event_hash(json.loads(row["approval"]))
    if row["outcome"]:
        event = json.loads(row["outcome"])
        if event["jobId"]:
            result["jobId"] = event["jobId"]
        if row["receipt"]:
            result["receiptSha256"] = row["receipt"]
    return result


def catalog() -> dict:
    _enabled()
    try:
        from horus.research import oq_provider

        return {"backends": oq_provider.catalog()}
    except (ValueError, ImportError):
        raise LabError("OQ_CATALOG", "Check SDK credentials and Open Quantum availability.", 503) from None


def preview(data: dict, owner: str) -> dict:
    _enabled()
    if set(data) != {"backend", "shots", "qasm", "sourceSha256", "upload"} or data["upload"] is not True:
        raise LabError("OQ_CONSENT", "A preview requires explicit consent to upload this circuit.")
    backend, shots, program, source = (data[k] for k in ("backend", "shots", "qasm", "sourceSha256"))
    if (
        not isinstance(backend, str)
        or not backends._UUID.fullmatch(backend)
        or type(shots) is not int
        or not 1 <= shots <= 4096
        or not isinstance(source, str)
        or not re.fullmatch("[0-9a-f]{64}", source)
        or not isinstance(program, str)
        or len(program.encode()) > MAX_QASM
        or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", program)
        or not re.match(r"\s*(?://[^\n]*\n\s*)*OPENQASM\s+(?:2\.0|3(?:\.0)?)\s*;", program)
    ):
        raise LabError("OQ_INVALID", "Check backend, shots, source hash and OpenQASM (64 KiB maximum).")
    try:
        from horus.research import oq_provider

        quote = oq_provider.quote(backend, shots, program)
        if (
            set(quote) != QUOTE_FIELDS
            or quote["backend"] != backend
            or quote["shots"] != shots
            or quote["qasmSha256"] != _hash(program)
            or quote["plan"] != "private"
            or quote["priority"] != "standard"
            or type(quote["credits"]) is not int
            or not 0 <= quote["credits"] <= 2**53 - 1
        ):
            raise ValueError
    except (ValueError, ImportError):
        raise LabError(
            "OQ_QUOTE", "No verified private quote. Check target, organization and upload host.", 503
        ) from None
    key, expiry = str(uuid.uuid4()), _now() + TTL
    digest = receipt_event_hash(quote)
    with _journal() as db:
        db.execute(
            """INSERT INTO requests(id,owner,source,qasm,quote,digest,expires,preparation,stage)
                      VALUES (?,?,?,?,?,?,?,?,'PREVIEW')""",
            (key, owner, source, program, json.dumps(quote), digest, expiry, quote["preparation"]),
        )
    return {
        **{k: v for k, v in quote.items() if k != "preparation"},
        "requestId": key,
        "stage": "PREVIEW",
        "expiresAt": expiry,
        "quoteSha256": digest,
    }


def _check_budget(db, quote: dict, balance: int) -> None:
    """Apply the HORUS 25/70/30 limits in Full credits, without a currency conversion."""
    org, cost = quote["organization"], quote["credits"]
    if not cost:
        return
    if type(balance) is not int or not 0 <= balance <= 2**53 - 1:
        raise LabError("OQ_BALANCE", "Full credit balance is unavailable.")
    db.execute("INSERT OR IGNORE INTO budgets VALUES (?,?)", (org, balance))
    initial = db.execute("SELECT initial FROM budgets WHERE organization=?", (org,)).fetchone()[0]
    spent = 0
    for row in db.execute(
        "SELECT quote,stage,receipt FROM requests WHERE stage IN ('APPROVED','SUBMITTED','UNKNOWN')"
    ):
        prior = json.loads(row["quote"])
        if prior["organization"] == org and prior["credits"]:
            if row["stage"] != "SUBMITTED" or not row["receipt"]:
                raise LabError(
                    "OQ_PENDING", "Reconcile the unresolved submission before approving more spend."
                )
            spent += prior["credits"]
    # A concurrent quote may have obtained its balance before a prior claim finished.
    balance = min(balance, initial - spent)
    if 4 * cost > balance or 10 * (spent + cost) > 7 * initial or 10 * (balance - cost) < 3 * initial:
        raise LabError("OQ_BUDGET", "The quote exceeds the per-run, total or reserve policy.")


def _end_preview(key: str, stage: str) -> None:
    with _journal() as db:
        db.execute("UPDATE requests SET stage=?, qasm=NULL WHERE id=? AND stage='PREVIEW'", (stage, key))


def _confirm(row, quote: dict) -> bool:
    # Never render untrusted terminal controls, including in QASM comments.
    if not sys.stdin.isatty() or not sys.stdout.isatty():
        raise LabError("OQ_TERMINAL", "Approval requires an interactive operator terminal.")
    print("Open Quantum | PRIVATE | STANDARD | May spend paid Full credits")
    print("Circuit (escaped)")
    for line in row["qasm"].split("\n"):
        print("  " + ascii(line)[1:-1])
    print("Client source SHA-256", ascii(row["source"]))
    print("Quote SHA-256", row["digest"])
    print(json.dumps(quote, indent=2, ensure_ascii=True))
    print("Request", row["id"], "expires at", row["expires"], "(Unix seconds)")
    phrase = f"SUBMIT {quote['credits']} {row['digest'][:12]}"
    try:
        return input(f"To submit this job type {phrase} (anything else declines)\n> ") == phrase
    except (EOFError, KeyboardInterrupt):
        return False


def sync(key: str) -> dict:
    """Retry a locally saved *receipt* only. Never call the scheduler."""
    _enabled()
    from horus.research import oq_receipts

    with _journal() as db:
        row = _lookup(db, key)
    if not row["outcome"]:
        raise LabError("OQ_NO_OUTCOME", "No outcome to synchronize. Check the provider before retrying.")
    if not row["receipt"]:
        try:
            event = json.loads(row["outcome"])
            digest = oq_receipts.record(event)
            if digest != receipt_event_hash(event):
                raise ValueError
        except (ValueError, RuntimeError):
            return status(key)
        with _journal() as db:
            # An overlapping reconciliation may already have replaced this outcome.
            db.execute(
                "UPDATE requests SET receipt=? WHERE id=? AND outcome=?", (digest, key, row["outcome"])
            )
    return status(key)


def approve(key: str) -> dict:
    _enabled()
    from horus.research import oq_provider, oq_receipts

    with _journal() as db:
        row = _lookup(db, key)
    if row["stage"] != "PREVIEW":
        raise LabError("OQ_STALE", "Preview expired or already consumed. Check status before any new job.")
    quote = json.loads(row["quote"])
    if (
        receipt_event_hash(quote) != row["digest"]
        or _hash(row["qasm"]) != quote["qasmSha256"]
        or quote["preparation"] != row["preparation"]
    ):
        raise LabError("OQ_CHANGED", "Stored quote or circuit changed.")
    if not _confirm(row, quote):
        _end_preview(key, "DECLINED")
        return status(key)

    operator = _hash(f"{socket.gethostname()}:{os.getuid()}" if hasattr(os, "getuid") else os.getlogin())
    event = {
        "schema": "horus.open-quantum/1",
        "requestId": key,
        "stage": "APPROVED",
        "approvedBySha256": operator,
        "sourceSha256": row["source"],
        "qasmSha256": quote["qasmSha256"],
        "quoteSha256": row["digest"],
        "backend": quote["backend"],
        "shots": quote["shots"],
        "credits": quote["credits"],
        "createdAt": _now(),
        "parentSha256": None,
        "jobId": None,
    }
    parent = None

    def claim():
        nonlocal parent
        # Called only after the provider has revalidated the exact preparation.
        # Commit the single-use local claim first. A crash can never reopen it.
        with _journal() as db:
            current = _lookup(db, key)
            if current != row or _now() >= row["expires"]:
                raise LabError("OQ_STALE", "Preview is no longer current.")
            _check_budget(db, quote, balance)
            db.execute(
                "UPDATE requests SET stage='APPROVED',approval=?,qasm=NULL WHERE id=?",
                (json.dumps(event), key),
            )
        try:
            digest = oq_receipts.record(event)
            if digest != receipt_event_hash(event) or _now() >= row["expires"]:
                raise ValueError
        except (ValueError, RuntimeError):
            with _journal() as db:
                db.execute("UPDATE requests SET stage='BLOCKED' WHERE id=?", (key,))
            raise LabError("OQ_BLOCKED", "Approval receipt unavailable or expired. No job sent.") from None
        parent = digest

    job = None
    try:
        if _now() >= row["expires"]:
            raise LabError("OQ_STALE", "Preview expired during review.")
        balance = oq_provider.full_balance(quote["organization"]) if quote["credits"] else 0
        job = oq_provider.submit(quote, quote["shots"], row["qasm"], before_dispatch=claim)
    except (Exception, KeyboardInterrupt) as exc:
        if parent is None:
            if isinstance(exc, LabError):
                raise
            _end_preview(key, "CHANGED" if isinstance(exc, oq_provider.QuoteChanged) else "BLOCKED")
            raise LabError("OQ_RECHECK", "Recheck failed. No dispatch. Review a new quote.") from None
        # The provider may already have received the job. Never repeat a create.
    outcome = {
        **event,
        "createdAt": max(_now(), event["createdAt"]),
        "stage": "SUBMITTED" if job else "UNKNOWN",
        "parentSha256": parent,
        "jobId": job,
    }
    with _journal() as db:
        db.execute(
            "UPDATE requests SET stage=?,outcome=? WHERE id=? AND stage='APPROVED'",
            (outcome["stage"], json.dumps(outcome), key),
        )
    return sync(key)


def reconcile(key: str, job_id: str) -> dict:
    """Link a verified existing job after a lost response. No create or cancellation."""
    _enabled()
    from horus.research import oq_provider

    with _journal() as db:
        row = _lookup(db, key)
    if row["stage"] not in ("UNKNOWN", "APPROVED"):
        raise LabError("OQ_STATE", "Only an unresolved submission can be reconciled.")
    prior = json.loads(row["outcome"] or row["approval"])
    parent = receipt_event_hash(prior)
    if prior["stage"] == "UNKNOWN" and parent != row["receipt"]:
        raise LabError("OQ_UNSYNCED", "Sync the unknown outcome before reconciliation.")
    quote = json.loads(row["quote"])
    if receipt_event_hash(quote) != prior["quoteSha256"]:
        raise LabError("OQ_CHANGED", "Stored quote changed.")
    try:
        oq_provider.confirm_existing(quote, job_id)
    except ValueError:
        raise LabError(
            "OQ_UNMATCHED", "No verified match. Check the preparation in the provider portal."
        ) from None
    event = {
        **prior,
        "stage": "RECONCILED" if prior["stage"] == "UNKNOWN" else "SUBMITTED",
        "parentSha256": parent,
        "jobId": job_id,
        "createdAt": max(_now(), prior["createdAt"]),
    }
    with _journal() as db:
        if _lookup(db, key) != row:
            raise LabError("OQ_STALE", "Outcome changed. Check status.")
        db.execute(
            "UPDATE requests SET stage='SUBMITTED',outcome=?,receipt=NULL WHERE id=?",
            (json.dumps(event), key),
        )
    return sync(key)


def _run(args) -> int:
    try:
        if args.action == "catalog":
            result = catalog()
        elif args.action == "upload-host":
            _enabled()
            from horus.research import oq_provider

            result = {"candidateHost": oq_provider.upload_host()}
        elif args.action == "reconcile":
            result = reconcile(args.request_id, args.job_id)
        elif args.action == "preview":
            with args.file.open("rb") as stream:
                program = stream.read(MAX_QASM + 1).decode()
            result = preview(
                {
                    "backend": args.backend,
                    "shots": args.shots,
                    "qasm": program,
                    "sourceSha256": _hash(program),
                    "upload": args.upload,
                },
                "operator",
            )
        else:
            result = {"approve": approve, "status": status, "sync": sync}[args.action](args.request_id)
        print(json.dumps(result, sort_keys=True))
        if result.get("stage") in ("UNKNOWN", "APPROVED"):
            print("Check the provider portal. Do not resubmit.", file=sys.stderr)
            return 1
        if result.get("stage") == "SUBMITTED" and not result.get("receiptSha256"):
            print("Job submitted. Use sync to retry only the Neon receipt.", file=sys.stderr)
            return 1
        return 0
    except LabError as exc:
        print(f"{exc.code} | {exc}", file=sys.stderr)
    except (ImportError, OSError, ValueError, sqlite3.Error):
        print("Open Quantum unavailable. Check local setup and job status before retrying.", file=sys.stderr)
    return 1


def register_cli(subparsers: Any) -> None:
    parser = subparsers.add_parser(
        "open-quantum", help="Review Lab quotes and approve individual jobs locally"
    )
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("catalog", help="List eligible Open Quantum targets")
    actions.add_parser("upload-host", help="Inspect the hostname of an empty upload ticket")
    upload = actions.add_parser("preview", help="Upload OpenQASM for a price, without creating a job")
    upload.add_argument("file", type=Path)
    upload.add_argument("--backend", required=True)
    upload.add_argument("--shots", type=int, required=True)
    upload.add_argument("--upload", action="store_true", required=True, help="Consent to circuit upload")
    recover = actions.add_parser(
        "reconcile", help="Match a known job to an unresolved request without resubmitting"
    )
    recover.add_argument("request_id")
    recover.add_argument("job_id")
    for name in ("approve", "status", "sync"):
        actions.add_parser(name).add_argument("request_id")
    parser.set_defaults(func=_run)
