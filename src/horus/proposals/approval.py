# SPDX-License-Identifier: Apache-2.0
"""Approve once: one deliberate dedicated-key press on the displayed revision, consumed atomically.

The grant binds to the canonical (RFC 8785) proposal digest, revision, action scope, node, workspace and
workspace baseline. It is revalidated immediately before each action. It can never be issued from pasted
text, a slash command, model output, Enter, a stale screen, a changed proposal, or a second press.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from horus.db import utc_now_iso
from horus.proposals.store import ProposalStore, blockers, proposal_digest
from horus.quality.acceptance import jcs_sha256
from horus.tui.components.approval import AuthorizationBroker, AuthorizationError

GRACE_S = 0.8
TTL_S = 180.0
TRUSTED_GESTURES = {"terminal_key_f6", "fold_touch_f6"}
# The only action kind this workflow itself carries out. Everything else is handed to the gate that owns it.
EXECUTABLE_KINDS = {"sandbox_marker"}


def this_node() -> str:
    return "alpha" if "com.termux" in os.environ.get("PREFIX", "") else "beta"


def workspace_baseline(ws: str) -> str:
    p = Path(ws)
    if not p.is_dir():
        return "missing"
    try:
        head = subprocess.run(
            ["git", "-C", ws, "rev-parse", "HEAD"], check=False, capture_output=True, text=True, timeout=10
        )
        if head.returncode == 0:
            st = subprocess.run(
                ["git", "-C", ws, "status", "--porcelain=v1", "-uall"],
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            return "git:" + hashlib.sha256((head.stdout + st.stdout).encode()).hexdigest()
    except (OSError, subprocess.SubprocessError):
        pass
    rows = []
    for f in sorted(p.rglob("*"))[:5000]:
        try:
            st = f.stat()
            rows.append(f"{f.relative_to(p)}:{st.st_size}:{int(st.st_mtime_ns)}")
        except OSError:
            continue
    return "tree:" + hashlib.sha256("\n".join(rows).encode()).hexdigest()


def action_scope(p: dict[str, Any]) -> str:
    return jcs_sha256([{k: a.get(k) for k in ("kind", "text", "path")} for a in p.get("actions") or []])


@dataclass
class Challenge:
    nonce: str
    pid: str
    revision: int
    digest: str
    scope: str
    node: str
    workspace: str
    baseline: str
    shown_m: float
    expires_m: float


class ApprovalGate:
    def __init__(self, store: ProposalStore, broker: AuthorizationBroker | None = None, *, node: str | None = None,
                 grace_s: float = GRACE_S, ttl_s: float = TTL_S) -> None:
        self.store = store
        self.broker = broker or AuthorizationBroker(grace_period_s=grace_s)
        self.node = node or this_node()
        self.grace_s = grace_s
        self.ttl_s = ttl_s
        self.current: Challenge | None = None
        self.counts = {"attempts": 0, "rejected": 0, "grants": 0, "actions_executed": 0, "actions_handed_off": 0}

    def present(self, p: dict[str, Any]) -> Challenge | None:
        """Called right after the review screen for this exact revision is rendered."""
        self.current = None
        if blockers(p) or self.store.state(p["id"]) != "open":
            return None
        self.current = Challenge(
            nonce=secrets.token_hex(16), pid=p["id"], revision=int(p["revision"]), digest=p["digest"],
            scope=action_scope(p), node=str(p.get("target_node")), workspace=str(p.get("workspace")),
            baseline=workspace_baseline(str(p.get("workspace"))), shown_m=time.monotonic(),
            expires_m=time.monotonic() + self.ttl_s,
        )
        return self.current

    def withdraw(self) -> None:
        self.current = None

    def _audit(self, pid: str, rec: dict[str, Any]) -> None:
        d = self.store.root / pid
        with open(d / "approvals.jsonl", "a", encoding="utf-8") as fh:
            fh.write(json.dumps({"at": utc_now_iso(), **rec}, sort_keys=True) + "\n")

    def _reject(self, pid: str, reason: str) -> dict[str, Any]:
        self.counts["rejected"] += 1
        if pid:
            self._audit(pid, {"event": "rejected", "reason": reason})
        return {"ok": False, "reason": reason, "executed": 0}

    def approve(self, *, gesture: str, nonce: str | None = None) -> dict[str, Any]:
        self.counts["attempts"] += 1
        ch = self.current
        if gesture not in TRUSTED_GESTURES:
            return self._reject(ch.pid if ch else "", f"untrusted approval source {gesture!r}")
        if ch is None:
            return self._reject("", "no approvable revision is on screen")
        if nonce is not None and nonce != ch.nonce:
            return self._reject(ch.pid, "approval does not match the displayed review (stale or replayed)")
        now = time.monotonic()
        if now - ch.shown_m < self.grace_s:
            return self._reject(ch.pid, f"pressed within {self.grace_s:.1f}s of the screen appearing; press again deliberately")
        if now > ch.expires_m:
            self.current = None
            return self._reject(ch.pid, "the review expired; reopen it with /proposal")
        try:
            p = self.store.load(ch.pid)
        except (OSError, ValueError):
            return self._reject(ch.pid, "proposal can no longer be read")
        if int(p["revision"]) != ch.revision or p["digest"] != ch.digest or proposal_digest(
                {**p, "history": p["history"][:-1]}) != ch.digest:
            self.current = None
            return self._reject(ch.pid, "the proposal changed after review; review the new revision")
        if action_scope(p) != ch.scope:
            self.current = None
            return self._reject(ch.pid, "the action scope changed after review")
        if ch.node != self.node:
            return self._reject(ch.pid, f"this revision targets Node {ch.node.title()}, this is Node {self.node.title()}")
        if blockers(p):
            return self._reject(ch.pid, "approval blocked: " + "; ".join(blockers(p)))
        if workspace_baseline(ch.workspace) != ch.baseline:
            self.current = None
            return self._reject(ch.pid, "the workspace changed since review; review again")
        # Atomic single use across retries, restarts and other consoles sharing this store.
        try:
            fd = os.open(self.store.root / ch.pid / f"grant-rev{ch.revision}", os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            self.current = None
            return self._reject(ch.pid, "this revision was already approved once (replay refused)")
        self.current = None
        req = self.broker.request_authorization(
            requested_action=f"proposal:{ch.pid}@rev{ch.revision}", originating_worker="proposal_review",
            target_resources=[ch.digest, ch.workspace], execution_node=f"node_{ch.node}",
            authorization_scope="proposal_approve_once", expected_side_effects=f"{len(p['actions'])} reviewed action(s)",
            risk_classification="HIGH", ttl_s=60.0,
        )
        try:
            self.broker.decide(req.authorization_id, decision="approve_once", actor_source="operator_interactive")
        except AuthorizationError as exc:
            os.close(fd)
            return self._reject(ch.pid, str(exc))
        grant = {"nonce": ch.nonce, "authorization_id": req.authorization_id, "digest": ch.digest,
                 "revision": ch.revision, "scope": ch.scope, "node": ch.node, "workspace": ch.workspace,
                 "baseline": ch.baseline, "gesture": gesture, "at": utc_now_iso()}
        os.write(fd, json.dumps(grant, sort_keys=True).encode())
        os.close(fd)
        self.counts["grants"] += 1
        self._audit(ch.pid, {"event": "granted", **grant})
        results = self._execute(p, ch)
        req.status = "CONSUMED"
        self.store.mark(ch.pid, "approved")
        receipt = {"grant": grant, "results": results, "executed": sum(r["status"] == "executed" for r in results)}
        receipt["receipt_sha256"] = jcs_sha256(receipt)
        (self.store.root / ch.pid / f"receipt-rev{ch.revision}.json").write_text(json.dumps(receipt, indent=2, sort_keys=True))
        return {"ok": True, **receipt}

    def _execute(self, p: dict[str, Any], ch: Challenge) -> list[dict[str, Any]]:
        out = []
        sandbox = (self.store.root / "sandbox" / ch.pid).resolve()
        expected = ch.baseline  # advances only by this workflow's own executed actions
        for i, a in enumerate(p.get("actions") or []):
            # revalidate immediately before each action
            if workspace_baseline(ch.workspace) != expected or self.store.load(ch.pid)["digest"] != ch.digest:
                out.append({"index": i, "status": "stopped", "reason": "baseline or proposal changed during execution"})
                break
            kind = str(a.get("kind") or "")
            if kind in EXECUTABLE_KINDS:
                target = Path(str(a.get("path") or "")).resolve()
                if sandbox not in target.parents or Path(ch.workspace).resolve() != sandbox:
                    out.append({"index": i, "status": "refused", "reason": "sandbox marker outside its sandbox"})
                    continue
                try:
                    fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                except FileExistsError:
                    out.append({"index": i, "status": "refused", "reason": "marker already exists"})
                    continue
                os.write(fd, f"approved {ch.pid} rev{ch.revision} {ch.digest}\n".encode())
                os.close(fd)
                expected = workspace_baseline(ch.workspace)
                self.counts["actions_executed"] += 1
                out.append({"index": i, "status": "executed", "path": str(target)})
            else:
                self.counts["actions_handed_off"] += 1
                out.append({"index": i, "status": "handed_off", "kind": kind,
                            "reason": "not executed by the proposal workflow; its own gate (edit, shell or mission authorization) still applies"})
        return out
