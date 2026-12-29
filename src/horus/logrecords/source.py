# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Read one saved log without changing it: identity, line numbers, redaction and visible gaps.

Redaction runs before anything else looks at the text and never changes the number of lines, so a
line number in a record is a line number in the original file. Findings carry kind and line only.
"""

from __future__ import annotations

import hashlib
import itertools
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from horus.tui.rendering.ansi import redact_secrets, strip_ansi

MAX_BYTES = 64 * 1024 * 1024
MAX_LINES = 1_000_000

_T = r"[A-Za-z0-9_\-]"
# (kind, pattern). Group 1, when present, is the secret part; otherwise the whole match is.
_SECRETS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("anthropic_key", re.compile(rf"\bsk-ant-{_T}{{16,}}")),
    ("openai_style_key", re.compile(rf"\bsk-(?:proj-|svcacct-|admin-|or-v1-|live-)?{_T}{{16,}}")),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("google_api_key", re.compile(rf"\bAIza{_T}{{30,}}")),
    ("google_oauth", re.compile(rf"\b(?:ya29\.{_T}{{16,}}|GOCSPX-{_T}{{16,}}|1//0{_T}{{20,}})")),
    ("oauth_code", re.compile(r"(?i)[?&]code=([^&\s\"')]{12,})")),
    ("aws_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{20,}")),
    ("vercel_token", re.compile(r"\bvc[pkrai]_[A-Za-z0-9]{20,}")),
    ("supabase_key", re.compile(rf"\b(?:sbp_[A-Za-z0-9]{{20,}}|sb_(?:secret|publishable)_{_T}{{10,}})")),
    ("neon_key", re.compile(rf"\b(?:napi_{_T}{{16,}}|npg_{_T}{{8,}}|nt_live_[A-Za-z0-9._~\-]+)")),
    ("jwt", re.compile(rf"\beyJ{_T}{{10,}}\.{_T}{{10,}}(?:\.{_T}{{6,}})?")),
    ("url_password", re.compile(r"\b[a-z][a-z0-9+.\-]{2,20}://[^\s:/@\"']+:([^\s@\"']{4,})@")),
    ("url_token", re.compile(r"(?i)[?&](?:access_token|refresh_token|token|sig|signature|api_?key|secret|password)=([^&\s\"')]{8,})")),
    ("bearer", re.compile(r"(?i)\bbearer\s+([A-Za-z0-9_\-.=/+]{20,})")),
    ("tailscale_key", re.compile(rf"\btskey-{_T}{{8,}}")),
    ("assigned_secret", re.compile(  # any name that says it holds a secret, to the closing quote or the next space
        r"(?i)(?:[\w\-]*(?:api[_-]?key|auth[_-]?key|access[_-]?key|private[_-]?key|secret(?:[_-]?key)?|token|passwd|password|passphrase|credentials?))"
        r"[\"']?\s*(?:=|:(?!:))\s*(?:\"([^\"\s]{8,})\"|'([^'\s]{8,})'|(?=[^\s\"',;)}\]]*\d)([^\s\"',;)}\]]{12,}))")),
    ("assigned_secret", re.compile(r"^\s*(?:export\s+)?[A-Z][A-Z0-9_\-]*(?:KEY|TOKEN|SECRET|PASS|PASSWORD|CREDENTIALS?)=[\"']?([^\s\"']{8,})")),
    ("long_random_string", re.compile(rf"(?<![\w/.\-]){_T}{{32,8000}}(?![\w/])")),
)
_PERSONAL: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("email", re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"(?<![\d.\-/])(?:\+?1[\s\-.])?\(?[2-9]\d{2}\)?[\s\-.][2-9]\d{2}[\s\-.]\d{4}(?![\d\-])")),
    ("device_serial", re.compile(r"(?i)(?:\badb(?:\.exe\"?)?\s+-s\s+|\bfastboot\s+-s\s+|\"serial\"\s*:\s*\"|\bserial(?: number)?:?\s*[`\"'])((?=[A-Z]*\d)(?=\d*[A-Z])[A-Z0-9]{8,20})\b")),
)
_KEY_BEGIN = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_KEY_END = re.compile(r"-----END [A-Z ]*PRIVATE KEY-----")
# Shapes that are a name or a reference to a secret rather than a value.
_PLACEHOLDER = re.compile(
    r"(?i)(redact|example|placeholder|your[_-]|changeme|dummy|fake|sample|synthetic|fixture|test|x{4,}|\*{3,}|\.\.\.|"
    r"^\$|^<|environ|getenv|process\.env|^(?:self|args|os|str|None|null|true|false)\b|^[a-z_]+(?:\.[a-z_]+)*$|^[A-Z][A-Z0-9_]+$|"
    r"0123456789|abcdef|123456)"
)
_STAMP = re.compile(r"20\d{6}T\d{6}Z?")
# Markdown exports write `\_` inside a token, which would end the match early.
_REST_OF_TOKEN = re.compile(r"(?:\\?[A-Za-z0-9_\-.~+/=]){8,}|(?:\\[_\-.][A-Za-z0-9_\-.~+/=]*)+")
_ASSIGNMENT = re.compile(r"^\s*(?:export\s+)?[A-Za-z_][\w\-]*=")
_TOKEN_RUN = re.compile(r"^(\s*)([A-Za-z0-9_\-./+=]{8,})")
_USER_PATHS = (
    (re.compile(r"(?i)([A-Z]:[\\/]+Users[\\/]+)[^\\/\s\"'`]+"), r"\1<user>"),
    (re.compile(r"(/mnt/[a-z]/Users/)[^/\s\"'`]+"), r"\1<user>"),
    (re.compile(r"(?<![\w])(/home/|/Users/)[a-z_][\w.\-]*"), r"\1<user>"),
)

# Gaps the exporting tool left in the text. Each one is something a reader cannot recover from this file.
_GAPS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("hidden_lines", re.compile(r"─{2,}\s*\((\d[\d,]*) lines? hidden\)")),
    ("collapsed_output", re.compile(r"(?:…|\.\.\.)\s*\+(\d[\d,]*) lines")),
    ("collapsed_paste", re.compile(r"\[Pasted text #\d+ \+(\d[\d,]*) lines\]")),
    ("omitted", re.compile(r"(?i)\boutput truncated\b|<truncated[^>]*>|\[\.\.\. \+?\d+ (?:bytes|lines|chars)[^\]]*\]|\bcontent truncated\b")),
)


@dataclass
class Source:
    doc_id: str
    name: str
    sha256: str
    bytes: int
    lines: list[str]  # redacted, one entry per original line
    status: str = "PARSED"  # PARSED | NOT_TEXT | EMPTY | TOO_LARGE
    decode_errors: int = 0
    findings: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    duplicate_of: str | None = None
    raw_lines: list[str] = field(default_factory=list, repr=False)  # unredacted; dropped by bundle.py

    def describe(self) -> dict[str, Any]:
        return {
            "doc_id": self.doc_id, "name": self.name, "sha256": self.sha256, "bytes": self.bytes,
            "lines": len(self.lines), "status": self.status, "decode_errors": self.decode_errors,
            "duplicate_of": self.duplicate_of,
        }


def _random_looking(value: str) -> bool:
    """Character classes change every couple of characters in a key, and only at word ends in a name."""
    value = _STAMP.sub("", value)
    if sum(c.isdigit() for c in value) < 3 or not any(c.isupper() for c in value) or not any(c.islower() for c in value):
        return False
    kinds = ["d" if c.isdigit() else "u" if c.isupper() else "l" if c.islower() else "-" for c in value]
    return sum(a != b for a, b in itertools.pairwise(kinds)) >= 0.35 * len(value)


def _mask(line: str, start: int, end: int, kind: str) -> str:
    return f"{line[:start]}[REDACTED:{kind}]{line[end:]}"


def redact_lines(lines: list[str]) -> tuple[list[str], list[dict[str, Any]]]:
    """Return the same number of lines with secrets and personal details masked, plus where they were."""
    out: list[str] = []
    found: list[dict[str, Any]] = []
    serials: set[str] = set()  # a phone's serial number is masked everywhere once a command shows what it is
    in_key = False
    carry: str | None = None  # kind of a secret that ran to the end of the previous line (wrapped export)
    for n, line in enumerate(lines, 1):
        if in_key or _KEY_BEGIN.search(line):
            if not in_key:
                found.append({"kind": "private_key", "class": "secret", "line": n, "assessment": "UNCONFIRMED"})
            in_key = not _KEY_END.search(line)
            out.append("[REDACTED:private_key]")
            carry = None
            continue
        if carry:
            run = _TOKEN_RUN.match(line)
            if run and not _ASSIGNMENT.match(line):
                line = _mask(line, run.start(2), run.end(2), carry)
                if line.rstrip().endswith("]") and not line[run.start(2):].strip().partition("]")[2]:
                    out.append(line)
                    continue  # the token fills this line too, so it may go on
        carry = None
        for klass, table in (("secret", _SECRETS), ("personal", _PERSONAL)):
            for kind, pat in table:
                pos = 0
                while m := pat.search(line, pos):
                    g = m.lastindex or 0
                    value = m.group(g)
                    if value.startswith("[REDACTED") or (kind == "long_random_string" and not _random_looking(value)):
                        pos = m.end()
                        continue
                    if klass == "secret":
                        note = "LIKELY_PLACEHOLDER" if _PLACEHOLDER.search(value) else "UNCONFIRMED"
                    else:
                        note = "PERSONAL"
                    found.append({"kind": kind, "class": klass, "line": n, "assessment": note})
                    if kind == "device_serial":
                        serials.add(value)
                    end = m.end(g)
                    if klass == "secret" and kind != "url_password" and (rest := _REST_OF_TOKEN.match(line, end)):
                        end = rest.end()
                    if klass == "secret" and not line[end:].strip():
                        carry = kind
                    line = _mask(line, m.start(g), end, kind)
                    pos = m.start(g) + len(kind) + 11
        again = redact_secrets(line)  # HORUS's own patterns are the backstop
        if again != line and "[REDACTED:" not in line:
            found.append({"kind": "horus_pattern", "class": "secret", "line": n, "assessment": "UNCONFIRMED"})
            line = again
        for pat, repl in _USER_PATHS:
            line = pat.sub(repl, line)
        out.append(line)
    if serials:
        known = re.compile("|".join(sorted(map(re.escape, serials))))
        out = [known.sub("[REDACTED:device_serial]", line) for line in out]
    return out, found


def find_gaps(lines: list[str]) -> list[dict[str, Any]]:
    gaps = []
    for n, line in enumerate(lines, 1):
        for kind, pat in _GAPS:
            m = pat.search(line)
            if m:
                count = m.group(1) if m.re.groups and m.group(1) else None
                gaps.append({"kind": kind, "line": n, "lines_missing": int(count.replace(",", "")) if count else None})
                break
    return gaps


def from_bytes(name: str, raw: bytes) -> Source:
    digest = hashlib.sha256(raw).hexdigest()
    src = Source(doc_id=f"D-{digest[:12]}", name=name, sha256=digest, bytes=len(raw), lines=[])
    if len(raw) > MAX_BYTES:
        src.status = "TOO_LARGE"
        return src
    if not raw.strip():
        src.status = "EMPTY"
        return src
    if b"\x00" in raw[:65536] or raw[:4] in (b"PK\x03\x04", b"%PDF", b"\x89PNG"):
        src.status = "NOT_TEXT"
        return src
    text = raw.decode("utf-8", errors="replace").removeprefix("\ufeff")
    src.decode_errors = text.count("\ufffd") - raw.count("\ufffd".encode())
    text = strip_ansi(text).replace("\r\n", "\n").replace("\r", "\n")
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_LINES:
        src.status = "TOO_LARGE"
        return src
    src.raw_lines = lines
    src.lines, src.findings = redact_lines(lines)
    src.gaps = find_gaps(src.lines)
    return src


def read(path: str | Path) -> Source:
    p = Path(path)
    if p.stat().st_size > MAX_BYTES:
        with p.open("rb") as fh:
            digest = hashlib.file_digest(fh, "sha256").hexdigest()
        return Source(f"D-{digest[:12]}", p.name, digest, p.stat().st_size, [], status="TOO_LARGE")
    return from_bytes(p.name, p.read_bytes())
