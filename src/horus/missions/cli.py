# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""`horus mission ...` CLI: create, sign, authorize, run, cancel, verify missions.

The authorization review is one human-readable manifest; after `authorize`
the mission covers every scoped action with no further prompts.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from horus.config import ensure_horus_home, get_horus_home
from horus.missions.authorization import (
    AuthorizationError,
    MissionStore,
    activate_mission,
    cancel_mission,
    load_operator_key,
    recover_active,
    revoke_mission,
    sign_manifest,
)
from horus.missions.lifecycle import MissionState
from horus.missions.manifest import (
    DENIABLE_CAPABILITIES,
    REPO_ACTIONS,
    ManifestError,
    canonical_manifest_digest,
    validate_manifest,
)


def _store() -> MissionStore:
    home = ensure_horus_home()
    return MissionStore(home / "missions.db")


def _evidence_key() -> bytes:
    """Separate evidence-checkpoint key (never the operator mission key)."""
    env = os.environ.get("HORUS_EVIDENCE_KEY")
    if env:
        return env.encode()
    env_file = os.environ.get("HORUS_EVIDENCE_KEY_FILE", "").strip()
    path = Path(env_file).expanduser() if env_file else (get_horus_home() / "evidence.key")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(secrets.token_bytes(32))
        os.chmod(path, 0o600)
    if (path.stat().st_mode & 0o077) != 0:
        raise AuthorizationError(f"evidence key file {path} must be chmod 600")
    return path.read_bytes().strip()


def _print(args: argparse.Namespace, payload: dict[str, Any]) -> None:
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        for k, v in payload.items():
            print(f"{k}: {v}")


def _now_z() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _cmd_create(args: argparse.Namespace) -> int:
    expires = datetime.now(timezone.utc) + timedelta(seconds=args.expires_in)
    manifest = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": args.mission_id or str(uuid.uuid4()),
        "operator_id": args.operator_id,
        "objective": args.objective,
        "deliverables": [
            {"id": f"D{i+1}", "description": d, "verification": "independent",
             "acceptance_criteria": ["independent verification receipt issued"]}
            for i, d in enumerate(args.deliverable or [args.objective])
        ],
        "scope": {
            "repositories": [
                {"repo": r, "branches": args.branches, "actions": args.actions}
                for r in args.repos
            ],
            "devices": [
                {"node": d, "actions": args.device_actions} for d in args.devices
            ],
            "explicitly_denied": args.denied,
        },
        "limits": {
            "max_spend_usd": args.max_spend_usd,
            "max_runtime_s": args.expires_in,
            "max_parallel_jobs": args.max_parallel_jobs,
        },
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": args.rollback_actions},
        "created_at": _now_z(),
        "expires_at": expires.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nonce": secrets.token_hex(16),
    }
    try:
        m = validate_manifest(manifest)
    except ManifestError as exc:
        print(f"ERROR: invalid manifest: {exc}", file=sys.stderr)
        return 2
    store = _store()
    try:
        digest = canonical_manifest_digest(manifest)
        store.insert_pending(manifest, signer=manifest["operator_id"], digest=digest)
        out = get_horus_home() / "missions" / f"{m.mission_id}.manifest.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        _print(args, {"status": "DRAFT", "mission_id": m.mission_id,
                     "digest": digest, "manifest_file": str(out)})
        return 0
    finally:
        store.close()


def _cmd_sign(args: argparse.Namespace) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    key = load_operator_key(args.key_file)
    signed = sign_manifest(manifest, key)
    text = json.dumps(signed, indent=2, sort_keys=True) + "\n"
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        _print(args, {"status": "SIGNED", "out": args.out,
                      "alg": signed["signature"]["alg"]})
    else:
        print(text)
    return 0


def _cmd_authorize(args: argparse.Namespace) -> int:
    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    key = load_operator_key(args.key_file)
    store = _store()
    try:
        digest = activate_mission(store, manifest, key)
        _print(args, {"status": "AUTHORIZED", "mission_id": manifest["mission_id"],
                      "digest": digest,
                      "note": "one authorization covers all scoped actions until expiry/cancel/revoke"})
        return 0
    except (AuthorizationError, ManifestError) as exc:
        print(f"ERROR: authorization denied: {exc}", file=sys.stderr)
        return 2
    finally:
        store.close()


def _with_mission(args: argparse.Namespace, fn) -> int:
    store = _store()
    try:
        return fn(store)
    finally:
        store.close()


def _cmd_start(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        store.set_state(args.mission_id, MissionState.EXECUTING)
        _print(args, {"status": "EXECUTING", "mission_id": args.mission_id})
        return 0
    return _with_mission(args, go)


def _cmd_resume(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        active = {m["mission_id"] for m in recover_active(store)}
        if args.mission_id not in active:
            print(f"ERROR: mission {args.mission_id} is not recoverable (not active/unexpired)", file=sys.stderr)
            return 2
        row = store.get(args.mission_id)
        cur = MissionState(row["status"])
        target = MissionState.EXECUTING if cur in (MissionState.BLOCKED, MissionState.RECOVERY_REQUIRED) else cur
        if target != cur:
            store.set_state(args.mission_id, target)
        _print(args, {"status": store.get(args.mission_id)["status"], "mission_id": args.mission_id,
                      "recovered_from": "durable store (restart-safe)"})
        return 0
    return _with_mission(args, go)


def _cmd_cancel(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        cancel_mission(store, args.mission_id)
        _print(args, {"status": "CANCELLED", "mission_id": args.mission_id,
                      "note": "forward execution blocked; rollback_policy.allowed_actions remain authorized"})
        return 0
    return _with_mission(args, go)


def _cmd_revoke(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        revoke_mission(store, args.mission_id)
        _print(args, {"status": "REVOKED", "mission_id": args.mission_id})
        return 0
    return _with_mission(args, go)


def _cmd_status(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        row = store.get(args.mission_id)
        if row is None:
            print(f"ERROR: unknown mission {args.mission_id}", file=sys.stderr)
            return 2
        chain = store.verify_ledger_chain()
        _print(args, {"mission_id": row["mission_id"], "status": row["status"],
                      "activated_at": row["activated_at"], "expires_at": row["expires_at"],
                      "revoked": bool(row["revoked"]), "ledger_chain_ok": chain,
                      "tip": store.ledger_tip()})
        return 0 if chain else 3
    return _with_mission(args, go)


def _cmd_verify(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        result = store.verify_ledger_chain_with_checkpoint(
            key=_evidence_key() if args.with_checkpoint else None
        )
        _print(args, result)
        return 0 if result["ok"] else 3
    return _with_mission(args, go)


def _cmd_checkpoint(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        cp = store.add_checkpoint(_evidence_key(), key_id=args.key_id)
        _print(args, {"status": "CHECKPOINT", **cp})
        return 0
    return _with_mission(args, go)


def _cmd_export(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        n = store.export_events_jsonl(args.out)
        _print(args, {"status": "EXPORTED", "lines": n, "out": args.out})
        return 0
    return _with_mission(args, go)


def _cmd_history(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        rows = store.list_missions()
        if getattr(args, "json", False):
            print(json.dumps(rows, indent=2, sort_keys=True))
        else:
            for r in rows:
                print(f"{r['mission_id']}  {r['status']:<24} revoked={int(r['revoked'])} expires={r['expires_at']}")
        return 0
    return _with_mission(args, go)


def _cmd_trust_key(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        store.pin_trusted_signer(args.key_id, args.pub_hex)
        _print(args, {"status": "PINNED", "key_id": args.key_id, "alg": "Ed25519"})
        return 0
    return _with_mission(args, go)


def _cmd_untrust_key(args: argparse.Namespace) -> int:
    def go(store: MissionStore) -> int:
        store.unpin_trusted_signer(args.key_id)
        _print(args, {"status": "UNPINNED", "key_id": args.key_id})
        return 0
    return _with_mission(args, go)


def register_cli(subparsers: Any) -> None:
    p = subparsers.add_parser("mission", help="Native HORUS mission authorization lifecycle")
    sub = p.add_subparsers(dest="mission_cmd", required=True)

    def base(sp: argparse.ArgumentParser) -> None:
        sp.add_argument("--json", action="store_true", help="Emit JSON")

    c = sub.add_parser("create", help="Create a DRAFT mission manifest")
    c.add_argument("--objective", required=True)
    c.add_argument("--mission-id", default=None)
    c.add_argument("--operator-id", default="horus:operator:devin")
    c.add_argument("--repo", dest="repos", action="append", default=[],
                   help="org/name (repeatable)")
    c.add_argument("--branch", dest="branches", action="append", default=["main"])
    c.add_argument("--action", dest="actions", action="append", default=[],
                   choices=sorted(REPO_ACTIONS), help="repo action (repeatable)")
    c.add_argument("--device", dest="devices", action="append", default=[],
                   help="device node id (repeatable)")
    c.add_argument("--device-action", dest="device_actions", action="append", default=["test"])
    c.add_argument("--deny", dest="denied", action="append", default=[],
                   choices=sorted(DENIABLE_CAPABILITIES))
    c.add_argument("--rollback-action", dest="rollback_actions", action="append", default=[])
    c.add_argument("--deliverable", action="append", default=None)
    c.add_argument("--expires-in", type=int, default=14400, help="seconds until expiry")
    c.add_argument("--max-spend-usd", type=float, default=0.0)
    c.add_argument("--max-parallel-jobs", type=int, default=1)
    base(c)
    c.set_defaults(func=_cmd_create)

    s = sub.add_parser("sign", help="Sign a manifest with the operator key (workstation path)")
    s.add_argument("--manifest", required=True)
    s.add_argument("--out", default=None)
    s.add_argument("--key-file", default=None)
    base(s)
    s.set_defaults(func=_cmd_sign)

    a = sub.add_parser("authorize", help="Activate a signed manifest (nonce consumed once)")
    a.add_argument("--manifest", required=True)
    a.add_argument("--key-file", default=None)
    base(a)
    a.set_defaults(func=_cmd_authorize)

    for name, fn, mid_help in (
        ("start", _cmd_start, "begin EXECUTING"),
        ("resume", _cmd_resume, "recover from durable store after restart"),
        ("cancel", _cmd_cancel, "stop forward execution; recovery ops stay authorized"),
        ("revoke", _cmd_revoke, "hard revoke"),
        ("status", _cmd_status, "mission state + ledger chain"),
    ):
        sp = sub.add_parser(name, help=mid_help)
        sp.add_argument("--mission-id", required=True)
        base(sp)
        sp.set_defaults(func=fn)

    v = sub.add_parser("verify", help="Verify event chain (+ checkpoint truncation detection)")
    v.add_argument("--with-checkpoint", action="store_true")
    base(v)
    v.set_defaults(func=_cmd_verify)

    cp = sub.add_parser("checkpoint", help="Append a signed evidence checkpoint")
    cp.add_argument("--key-id", default="horus:evidence:checkpoint")
    base(cp)
    cp.set_defaults(func=_cmd_checkpoint)

    e = sub.add_parser("export", help="Export event chain to JSONL")
    e.add_argument("--out", required=True)
    base(e)
    e.set_defaults(func=_cmd_export)

    h = sub.add_parser("history", help="List missions")
    base(h)
    h.set_defaults(func=_cmd_history)

    tk = sub.add_parser("trust-key", help="Pin an operator Ed25519 public key as a trust anchor")
    tk.add_argument("--key-id", required=True)
    tk.add_argument("--pub-hex", required=True, help="64-char hex Ed25519 public key")
    base(tk)
    tk.set_defaults(func=_cmd_trust_key)

    ut = sub.add_parser("untrust-key", help="Revoke a pinned signer key")
    ut.add_argument("--key-id", required=True)
    base(ut)
    ut.set_defaults(func=_cmd_untrust_key)
