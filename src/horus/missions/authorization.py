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
"""

EMPTY_SHA = hashlib.sha256(b"").hexdigest()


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


def sign_manifest(manifest: dict[str, Any], key: bytes | None = None, *,
                  priv_key: Any | None = None, pub_hex: str | None = None) -> dict[str, Any]:
    """Attach a signature block over the canonical manifest digest.

    Prefers operator-exclusive Ed25519 (asymmetric) when priv_key is given;
    otherwise falls back to the explicitly-labeled symmetric HMAC-SHA256 mode.
    """
    from horus.missions.asymmetric import ALG_ED25519, ALG_HMAC, sign_digest

    digest = canonical_manifest_digest(manifest)
    out = dict(manifest)
    if priv_key is not None:
        out["signature"] = {
            "alg": ALG_ED25519, "signer": "horus:operator", "digest": digest,
            "sig": sign_digest(priv_key, digest), "pub": pub_hex or "",
            "mode": "asymmetric_operator_exclusive",
        }
    else:
        if key is None:
            raise AuthorizationError("sign_manifest needs priv_key (Ed25519) or key (HMAC)")
        sig = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
        out["signature"] = {
            "alg": ALG_HMAC, "signer": "horus:operator", "digest": digest, "sig": sig,
            "mode": "symmetric_shared_key_not_operator_exclusive",
        }
    return out

def verify_signature(manifest: dict[str, Any], key: bytes) -> str:
    """Verify the signature block; returns the canonical digest or raises."""
    sig_block = manifest.get("signature")
    if not isinstance(sig_block, dict):
        raise AuthorizationError("missing signature block")
    if sig_block.get("alg") != "HMAC-SHA256":
        raise AuthorizationError(f"unsupported alg: {sig_block.get('alg')!r}")
    digest = canonical_manifest_digest(manifest)
    if not hmac.compare_digest(digest, str(sig_block.get("digest", ""))):
        raise AuthorizationError("signature digest mismatch (manifest tampered)")
    expected = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(sig_block.get("sig", ""))):
        raise AuthorizationError("wrong signer: HMAC mismatch")
def verify_signature(manifest: dict[str, Any], key: bytes | None = None,
                     *, pub_hex: str | None = None) -> str:
    """Verify the signature block; returns the canonical digest or raises.

    Ed25519 verifies against the operator public key (pub_hex or the sig
    block's embedded pub). HMAC-SHA256 is accepted only as the labeled
    symmetric mode, never as operator-exclusive asymmetric signing.
    """
    from horus.missions.asymmetric import ALG_ED25519, ALG_HMAC, load_public_key_hex, verify_digest

    sig_block = manifest.get("signature")
    if not isinstance(sig_block, dict):
        raise AuthorizationError("missing signature block")
    alg = sig_block.get("alg")
    digest = canonical_manifest_digest(manifest)
    if not hmac.compare_digest(digest, str(sig_block.get("digest", ""))):
        raise AuthorizationError("signature digest mismatch (manifest tampered)")
    if alg == ALG_ED25519:
        pub = pub_hex or sig_block.get("pub")
        if not pub:
            raise AuthorizationError("Ed25519 signature missing public key")
        if not verify_digest(load_public_key_hex(str(pub)), digest, str(sig_block.get("sig", ""))):
            raise AuthorizationError("wrong signer: Ed25519 mismatch")
    elif alg == ALG_HMAC:
        if key is None:
            raise AuthorizationError("HMAC verification requires the symmetric key")
        expected = hmac.new(key, digest.encode(), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected, str(sig_block.get("sig", ""))):
            raise AuthorizationError("wrong signer: HMAC mismatch")
    else:
        raise AuthorizationError(f"unsupported alg: {alg!r}")
    return digest


class MissionStore:
    """Durable mission/action/event ledger (SQLite + hash chain)."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._db = sqlite3.connect(str(self.path))
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA_SQL)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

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
        """Consume the activation nonce exactly once; returns canonical digest."""
        digest = verify_signature(manifest, key)  # raises on tamper/wrong signer
        m = validate_manifest(manifest)
        if m.mission_id != mission_id:
            raise AuthorizationError("mission_id mismatch between path and manifest")
        with self._db:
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
                    "UPDATE missions SET status=?, digest=?, activated_at=? WHERE mission_id=?",
                    (MissionState.AUTHORIZED.value, digest, _now(), mission_id),
                )
            self._event(mission_id, "MISSION_ACTIVATED", {"digest": digest})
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
                      idempotency_key: str, status: str, result: dict[str, Any]) -> bool:
        """Returns True if newly recorded; False if idempotency_key already seen."""
        try:
            with self._db:
                self._db.execute(
                    "INSERT INTO actions(action_id, mission_id, op, idempotency_key, status, result_json, created_at)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (action_id, mission_id, op, idempotency_key, status,
                     json.dumps(result, sort_keys=True), _now()),
                )
                self._event(mission_id, "ACTION_" + status.upper(), {"action_id": action_id, "op": op})
            return True
        except sqlite3.IntegrityError:
            return False

    def action_by_idempotency(self, idempotency_key: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT * FROM actions WHERE idempotency_key=?", (idempotency_key,)
        ).fetchone()
        return dict(row) if row else None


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
