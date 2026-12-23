# SPDX-License-Identifier: Apache-2.0
"""Validate a planner's proposed split without starting workers or granting access.

Caller supplies trusted identifiers, per-role eligible engines and exact paths.
The result is a proposal. EQD must still authorize and isolate every dispatch.
Paths here are lexical. Recheck actual filesystem identities at snapshot and apply.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re
from typing import Collection

from horus.engine.bridge_receipts import jcs_dumps
from horus.engines.registry import list_engines
from horus.quality.acceptance import TEST_SETUP_FILES
from horus.security import is_forbidden_secret_name

_ID = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}")
_NODE_KEYS = {"id", "objective", "engine", "after", "files", "checks"}


@dataclass(frozen=True)
class Part:
    id: str
    objective: str
    engine: str
    after: tuple[str, ...]
    files: tuple[str, ...]
    checks: tuple[str, ...]


@dataclass(frozen=True)
class TeamPlan:
    parent_id: str
    baseline: str
    planner: str
    parts: tuple[Part, ...]
    layers: tuple[tuple[str, ...], ...]
    reviewer: str

    @property
    def digest(self) -> str:
        return sha256(jcs_dumps(asdict(self))).hexdigest()


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate JSON key")
        obj[key] = value
    return obj


def _strings(values, *, identifiers=False, empty=False):
    if not isinstance(values, list) or len(values) > 64 or (not values and not empty):
        raise ValueError("invalid list size")
    if any(not isinstance(s, str) or not s or (identifiers and not _ID.fullmatch(s))
           for s in values):
        raise ValueError("invalid string or identifier")
    if len(set(values)) != len(values):
        raise ValueError("duplicate value")
    return tuple(sorted(values))


def _path_ok(path: str) -> bool:
    parts = path.split("/")
    return (len(path) <= 512 and path.isprintable() and path.isascii()
            and "\\" not in path and ":" not in path
            and all(p.casefold() not in ("", ".", "..", ".git", ".horus") and p == p.strip()
                    and not is_forbidden_secret_name(p) for p in parts)
            and parts[-1].casefold() not in TEST_SETUP_FILES)


def compile_plan(
    proposal: bytes, *, parent_id: str, baseline: str, planner: str,
    reviewer: str, eligible_writers: Collection[str],
    exact_writes: Collection[str], required_checks: Collection[str],
    protected: Collection[str], max_parts: int = 12,
) -> TeamPlan:
    """Validate a bounded JSON plan. Only trusted host code supplies keyword arguments.

    Each implementation part owns a disjoint set of files for the entire plan.
    The reviewer is distinct from all implementers. An additional independent
    verifier must grade the integrated candidate. Check IDs are never commands.
    """
    if not isinstance(proposal, bytes) or not 0 < len(proposal) <= 65536:
        raise ValueError("expected 1 to 65536 UTF-8 bytes")
    if not _ID.fullmatch(parent_id) or not re.fullmatch(r"[0-9a-f]{64}", baseline):
        raise ValueError("invalid parent or baseline")
    available_names = set(list_engines())
    if planner not in available_names or reviewer not in available_names:
        raise ValueError("unknown planner or reviewer")
    if any(isinstance(field, (str, bytes)) for field in
           (eligible_writers, exact_writes, required_checks, protected)):
        raise ValueError("expected collections")
    writers = set(eligible_writers) & available_names
    permitted = set(exact_writes)
    denied = {p.rstrip("/").casefold() for p in protected}
    checks = set(required_checks)
    if not checks or type(max_parts) is not int or not 1 <= max_parts <= 64:
        raise ValueError("missing checks or invalid part budget")
    try:
        obj = json.loads(proposal.decode("utf-8"), object_pairs_hook=_unique_object)
        # Reject invalid Unicode, non-finite numbers and unsupported scalar types.
        jcs_dumps(obj)
    except (ValueError, RecursionError, TypeError, OverflowError) as exc:
        raise ValueError("malformed plan") from exc
    if not isinstance(obj, dict) or set(obj) != {"parent_id", "baseline", "parts"}:
        raise ValueError("unexpected plan fields")
    if obj["parent_id"] != parent_id or obj["baseline"] != baseline:
        raise ValueError("stale proposal or wrong parent")
    if not isinstance(obj["parts"], list) or not 1 <= len(obj["parts"]) <= max_parts:
        raise ValueError("invalid number of parts")
    parts: dict[str, Part] = {}
    owned: set[str] = set()
    covered: set[str] = set()
    for row in obj["parts"]:
        if not isinstance(row, dict) or set(row) != _NODE_KEYS:
            raise ValueError("unexpected work item fields")
        uid, objective, engine = row["id"], row["objective"], row["engine"]
        if not isinstance(uid, str) or not _ID.fullmatch(uid) or uid in parts or uid == parent_id:
            raise ValueError("invalid or duplicate item id")
        if (not isinstance(objective, str) or not objective.strip()
                or len(objective) > 2000 or not objective.isprintable()):
            raise ValueError("expected a bounded single-line objective")
        if not isinstance(engine, str) or engine not in writers or engine == reviewer:
            raise ValueError("ineligible worker or self-review")
        files = _strings(row["files"])
        if any(not _path_ok(p) or p not in permitted for p in files):
            raise ValueError("invalid or unauthorized write path")
        for path in files:
            key = path.casefold()
            if any(key == p or key.startswith(p + "/") or p.startswith(key + "/")
                   for p in denied | owned):
                raise ValueError("protected or overlapping path")
            owned.add(key)
        required = _strings(row["checks"], identifiers=True)
        if not set(required) <= checks:
            raise ValueError("unrecognized check")
        covered.update(required)
        after = _strings(row["after"], identifiers=True, empty=True)
        parts[uid] = Part(uid, objective, engine, after, files, required)
    if covered != checks:
        raise ValueError("missing required check coverage")
    done: set[str] = set()
    layers = []
    while len(done) < len(parts):
        layer = tuple(sorted(k for k, part in parts.items()
                             if k not in done and set(part.after) <= done))
        if not layer:
            raise ValueError("cycle or missing dependency")
        done.update(layer)
        layers.append(layer)
    return TeamPlan(parent_id, baseline, planner, tuple(parts[k] for k in sorted(parts)),
                    tuple(layers), reviewer)
