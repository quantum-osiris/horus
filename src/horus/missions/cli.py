# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""`horus mission ...` CLI — operator-facing mission authorization (S11 §12)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _db_path(args: argparse.Namespace) -> Path:
    return Path(getattr(args, "db", None) or os.environ.get("HORUS_MISSION_DB")
                or Path.home() / ".horus" / "missions.db")


def _load(args: argparse.Namespace):
    from horus.missions.authorization import MissionStore

    store = MissionStore(_db_path(args))
    return store


def _key_path(args: argparse.Namespace) -> Path:
    return Path(getattr(args, "key", None) or os.environ.get("HORUS_OPERATOR_KEY_FILE")
                or Path.home() / ".horus" / "operator.ed25519")


def _cmd_keygen(args: argparse.Namespace) -> int:
    from horus.missions.asymmetric import generate_keypair

    path, pub_hex = generate_keypair(_key_path(args))
    print(json.dumps({"status": "KEYGENERATED", "private_key_file": str(path),
                      "public_key_hex": pub_hex}, indent=1))
    print("private key is chmod 600 and never printed; keep it operator-controlled", file=sys.stderr)
    return 0


def _cmd_create(args: argparse.Namespace) -> int:
    store = _load(args)
    now = datetime.now(timezone.utc)
    manifest = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": str(uuid.uuid4()),
        "operator_id": args.operator,
        "objective": args.objective,
        "deliverables": [{"id": "D1", "description": args.objective,
                          "verification": "independent",
                          "acceptance_criteria": ["independent verification receipts"]}],
        "scope": {
            "repositories": [{"repo": r, "branches": args.branches, "actions": args.actions}
                             for r in args.repos],
            "devices": [{"node": d, "actions": ["local_inference", "build", "test"]}
                        for d in args.devices],
            "explicitly_denied": ["force_push", "history_rewrite", "secret_export",
                                   "paid_api", "qpu_submit", "protected_test_modify",
                                   "evidence_tamper", "qualification_threshold_modify"],
        },
        "limits": {"max_spend_usd": args.max_spend, "max_runtime_s": args.max_runtime,
                   "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": []},
        "created_at": now.isoformat(),
        "expires_at": (now + timedelta(seconds=args.max_runtime)).isoformat(),
        "nonce": uuid.uuid4().hex + uuid.uuid4().hex[:8],
    }
    out = _db_path(args).parent / f"mission-{manifest['mission_id']}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(manifest, indent=1))
    out.chmod(0o600)
    store.insert_pending(manifest, "horus:operator", "pending-signature")
    store.close()
    print(json.dumps({"status": "DRAFT", "mission_id": manifest["mission_id"],
                      "manifest_file": str(out)}, indent=1))
    return 0


def _cmd_authorize(args: argparse.Namespace) -> int:
    from horus.missions.asymmetric import load_private_key
    from horus.missions.authorization import MissionStore, activate_mission, sign_manifest

    store = _load(args)
    manifest = json.loads(Path(args.manifest).read_text())
    priv = load_private_key(_key_path(args))
    pub_hex = priv.public_key().public_bytes_raw().hex() if hasattr(priv.public_key(), "public_bytes_raw") else None
    from cryptography.hazmat.primitives import serialization
    pub_hex = priv.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    signed = sign_manifest(manifest, priv_key=priv, pub_hex=pub_hex)
    digest = activate_mission(store, signed, key=b"")
    Path(args.manifest).write_text(json.dumps(signed, indent=1))
    Path(args.manifest).chmod(0o600)
    store.close()
    print(json.dumps({"status": "AUTHORIZED", "mission_id": manifest["mission_id"],
                      "alg": "Ed25519", "digest": digest}, indent=1))
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    store = _load(args)
    row = store.get(args.mission_id)
    tip = store.ledger_tip()
    ok = store.verify_ledger_chain()
    store.close()
    print(json.dumps({"mission": row, "ledger_tip": tip, "ledger_chain_valid": ok}, indent=1, default=str))
    return 0 if row else 1


def _cmd_cancel(args: argparse.Namespace) -> int:
    from horus.missions.authorization import cancel_mission

    store = _load(args)
    cancel_mission(store, args.mission_id)
    store.close()
    print(json.dumps({"status": "CANCELLED", "mission_id": args.mission_id}, indent=1))
    return 0


def _cmd_verify(args: argparse.Namespace) -> int:
    store = _load(args)
    ok = store.verify_ledger_chain()
    store.close()
    print(json.dumps({"ledger_chain_valid": ok}, indent=1))
    return 0 if ok else 1


def _cmd_history(args: argparse.Namespace) -> int:
    import sqlite3

    db = sqlite3.connect(str(_db_path(args)))
    db.row_factory = sqlite3.Row
    rows = [dict(r) for r in db.execute(
        "SELECT seq, mission_id, kind, event_hash FROM events ORDER BY seq")]
    db.close()
    print(json.dumps(rows, indent=1))
    return 0


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("mission", help="Mission authorization (horus.mission-manifest.v1)")
    sub = p.add_subparsers(dest="mission_cmd", required=True)

    def add_db(sp):
        sp.add_argument("--db", default=None, help="mission ledger path (default $HORUS_MISSION_DB or ~/.horus/missions.db)")

    k = sub.add_parser("keygen", help="Generate operator Ed25519 keypair (chmod 600)")
    k.add_argument("--key", default=None)
    add_db(k)
    k.set_defaults(func=_cmd_keygen)

    c = sub.add_parser("create", help="Create a DRAFT mission manifest")
    c.add_argument("--objective", required=True)
    c.add_argument("--operator", default="horus:operator:devin")
    c.add_argument("--repos", nargs="+", default=["quantum-osiris/horus"])
    c.add_argument("--branches", nargs="+", default=["main", "feat/*"])
    c.add_argument("--actions", nargs="+",
                   default=["read", "edit", "test", "commit", "push", "pr_open", "pr_merge"])
    c.add_argument("--devices", nargs="*", default=["node-beta"])
    c.add_argument("--max-spend", type=float, default=0.0)
    c.add_argument("--max-runtime", type=int, default=14400)
    add_db(c)
    c.set_defaults(func=_cmd_create)

    a = sub.add_parser("authorize", help="Sign + activate a mission manifest (Ed25519)")
    a.add_argument("manifest")
    a.add_argument("--key", default=None)
    add_db(a)
    a.set_defaults(func=_cmd_authorize)

    s = sub.add_parser("status", help="Show mission state + ledger tip")
    s.add_argument("mission_id")
    add_db(s)
    s.set_defaults(func=_cmd_status)

    x = sub.add_parser("cancel", help="Cancel a mission (stops forward execution)")
    x.add_argument("mission_id")
    add_db(x)
    x.set_defaults(func=_cmd_cancel)

    v = sub.add_parser("verify", help="Verify ledger hash chain integrity")
    add_db(v)
    v.set_defaults(func=_cmd_verify)

    h = sub.add_parser("history", help="List ledger events")
    add_db(h)
    h.set_defaults(func=_cmd_history)
