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
        seq so repeated exports never duplicate rows. Returns lines written
        in this call.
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
                last_seq = 0
                fh.seek(0)
                for raw_line in fh:
                    line = raw_line.strip()
                    if not line:
                        continue
                    try:
                        last_seq = max(last_seq, int(json.loads(line)["seq"]))
                    except (ValueError, KeyError, json.JSONDecodeError):
                        raise AuthorizationError(
                            f"export target {target} contains a malformed line; refusing to append"
                        )
                fh.seek(0, os.SEEK_END)
                for row in self._db.execute(
                    "SELECT seq, mission_id, kind, payload_json, prev_hash, event_hash FROM events"
                    " WHERE seq > ? ORDER BY seq",
                    (last_seq,),
                ):
                    line = jcs_dumps({
                        "seq": row["seq"], "mission_id": row["mission_id"], "kind": row["kind"],
                        "payload_json": row["payload_json"], "prev_hash": row["prev_hash"],
                        "event_hash": row["event_hash"],
                    })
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

    def unpin_trusted_signer(self, key_id: str) -> None:
        with self._db:
            self._db.execute(
                "UPDATE trusted_signers SET revoked_at=? WHERE key_id=?", (_now(), key_id)
            )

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
                    "UPDATE missions SET status=?, digest=?, activated_at=? WHERE mission_id=?",
                    (MissionState.AUTHORIZED.value, digest, _now(), mission_id),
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
