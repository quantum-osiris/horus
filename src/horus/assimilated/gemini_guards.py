# Copyright 2025 Google LLC
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Period-k tool cycle detection, content-chanting detection, and omission placeholder detection.

Directly ported from ``google-gemini/gemini-cli`` (commit ``a637190d501a``,
``Apache-2.0``):
- ``packages/core/src/services/loopDetectionService.ts`` (period-k tool-call
  cycle check ``k = 1..5``, 50-char sliding-window content-chanting detector)
- ``packages/core/src/tools/omissionPlaceholderDetector.ts``
  (``detectOmissionPlaceholders``)

Modifications for HORUS:
- Translated TypeScript heuristics to zero-dependency Python >=3.12 stdlib,
  supporting both ``k=1`` consecutive identical calls (``R=3``) and multi-step
  period-``k`` cycles (``k=2..5``, ``R=5``) plus ``#`` Python comments in
  addition to ``//`` comments for omission placeholder checks.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import re
from typing import Any

from horus.engine.recovery import canonical_tool_fingerprint

_CONTENT_CHUNK_SIZE = 50
_CONTENT_LOOP_THRESHOLD = 10
_MAX_HISTORY_LENGTH = 5000

_OMITTED_PREFIXES = frozenset({
    "rest of",
    "rest of method",
    "rest of methods",
    "rest of code",
    "unchanged code",
    "unchanged method",
    "unchanged methods",
    "existing implementation",
    "existing code",
    "remaining code",
    "remaining methods",
})


@dataclass(frozen=True)
class LoopCheckResult:
    detected: bool
    loop_type: str = ""
    period: int = 0
    detail: str = ""


@dataclass
class LoopDetector:
    """Detect period-k repeating tool cycles (k=1..5) and streaming content chanting."""

    k1_threshold: int = 3
    cycle_threshold: int = 5
    max_period: int = 5
    _tool_history: list[str] = field(default_factory=list)
    _tool_labels: list[str] = field(default_factory=list)
    _stream_history: str = ""
    _content_stats: dict[str, list[int]] = field(default_factory=dict)
    _last_content_idx: int = 0
    _in_code_block: bool = False

    def _tool_key(self, name: str, args: Any) -> str:
        try:
            return canonical_tool_fingerprint(name, args)
        except (TypeError, ValueError):
            return canonical_tool_fingerprint(name, {"unparsed": str(args)})

    def reset_content(self) -> None:
        self._stream_history = ""
        self._content_stats.clear()
        self._last_content_idx = 0
        self._in_code_block = False

    def record_tool_call(self, name: str, args: Any) -> LoopCheckResult:
        """Record a tool call and check for period-k cycles (k=1..max_period)."""
        self.reset_content()
        key = self._tool_key(name, args)
        self._tool_history.append(key)
        self._tool_labels.append(f"{name}({str(args)[:80]})")

        max_len = self.max_period * max(self.cycle_threshold, self.k1_threshold)
        if len(self._tool_history) > max_len:
            self._tool_history = self._tool_history[-max_len:]
            self._tool_labels = self._tool_labels[-max_len:]

        n = len(self._tool_history)
        if n >= self.k1_threshold:
            tail = self._tool_history[-self.k1_threshold :]
            if len(set(tail)) == 1:
                return LoopCheckResult(
                    detected=True,
                    loop_type="consecutive_identical_tool_calls",
                    period=1,
                    detail=f"Repeated identical tool call {self.k1_threshold}x: {self._tool_labels[-1]}",
                )

        for k in range(2, self.max_period + 1):
            req = k * self.cycle_threshold
            if n < req:
                continue
            cycle = self._tool_history[-k:]
            if all(
                self._tool_history[n - req + i] == cycle[i % k]
                for i in range(req)
            ):
                summary = " -> ".join(self._tool_labels[-k:])
                return LoopCheckResult(
                    detected=True,
                    loop_type="periodic_tool_cycle",
                    period=k,
                    detail=f"Repeating period-{k} tool cycle ({self.cycle_threshold}x): {summary}",
                )
        return LoopCheckResult(detected=False)

    def check_content(self, content: str) -> LoopCheckResult:
        """Check assistant prose for 50-char sliding-window chanting loops."""
        if not content:
            return LoopCheckResult(detected=False)
        num_fences = content.count("```")
        has_table = bool(re.search(r"(^|\n)\s*(\|.*\||[|+-]{3,})", content))
        has_list = bool(
            re.search(r"(^|\n)\s*[*-+]\s", content)
            or re.search(r"(^|\n)\s*\d+\.\s", content)
        )
        has_heading = bool(re.search(r"(^|\n)#+\s", content))
        has_quote = bool(re.search(r"(^|\n)>\s", content))
        is_divider = bool(re.fullmatch(r"[+\-_=*\u2500-\u257f]+", content.strip()))
        if num_fences or has_table or has_list or has_heading or has_quote or is_divider:
            self.reset_content()
        was_in_code = self._in_code_block
        if num_fences % 2 == 1:
            self._in_code_block = not self._in_code_block
        if was_in_code or self._in_code_block or is_divider:
            return LoopCheckResult(detected=False)

        self._stream_history += content
        if len(self._stream_history) > _MAX_HISTORY_LENGTH:
            trunc = len(self._stream_history) - _MAX_HISTORY_LENGTH
            self._stream_history = self._stream_history[trunc:]
            self._last_content_idx = max(0, self._last_content_idx - trunc)
            new_stats: dict[str, list[int]] = {}
            for h, idxs in self._content_stats.items():
                adj = [i - trunc for i in idxs if i >= trunc]
                if adj:
                    new_stats[h] = adj
            self._content_stats = new_stats

        while self._last_content_idx + _CONTENT_CHUNK_SIZE <= len(self._stream_history):
            chunk = self._stream_history[
                self._last_content_idx : self._last_content_idx + _CONTENT_CHUNK_SIZE
            ]
            digest = hashlib.sha256(chunk.encode("utf-8", errors="replace")).hexdigest()
            indices = self._content_stats.get(digest)
            if indices is None:
                self._content_stats[digest] = [self._last_content_idx]
            else:
                orig = self._stream_history[indices[0] : indices[0] + _CONTENT_CHUNK_SIZE]
                if orig == chunk:
                    indices.append(self._last_content_idx)
                    if len(indices) >= _CONTENT_LOOP_THRESHOLD:
                        recent = indices[-_CONTENT_LOOP_THRESHOLD:]
                        total_dist = recent[-1] - recent[0]
                        avg_dist = total_dist / (_CONTENT_LOOP_THRESHOLD - 1)
                        if avg_dist <= _CONTENT_CHUNK_SIZE * 5:
                            periods = {
                                self._stream_history[recent[i] : recent[i + 1]]
                                for i in range(len(recent) - 1)
                            }
                            if len(periods) <= _CONTENT_LOOP_THRESHOLD // 2:
                                return LoopCheckResult(
                                    detected=True,
                                    loop_type="content_chanting_loop",
                                    period=1,
                                    detail=f"Repeating content detected: {chunk.strip()[:60]!r}",
                                )
            self._last_content_idx += 1
        return LoopCheckResult(detected=False)


def _normalize_placeholder_line(raw_line: str) -> str | None:
    text = raw_line.strip()
    if not text:
        return None
    if text.startswith("//"):
        text = text[2:].strip()
    elif text.startswith("#"):
        text = text[1:].strip()
    if text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
    idx = text.find("...")
    if idx < 0:
        return None
    prefix = " ".join(text[:idx].strip().lower().split())
    suffix = text[idx + 3 :].strip()
    if prefix not in _OMITTED_PREFIXES:
        return None
    if suffix and not all(ch == "." for ch in suffix):
        return None
    return f"{prefix} ..."


def detect_omission_placeholders(text: str) -> list[str]:
    """Detect LLM truncation stub placeholders (e.g. ``# rest of code ...``)."""
    matches: list[str] = []
    for raw_line in (text or "").replace("\r\n", "\n").split("\n"):
        norm = _normalize_placeholder_line(raw_line)
        if norm:
            matches.append(norm)
    return matches
