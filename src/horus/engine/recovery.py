# SPDX-License-Identifier: Apache-2.0
"""Canonical tool fingerprints and bounded, state-aware failure recovery.

The execution loop remains authoritative. This module only classifies failures and
decides whether a repeated operation may run, must be suppressed, needs a corrective
read, or has exhausted its transient retry budget.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import os
from pathlib import Path
from typing import Any, Sequence

from horus.assimilated.pi_resilience import is_context_overflow_error
from horus.engine.bridge_receipts import jcs_dumps

TRANSIENT = "transient"
CONTEXT_OVERFLOW = "context_overflow"
EDIT_MISMATCH = "edit_mismatch"
STALE_FILE = "stale_file"
NO_OP = "no_op"
PERMISSION_DENIED = "permission_denied"
INVALID_ARGUMENTS = "invalid_arguments"
DETERMINISTIC = "deterministic_failure"

_HASH_CHUNK_BYTES = 64 * 1024


@dataclass(frozen=True)
class FailureClassification:
    kind: str
    transient: bool
    recoverable: bool
    detail: str


@dataclass(frozen=True)
class FileEntry:
    path: str
    exists: bool
    size: int
    sha256: str | None


@dataclass(frozen=True)
class FileState:
    digest: str
    entries: tuple[FileEntry, ...]

    def entry(self, path: str) -> FileEntry | None:
        return next((entry for entry in self.entries if entry.path == path), None)


@dataclass(frozen=True)
class RecoveryAction:
    tool: str
    arguments: dict[str, Any]
    reason: str

    def render(self) -> str:
        arguments = jcs_dumps(self.arguments).decode("utf-8")
        return f"RECOVERY ACTION: {self.tool} {arguments} — {self.reason}"


@dataclass(frozen=True)
class RecoveryDecision:
    reason: str = ""
    suppress: bool = False
    terminal: bool = False
    retry_delay_s: float = 0.0
    action: RecoveryAction | None = None
    classification: FailureClassification | None = None


@dataclass
class _FailureRecord:
    tool: str
    arguments: dict[str, Any]
    classification: FailureClassification
    state: FileState | None
    attempts: int = 1
    suppressions: int = 0


class FileStateChangedError(OSError):
    """The file changed while its state was being captured."""


def canonical_tool_fingerprint(tool: str, arguments: Any) -> str:
    """Return full SHA-256 over the repository's RFC 8785 JSON encoding."""
    payload = {"tool": str(tool), "arguments": arguments}
    return hashlib.sha256(jcs_dumps(payload)).hexdigest()


def backoff_delay(attempt: int, *, base_s: float, cap_s: float, multiplier: float = 2.0) -> float:
    """Return a deterministic bounded delay for a zero-based retry attempt."""
    if attempt < 0:
        raise ValueError("attempt must be non-negative")
    if base_s < 0 or cap_s < 0 or multiplier < 1:
        raise ValueError("invalid backoff configuration")
    return min(float(cap_s), float(base_s) * (float(multiplier) ** attempt))


def classify_tool_failure(tool: str, error: BaseException) -> FailureClassification:
    """Classify an exception without treating every repeated error as transient."""
    text = str(error).strip() or type(error).__name__
    low = text.lower()
    if is_context_overflow_error(text):
        return FailureClassification(CONTEXT_OVERFLOW, False, True, text)
    if any(marker in low for marker in ("invalid", "arguments not valid", "unknown tool", "non-jcs type")):
        return FailureClassification(INVALID_ARGUMENTS, False, False, text)
    transient_markers = (
        "http 500", "http 502", "http 503", "http 504", "rate limit",
        "too many requests", "timed out", "timeout", "connection reset",
        "connection refused", "temporary failure", "temporarily unavailable", "eai_again",
    )
    if isinstance(error, (TimeoutError, ConnectionError)) or any(
        marker in low for marker in transient_markers
    ):
        return FailureClassification(TRANSIENT, True, True, text)
    if isinstance(error, FileStateChangedError) or any(
        marker in low
        for marker in ("changed since you last read", "was deleted since", "stale source precondition")
    ):
        return FailureClassification(STALE_FILE, False, True, text)
    if any(
        marker in low
        for marker in (
            "search text not found", "ambiguous search", "edit failed", "diff failed",
            "patch failed", "would introduce python", "syntaxerror", "indentationerror",
        )
    ):
        return FailureClassification(EDIT_MISMATCH, False, True, text)
    if "no-op" in low or "no change" in low or "noop blocked" in low:
        return FailureClassification(NO_OP, False, False, text)
    if any(
        marker in low
        for marker in ("refused", "not permitted", "modifying test files", "denied", "outside ")
    ):
        return FailureClassification(PERMISSION_DENIED, False, False, text)
    return FailureClassification(DETERMINISTIC, False, False, text)


def capture_file_entry(path: Path, display_path: str | None = None) -> FileEntry:
    """Hash one file with bounded memory and reject a concurrent write during hashing."""
    display = display_path or str(path)
    try:
        with path.open("rb") as handle:
            before = os.fstat(handle.fileno())
            digest = hashlib.sha256()
            size = 0
            while True:
                chunk = handle.read(_HASH_CHUNK_BYTES)
                if not chunk:
                    break
                size += len(chunk)
                digest.update(chunk)
            after = os.fstat(handle.fileno())
    except FileNotFoundError:
        return FileEntry(display, False, 0, None)
    identity_before = (before.st_dev, before.st_ino, before.st_mtime_ns, before.st_size)
    identity_after = (after.st_dev, after.st_ino, after.st_mtime_ns, after.st_size)
    if identity_before != identity_after or size != after.st_size:
        raise FileStateChangedError(f"file changed while being hashed: {display}")
    return FileEntry(display, True, size, digest.hexdigest())


def capture_file_state(entries: Sequence[FileEntry]) -> FileState:
    """Bind an operation to every file it touches, in canonical order."""
    ordered = tuple(sorted(entries, key=lambda entry: entry.path))
    payload = [asdict(entry) for entry in ordered]
    digest = hashlib.sha256(jcs_dumps(payload)).hexdigest()
    return FileState(digest, ordered)


def _read_action(path: str, reason: str) -> RecoveryAction:
    return RecoveryAction(
        "read_file",
        {"path": path, "offset": 0, "limit": 400},
        reason,
    )


class ToolRecoveryController:
    """Track failed operations and the file states against which they failed."""

    def __init__(
        self,
        *,
        max_transient_retries: int = 2,
        base_delay_s: float = 0.25,
        max_delay_s: float = 2.0,
    ) -> None:
        self.max_transient_retries = max(0, int(max_transient_retries))
        self.base_delay_s = max(0.0, float(base_delay_s))
        self.max_delay_s = max(0.0, float(max_delay_s))
        self._failures: dict[str, _FailureRecord] = {}
        self._observed: dict[str, FileEntry] = {}

    def before_attempt(
        self,
        tool: str,
        arguments: dict[str, Any],
        state: FileState | None = None,
    ) -> RecoveryDecision:
        fingerprint = canonical_tool_fingerprint(tool, arguments)
        record = self._failures.get(fingerprint)
        if record is None:
            return RecoveryDecision()
        classification = record.classification
        if classification.transient:
            if record.attempts > self.max_transient_retries:
                reason = (
                    f"RECOVERY EXHAUSTED: {tool} failed {record.attempts} times with "
                    f"{classification.kind}; no further retry will be dispatched. Last error: "
                    f"{classification.detail}"
                )
                return RecoveryDecision(
                    reason=reason,
                    suppress=True,
                    terminal=True,
                    classification=classification,
                )
            delay = backoff_delay(
                record.attempts - 1,
                base_s=self.base_delay_s,
                cap_s=self.max_delay_s,
            )
            return RecoveryDecision(
                reason=(
                    f"TRANSIENT RETRY: {tool} attempt {record.attempts + 1} after "
                    f"{classification.kind}; delay={delay:.3f}s"
                ),
                retry_delay_s=delay,
                classification=classification,
            )

        if state is not None and record.state is not None:
            if state.digest == record.state.digest:
                return RecoveryDecision(
                    reason=(
                        f"SUPPRESSED: identical deterministic {classification.kind} failure for {tool}; "
                        f"file state {state.digest[:12]} is unchanged. The operation was not executed. "
                        "Issue corrected arguments based on the current file content."
                    ),
                    suppress=True,
                    classification=classification,
                )
            previous = {entry.path: entry for entry in record.state.entries}
            changed = [
                entry for entry in state.entries
                if previous.get(entry.path) != entry
            ]
            unobserved = [
                entry for entry in changed
                if self._observed.get(entry.path) != entry
            ]
            if unobserved:
                entry = unobserved[0]
                action = _read_action(
                    entry.path,
                    "the file changed after the failed attempt; read current bytes before any retry",
                )
                return RecoveryDecision(
                    reason=(
                        f"SUPPRESSED: {tool} file state changed and has not been read. "
                        "The identical operation was not executed. " + action.render()
                    ),
                    suppress=True,
                    action=action,
                    classification=classification,
                )
            return RecoveryDecision(
                reason="changed file state was read; one retry with the same arguments is allowed",
                classification=classification,
            )

        action = self._corrective_action(record)
        suffix = f" {action.render()}" if action else " No automatic retry is safe; change the operation."
        return RecoveryDecision(
            reason=(
                f"SUPPRESSED: identical deterministic {classification.kind} failure for {tool}. "
                f"The operation was not executed.{suffix}"
            ),
            suppress=True,
            action=action,
            classification=classification,
        )

    def record_failure(
        self,
        tool: str,
        arguments: dict[str, Any],
        error: BaseException,
        state: FileState | None = None,
    ) -> tuple[str, FailureClassification, RecoveryAction | None]:
        fingerprint = canonical_tool_fingerprint(tool, arguments)
        classification = classify_tool_failure(tool, error)
        record = self._failures.get(fingerprint)
        if record is None:
            record = _FailureRecord(tool, arguments, classification, state)
            self._failures[fingerprint] = record
        else:
            record.tool = tool
            record.arguments = arguments
            record.classification = classification
            record.state = state
            record.attempts += 1
        return fingerprint, classification, self._corrective_action(record)

    def record_suppression(self, tool: str, arguments: dict[str, Any]) -> None:
        fingerprint = canonical_tool_fingerprint(tool, arguments)
        record = self._failures.get(fingerprint)
        if record is not None:
            record.suppressions += 1

    def record_read(self, entry: FileEntry) -> None:
        """Mark exact current bytes as observed after a successful read."""
        if entry.exists and entry.sha256 is not None:
            self._observed[entry.path] = entry

    def record_success(
        self,
        tool: str,
        arguments: dict[str, Any],
        state: FileState | None = None,
    ) -> None:
        fingerprint = canonical_tool_fingerprint(tool, arguments)
        self._failures.pop(fingerprint, None)
        if state is not None:
            for entry in state.entries:
                self.record_read(entry)

    def _corrective_action(self, record: _FailureRecord) -> RecoveryAction | None:
        if record.classification.kind not in (EDIT_MISMATCH, STALE_FILE):
            return None
        if record.state and record.state.entries:
            path = record.state.entries[0].path
        else:
            path = str(record.arguments.get("path") or "").strip()
        if not path:
            return None
        return _read_action(
            path,
            f"{record.classification.kind}: read current bytes, then issue corrected arguments; "
            "an identical retry remains suppressed while the file state is unchanged",
        )
