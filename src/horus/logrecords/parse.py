# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Split a redacted log into turns, say who wrote each one, and find passages that are pasted copies.

Formats are recognised per line, not per file, because saved logs are often several sessions pasted
together. A line no marker accounts for stays UNATTRIBUTED; it is never guessed to be the operator.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from typing import Any

from horus.logrecords.source import Source, find_gaps, redact_lines

_RULE = re.compile(r"^\s{0,4}[─━]{12,}")
_CLAUDE_USER = re.compile(r"^❯[ \xa0](?:❯[ \xa0])?(?=\S)")
_ANGLE_USER = re.compile(r"^(\s{0,3})> (?=\S)")
# Text the tool shows inside its own prompt box: placeholders, mode hints and rows of the slash-command menu.
_UI_HINT = re.compile(r"^\s{0,3}[>❯][ \xa0](?:Auto mode: edits|Plan mode:|Type your message|Try \"|/[\w:\-]+ {6,}\S)")
_ASSISTANT_BULLET = re.compile(r"^(\s{0,3})[●○] (?=\S)")
_TOOL = re.compile(r"^\s{0,3}[●○] (?:[A-Z][A-Za-z]+|mcp__\w+)\(")
_THOUGHT = re.compile(r"^\s{0,3}[▸▾] ?Thought\b")
_END = re.compile(r"^\s{0,2}(?:✻|✽|※|◆ |⎿|⚠ |\[process exited)")
_ACTIVITY = re.compile(r"^  (?:⎿|Ran \d|Read \d|Searched for|Searched \d|Created PR|Did not run|Edited \d|Wrote \d|Listed \d|Loaded \w)")
_LABEL = re.compile(
    r"^(?:#{1,3} |\*\*)?(You said|You|User|Human|Operator|Me|ChatGPT said|ChatGPT|Copilot said|Copilot|Gemini said|Gemini|"
    r"Claude|Assistant|AI|Model|System)(?:\*\*)?(:)?(?:\*\*)?\s*(.*)$"
)
_USER_WORDS = {"you said", "you", "user", "human", "operator", "me"}
_BANNERS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("chrome_devtools_ai", re.compile(r"Exported Chat from Chrome DevTools AI")),
    ("claude_code", re.compile(r"Claude Code v\d")),
    ("antigravity_cli", re.compile(r"Antigravity CLI \d|Gemini (?:Carbon|Helium)|^▄▀▀▄")),
    ("mistral_vibe", re.compile(r"Mistral Vibe v\d")),
    ("gemini_web", re.compile(r"^Conversation with Gemini\s*$")),
    ("perplexity", re.compile(r"perplexity\.ai/|frontend-cdn\.perplexity")),
    ("notebooklm", re.compile(r"add_2 Create notebook")),
)
_HEADING_ASK = re.compile(
    r"^# (?:enhance|add|show|check|map|review|walk|draft|verify|write|make|build|create|fix|explain|compare|test|run|find|"
    r"update|summari[sz]e|rewrite|expand|list|give|turn|convert|what|why|how|can|please)\b", re.IGNORECASE)


@dataclass
class Turn:
    turn_id: str
    role: str  # user | assistant | tool | system | unattributed
    fmt: str
    start: int  # 1-based, inclusive, in the original file
    end: int
    text: str
    sha256: str  # digest of the unredacted original lines
    gaps: list[dict[str, Any]] = field(default_factory=list)
    copy_of: str | None = None
    copies: list[dict[str, Any]] = field(default_factory=list)
    nested: bool = False
    marked_by: str = "rule"  # or "analyst", from a break supplied with --notes


def _prev_nonblank(lines: list[str], i: int, back: int = 6) -> str:
    for j in range(i - 1, max(-1, i - 1 - back), -1):
        if lines[j].strip():
            return lines[j]
    return ""


def _perplexity_marks(lines: list[str]) -> set[int]:
    """`---`, blank, `# short request` repeated at least three times is a Perplexity-style export."""
    marks = set()
    fence = False
    for i, line in enumerate(lines):
        if line.lstrip().startswith("```"):
            fence = not fence
        if not fence and _HEADING_ASK.match(line) and _prev_nonblank(lines, i, 3).strip() == "---":
            marks.add(i)
    return marks if len(marks) >= 3 else set()


def _jsonl(src: Source) -> list[Turn] | None:
    """Claude Code / OpenAI-style `role` + `content` rows and HORUS `*.protocol.jsonl` journals."""
    rows: list[tuple[int, str, str]] = []
    seen = bad = 0
    for n, line in enumerate(src.raw_lines, 1):
        if not line.strip():
            continue
        seen += 1
        try:
            row = json.loads(line)
        except (ValueError, RecursionError):
            bad += 1
            continue
        if not isinstance(row, dict):
            bad += 1
            continue
        if row.get("schema_version") == "horus.protocol.v1":
            kind, body = row.get("event_type"), row.get("payload") if isinstance(row.get("payload"), dict) else {}
            role = {"message.submitted": "user", "message.completed": "assistant", "tool.completed": "tool"}.get(str(kind))
            text = body.get("text") or body.get("content") or body.get("output") or body.get("summary")
        else:
            msg = row.get("message") if isinstance(row.get("message"), dict) else row
            role, text = msg.get("role"), msg.get("content")
            if isinstance(text, list):
                parts = [p for p in text if isinstance(p, dict)]
                if role == "user" and parts and all(p.get("type") == "tool_result" for p in parts):
                    role = "tool"
                text = "\n".join(str(p.get("text") or p.get("content") or "") for p in parts)
        if role in ("user", "assistant", "tool", "system") and isinstance(text, str) and text.strip():
            rows.append((n, role, text))
    if not rows or seen < 2 or bad > seen // 2:
        return None
    turns = []
    for k, (n, role, text) in enumerate(rows, 1):
        clean, found = redact_lines(text.split("\n"))
        src.findings.extend({**f, "line": n} for f in found if f["kind"] not in {x["kind"] for x in src.findings if x["line"] == n})
        turns.append(Turn(f"{src.doc_id}/T{k:04d}", role, "jsonl", n, n, "\n".join(clean),
                          hashlib.sha256(text.encode("utf-8", "replace")).hexdigest(), find_gaps(clean)))
    return turns


def split_turns(src: Source, breaks: list[dict[str, Any]] | None = None) -> list[Turn]:
    """`breaks` are lines a person has read and labelled, for places where a paste carries no marker."""
    if src.status != "PARSED":
        return []
    if src.raw_lines and src.raw_lines[0].lstrip().startswith("{") and (rows := _jsonl(src)) is not None:
        return rows
    lines = src.lines
    headings = _perplexity_marks(lines)
    manual = {int(b["line"]) - 1: b for b in breaks or [] if 0 < int(b["line"]) <= len(lines)}
    # (index, role, fmt, nested); every line belongs to the last mark at or before it.
    marks: list[tuple[int, str, str, bool]] = [(0, "unattributed", "unknown", False)]
    banner = "unknown"
    fence = locked = False
    title: int | None = None
    labels = sum(1 for ln in lines if (m := _LABEL.match(ln)) and (m.group(2) or not m.group(3)) and ln[:1] in "#*YUHOMCAG")

    def mark(i: int, role: str, fmt: str, nested: bool = False) -> None:
        if marks[-1][0] == i:
            marks[-1] = (i, role, fmt, nested)
        elif marks[-1][1:3] != (role, fmt) or role == "user":
            marks.append((i, role, fmt, nested))

    for i, line in enumerate(lines):
        role = marks[-1][1]
        for name, pat in _BANNERS:
            if pat.search(line) and banner != name and not (role == "user" and name != "chrome_devtools_ai"):
                banner = name
                if name in ("chrome_devtools_ai", "gemini_web"):
                    mark(i, "unattributed", name)
                    title = i if name == "gemini_web" else None
        if i in manual:
            banner = str(manual[i].get("fmt") or "unknown")
            marks.append((i, str(manual[i].get("role") or "unattributed"), banner, False))
            if marks[0][0] == i:
                marks.pop(0)
            fence = False
            title = None
            locked = marks[-1][1] == "user"  # the reader also marks where this prompt ends
            continue
        if locked or not line.strip():
            continue
        if title is not None and i > title:
            # A copied Gemini page names itself, then shows the first request. Later ones carry no marker.
            if len(line.split()) >= 3:  # one or two words are an attachment chip or a page control
                mark(i, "user", "gemini_web")
                marks.append((i + 1, "unattributed", "gemini_web", False))
            title = None
            continue
        if line.lstrip().startswith("```"):
            fence = not fence
        if _UI_HINT.match(line):
            mark(i, "system", marks[-1][2])
        elif _CLAUDE_USER.match(line):
            mark(i, "user", "claude_code")
        elif (m := _ANGLE_USER.match(line)) and (
            _RULE.match(prev := _prev_nonblank(lines, i)) or prev.lstrip().startswith("? ")
        ):
            mark(i, "user", "angle_prompt", nested=len(m.group(1)) > 0)
        elif _TOOL.match(line):
            mark(i, "tool", marks[-1][2] if marks[-1][2] != "unknown" else banner)
        elif _ASSISTANT_BULLET.match(line) or _THOUGHT.match(line):
            mark(i, "assistant", marks[-1][2] if marks[-1][2] != "unknown" else banner)
        elif role == "user" and marks[-1][2] in ("claude_code", "angle_prompt") and i > marks[-1][0]:
            # The prompt box indents continuation lines; output and prose start elsewhere.
            if _ACTIVITY.match(line) or _END.match(line):
                mark(i, "tool", marks[-1][2])
            elif not line[0].isspace() and marks[-1][2] == "claude_code":
                mark(i, "assistant", marks[-1][2])
            elif _RULE.match(line):
                mark(i, "unattributed", marks[-1][2])
        elif i in headings:
            mark(i, "user", "perplexity")
        elif role == "user" and marks[-1][2] == "perplexity" and i > marks[-1][0]:
            mark(i, "assistant", "perplexity")
        elif not fence and labels >= 2 and (m := _LABEL.match(line)) and (m.group(2) or not m.group(3)):
            who = "user" if m.group(1).lower() in _USER_WORDS else "system" if m.group(1) == "System" else "assistant"
            mark(i, who, "chrome_devtools_ai" if banner == "chrome_devtools_ai" else "labelled")

    turns = []
    for k, (i, role, fmt, nested) in enumerate(marks):
        end = marks[k + 1][0] if k + 1 < len(marks) else len(lines)
        body = lines[i:end]
        if not any(x.strip() for x in body):
            continue
        raw = "\n".join(src.raw_lines[i:end]) if src.raw_lines else "\n".join(body)
        text = "\n".join(x.rstrip() for x in body).strip("\n")
        if role == "user":
            text = _prompt_text(text, fmt)
            if not text:
                continue
        turns.append(Turn(f"{src.doc_id}/T{len(turns) + 1:04d}", role, fmt, i + 1, end, text,
                          hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest(),
                          [g for g in src.gaps if i + 1 <= g["line"] <= end] if role == "user" else [], nested=nested,
                          marked_by="analyst" if i in manual else "rule"))
    return turns


def _prompt_text(text: str, fmt: str) -> str:
    """The operator's words without the marker and the box indent."""
    if fmt == "claude_code":
        text = _CLAUDE_USER.sub("", text, count=1)
    elif fmt == "angle_prompt":
        text = _RULE.sub("", _ANGLE_USER.sub("", text, count=1), count=1)
    elif fmt == "perplexity":
        return text.removeprefix("# ").strip()
    else:
        first, _, rest = text.partition("\n")
        m = _LABEL.match(first)
        return ((m.group(3) if m else first) + "\n" + rest).strip()
    rows = text.split("\n")
    pads = [len(r) - len(r.lstrip()) for r in rows[1:] if r.strip()]
    cut = min(pads, default=0)
    return "\n".join([rows[0].strip(), *(r[cut:].rstrip() for r in rows[1:])]).strip()


# ---- pasted copies -------------------------------------------------------------------------------

_WORD = re.compile(r"[a-z0-9]+")
_ENTITY = re.compile(r"&#?\w{2,6};")  # one export of a chat escapes spaces, another does not


def _words(text: str) -> list[str]:
    return _WORD.findall(_ENTITY.sub(" ", text).replace("\\_", "_").lower())


def _norm(text: str) -> str:
    return " ".join(_words(text))


def _shingles(text: str, size: int = 8, limit: int = 4000) -> set[int]:
    words = _words(text)[:limit]
    return {hash(tuple(words[i:i + size])) for i in range(max(0, len(words) - size + 1))}


def reply_end(turns: list[Turn], i: int) -> int:
    """Index after the last turn that answers prompt `i`: the next prompt, another conversation or the file end stops it."""
    doc = turns[i].turn_id.partition("/")[0]
    j = i + 1
    while j < len(turns) and turns[j].role != "user" and turns[j].turn_id.startswith(doc):
        if turns[j].marked_by == "analyst" and (turns[j].role, turns[j].fmt) != ("assistant", turns[i].fmt):
            break
        j += 1
    return j


def mark_copies(turns: list[Turn], *, threshold: float = 0.5) -> int:
    """Find exchanges that appear again because scrollback was exported or pasted more than once.

    Pass the turns of several files together to find the same exchange saved twice.
    The same short prompt ("retry") can be typed many times, so equal words are not enough: the reply
    must match too. An exchange with almost no reply counts as a copy only between two exchanges that
    are copies of the originals on either side of it. The first appearance is kept as the original.
    """
    asks = [i for i, t in enumerate(turns) if t.role == "user"]
    stops = [reply_end(turns, i) for i in asks]
    info = []
    for i, stop in zip(asks, stops):
        prompt = turns[i].text
        info.append((_norm(prompt)[:160], _shingles(prompt), _shingles("\n".join(t.text for t in turns[i + 1:stop]))))
    first: dict[str, list[int]] = {}
    origin: list[int | None] = [None] * len(asks)

    def overlap(a: set[int], b: set[int]) -> float:
        return len(a & b) / min(len(a), len(b)) if a and b else 0.0

    for k, (key, words, reply) in enumerate(info):
        for j in first.get(key[:40], []):
            jkey, jwords, jreply = info[j]
            same_ask = key == jkey or key.startswith(jkey) or jkey.startswith(key) or overlap(words, jwords) >= threshold
            if same_ask and min(len(reply), len(jreply)) >= 5 and overlap(reply, jreply) >= threshold:
                origin[k] = j
                break
        if origin[k] is None:
            first.setdefault(key[:40], []).append(k)
    # An exchange with no usable reply is a copy when it sits beside a copy exactly as its original did.
    for step, order in ((1, range(len(asks) - 2, -1, -1)), (-1, range(1, len(asks)))):
        for k in order:
            beside = origin[k + step]
            if origin[k] is not None or beside is None or not 0 <= beside - step < k:
                continue
            j = beside - step
            thin = min(len(info[k][2]), len(info[j][2])) < 5
            if origin[j] is None and info[j][0] == info[k][0] and (thin or len(info[k][0]) >= 40):
                origin[k] = j
    count = 0
    for k, j in enumerate(origin):
        if j is None:
            continue
        base = turns[asks[j]]
        turns[asks[k]].copy_of = base.turn_id
        base.copies.append({"turn_id": turns[asks[k]].turn_id, "start": turns[asks[k]].start,
                            "end": turns[asks[k]].end, "reply_words": len(info[k][2])})
        count += 1
        for t in turns[asks[k] + 1:stops[k]]:
            t.copy_of = base.turn_id
    return count


def repeated_lines(lines: list[str], min_words: int = 6) -> int:
    """Non-trivial lines whose words already appeared earlier in the same file."""
    seen: set[str] = set()
    again = 0
    for line in lines:
        key = _norm(line)
        if key.count(" ") + 1 < min_words:
            continue
        if key in seen:
            again += 1
        seen.add(key)
    return again
