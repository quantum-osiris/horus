# SPDX-License-Identifier: Apache-2.0
"""Shared mission-boundary client for every mutating effect path (S11).

Doctrine: every mutating operation — from any engine adapter or the
operator CLI — passes through ``authorize_action()``. Two effect paths
existed: ``engine/tools.py::Toolbox`` (enforced) and
``engine/transaction.py::EditTransaction`` (used by the S9/S10 procedure
engine; historically NOT enforced). Both now share this client so there is
exactly one boundary implementation and one idempotency-key derivation.

Environment contract (unchanged): when ``HORUS_MISSION_ID`` and
``HORUS_MISSION_DB`` are both set, mutating effects are enforced and
recorded; otherwise legacy behavior is preserved exactly.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

from horus.engine.bridge_receipts import jcs_dumps
from horus.missions.authorization import MissionStore
from horus.missions.capabilities import ActionRequest, ActionResult, authorize_action


class MissionDenied(Exception):
    """A mutating op was denied by the mission boundary (fail closed)."""

    def __init__(self, result: ActionResult) -> None:
        super().__init__(f"[{result.code}] {result.reason}")
        self.result = result


class MissionBoundary:
    """One authorized session with the single enforcement boundary."""

    def __init__(self, mission_id: str, mission_db: str | Path) -> None:
        self.mission_id = mission_id
        self.mission_db = str(mission_db)
        self._store: MissionStore | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "MissionBoundary | None":
        e = env if env is not None else os.environ
        mission_id = (e.get("HORUS_MISSION_ID") or "").strip() or None
        mission_db = (e.get("HORUS_MISSION_DB") or "").strip() or None
        if not (mission_id and mission_db):
            return None
        return cls(mission_id, mission_db)

    @property
    def store(self) -> MissionStore:
        if self._store is None:
            self._store = MissionStore(self.mission_db)
        return self._store

    def build_request(self, op: str, detail: dict[str, Any]) -> ActionRequest:
        d = detail or {}
        idem = hashlib.sha256(
            jcs_dumps({"mission": self.mission_id, "op": op, "detail": d})
        ).hexdigest()
        repo = d.get("repo") or os.environ.get("HORUS_MISSION_REPO") or None
        branch = d.get("branch") or os.environ.get("HORUS_MISSION_BRANCH") or None
        return ActionRequest(
            mission_id=self.mission_id,
            action_id=str(uuid.uuid4()),
            idempotency_key=idem,
            op=op,
            repo=repo,
            branch=branch,
            device=None if repo else d.get("device", "node-beta"),
            cost_usd=float(d.get("cost_usd", 0.0)),
            detail=d,
        )

    def authorize(self, op: str, detail: dict[str, Any]) -> ActionResult:
        """Authorize a mutating op. Raises nothing; the caller maps denials."""
        return authorize_action(self.store, self.build_request(op, detail))

    def enforce(self, op: str, detail: dict[str, Any]) -> "ActionRequest | ActionResult":
        """Authorize a mutating op and return the handle for the effect path.

        * denial -> raises :class:`MissionDenied` (nothing recorded, ever)
        * replay -> returns the :class:`ActionResult` (replayed=True): the
          caller must skip the effect and record nothing — the original
          run's DONE already covers it.
        * fresh allow -> returns the authorized :class:`ActionRequest`:
          the caller performs the physical effect and then calls
          :meth:`record_authorized` with that exact request, so the DONE
          row's request binding matches byte-for-byte. A refused or failed
          write therefore never receives DONE status.
        """
        req = self.build_request(op, detail)
        res = authorize_action(self.store, req)
        if not res.allowed:
            raise MissionDenied(res)
        if res.replayed:
            return res
        return req

    def record_authorized(self, req: ActionRequest) -> None:
        """Record DONE for an effectuated action, reusing the authorized
        request (identical binding; no second idempotency binding)."""
        self.store.record_action(
            self.mission_id, req.action_id, req.op, req.idempotency_key,
            "DONE", {}, request=req,
        )
