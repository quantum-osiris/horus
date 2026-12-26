# Copyright 2025 Mistral AI
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Turn-level & hunk-level dependency-closed file checkpointing and undo recovery.

Directly adapted from ``mistralai/mistral-vibe`` ``v2.25.5`` (commit
``c069ffa1e12f``, ``Apache-2.0``):
- ``vibe/core/checkpoints/models.py``
- ``vibe/core/checkpoints/_events.py``
- ``vibe/core/checkpoints/fs.py``
- ``vibe/core/checkpoints/file_store.py``
- ``vibe/core/checkpoints/history.py``
- ``vibe/core/checkpoints/checkpointer.py``

Modifications for HORUS: consolidated into one stdlib-only module wired to
``horus.assimilated.vibe_io`` (preserving original CRLF/UTF-8-sig encodings during
reconstruction and using atomic replacement on disk writes), plus
``VibeWorkspaceCheckpointer`` to replace greenfield git-shellout checkpoints in
``horus.engine.repl`` on both git and non-git repositories.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from difflib import SequenceMatcher, unified_diff
from enum import StrEnum, auto
import os
from pathlib import Path
from typing import Any, Literal, Protocol, Sequence

from horus.workspace_scan import ScanError, WorkspaceScan
from horus.assimilated.vibe_io import atomic_replace_bytes, decode_safe, encode_safe
from horus.security import is_forbidden_secret_name

_SKIP_SCAN_DIRS = frozenset({
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    ".venvs",
    "__pycache__",
    ".pytest_cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".horus",
    ".cache",
    ".local",
    ".npm",
    ".cargo",
    ".rustup",
    ".gradle",
    ".android",
    ".jdks",
    "node_modules",
    "build",
    "dist",
    "target",
    ".next",
    "coverage",
    "_osiris_attic",
})


class FileStateError(Exception):
    """Base error for checkpoint operations."""


class TurnStateError(FileStateError):
    """Raised on turn-lifecycle misuse (recording or deciding out of turn order)."""


class OpaqueReason(StrEnum):
    MISSING = auto()
    BINARY_OR_UNDECODABLE = auto()


@dataclass(frozen=True, slots=True)
class FileState:
    data: bytes | None

    @property
    def exists(self) -> bool:
        return self.data is not None

    @property
    def is_binary(self) -> bool:
        return self.data is not None and b"\x00" in self.data

    @classmethod
    def absent(cls) -> FileState:
        return cls(data=None)

    @classmethod
    def from_text(cls, text: str) -> FileState:
        return cls(data=text.encode("utf-8"))


@dataclass(frozen=True, slots=True)
class Region:
    baseline_start: int
    baseline_lines: tuple[str, ...]
    current_start: int
    current_lines: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class OpaqueChange:
    reason: OpaqueReason
    baseline: FileState
    current: FileState


@dataclass(frozen=True, slots=True)
class AgentTurn:
    turn_id: int


@dataclass(frozen=True, slots=True)
class ManualEdit:
    index: int


Owner = AgentTurn | ManualEdit


class Decision(StrEnum):
    PENDING = auto()
    KEEP = auto()
    REVERT = auto()


@dataclass(frozen=True, slots=True)
class RegionId:
    version_index: int
    ordinal: int


@dataclass(frozen=True, slots=True)
class TurnRegion:
    region_id: RegionId
    owner: Owner
    change: Region | OpaqueChange
    decision: Decision
    depends_on: tuple[RegionId, ...]


HunkSide = Literal["additions", "deletions"]


@dataclass(frozen=True, slots=True)
class HunkAnchor:
    side: HunkSide
    line: int
    regions: tuple[RegionId, ...]


@dataclass(slots=True)
class _TurnMark:
    seq: int
    turn_id: int
    pre: dict[str, FileState] = field(default_factory=dict)


@dataclass(slots=True)
class _Edit:
    seq: int
    owner: Owner
    path: str
    before: FileState
    after: FileState
    deps: dict[int, tuple[RegionId, ...]]


@dataclass(slots=True)
class _Decide:
    seq: int
    path: str
    hunk: RegionId
    keep: bool


_Event = _TurnMark | _Edit | _Decide


def _rid_key(rid: RegionId) -> tuple[int, int]:
    return (rid.version_index, rid.ordinal)


class Filesystem(Protocol):
    def read_bytes(self, path: str) -> bytes | None: ...
    def write_bytes(self, path: str, data: bytes) -> None: ...
    def remove(self, path: str) -> None: ...
    def exists(self, path: str) -> bool: ...


class DiskFilesystem:
    def read_bytes(self, path: str) -> bytes | None:
        try:
            return Path(path).read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            return None

    def write_bytes(self, path: str, data: bytes) -> None:
        atomic_replace_bytes(Path(path), data)

    def remove(self, path: str) -> None:
        os.remove(path)

    def exists(self, path: str) -> bool:
        return Path(path).exists()


class FileStore:
    """Reads and restores checkpoint file states on disk through a Filesystem port."""

    def __init__(self, fs: Filesystem | None = None) -> None:
        self._fs = fs or DiskFilesystem()

    def read(self, path: str) -> FileState:
        return FileState(self._fs.read_bytes(path))

    def apply(self, plan: dict[str, FileState]) -> tuple[list[str], list[str]]:
        errors: list[str] = []
        restored_paths: list[str] = []
        for path, state in plan.items():
            if state.data is None:
                if not self._fs.exists(path):
                    continue
                try:
                    self._fs.remove(path)
                    restored_paths.append(path)
                except Exception:
                    errors.append(f"Failed to delete file: {path}")
                continue
            if self.read(path) == state:
                continue
            try:
                self._fs.write_bytes(path, state.data)
                restored_paths.append(path)
            except Exception:
                errors.append(f"Failed to restore file: {path}")
        return errors, restored_paths


def _decode_lines(state: FileState) -> list[str] | None:
    if state.data is None:
        return []
    if state.is_binary:
        return None
    return decode_safe(state.data).text.splitlines(keepends=True)


def _lines(state: FileState) -> list[str]:
    return _decode_lines(state) or []


def _reencode(text: str, ref: FileState) -> FileState:
    if ref.data is None:
        return FileState.from_text(text)
    decoded = decode_safe(ref.data)
    return FileState(encode_safe(text, encoding=decoded.encoding, newline=decoded.newline))


def _regions(base_lines: list[str], cur_lines: list[str]) -> Iterator[Region]:
    matcher = SequenceMatcher(a=base_lines, b=cur_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            continue
        yield Region(
            baseline_start=i1,
            baseline_lines=tuple(base_lines[i1:i2]),
            current_start=j1,
            current_lines=tuple(cur_lines[j1:j2]),
        )


def _base_to_result(base: list[str], result: list[str]) -> list[int]:
    mapping = [0] * (len(base) + 1)
    for tag, i1, i2, j1, j2 in SequenceMatcher(a=base, b=result, autojunk=False).get_opcodes():
        if tag == "equal":
            for offset in range(i2 - i1 + 1):
                mapping[i1 + offset] = j1 + offset
        else:
            mapping[i1] = j1
            mapping[i2] = j2
    return mapping


def _splice(result: list[str], base: list[str], hunks: list[Region]) -> None:
    mapping = _base_to_result(base, result)
    edits = sorted(
        (mapping[h.baseline_start], mapping[h.baseline_start + len(h.baseline_lines)], h.current_lines)
        for h in hunks
    )
    for start, end, lines in reversed(edits):
        result[start:end] = lines


def _splice_with_prov(
    result: list[str],
    prov: list[RegionId | None],
    base: list[str],
    hunks: list[tuple[RegionId, Region]],
) -> None:
    mapping = _base_to_result(base, result)
    items = sorted(
        (mapping[h.baseline_start], mapping[h.baseline_start + len(h.baseline_lines)], h.current_lines, rid)
        for rid, h in hunks
    )
    for start, end, lines, rid in reversed(items):
        result[start:end] = list(lines)
        prov[start:end] = [rid] * len(lines)


def _opaque_reason(before: FileState, after: FileState) -> OpaqueReason:
    if before.data is None or after.data is None:
        return OpaqueReason.MISSING
    return OpaqueReason.BINARY_OR_UNDECODABLE


def _is_opaque(edit: _Edit) -> bool:
    lb = _decode_lines(edit.before)
    la = _decode_lines(edit.after)
    if lb is None or la is None or edit.after.data is None:
        return True
    return edit.before.exists != edit.after.exists and lb == la


def _compute_changes(edit: _Edit) -> list[tuple[int, Region | OpaqueChange]]:
    if _is_opaque(edit):
        return [(0, OpaqueChange(_opaque_reason(edit.before, edit.after), edit.before, edit.after))]
    return list(enumerate(_regions(_lines(edit.before), _lines(edit.after))))


def _reference_state(edits: list[_Edit]) -> FileState:
    for edit in edits:
        if edit.before.data is not None:
            return edit.before
    for edit in edits:
        if edit.after.data is not None:
            return edit.after
    return FileState.absent()


class History:
    """Read model projecting turn logs, manual edits, and restore plans."""

    __slots__ = ("_changes_cache", "_edits_cache", "_effective_cache", "_events")

    def __init__(self, events: list[_Event]) -> None:
        self._events = list(events)
        self._edits_cache: dict[str, list[_Edit]] = {}
        self._changes_cache: dict[int, list[tuple[int, Region | OpaqueChange]]] = {}
        self._effective_cache: dict[str, dict[RegionId, Decision]] = {}

    def _changes_of(self, edit: _Edit) -> list[tuple[int, Region | OpaqueChange]]:
        cached = self._changes_cache.get(edit.seq)
        if cached is None:
            cached = _compute_changes(edit)
            self._changes_cache[edit.seq] = cached
        return cached

    def has_edits(self, path: str) -> bool:
        return bool(self._edits_for(path))

    def project(self, path: str, *, only_kept: bool) -> FileState:
        return self._reconstruct(path, self._applied(path, only_kept=only_kept))

    def content(self, path: str) -> FileState:
        return self.project(path, only_kept=False)

    def hunk_order(self, path: str) -> list[tuple[RegionId, tuple[RegionId, ...]]]:
        out: list[tuple[RegionId, tuple[RegionId, ...]]] = []
        for edit in self._edits_for(path):
            for ordinal, _c in self._changes_of(edit):
                out.append((RegionId(edit.seq, ordinal), edit.deps.get(ordinal, ())))
        return out

    def effective(self, path: str) -> dict[RegionId, Decision]:
        cached = self._effective_cache.get(path)
        if cached is not None:
            return cached
        explicit = self._explicit_decisions(path)
        order = self.hunk_order(path)
        reverted: set[RegionId] = set()
        for rid, deps in order:
            if explicit.get(rid) is Decision.REVERT or any(d in reverted for d in deps):
                reverted.add(rid)
        eff: dict[RegionId, Decision] = {}
        for rid, _deps in order:
            if rid in reverted:
                eff[rid] = Decision.REVERT
            elif explicit.get(rid) is Decision.KEEP:
                eff[rid] = Decision.KEEP
            else:
                eff[rid] = Decision.PENDING
        self._effective_cache[path] = eff
        return eff

    def original(self, path: str) -> FileState:
        for e in self._events:
            if isinstance(e, _Edit) and e.path == path:
                return e.before
            if isinstance(e, _TurnMark) and path in e.pre:
                return e.pre[path]
        return FileState.absent()

    def compute_deps(self, path: str, before: FileState, after: FileState) -> dict[int, tuple[RegionId, ...]]:
        lb = _decode_lines(before)
        la = _decode_lines(after)
        applied = self._applied(path, only_kept=False)
        if lb is None or la is None or after.data is None:
            return {0: tuple(sorted(applied, key=_rid_key))}
        if before.exists != after.exists and lb == la:
            return {0: tuple(sorted(applied, key=_rid_key))}
        if self._edits_for(path):
            _proj, prov = self._reconstruct_with_prov(path, applied)
        else:
            prov = [None] * len(lb)
        barriers = self._applied_barriers(path, applied)
        deps: dict[int, tuple[RegionId, ...]] = {}
        for ordinal, region in enumerate(_regions(lb, la)):
            i = region.baseline_start
            j = i + len(region.baseline_lines)
            if j > i:
                ids = {prov[k] for k in range(i, j) if k < len(prov) and prov[k] is not None}
            else:
                anchor = i - 1 if i > 0 else 0
                ids = {prov[anchor]} if 0 <= anchor < len(prov) and prov[anchor] is not None else set()
            ids.update(barriers)
            deps[ordinal] = tuple(sorted((r for r in ids if r is not None), key=_rid_key))
        return deps

    def _applied_barriers(self, path: str, applied: set[RegionId]) -> set[RegionId]:
        return {
            RegionId(edit.seq, 0)
            for edit in self._edits_for(path)
            if _is_opaque(edit) and RegionId(edit.seq, 0) in applied
        }

    def restore_plan(self, index: int) -> dict[str, FileState]:
        kept = History(self._events[:index])
        plan: dict[str, FileState] = {}
        for e in self._events[index:]:
            if isinstance(e, _TurnMark):
                for path, pre in e.pre.items():
                    plan.setdefault(path, pre)
        for e in self._events[index:]:
            if isinstance(e, _Edit) and e.path not in plan:
                plan[e.path] = kept.project(e.path, only_kept=False)
        return plan

    def restore_plan_to_turn(self, turn_id: int) -> dict[str, FileState]:
        if not self.has_turn(turn_id):
            return {}
        index = self.event_index_of_turn(turn_id)
        return {} if index is None else self.restore_plan(index)

    def event_index_of_turn(self, turn_id: int) -> int | None:
        exact: int | None = None
        later: int | None = None
        for i, e in enumerate(self._events):
            if not isinstance(e, _TurnMark):
                continue
            if e.turn_id == turn_id:
                exact = i
            elif e.turn_id > turn_id and later is None:
                later = i
        return exact if exact is not None else later

    @property
    def tracked_paths(self) -> list[str]:
        seen: dict[str, None] = {}
        for e in self._events:
            if isinstance(e, _Edit):
                seen[e.path] = None
            elif isinstance(e, _TurnMark):
                for path in e.pre:
                    seen[path] = None
        return list(seen)

    def has_turn(self, turn_id: int) -> bool:
        return any(mark.turn_id == turn_id for mark in self._marks)

    @property
    def _marks(self) -> list[_TurnMark]:
        return [e for e in self._events if isinstance(e, _TurnMark)]

    def _edits_for(self, path: str) -> list[_Edit]:
        cached = self._edits_cache.get(path)
        if cached is None:
            cached = [e for e in self._events if isinstance(e, _Edit) and e.path == path]
            self._edits_cache[path] = cached
        return cached

    def _explicit_decisions(self, path: str) -> dict[RegionId, Decision]:
        decisions: dict[RegionId, Decision] = {}
        for ev in self._events:
            if isinstance(ev, _Decide) and ev.path == path:
                if decisions.get(ev.hunk) is Decision.REVERT:
                    continue
                decisions[ev.hunk] = Decision.KEEP if ev.keep else Decision.REVERT
        return decisions

    def _applied(self, path: str, *, only_kept: bool) -> set[RegionId]:
        eff = self.effective(path)
        applied: set[RegionId] = set()
        for rid, deps in self.hunk_order(path):
            decision = eff[rid]
            if decision is Decision.REVERT:
                continue
            if only_kept and decision is not Decision.KEEP:
                continue
            if all(dep in applied for dep in deps):
                applied.add(rid)
        return applied

    def _reconstruct(self, path: str, applied: set[RegionId]) -> FileState:
        edits = self._edits_for(path)
        if not edits:
            return self.original(path)
        ref = _reference_state(edits)
        result = edits[0].before
        for edit in edits:
            here = [
                change
                for ordinal, change in self._changes_of(edit)
                if RegionId(edit.seq, ordinal) in applied
            ]
            if not here:
                continue
            if _is_opaque(edit):
                result = edit.after
            else:
                lines = _lines(result)
                _splice(lines, _lines(edit.before), [c for c in here if isinstance(c, Region)])
                result = _reencode("".join(lines), ref)
        return result

    def _reconstruct_with_prov(
        self, path: str, applied: set[RegionId]
    ) -> tuple[list[str], list[RegionId | None]]:
        edits = self._edits_for(path)
        result = _lines(edits[0].before) if edits else []
        prov: list[RegionId | None] = [None] * len(result)
        for edit in edits:
            here = [
                (RegionId(edit.seq, ordinal), change)
                for ordinal, change in self._changes_of(edit)
                if RegionId(edit.seq, ordinal) in applied
            ]
            if not here:
                continue
            if _is_opaque(edit):
                result = _lines(edit.after)
                prov = [RegionId(edit.seq, 0)] * len(result)
            else:
                _splice_with_prov(
                    result,
                    prov,
                    _lines(edit.before),
                    [(rid, c) for rid, c in here if isinstance(c, Region)],
                )
        return result, prov


@dataclass(slots=True)
class _OpenTurn:
    mark: _TurnMark
    post: dict[str, FileState] = field(default_factory=dict)


class Checkpointer:
    """Append-only log of turns, manual edits, and hunk decisions resolved via History."""

    def __init__(self) -> None:
        self._events: list[_Event] = []
        self._seq = 0
        self._manual_index = 0
        self._open: _OpenTurn | None = None

    def _bump(self) -> int:
        self._seq += 1
        return self._seq

    def _next_manual_index(self) -> int:
        self._manual_index += 1
        return self._manual_index

    def begin_turn(self, turn_id: int) -> None:
        if self._open is not None:
            raise TurnStateError("begin_turn called while a turn is still open")
        mark = _TurnMark(seq=self._bump(), turn_id=turn_id)
        self._events.append(mark)
        self._open = _OpenTurn(mark=mark)

    def record_pre_edit(self, path: str, pre: FileState) -> None:
        if self._open is None:
            raise TurnStateError("record_pre_edit requires an open turn")
        if path in self._open.mark.pre:
            return
        history = History(self._events)
        if path in history.tracked_paths:
            projection = history.project(path, only_kept=False)
            if pre != projection:
                self._insert_local_before_mark(self._open.mark, path, projection, pre)
        self._open.mark.pre[path] = pre

    def _insert_local_before_mark(
        self, mark: _TurnMark, path: str, before: FileState, after: FileState
    ) -> None:
        deps = History(self._events).compute_deps(path, before, after)
        edit = _Edit(
            seq=self._bump(),
            owner=ManualEdit(self._next_manual_index()),
            path=path,
            before=before,
            after=after,
            deps=deps,
        )
        self._events.insert(self._events.index(mark), edit)

    def record_post_edit(self, path: str, post: FileState) -> None:
        if self._open is None:
            raise TurnStateError("record_post_edit requires an open turn")
        self._open.post[path] = post

    def seal_turn(self) -> None:
        if self._open is None:
            return
        turn = self._open
        for path, before in turn.mark.pre.items():
            after = turn.post.get(path, before)
            self._append_edit(AgentTurn(turn.mark.turn_id), path, before, after)
        self._open = None

    def _append_edit(self, owner: Owner, path: str, before: FileState, after: FileState) -> None:
        if before == after:
            return
        deps = History(self._events).compute_deps(path, before, after)
        self._events.append(
            _Edit(
                seq=self._bump(),
                owner=owner,
                path=path,
                before=before,
                after=after,
                deps=deps,
            )
        )

    @contextmanager
    def atomic(self) -> Iterator[None]:
        events = list(self._events)
        seq, manual_index, open_turn = self._seq, self._manual_index, self._open
        try:
            yield
        except Exception:
            self._events = events
            self._seq = seq
            self._manual_index = manual_index
            self._open = open_turn
            raise

    def drop_turns_from(self, turn_id: int) -> None:
        index = History(self._events).event_index_of_turn(turn_id)
        if index is not None:
            self._events = self._events[:index]
            self._open = None

    def reconcile(self, path: str, current: FileState) -> None:
        if self._open is not None:
            return
        projection = History(self._events).project(path, only_kept=False)
        if current != projection:
            self._append_edit(ManualEdit(self._next_manual_index()), path, projection, current)

    def view(self, current: dict[str, FileState] | None = None) -> History:
        return History(self._events)


class _OnlyLooking(Exception):
    """Ends `diff_since_last` inside `atomic()`, which then puts the history back."""


class VibeWorkspaceCheckpointer:
    """High-level git-independent workspace checkpoint/undo manager using Vibe's Checkpointer + History."""

    def __init__(self, workspace: Path) -> None:
        self.root = Path(workspace).resolve()
        self.store = FileStore()
        self.checkpointer = Checkpointer()
        self._checkpoints: list[tuple[int, str]] = []
        self._baseline_paths: set[str] | None = None
        self._tracked_paths: set[str] = set()
        self._next_turn = 1

    def _scan_files(self) -> dict[str, FileState]:
        from horus.quality.procedures import not_a_project

        if not_a_project(self.root):
            return {}
        # Complete the bounded read before changing history. A previously tracked
        # path under a link must not be interpreted as a deleted regular file.
        scan = WorkspaceScan(self.root)
        states: dict[str, FileState] = {}
        try:
            for fp in scan.files(skip_dirs=_SKIP_SCAN_DIRS):
                rel = fp.relative_to(self.root)
                if any(is_forbidden_secret_name(part) for part in rel.parts):
                    continue
                states[str(fp)] = FileState(scan.read(fp))
            for missing in self._tracked_paths - states.keys():
                path = Path(missing)
                if path.is_symlink() or path.resolve() != path:
                    raise ScanError("tracked path became a link")
        except (ScanError, OSError, RuntimeError) as exc:
            raise FileStateError(f"incomplete workspace checkpoint: {exc}") from exc
        return states

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Snapshot and restore checkpointer metadata and event history on failure."""
        checkpoints = list(self._checkpoints)
        baseline_paths = None if self._baseline_paths is None else set(self._baseline_paths)
        tracked_paths = set(self._tracked_paths)
        next_turn = self._next_turn
        with self.checkpointer.atomic():
            try:
                yield
            except BaseException:
                self._checkpoints = checkpoints
                self._baseline_paths = baseline_paths
                self._tracked_paths = tracked_paths
                self._next_turn = next_turn
                raise

    @property
    def count(self) -> int:
        return len(self._checkpoints)

    def _reconcile_workspace(self, scan_paths: dict[str, FileState]) -> None:
        all_paths = sorted(self._tracked_paths | set(scan_paths))
        for abs_p in all_paths:
            self.checkpointer.reconcile(abs_p, scan_paths.get(abs_p, FileState.absent()))
            self._tracked_paths.add(abs_p)

    def save_checkpoint(self, label: str = "") -> dict[str, Any]:
        """Record a reversible checkpoint turn using Checkpointer/History."""
        snap_paths = self._scan_files()
        clean_label = label.strip() or f"turn-{self._next_turn}"
        with self.atomic():
            turn_id = self._next_turn
            self._next_turn += 1
            if self._baseline_paths is None:
                self._baseline_paths = set(snap_paths)

            # Reconcile any workspace mutations since the previous checkpoint into History
            # BEFORE opening the new turn marker so History.restore_plan_to_turn(turn_id)
            # projects the exact state at this checkpoint.
            if self._checkpoints:
                self._reconcile_workspace(snap_paths)

            self.checkpointer.begin_turn(turn_id)
            tracked_count = 0
            for abs_p in sorted(self._tracked_paths | set(snap_paths)):
                st = snap_paths.get(abs_p, FileState.absent())
                self.checkpointer.record_pre_edit(abs_p, st)
                self._tracked_paths.add(abs_p)
                if st.exists:
                    tracked_count += 1
            self.checkpointer.seal_turn()
            self._checkpoints.append((turn_id, clean_label))
            return {"turn_id": turn_id, "label": clean_label, "tracked_files": tracked_count}

    def _plan_undo(self, turn_id: int, cur_paths: dict[str, FileState]) -> dict[str, FileState]:
        """What every file held at `turn_id`. Records the current files in the history first."""
        self._reconcile_workspace(cur_paths)
        history = self.checkpointer.view()
        plan = history.restore_plan_to_turn(turn_id)
        for abs_p in cur_paths:
            if abs_p not in plan and abs_p not in history.tracked_paths:
                plan[abs_p] = FileState.absent()
        for abs_p in self._tracked_paths:
            if abs_p not in plan and abs_p in cur_paths:
                plan[abs_p] = history.project(abs_p, only_kept=False)
        return plan

    def diff_since_last(self) -> tuple[list[str], str]:
        """(files, unified diff) of what `undo_last` would take back. Changes nothing."""
        if not self._checkpoints:
            return [], ""
        now = self._scan_files()
        turn_id = self._checkpoints[-1][0]
        plan: dict[str, FileState] = {}
        try:
            with self.atomic():
                plan = self._plan_undo(turn_id, now)
                raise _OnlyLooking
        except _OnlyLooking:
            pass
        files: list[str] = []
        lines: list[str] = []
        for abs_p in sorted(plan):
            old, new = plan[abs_p], now.get(abs_p, FileState.absent())
            if old == new:
                continue
            rel = Path(abs_p).relative_to(self.root).as_posix()
            files.append(rel)
            if old.is_binary or new.is_binary:
                lines.append(f"Binary file {rel} changed")
                continue
            before, after = [(s.data or b"").decode("utf-8", "replace").splitlines() for s in (old, new)]
            lines += unified_diff(
                before, after, f"a/{rel}" if old.exists else "/dev/null", f"b/{rel}" if new.exists else "/dev/null",
                lineterm="",
            )
        return files, "\n".join(lines)

    def undo_last(self) -> dict[str, Any]:
        """Restore the workspace back to the most recent checkpoint via History.restore_plan_to_turn."""
        if not self._checkpoints:
            raise FileStateError("No checkpoints recorded in this session.")
        cur_paths = self._scan_files()
        with self.atomic():
            turn_id, label = self._checkpoints.pop()
            plan = self._plan_undo(turn_id, cur_paths)
            errors, restored_abs = self.store.apply(plan)
            self.checkpointer.drop_turns_from(turn_id)

        restored_rel = sorted(
            Path(p).relative_to(self.root).as_posix()
            for p in restored_abs
            if Path(p).resolve().is_relative_to(self.root)
        )
        return {
            "turn_id": turn_id,
            "label": label,
            "restored": restored_rel,
            "errors": errors,
        }
