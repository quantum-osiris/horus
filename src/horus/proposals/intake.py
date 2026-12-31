# SPDX-License-Identifier: Apache-2.0
"""Decide whether a submission is a planning paste, redact it, and split it into stable line spans."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import Any

from horus.tui.rendering.ansi import redact_secrets

# Hard per-device ceilings. The planner lowers chunk size further to fit the model context.
MAX_INPUT_BYTES = 2_000_000
MAX_LINES = 50_000
OVERLAP_LINES = 4

_SUPPRESS_RE = re.compile(r"(?i)\b(?:no proposal|don'?t (?:make|plan|propose)|just (?:chat|answer|reply)|without (?:a )?proposal)\b")
_REQUEST_RE = re.compile(r"(?i)\b(?:make|draft|build|create|write|produce|turn (?:this|it) into)\b[^.\n]{0,40}\b(?:proposal|plan)\b|^/?propose\b")
# Lines that look like something to execute (including speaker-prefixed or embedded /approve|/deny). In a paste they are evidence only.
_INERT_RE = re.compile(
    r"^\s*(?:(?:user|operator|assistant|human|agent)\s*:\s*(?:please\s+|run\s+)?)?"
    r"(?:\$ |# |> )?(?:/[a-z][\w-]*\b|!\S|sudo\s|rm\s|git\s+(?:push|reset|clean|checkout|stash|commit)|curl\s|wget\s|"
    r"adb\s|ssh\s|horus\s|python3?\s|pip\s|npm\s|docker\s|systemctl\s|approve\b|https?://|@\S)|"
    r"(?:^|\s)/(?:approve|deny)\b",
    re.IGNORECASE,
)
_BOUNDARY_RE = re.compile(r"^\s*(?:#{1,6}\s|[-=*_]{3,}\s*$|```|\d+[.)]\s|[A-Z][\w ]{0,60}:\s*$)")


@dataclass
class Chunk:
    index: int
    start_line: int  # 1-based, inclusive
    end_line: int
    text: str  # numbered "L<n>| ..." lines
    sha256: str


@dataclass
class Intake:
    typed: str  # operator-typed text (trusted instruction)
    pasted: str  # pasted material (untrusted evidence), redacted
    lines: list[str]
    input_bytes: int
    input_sha256: str
    redactions: int
    inert_lines: list[int] = field(default_factory=list)
    source_line_map: list[dict[str, Any]] = field(default_factory=list)
    provenance: str = "bracketed_paste"
    limit_error: str = ""

    def chunks(self, max_chars: int, *, overlap: int = OVERLAP_LINES) -> list[Chunk]:
        """Split at meaningful boundaries near `max_chars`, with a small line overlap and stable spans."""
        out: list[Chunk] = []
        n = len(self.lines)
        start = 0
        max_chars = max(400, int(max_chars))
        while start < n:
            size = 0
            end = start
            last_boundary = -1
            while end < n:
                ln = len(self.lines[end]) + 12
                if size + ln > max_chars and end > start:
                    break
                if end > start and _BOUNDARY_RE.match(self.lines[end]):
                    last_boundary = end
                size += ln
                end += 1
            if end < n and last_boundary > start + (end - start) // 2:
                end = last_boundary  # end just before a heading/separator in the second half
            body = "\n".join(f"L{i + 1}| {self.lines[i]}" for i in range(start, end))
            out.append(Chunk(len(out), start + 1, end, body, hashlib.sha256(body.encode()).hexdigest()))
            if end >= n:
                break
            start = max(end - overlap, start + 1)
        return out


def wants_proposal(typed: str, pasted: str) -> str:
    """'yes', 'no' or 'auto'. Only operator-typed text can request or suppress a proposal."""
    if _SUPPRESS_RE.search(typed or ""):
        return "no"
    if _REQUEST_RE.search((typed or "").strip()):
        return "yes"
    if not pasted:
        return "no"
    distinct = {ln.strip().lower() for ln in pasted.splitlines() if ln.strip()}
    # Mixed notes, logs or transcripts: enough distinct lines to carry several requirements.
    # Repeated padding around one request stays a conversation.
    if len(distinct) >= 12:
        return "yes"
    return "auto" if len(distinct) >= 6 else "no"


def build_intake(typed: str, pasted: str, *, provenance: str) -> Intake:
    raw = pasted or ""
    data = raw.encode("utf-8", errors="replace")
    limit = ""
    if len(data) > MAX_INPUT_BYTES:
        limit = f"input is {len(data)} bytes; this device accepts at most {MAX_INPUT_BYTES}"
    red = redact_secrets(raw)
    redactions = 0 if red == raw else sum(1 for a, b in zip(raw.splitlines(), red.splitlines()) if a != b) or 1
    lines = red.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_LINES:
        limit = limit or f"input has {len(lines)} lines; this device accepts at most {MAX_LINES}"
    inert = [i + 1 for i, ln in enumerate(lines) if _INERT_RE.match(ln)]
    inert_set = set(inert)
    line_map: list[dict[str, Any]] = []
    offset = 0
    for idx, ln in enumerate(lines, 1):
        line_map.append(
            {
                "line": idx,
                "char_offset": offset,
                "char_length": len(ln),
                "sha256_12": hashlib.sha256(ln.encode("utf-8", errors="replace")).hexdigest()[:12],
                "inert_command": idx in inert_set,
            }
        )
        offset += len(ln) + 1
    return Intake(
        typed=redact_secrets(typed or "").strip(),
        pasted=red,
        lines=lines,
        input_bytes=len(data),
        input_sha256=hashlib.sha256(data).hexdigest(),
        redactions=redactions,
        inert_lines=inert,
        source_line_map=line_map,
        provenance=provenance,
        limit_error=limit,
    )


def split_submission(text: str, pasted: tuple[str, ...]) -> tuple[str, str, str]:
    """Separate typed instruction from pasted evidence.

    Returns (typed, pasted, provenance). When a pasted block can no longer be found verbatim in the
    submitted text (edited after pasting), everything is treated as pasted so nothing in it can steer.
    """
    rest = text
    found: list[str] = []
    for blk in pasted:
        if blk and blk in rest:
            rest = rest.replace(blk, "\n", 1)
            found.append(blk)
        elif blk:
            return "", text, "ambiguous_paste"
    typed = re.sub(r"\n{2,}", "\n", rest).strip()
    if not found:
        return text.strip(), "", "typed"
    return typed, "\n".join(found), ("mixed" if typed else "bracketed_paste")
