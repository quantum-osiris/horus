"""Which phones may use the :8790 worker: approved keys, and keys waiting for approval.

The worker accepts a signed request only when the operator has approved that phone's Ed25519
public key in ``~/.osiris/keys/trusted_clients.json``. Until now that file had to be written by
hand. This module adds a waiting list: when a phone the worker does not know signs a request
correctly and includes its public key, the key is listed as waiting. The request is still
refused. Only ``horus worker allow <id>``, typed on this computer, approves it.

A key id is ``osiris-android-`` plus the first 16 hex digits of SHA-256(raw public key), so the
id shown on the phone identifies the key itself and not a name someone chose.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

KEY_ID_PREFIX = "osiris-android-"
MAX_WAITING = 8
WAITING_TTL_S = 7 * 24 * 3600
_SHORT_ID_RE = re.compile(r"^[0-9a-f]{16}$")


class ClientKeyError(Exception):
    """A plain sentence for the operator."""


def key_id_for(pubkey_b64: str) -> str:
    """The id that belongs to this public key. Raises ClientKeyError when it is not one."""
    try:
        raw = base64.b64decode(pubkey_b64.strip(), validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ClientKeyError("That is not a base64 public key.") from exc
    if len(raw) != 32:
        raise ClientKeyError(f"An Ed25519 public key has 32 bytes; this has {len(raw)}.")
    return KEY_ID_PREFIX + hashlib.sha256(raw).hexdigest()[:16]


def normalize_id(raw: str) -> str:
    """Accepts the full id, or its 16 digits with or without the spaces the phone shows."""
    s = re.sub(r"\s+", "", raw).lower()
    short = s[len(KEY_ID_PREFIX):] if s.startswith(KEY_ID_PREFIX) else s
    if not _SHORT_ID_RE.match(short):
        raise ClientKeyError(f"'{raw.strip()}' is not a phone code. It has 16 letters and digits, 0-9 and a-f.")
    return KEY_ID_PREFIX + short


def grouped(key_id: str) -> str:
    """'osiris-android-56475aa75463474c' -> '5647 5aa7 5463 474c', as the phone shows it."""
    short = key_id[len(KEY_ID_PREFIX):] if key_id.startswith(KEY_ID_PREFIX) else key_id
    return " ".join(short[i:i + 4] for i in range(0, len(short), 4))


def _write_private(path: Path, body: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", dir=str(path.parent))  # mkstemp makes it 0600
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(body, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


class ClientKeyStore:
    """Approved and waiting phone keys. Approvals take effect without restarting the worker."""

    def __init__(self, keys_dir: Optional[Path] = None) -> None:
        if keys_dir is None:
            from horus.worker import legacy
            keys_dir = Path(legacy.resolve_osiris_home()) / "keys"
        self.keys_dir = Path(keys_dir)
        self.trusted_path = self.keys_dir / "trusted_clients.json"
        self.waiting_path = self.keys_dir / "waiting_clients.json"
        self._lock = threading.Lock()
        self._cache: Dict[str, str] = {}
        self._cache_stamp: Optional[tuple] = None

    # -- approved

    def approved(self) -> Dict[str, str]:
        """key id -> base64 public key. Re-read only when the file changed."""
        from horus.worker import legacy
        try:
            st = self.trusted_path.stat()
            stamp = (st.st_mtime_ns, st.st_size, st.st_ino)
        except OSError:
            stamp = None
        with self._lock:
            if stamp is None:
                self._cache, self._cache_stamp = {}, None
            elif stamp != self._cache_stamp:
                self._cache, self._cache_stamp = legacy.load_trusted_client_keys(self.keys_dir), stamp
            return dict(self._cache)

    def get(self, key_id: str) -> Optional[str]:
        return self.approved().get(key_id)

    def _trusted_doc(self) -> Dict[str, Any]:
        """The file as it is. Refuses to go on when it can't be read, so nothing is overwritten."""
        if not self.trusted_path.exists():
            return {"clients": {}}
        try:
            doc = json.loads(self.trusted_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise ClientKeyError(f"{self.trusted_path} can't be read ({exc}). Nothing was changed.") from exc
        if not isinstance(doc, dict) or not isinstance(doc.get("clients", {}), dict):
            raise ClientKeyError(f"{self.trusted_path} is not in the expected format. Nothing was changed.")
        return doc

    def allow(self, raw_id: str, pubkey_b64: str = "") -> str:
        """Approve one key. Without [pubkey_b64] the key must be waiting. Returns its id."""
        key_id = normalize_id(raw_id)
        pub = pubkey_b64.strip()
        if not pub:
            entry = next((w for w in self.waiting() if w["key_id"] == key_id), None)
            if entry is None:
                raise ClientKeyError(
                    f"No phone with the code {grouped(key_id)} is waiting. Tap Enhance on the phone once, "
                    "then run `horus worker clients`.")
            pub = entry["pubkey_ed25519_b64"]
        if key_id_for(pub) != key_id:
            raise ClientKeyError("That public key does not belong to that code. Nothing was changed.")
        doc = self._trusted_doc()
        clients = doc["clients"] if "clients" in doc else doc  # older files are a flat map
        clients[key_id] = {"pubkey_ed25519_b64": pub, "allowed_at": _utc_now()}
        _write_private(self.trusted_path, doc)
        self._drop_waiting(key_id)
        return key_id

    def remove(self, raw_id: str) -> bool:
        """Withdraw an approval, or drop a waiting key. False when the id is in neither list."""
        key_id = normalize_id(raw_id)
        doc = self._trusted_doc()
        clients = doc["clients"] if "clients" in doc else doc
        found = clients.pop(key_id, None) is not None
        if found:
            _write_private(self.trusted_path, doc)
        return self._drop_waiting(key_id) or found

    # -- waiting

    def waiting(self) -> List[Dict[str, Any]]:
        try:
            doc = json.loads(self.waiting_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return []
        rows = doc.get("waiting") if isinstance(doc, dict) else None
        cutoff = time.time() - WAITING_TTL_S
        out = []
        for row in rows if isinstance(rows, list) else []:
            if not isinstance(row, dict) or not isinstance(row.get("last_seen_s"), (int, float)):
                continue
            try:
                if key_id_for(str(row.get("pubkey_ed25519_b64"))) != row.get("key_id"):
                    continue
            except ClientKeyError:
                continue
            if row["last_seen_s"] >= cutoff:
                out.append(row)
        return out[:MAX_WAITING]

    def record_waiting(self, key_id: str, pubkey_b64: str) -> bool:
        """List a key that signed correctly but is not approved. Approves nothing."""
        try:
            if key_id_for(pubkey_b64) != key_id:
                return False
        except ClientKeyError:
            return False
        with self._lock:
            now = int(time.time())
            rows = self.waiting()
            row = next((r for r in rows if r["key_id"] == key_id), None)
            if row is not None and now - row["last_seen_s"] < 60:
                return True  # already listed; don't rewrite the file on every tap
            first = row["first_seen_s"] if row and isinstance(row.get("first_seen_s"), int) else now
            rows = [r for r in rows if r["key_id"] != key_id]
            rows.insert(0, {"key_id": key_id, "pubkey_ed25519_b64": pubkey_b64.strip(),
                            "first_seen_s": first, "last_seen_s": now})
            try:
                _write_private(self.waiting_path, {"waiting": rows[:MAX_WAITING]})
            except OSError:
                return False
            return True

    def _drop_waiting(self, key_id: str) -> bool:
        with self._lock:
            rows = self.waiting()
            kept = [r for r in rows if r["key_id"] != key_id]
            if len(kept) == len(rows):
                return False
            _write_private(self.waiting_path, {"waiting": kept})
            return True


def _utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
