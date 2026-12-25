# SPDX-License-Identifier: Apache-2.0
"""Shared mission-boundary client for every mutating effect path (S11).

Doctrine: every mutating operation — from any engine adapter or the
operator CLI — passes through ``authorize_action()``. Two effect paths
existed: ``engine/tools.py::Toolbox`` (enforced) and
``engine/transaction.py::EditTransaction`` (used by the S9/S10 procedure
engine; historically NOT enforced). Both now share this client so there is
exactly one boundary implementation and one idempotency-key derivation.

Environment contract: when ``HORUS_MISSION_ID`` and
``HORUS_MISSION_DB`` are both set, mutating effects are enforced and
recorded. A partial binding is invalid. Both absent preserves local operation.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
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


# The dispatcher can be given an explicit signed mission without any environment
# variables. Bind its validated target just for the synchronous worker call.
_WORKER: ContextVar[MissionBoundary | None] = ContextVar("horus_worker_mission", default=None)


@contextmanager
def worker_mission(context: dict[str, Any] | None):
    if context is None:
        yield
        return
    bound = MissionBoundary(context["mission_id"], context["store"].path)
    bound._store = context["store"]
    bound._target = (context["repo"], context["branch"])
    token = _WORKER.set(bound)
    try:
        yield
    finally:
        _WORKER.reset(token)


def mission_binding() -> tuple[str | None, str | None]:
    worker = _WORKER.get()
    if worker:
        return worker.mission_id, worker.mission_db
    return tuple((os.environ.get("HORUS_MISSION_" + k) or "").strip() or None for k in ("ID", "DB"))


class MissionBoundary:
    """One authorized session with the single enforcement boundary."""

    def __init__(self, mission_id: str, mission_db: str | Path) -> None:
        self.mission_id = mission_id
        self.mission_db = str(mission_db)
        self._store: MissionStore | None = None
        self._target: tuple[str, str] | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> "MissionBoundary | None":
        e = env if env is not None else os.environ
        mission_id = (e.get("HORUS_MISSION_ID") or "").strip() or None
        mission_db = (e.get("HORUS_MISSION_DB") or "").strip() or None
        worker = _WORKER.get()
        if not mission_id and not mission_db:
            return worker
        if not mission_id or not mission_db:
            raise MissionDenied(ActionResult(
                False, "A signed mission requires both HORUS_MISSION_ID and HORUS_MISSION_DB.",
                "INCOMPLETE_MISSION",
            ))
        if worker:
            if worker.mission_id != mission_id or Path(worker.mission_db).resolve() != Path(mission_db).resolve():
                raise MissionDenied(ActionResult(False, "Conflicting mission bindings", "MISSION_MISMATCH"))
            return worker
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
        if self._target is not None:
            if (repo and repo != self._target[0]) or (branch and branch != self._target[1]):
                raise MissionDenied(ActionResult(False, "Conflicting mission target", "MISSION_MISMATCH"))
            repo, branch = self._target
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
        # A prior attempt may have been bound but never dispatched, e.g. if
        # isolation was unavailable. authorize_action has checked the full
        # request against the live grant and any existing binding. Reuse that
        # action_id so recording cannot conflict after a successful retry.
        import json
        from dataclasses import replace

        registered = self.store.action_request_by_idempotency(req.idempotency_key)
        if registered is None:
            raise MissionDenied(ActionResult(False, "missing action binding", "IDEMPOTENCY_CONFLICT"))
        action_id = json.loads(registered["request_json"])["action_id"]
        return replace(req, action_id=action_id)

    def close(self) -> None:
        """Release a local connection. The dispatcher owns a worker's store."""
        if self._store is not None and self is not _WORKER.get():
            self._store.close()
            self._store = None

    def record_authorized(self, req: ActionRequest) -> None:
        """Record DONE for an effectuated action, reusing the authorized
        request (identical binding; no second idempotency binding)."""
        self.store.record_action(
            self.mission_id, req.action_id, req.op, req.idempotency_key,
            "DONE", {}, request=req,
        )
