# SPDX-License-Identifier: Apache-2.0
"""Mission activation, nonce consumption, revocation, and durable state (S11 §5-6, §10).

State lives in a dedicated SQLite ledger with a hash-chained events table
(reusing the RFC 8785 receipt hash from horus.engine.bridge_receipts), so
activation/action state survives process restarts and ledger truncation is
detectable via chain linkage.

Signing: HMAC-SHA256 over the canonical manifest digest with an operator key
loaded from a chmod-600 file (Node Beta path) or the HORUS_OPERATOR_KEY env
var. The key never leaves the operator's control surface; this module only
verifies. Ed25519 can be layered on later — the manifest's signature block
carries an "alg" field for that.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import math
import os
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import receipt_event_hash
from horus.missions.lifecycle import MissionState, TransitionError, transition
from horus.missions.manifest import (
    ManifestError,
    canonical_manifest_digest,
    validate_manifest,
)

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS missions (
    mission_id TEXT PRIMARY KEY,
    manifest_json TEXT NOT NULL,
    digest TEXT NOT NULL,
    signer TEXT NOT NULL,
    status TEXT NOT NULL,
    nonce TEXT NOT NULL UNIQUE,
    activated_at TEXT,
    expires_at TEXT NOT NULL,
    revoked INTEGER NOT NULL DEFAULT 0,
    revoked_at TEXT
);
CREATE TABLE IF NOT EXISTS actions (
    action_id TEXT PRIMARY KEY,
    mission_id TEXT NOT NULL REFERENCES missions(mission_id),
    op TEXT NOT NULL,
    idempotency_key TEXT NOT NULL UNIQUE,
    status TEXT NOT NULL,
    result_json TEXT NOT NULL DEFAULT '{}',
    request_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    mission_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    event_hash TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS action_requests (
    idempotency_key TEXT PRIMARY KEY,
    request_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS checkpoints (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_hash TEXT NOT NULL,
    alg TEXT NOT NULL,
    key_id TEXT NOT NULL,
    sig TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS trusted_signers (
    key_id TEXT PRIMARY KEY,
    alg TEXT NOT NULL DEFAULT 'Ed25519',
    pub_hex TEXT NOT NULL,
    pinned_at TEXT NOT NULL,
    revoked_at TEXT
);
"""

EMPTY_SHA = hashlib.sha256(b"").hexdigest()
# Trust-anchor changes are global registry events, not transitions of any one
# mission.  Keep them in the same hash chain with a stable synthetic owner.
TRUST_REGISTRY_MISSION_ID = "horus:trusted-signers"


class AuthorizationError(ValueError):
    """Raised on activation/revocation/state failures."""


def load_operator_key(key_file: str | Path | None = None) -> bytes:
    """Load the operator HMAC key from a 0600 file or env; never returns empty."""
    env = os.environ.get("HORUS_OPERATOR_KEY")
    if env:
        return env.encode()
    path = Path(key_file or os.environ.get("HORUS_OPERATOR_KEY_FILE", ""))
    if not str(path):
        raise AuthorizationError("no operator key: set HORUS_OPERATOR_KEY or HORUS_OPERATOR_KEY_FILE")
    if (path.stat().st_mode & 0o077) != 0:
        raise AuthorizationError(f"operator key file {path} must be chmod 600")
    key = path.read_bytes().strip()
    if len(key) < 32:
        raise AuthorizationError("operator key must be >= 32 bytes")
    return key


def sign_manifest(manifest: dict[str, Any], key: bytes) -> dict[str, Any]:
    """Attach an HMAC-SHA256 signature block over the canonical digest."""
    digest = canonical_manifest_digest(manifest)
    sig = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
    out = dict(manifest)
    out["signature"] = {"alg": "HMAC-SHA256", "signer": "horus:operator", "digest": digest, "sig": sig}
    return out


def verify_signature(
    manifest: dict[str, Any],
    key: bytes,
    *,
    trusted_ed25519_pubs: dict[str, str] | None = None,
) -> str:
    """Verify the signature block; returns the canonical digest or raises.

    Ed25519 public keys are NEVER taken from the untrusted manifest: the
    signer id must be pinned in `trusted_ed25519_pubs` (server-side trust
    anchor) and the manifest's `pub` header must match the pinned key. An
    unpinned signer is rejected outright (fail closed).
    """
    sig_block = manifest.get("signature")
    if not isinstance(sig_block, dict):
        raise AuthorizationError("missing signature block")
    alg = sig_block.get("alg")
    digest = canonical_manifest_digest(manifest)
    if not hmac.compare_digest(digest, str(sig_block.get("digest", ""))):
        raise AuthorizationError("signature digest mismatch (manifest tampered)")
    if alg == "HMAC-SHA256":
        expected = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(sig_block.get("sig", ""))):
            raise AuthorizationError("wrong signer: HMAC mismatch")
        return digest
    if alg == "Ed25519":
        return _verify_ed25519(sig_block, digest, trusted_ed25519_pubs)
    raise AuthorizationError(f"unsupported alg: {alg!r}")


def sign_manifest_ed25519(manifest: dict[str, Any], private_key: Any, key_id: str) -> dict[str, Any]:
    """Attach an Ed25519 signature block (Node Alpha BiometricPrompt path / workstation keys).

    `private_key` is a cryptography Ed25519PrivateKey. Requires the optional
    `mission` extra (cryptography). Never falls back to an unsigned grant.
    """
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    except ModuleNotFoundError as exc:
        raise AuthorizationError(
            "Ed25519 signing requires the `mission` extra (cryptography); "
            "use HMAC-SHA256 workstation signing or install horus[mission]"
        ) from exc
    if not isinstance(private_key, Ed25519PrivateKey):
        raise AuthorizationError("private_key must be an Ed25519PrivateKey")
    digest = canonical_manifest_digest(manifest)
    sig = private_key.sign(digest.encode()).hex()
    pub = private_key.public_key().public_bytes_raw().hex()
    out = dict(manifest)
    out["signature"] = {"alg": "Ed25519", "signer": key_id, "pub": pub, "digest": digest, "sig": sig}
    return out


def _verify_ed25519(
    sig_block: dict[str, Any],
    digest: str,
    trusted_ed25519_pubs: dict[str, str] | None,
) -> str:
    """Verify Ed25519 against the pinned trust anchor, never the payload header."""
    signer = str(sig_block.get("signer", ""))
    if not trusted_ed25519_pubs or signer not in trusted_ed25519_pubs:
        raise AuthorizationError(
            f"Ed25519 signer {signer!r} is not pinned in the trusted signer registry; "
            "operator must pin the public key (horus mission trust-key) before activation"
        )
    pinned_hex = trusted_ed25519_pubs[signer]
    claimed_hex = str(sig_block.get("pub", ""))
    if not hmac.compare_digest(pinned_hex, claimed_hex):
        raise AuthorizationError("Ed25519 manifest pub header does not match the pinned trust anchor")
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ModuleNotFoundError as exc:
        raise AuthorizationError("Ed25519 verification requires the `mission` extra") from exc
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(pinned_hex))
        pub.verify(bytes.fromhex(str(sig_block.get("sig", ""))), digest.encode())
    except Exception as exc:
        raise AuthorizationError(f"wrong signer: Ed25519 mismatch ({exc})") from exc
    return digest


class MissionStore:
    """Durable mission/action/event ledger (SQLite + hash chain)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db = sqlite3.connect(str(self.path), timeout=30.0)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA foreign_keys = ON;")
        self._db.execute("PRAGMA busy_timeout = 5000;")
        self._db.executescript(SCHEMA_SQL)
        action_columns = {
            str(row["name"]) for row in self._db.execute("PRAGMA table_info(actions)")
        }
        if "request_json" not in action_columns:
            self._db.execute("ALTER TABLE actions ADD COLUMN request_json TEXT")
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    @property
    def connection(self) -> sqlite3.Connection:
        """Read-only-by-convention access for co-located THOTH qualification lookup."""
        return self._db

    def _event(self, mission_id: str, kind: str, payload: dict[str, Any]) -> str:
        row = self._db.execute(
            "SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        prev = row["event_hash"] if row else EMPTY_SHA
        payload_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        eh = receipt_event_hash({"kind": kind, "mission_id": mission_id,
                                 "payload": payload_json, "prev_hash": prev})
        self._db.execute(
            "INSERT INTO events(mission_id, kind, payload_json, prev_hash, event_hash) VALUES (?,?,?,?,?)",
            (mission_id, kind, payload_json, prev, eh),
        )
        return eh

    def ledger_tip(self) -> str:
        row = self._db.execute(
            "SELECT event_hash FROM events ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        return row["event_hash"] if row else EMPTY_SHA

    def verify_ledger_chain(self) -> bool:
        prev = EMPTY_SHA
        for row in self._db.execute("SELECT kind, mission_id, payload_json, prev_hash, event_hash FROM events ORDER BY seq"):
            if row["prev_hash"] != prev:
                return False
            expect = receipt_event_hash({"kind": row["kind"], "mission_id": row["mission_id"],
                                         "payload": row["payload_json"], "prev_hash": prev})
            if expect != row["event_hash"]:
                return False
            prev = row["event_hash"]
        return True

    def add_checkpoint(self, key: bytes, key_id: str = "horus:evidence:checkpoint") -> dict[str, Any]:
        """Append an authenticated checkpoint over the current ledger tip.

        Checkpoint signing uses a separate evidence key, not the operator
        mission key: routine checkpoints must not require repeated operator
        signatures (directive: separate evidence checkpoint signing from
        operator mission authorization).
        """
        tip = self.ledger_tip()
        sig = hmac.new(key, f"evidence-checkpoint:{tip}".encode(), hashlib.sha256).hexdigest()
        with self._db:
            self._db.execute(
                "INSERT INTO checkpoints(event_hash, alg, key_id, sig, created_at) VALUES (?,?,?,?,?)",
                (tip, "HMAC-SHA256", key_id, sig, _now()),
            )
            seq = self._db.execute("SELECT MAX(seq) AS s FROM checkpoints").fetchone()["s"]
        return {"seq": seq, "event_hash": tip, "alg": "HMAC-SHA256", "key_id": key_id, "sig": sig}

    def verify_ledger_chain_with_checkpoint(self, key: bytes | None = None) -> dict[str, Any]:
        """Chain verification plus truncation/replacement detection.

        A hash chain alone cannot detect truncation without a trusted tail;
        the latest signed checkpoint pins an ancestor hash. If the tip no
        longer descends from the checkpoint, the ledger was truncated or
        replaced.
        """
        chain_ok = self.verify_ledger_chain()
        tip = self.ledger_tip()
        row = self._db.execute(
            "SELECT seq, event_hash, alg, key_id, sig FROM checkpoints ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return {"ok": chain_ok, "tip": tip, "checkpoint": None,
                    "reason": "no checkpoint" if not chain_ok else ""}
        cp_hash = row["event_hash"]
        ancestor = self._db.execute(
            "SELECT COUNT(*) AS c FROM events WHERE event_hash=?", (cp_hash,)
        ).fetchone()["c"] > 0 or cp_hash == tip
        sig_ok = True
        if key is not None:
            expect = hmac.new(key, f"evidence-checkpoint:{cp_hash}".encode(), hashlib.sha256).hexdigest()
            sig_ok = hmac.compare_digest(expect, row["sig"])
        ok = chain_ok and ancestor and sig_ok
        reason = "" if ok else ("chain broken" if not chain_ok else
                                "ledger truncated/replaced past checkpoint" if not ancestor
                                else "checkpoint signature mismatch")
        return {"ok": ok, "tip": tip, "reason": reason,
                "checkpoint": {"seq": row["seq"], "event_hash": cp_hash,
                               "key_id": row["key_id"], "alg": row["alg"]}}

    def export_events_jsonl(self, path: str | Path) -> int:
        """Export the authoritative event chain as append-only JSONL (one JCS line per event).

        Idempotent: under an exclusive lock, resumes after the last exported
        seq so repeated exports never duplicate rows.  The exported tail is
        checked against the database hash chain before any new line is written;
        a truncated, replaced, or tampered tail therefore fails closed.
        Returns lines written in this call.
        """
        try:
            import fcntl
        except ImportError:  # non-POSIX: proceed without an advisory file lock
            fcntl = None  # type: ignore[assignment]

        from horus.engine.bridge_receipts import jcs_dumps

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        count = 0
        with target.open("a+b") as fh:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                db_rows = self._db.execute(
                    "SELECT seq, mission_id, kind, payload_json, prev_hash, event_hash"
                    " FROM events ORDER BY seq"
                ).fetchall()
                db_seqs = [int(row["seq"]) for row in db_rows]
                if not self.verify_ledger_chain() or db_seqs != list(range(1, len(db_rows) + 1)):
                    raise AuthorizationError("database event chain is broken or non-contiguous; refusing to export")
                db_by_seq = {int(row["seq"]): row for row in db_rows}
                last_seq = 0
                last_record: dict[str, Any] | None = None
                export_prev = EMPTY_SHA
                expected_seq = 1
                needs_newline = False
                fh.seek(0)
                for raw_line in fh:
                    needs_newline = not raw_line.endswith(b"\n")
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        record = json.loads(line)
                        seq = int(record["seq"])
                    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                        raise AuthorizationError(
                            f"export target {target} contains a malformed line; refusing to append"
                        )
                    db_row = db_by_seq.get(seq)
                    if db_row is None or any(
                        record.get(field) != db_row[field]
                        for field in ("mission_id", "kind", "payload_json", "prev_hash", "event_hash")
                    ):
                        raise AuthorizationError(
                            f"export target {target} tail event_hash/database mismatch at seq {seq}; "
                            "refusing to append"
                        )
                    if seq != expected_seq or record.get("prev_hash") != export_prev:
                        raise AuthorizationError(
                            f"export target {target} has a chain linkage gap at seq {seq}; "
                            "refusing to append"
                        )
                    try:
                        expected_hash = receipt_event_hash({
                            "kind": record["kind"],
                            "mission_id": record["mission_id"],
                            "payload": record["payload_json"],
                            "prev_hash": record["prev_hash"],
                        })
                    except (TypeError, ValueError, KeyError, json.JSONDecodeError):
                        raise AuthorizationError(
                            f"export target {target} contains an invalid event at seq {seq}; "
                            "refusing to append"
                        )
                    if record.get("event_hash") != expected_hash:
                        raise AuthorizationError(
                            f"export target {target} tail event_hash mismatch at seq {seq}; "
                            "refusing to append"
                        )
                    last_seq = seq
                    last_record = record
                    export_prev = str(record["event_hash"])
                    expected_seq += 1

                if last_record is not None:
                    row = self._db.execute(
                        "SELECT seq, mission_id, kind, payload_json, prev_hash, event_hash"
                        " FROM events WHERE seq=?",
                        (last_seq,),
                    ).fetchone()
                    if row is None:
                        raise AuthorizationError(
                            f"export target {target} tail seq {last_seq} is absent from the ledger; "
                            "refusing to append"
                        )
                    expected_hash = receipt_event_hash({
                        "kind": row["kind"],
                        "mission_id": row["mission_id"],
                        "payload": row["payload_json"],
                        "prev_hash": row["prev_hash"],
                    })
                    if (
                        last_record.get("event_hash") != row["event_hash"]
                        or expected_hash != row["event_hash"]
                        or last_record.get("prev_hash") != row["prev_hash"]
                        or last_record.get("payload_json") != row["payload_json"]
                        or last_record.get("kind") != row["kind"]
                        or last_record.get("mission_id") != row["mission_id"]
                    ):
                        raise AuthorizationError(
                            f"export target {target} tail event_hash mismatch at seq {last_seq}; "
                            "refusing to append"
                        )

                fh.seek(0, os.SEEK_END)
                for row in db_rows:
                    if int(row["seq"]) <= last_seq:
                        continue
                    line = jcs_dumps({
                        "seq": row["seq"], "mission_id": row["mission_id"], "kind": row["kind"],
                        "payload_json": row["payload_json"], "prev_hash": row["prev_hash"],
                        "event_hash": row["event_hash"],
                    })
                    if count == 0 and needs_newline:
                        fh.write(b"\n")
                    fh.write(line + b"\n")
                    count += 1
            finally:
                if fcntl is not None:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return count

    def list_missions(self) -> list[dict[str, Any]]:
        return [dict(r) for r in self._db.execute(
            "SELECT mission_id, status, signer, activated_at, expires_at, revoked FROM missions ORDER BY rowid"
        ).fetchall()]

    # --- trusted signer registry (Ed25519 pinning; HMAC uses the operator key file) ---

    def pin_trusted_signer(self, key_id: str, pub_hex: str, alg: str = "Ed25519") -> None:
        clean_id = str(key_id).strip()
        clean_pub = str(pub_hex).strip().lower()
        if not clean_id:
            raise AuthorizationError("key_id required")
        if alg != "Ed25519" or len(clean_pub) != 64 or any(c not in "0123456789abcdef" for c in clean_pub):
            raise AuthorizationError("pub_hex must be a 64-char hex Ed25519 public key")
        with self._db:
            self._db.execute(
                "INSERT INTO trusted_signers(key_id, alg, pub_hex, pinned_at) VALUES (?,?,?,?)"
                " ON CONFLICT(key_id) DO UPDATE SET alg=excluded.alg, pub_hex=excluded.pub_hex,"
                " pinned_at=excluded.pinned_at, revoked_at=NULL",
                (clean_id, alg, clean_pub, _now()),
            )
            self._event(
                TRUST_REGISTRY_MISSION_ID,
                "TRUST_KEY",
                {"key_id": clean_id, "alg": alg},
            )

    def unpin_trusted_signer(self, key_id: str) -> None:
        clean_id = str(key_id).strip()
        if not clean_id:
            raise AuthorizationError("key_id required")
        with self._db:
            self._db.execute(
                "UPDATE trusted_signers SET revoked_at=? WHERE key_id=?", (_now(), clean_id)
            )
            self._event(
                TRUST_REGISTRY_MISSION_ID,
                "UNTRUST_KEY",
                {"key_id": clean_id},
            )

    def trust_key(self, key_id: str, pub_hex: str, alg: str = "Ed25519") -> None:
        """CLI-compatible alias for pinning a trust anchor with an audit event."""
        self.pin_trusted_signer(key_id, pub_hex, alg)

    def untrust_key(self, key_id: str) -> None:
        """CLI-compatible alias for revoking a trust anchor with an audit event."""
        self.unpin_trusted_signer(key_id)

    def trusted_ed25519_pubs(self) -> dict[str, str]:
        return {
            str(r["key_id"]): str(r["pub_hex"])
            for r in self._db.execute(
                "SELECT key_id, pub_hex FROM trusted_signers WHERE alg='Ed25519' AND revoked_at IS NULL"
            ).fetchall()
        }

    # --- missions ---

    def insert_pending(self, manifest: dict[str, Any], signer: str, digest: str) -> None:
        m = validate_manifest(manifest)
        self._db.execute(
            "INSERT INTO missions(mission_id, manifest_json, digest, signer, status, nonce, activated_at, expires_at)"
            " VALUES (?,?,?,?,?,?,NULL,?)",
            (m.mission_id, json.dumps(manifest, sort_keys=True), digest, signer,
             MissionState.AWAITING_AUTHORIZATION.value, manifest["nonce"], m.expires_at),
        )
        self._event(m.mission_id, "MISSION_SUBMITTED", {"digest": digest})
        self._db.commit()

    def activate(self, mission_id: str, manifest: dict[str, Any], key: bytes) -> str:
        """Consume the activation nonce exactly once; returns canonical digest.

        BEGIN IMMEDIATE takes the write lock up front so concurrent activations
        of the same nonce serialize; the UNIQUE constraint on missions.nonce is
        the authoritative single-use consume.
        """
        digest = verify_signature(manifest, key, trusted_ed25519_pubs=self.trusted_ed25519_pubs())
        m = validate_manifest(manifest)
        if m.mission_id != mission_id:
            raise AuthorizationError("mission_id mismatch between path and manifest")
        self._db.execute("BEGIN IMMEDIATE")
        try:
            row = self._db.execute(
                "SELECT status, nonce, manifest_json FROM missions WHERE mission_id=?", (mission_id,)
            ).fetchone()
            if row is None:
                # first activation: record then activate
                self._db.execute(
                    "INSERT INTO missions(mission_id, manifest_json, digest, signer, status, nonce, activated_at, expires_at)"
                    " VALUES (?,?,?,?,?,?,?,?)",
                    (mission_id, json.dumps(manifest, sort_keys=True), digest, "horus:operator",
                     MissionState.AUTHORIZED.value, manifest["nonce"],
                     _now(), m.expires_at),
                )
            else:
                if row["status"] != MissionState.AWAITING_AUTHORIZATION.value:
                    raise AuthorizationError(
                        f"duplicate activation: mission already {row['status']} (nonce consumed once)"
                    )
                if row["nonce"] != manifest["nonce"]:
                    raise AuthorizationError("activation nonce mismatch (replay)")
                self._db.execute(
                    "UPDATE missions SET manifest_json=?, digest=?, status=?, activated_at=?, expires_at=?"
                    " WHERE mission_id=?",
                    (
                        json.dumps(manifest, sort_keys=True),
                        digest,
                        MissionState.AUTHORIZED.value,
                        _now(),
                        m.expires_at,
                        mission_id,
                    ),
                )
            self._event(mission_id, "MISSION_ACTIVATED", {"digest": digest})
            self._db.commit()
        except sqlite3.IntegrityError as exc:
            self._db.rollback()
            raise AuthorizationError(f"activation nonce already consumed (replay): {exc}") from exc
        except Exception:
            self._db.rollback()
            raise
        return digest

    def revoke(self, mission_id: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE missions SET revoked=1, revoked_at=?, status=? WHERE mission_id=? AND revoked=0",
                (_now(), MissionState.CANCELLED.value, mission_id),
            )
            self._event(mission_id, "MISSION_REVOKED", {})

    def cancel(self, mission_id: str) -> None:
        with self._db:
            row = self._db.execute(
                "SELECT status FROM missions WHERE mission_id=?", (mission_id,)
            ).fetchone()
            if row is None:
                raise AuthorizationError("unknown mission")
            cur = MissionState(row["status"])
            new = transition(cur, MissionState.CANCELLED)
            self._db.execute("UPDATE missions SET status=? WHERE mission_id=?", (new.value, mission_id))
            self._event(mission_id, "MISSION_CANCELLED", {})

    def set_state(self, mission_id: str, target: MissionState) -> None:
        with self._db:
            row = self._db.execute("SELECT status FROM missions WHERE mission_id=?", (mission_id,)).fetchone()
            if row is None:
                raise AuthorizationError("unknown mission")
            new = transition(MissionState(row["status"]), target)
            self._db.execute("UPDATE missions SET status=? WHERE mission_id=?", (new.value, mission_id))
            self._event(mission_id, "STATE", {"to": new.value})

    def get(self, mission_id: str) -> dict[str, Any] | None:
        row = self._db.execute("SELECT * FROM missions WHERE mission_id=?", (mission_id,)).fetchone()
        if row is None:
            return None
        return dict(row)

    # --- actions / idempotency ---

    def record_action(self, mission_id: str, action_id: str, op: str,
                      idempotency_key: str, status: str, result: dict[str, Any],
                      *, request: Any = None) -> bool:
        """Record an action atomically, rechecking spend before committing it."""
        request_json = _request_json(request)
        try:
            self._db.execute("BEGIN IMMEDIATE")
            if request is not None:
                self._remember_action_request_in_tx(request, request_json)
            else:
                registered = self.action_request_by_idempotency(idempotency_key)
                if registered is not None:
                    try:
                        bound = json.loads(registered["request_json"])
                        if bound.get("mission_id") != mission_id or bound.get("op") != op:
                            raise AuthorizationError("registered request does not match action identity")
                    except (TypeError, ValueError, json.JSONDecodeError) as exc:
                        raise AuthorizationError(f"invalid registered request binding: {exc}") from exc
                    request_json = registered["request_json"]
            if request is not None or registered is not None:
                mission_row = self._db.execute(
                    "SELECT manifest_json FROM missions WHERE mission_id=?", (mission_id,)
                ).fetchone()
                if mission_row is None:
                    raise AuthorizationError(f"unknown mission {mission_id}")
                manifest = validate_manifest(json.loads(mission_row["manifest_json"]))
                max_spend = float(manifest.limits.get("max_spend_usd", 0))
                cost_source = request if request is not None else registered
                request_cost = float(
                    cost_source.get("cost_usd", 0.0) if isinstance(cost_source, dict)
                    else getattr(cost_source, "cost_usd", 0.0)
                )
                if not math.isfinite(max_spend) or max_spend < 0:
                    raise AuthorizationError("mission spend cap is invalid")
                if not math.isfinite(request_cost) or request_cost < 0:
                    raise AuthorizationError("request cost must be finite and non-negative")
                if self.recorded_spend(mission_id) + request_cost > max_spend:
                    raise AuthorizationError("spend limit exceeded while recording action")
            self._db.execute(
                "INSERT INTO actions(action_id, mission_id, op, idempotency_key, status, result_json, request_json, created_at)"
                " VALUES (?,?,?,?,?,?,?,?)",
                (action_id, mission_id, op, idempotency_key, status,
                 json.dumps(result, sort_keys=True), request_json, _now()),
            )
            self._event(mission_id, "ACTION_" + status.upper(), {"action_id": action_id, "op": op})
            self._db.commit()
            return True
        except sqlite3.IntegrityError:
            self._db.rollback()
            return False
        except Exception:
            self._db.rollback()
            raise

    def action_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM actions WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        return dict(row) if row else None

    def action_request_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM action_requests WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        return dict(row) if row else None

    def _request_key(self, request: Any) -> str:
        key = request.get("idempotency_key") if isinstance(request, dict) else getattr(request, "idempotency_key", "")
        if not str(key or "").strip():
            raise AuthorizationError("idempotency_key required for request binding")
        return str(key)

    def _remember_action_request_in_tx(self, request: Any, request_json: str) -> None:
        key = self._request_key(request)
        row = self._db.execute(
            "SELECT request_json FROM action_requests WHERE idempotency_key=?", (key,)
        ).fetchone()
        if row is None:
            self._db.execute(
                "INSERT INTO action_requests(idempotency_key, request_json) VALUES (?,?)",
                (key, request_json),
            )
        elif row["request_json"] != request_json:
            raise AuthorizationError("idempotency key is bound to a different request")

    def remember_action_request(self, request: Any) -> None:
        request_json = _request_json(request)
        if request_json is None:
            raise AuthorizationError("request required for binding")
        with self._db:
            self._remember_action_request_in_tx(request, request_json)

    def recorded_spend(self, mission_id: str) -> float:
        """Return recorded per-action spend; legacy rows without request cost are zero."""
        total = 0.0
        rows = self._db.execute(
            "SELECT a.request_json, r.request_json AS registered_request_json"
            " FROM actions a LEFT JOIN action_requests r"
            " ON r.idempotency_key=a.idempotency_key WHERE a.mission_id=?",
            (mission_id,),
        ).fetchall()
        for row in rows:
            raw = row["request_json"] or row["registered_request_json"]
            if not raw:
                continue
            try:
                request = json.loads(raw)
                cost = float(request.get("cost_usd", 0.0))
                if not math.isfinite(cost) or cost < 0:
                    raise ValueError("cost must be finite and non-negative")
            except (TypeError, ValueError, json.JSONDecodeError) as exc:
                raise AuthorizationError(f"invalid recorded spend request: {exc}") from exc
            total += cost
        return total


def _request_json(request: Any) -> str | None:
    if request is None:
        return None
    if isinstance(request, dict):
        source = request
    elif hasattr(request, "__dict__"):
        source = vars(request)
    else:
        raise TypeError("request must be an ActionRequest-like object or dict")
    # Store identity and a detail digest only.  Tool details can contain command
    # arguments or other sensitive data and must not be copied into the ledger.
    payload = {
        key: source[key]
        for key in ("mission_id", "action_id", "idempotency_key", "op", "repo", "branch", "device", "cost_usd")
        if key in source
    }
    if "detail" in source:
        detail_json = json.dumps(source["detail"], sort_keys=True, separators=(",", ":"))
        payload["detail_sha256"] = hashlib.sha256(detail_json.encode("utf-8")).hexdigest()
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def activate_mission(store: MissionStore, manifest: dict[str, Any], key: bytes) -> str:
    return store.activate(manifest["mission_id"], manifest, key)


def revoke_mission(store: MissionStore, mission_id: str) -> None:
    store.revoke(mission_id)


def cancel_mission(store: MissionStore, mission_id: str) -> None:
    store.cancel(mission_id)


def get_mission(store: MissionStore, mission_id: str) -> dict[str, Any] | None:
    return store.get(mission_id)


def is_expired(expires_at: str, now: float | None = None) -> bool:
    exp = datetime.fromisoformat(expires_at.replace("Z", "+00:00"))
    cur = datetime.fromtimestamp(now if now is not None else time.time(), tz=timezone.utc)
    return cur > exp


def recover_active(store: MissionStore) -> list[dict[str, Any]]:
    """Restart recovery: return missions whose durable state is still active.

    Activation and action state live in the hash-chained store, so a new
    process reconstructs mission state from SQLite instead of re-prompting.
    """
    active = {s.value for s in (MissionState.AUTHORIZED, MissionState.EXECUTING,
                                 MissionState.VERIFYING, MissionState.DELIVERING,
                                 MissionState.RECOVERING, MissionState.BLOCKED,
                                 MissionState.RECOVERY_REQUIRED)}
    return [m for m in store.list_missions()
            if m["status"] in active and not m["revoked"] and not is_expired(m["expires_at"])]
