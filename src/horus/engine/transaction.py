# Copyright (c) 2025 opencode (MIT; line-ending approach, see below)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""All-or-nothing file edits that leave untouched text byte-identical.

Every HORUS edit route stages its changes here, so they share three guarantees:

- nothing is written until every change in the group has been validated;
- a file that changed on disk since it was read is never overwritten;
- if a write fails, the files already written are restored. If a restore fails too, the originals
  stay in a ``.horus_tx_*.json`` manifest and the error says so.

Line-ending handling follows the approach of ``withRegionEndings`` in opencode's
``packages/core/src/tool/plugin/edit.ts`` (MIT, commit ``99632c6fec34``): lines an edit keeps retain
their own ending, also in files that mix CRLF and LF.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import time

from horus.workspace_scan import ScanError, WorkspaceScan
from horus.missions.enforcement import MissionBoundary, MissionDenied, mission_binding
import uuid
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, NamedTuple

from horus.assimilated.vibe_io import atomic_replace_bytes, decode_safe
from horus.security import SafePathError, SafePathGuard, is_forbidden_secret_name

_RAW_LINE_RE = re.compile(r"[^\r\n]*(?:\r\n|\r|\n)|[^\r\n]+")
_LF_LINE_RE = re.compile(r"[^\n]*\n|[^\n]+")
_MAX_ALIGN_CELLS = 4_000_000


class TransactionError(Exception):
    """The staged edits could not be written. The message says what state the files are in."""


class _Source(NamedTuple):
    data: bytes | None  # None: the file does not exist
    raw: str
    text: str
    encoding: str
    newline: str


def _to_lf(line: str) -> str:
    return line.replace("\r\n", "\n").replace("\r", "\n")


def restore_line_endings(raw_old: str, new_text: str, newline: str) -> str:
    """Give `new_text` (LF) the line endings of `raw_old`, line by line."""
    if "\r" not in raw_old:
        return new_text
    old_raw = _RAW_LINE_RE.findall(raw_old)
    old = [_to_lf(line) for line in old_raw]
    new = _LF_LINE_RE.findall(new_text)

    head = 0
    while head < min(len(old), len(new)) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < min(len(old), len(new)) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1

    def with_ending(line: str, like: str | None) -> str:
        if not line.endswith("\n"):
            return line
        ending = newline
        if like is not None and _to_lf(like).endswith("\n"):
            ending = like[len(like.rstrip("\r\n")):] if like.strip("\r\n") else like
        return line[:-1] + ending

    old_mid, new_mid = old[head:len(old) - tail], new[head:len(new) - tail]
    raw_mid = old_raw[head:len(old) - tail]
    middle: list[str] = []
    if len(old_mid) * len(new_mid) > _MAX_ALIGN_CELLS:
        middle = [with_ending(line, None) for line in new_mid]
    else:
        for tag, i1, i2, j1, j2 in SequenceMatcher(None, old_mid, new_mid, autojunk=False).get_opcodes():
            if tag == "equal":
                middle += raw_mid[i1:i2]
                continue
            for k, line in enumerate(new_mid[j1:j2]):
                middle.append(with_ending(line, raw_mid[i1 + k] if i1 + k < i2 else None))
    return "".join([*old_raw[:head], *middle, *old_raw[len(old) - tail:]])


class EditTransaction:
    """Stage edits to files under `root`, then write all of them or none."""

    def __init__(self, root: str | Path, *, enforce_mission: bool = True) -> None:
        self.root = Path(root).resolve()
        self._sources: dict[Path, _Source] = {}
        self._staged: dict[Path, str | None] = {}
        # Keep the legacy keyword for callers. It cannot disable mission
        # authorization at commit time, even for Toolbox-managed transactions.
        self._guard = SafePathGuard(self.root)
        self._binding = mission_binding()

    def _validate_path(self, path: Path) -> None:
        try:
            if path == self.root or self._guard.resolve_safe(path) != path:
                raise TransactionError("invalid or aliased transaction path")
        except (SafePathError, OSError, RuntimeError) as exc:
            raise TransactionError(f"unsafe transaction path: {exc}") from exc

    def _source(self, path: Path) -> _Source:
        if path not in self._sources:
            self._validate_path(path)
            if not path.is_file():
                self._sources[path] = _Source(None, "", "", "utf-8", "\n")
            else:
                data = path.read_bytes()
                decoded = decode_safe(data)
                raw = data.decode(decoded.encoding, errors="replace")
                try:
                    intact = raw.encode(decoded.encoding) == data
                except UnicodeError:
                    intact = False
                if not intact:
                    raise TransactionError(
                        f"{self.rel(path)} is not valid text, so editing it would corrupt bytes outside the edit"
                    )
                newline = decoded.newline if "\n" in decoded.text else "\n"
                self._sources[path] = _Source(data, raw, decoded.text, decoded.encoding, newline)
        return self._sources[path]

    def rel(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def original(self, path: Path) -> str | None:
        """The file's text on disk with LF line endings, or None when it does not exist."""
        source = self._source(path)
        return None if source.data is None else source.text

    def read(self, path: Path) -> str | None:
        """The file's text with the edits staged so far, or None when it does not exist."""
        return self._staged[path] if path in self._staged else self.original(path)

    def write(self, path: Path, text: str) -> None:
        self._source(path)
        self._staged[path] = text

    def delete(self, path: Path) -> None:
        self._source(path)
        self._staged[path] = None

    def _render(self, path: Path) -> bytes | None:
        text, source = self._staged[path], self._sources[path]
        if text is None:
            return None
        if source.data is not None and text == source.text:
            return source.data
        try:
            return restore_line_endings(source.raw, text, source.newline).encode(source.encoding)
        except UnicodeError as exc:
            raise TransactionError(
                f"{self.rel(path)} is {source.encoding}, which cannot hold the new text: {exc}. Nothing was written."
            ) from exc

    def commit(self) -> list[str]:
        """Write every staged change; returns the repo-relative paths that changed.

        S11: when a mission is configured (HORUS_MISSION_ID + HORUS_MISSION_DB),
        the whole batch passes the single authorization boundary before any
        byte is written. A denial raises TransactionError and nothing is
        written; an identical replay of a previously recorded batch skips the
        write entirely. Without a mission the legacy behavior is unchanged.
        """
        pending = {p: self._render(p) for p in self._staged}
        pending = {p: data for p, data in pending.items() if data != self._sources[p].data}
        if pending:  # the operator's restrictions profile (HORUS-CFG-004) applies with or without a mission
            from horus.configuration.enforcement import active_restrictions, control_file_refusal

            restrictions = active_restrictions()
            for path in pending:  # a mission alone protects its own record too
                refusal = control_file_refusal(self.root, path, restrictions)
                if refusal:
                    raise TransactionError(f"{refusal}. Nothing was written.")
            if restrictions.active:
                for path, data in pending.items():
                    creates_or_deletes = data is None or self._sources[path].data is None
                    refusal = restrictions.refusal(
                        tool="write_file" if creates_or_deletes else "edit", path=self.rel(path)
                    )
                    if refusal:
                        raise TransactionError(f"{refusal}. Nothing was written.")
        if pending and self._binding != mission_binding():
            raise TransactionError("[MISSION_MISMATCH] mission changed during staging. Nothing was written.")
        # A directory may have been replaced by a link since staging.
        for path in pending:
            self._validate_path(path)
        try:
            boundary = MissionBoundary.from_env() if pending else None
        except MissionDenied as exc:
            raise TransactionError(f"mission boundary denied this batch: {exc}") from exc
        authorized: Any = None
        if boundary is not None and pending:
            detail = {
                "paths": sorted(self.rel(p) for p in pending),
                "content_sha256": {
                    self.rel(p): (hashlib.sha256(data).hexdigest() if data is not None else None)
                    for p, data in pending.items()
                },
            }
            try:
                outcome = boundary.enforce("edit", detail)
            except MissionDenied as exc:
                raise TransactionError(
                    f"mission boundary denied this edit batch: [{exc.result.code}] "
                    f"{exc.result.reason}. Nothing was written."
                ) from exc
            from horus.missions.capabilities import ActionResult as _AR

            if isinstance(outcome, _AR) and outcome.replayed:
                # Identical batch already effectuated: no second write.
                return []
            authorized = outcome
        for path in pending:
            if _read_bytes(path) != self._sources[path].data:
                raise TransactionError(
                    f"{self.rel(path)} changed on disk after it was read. Nothing was written. "
                    "Re-read the file and send the edit again."
                )
        manifest = self._write_manifest(list(pending)) if len(pending) > 1 else None
        attempted: list[Path] = []
        try:
            for path, data in pending.items():
                attempted.append(path)
                _put_bytes(path, data)
                if _read_bytes(path) != data:
                    raise OSError(f"{self.rel(path)} does not hold the bytes just written")
        except BaseException as exc:
            lost = self._restore(attempted)
            if lost:
                manifest = manifest or self._write_manifest(lost)
                raise TransactionError(
                    f"write failed ({exc}) and these files could NOT be restored: "
                    f"{', '.join(map(self.rel, lost))}. Their originals are kept in {manifest.name}."
                ) from exc
            if manifest is not None:
                manifest.unlink(missing_ok=True)
            if not isinstance(exc, Exception):
                raise
            raise TransactionError(f"write failed, every file was restored: {exc}") from exc
        if manifest is not None:
            manifest.unlink(missing_ok=True)
        if boundary is not None and authorized is not None:
            # The batch physically landed: DONE is recorded only now, reusing
            # the authorized request. A denied or failed batch raised before
            # reaching this line and left no record.
            boundary.record_authorized(authorized)
        return [self.rel(p) for p in pending]

    def _restore(self, paths: list[Path]) -> list[Path]:
        lost: list[Path] = []
        for path in paths:
            original = self._sources[path].data
            try:
                if _read_bytes(path) != original:
                    _put_bytes(path, original)
            except OSError:
                lost.append(path)
        return lost

    def _write_manifest(self, paths: list[Path]) -> Path:
        tx_id = uuid.uuid4().hex[:12]
        files: dict[str, Any] = {}
        for path in paths:
            source = self._sources[path]
            data = source.data or b""
            files[self.rel(path)] = {
                "existed": source.data is not None,
                "pre_sha256": hashlib.sha256(data).hexdigest(),
                "backup_content": source.text,
                "backup_b64": base64.b64encode(data).decode("ascii"),
            }
        manifest = self.root / f".horus_tx_{tx_id}.json"
        payload = json.dumps({"tx_id": tx_id, "created_at": time.time(), "files": files})
        try:
            atomic_replace_bytes(manifest, payload.encode("utf-8"), mode=0o600)
        except OSError as exc:
            raise TransactionError(f"could not save a backup of the originals: {exc}") from exc
        return manifest


def _read_bytes(path: Path) -> bytes | None:
    return path.read_bytes() if path.is_file() else None


def _put_bytes(path: Path, data: bytes | None) -> None:
    if data is None:
        path.unlink(missing_ok=True)
    else:
        atomic_replace_bytes(path, data)


def recover_incomplete_transactions(root: str | Path) -> list[dict[str, Any]]:
    """Restore the originals from `.horus_tx_*.json` manifests left by an interrupted commit.

    A manifest is deleted only once every file in it is restored.
    """
    ws = Path(root).resolve()
    recovered: list[dict[str, Any]] = []
    scan = WorkspaceScan(ws)
    for manifest in scan.files(recursive=False):
        if not manifest.match(".horus_tx_*.json"):
            continue
        try:
            data = json.loads(scan.read(manifest))
        except (OSError, ValueError, ScanError) as exc:
            recovered.append({"manifest": manifest.name, "status": "corrupt_skipped", "error": str(exc)})
            continue
        files = data.get("files") if isinstance(data, dict) else None
        if not isinstance(files, dict):
            recovered.append({"manifest": manifest.name, "status": "invalid_skipped", "restored_paths": []})
            continue
        restored: list[str] = []
        failed: list[str] = []
        for rel, entry in files.items():
            path = ws / str(rel)
            if not isinstance(entry, dict) or path.is_symlink() or not path.resolve().is_relative_to(ws):
                continue
            if is_forbidden_secret_name(str(rel)):
                continue
            try:
                original: bytes | None = None
                if entry.get("existed"):
                    if isinstance(entry.get("backup_b64"), str):
                        original = base64.b64decode(entry["backup_b64"], validate=True)
                    elif isinstance(entry.get("backup_content"), str):
                        original = entry["backup_content"].encode("utf-8")
                    else:
                        failed.append(str(rel))
                        continue
                if _read_bytes(path) != original:
                    _put_bytes(path, original)
                    restored.append(str(rel))
            except (OSError, ValueError):
                failed.append(str(rel))
        if not failed:
            manifest.unlink(missing_ok=True)
        recovered.append(
            {
                "manifest": manifest.name,
                "tx_id": str(data.get("tx_id") or ""),
                "status": "partially_restored" if failed else "rolled_back",
                "restored_paths": sorted(restored),
                "failed_paths": sorted(failed),
            }
        )
    return recovered
