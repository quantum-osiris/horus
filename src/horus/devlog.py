# SPDX-License-Identifier: Apache-2.0
"""Offline review of saved chat logs. No model, tool calls, approvals or file writes."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

_ROLE = re.compile(
    r"^\s*(?:[│▌┃>]\s*)?(?:#{1,6}\s+)?(?:\*\*)?"
    r"(?P<role>user|operator|human|you(?: said)?|assistant|chatgpt(?: said)?|claude|gemini|tool|system)"
    r"(?:\*\*)?\s*(?::(?:\*\*)?\s*|$)", re.IGNORECASE,
)
_BANNER = re.compile(r"^[▐▛█\s]*(?:Mistral Vibe|Claude Code)\s+v?\d+\.\d+(?:\.\d+)*\s*$", re.IGNORECASE)
_EXPORT = re.compile(
    r"^\s*(?:BlueQubit AI|Conversation with Gemini|## Deduced user intent)\s*$",
    re.IGNORECASE,
)
_PROMPT = re.compile(r"^\s*[│▌┃]?\s*[❯›]\s+")
_USERS = {"user", "operator", "human", "you", "you said"}
_MODELS = {"assistant", "chatgpt", "chatgpt said", "claude", "gemini"}
_SECRET = re.compile(
    r"(?i)\b(?:bearer\s+|(?:[\w-]{0,80}(?:token|password|secret|api[_-]?key|access_key|database_url|sync_key|secret_key|"
    r"private_key|authorization|cookie))['\"]?\s*[:=]|[\w+.-]{1,32}://\S+@|-----BEGIN .*PRIVATE KEY)"
)
_MAX_QUOTES = 12


def is_transcript(text: str, *, document: bool = False) -> bool:
    """Conservative routing for labelled exports and terminal transcripts, not arbitrary prose."""
    from horus.tui.rendering.ansi import strip_ansi

    user = model = prompt = reply = fenced = False
    lines = strip_ansi(text).lstrip("\ufeff").splitlines()
    for index, line in enumerate(lines):
        if document and line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced:
            continue
        if len(lines) > 1 and (
            _BANNER.match(line) or (index < 5 and _EXPORT.match(line))
            or line.lstrip().startswith("› Message from @web-fetch ")
        ):
            return True
        if match := _ROLE.match(line):
            role = match["role"].lower()
            user |= role in _USERS
            model |= role in _MODELS
        if _PROMPT.match(line):
            prompt = True
        elif line.lstrip().startswith(("│ ", "● ", "⏺ ")):
            reply = True
        if (user and model) or (prompt and reply):
            return True
    return False


def protected_log(path: Path) -> bool:
    """Block edits to the archive, including the historical Backlog location, and labelled exports."""
    parts = tuple(p.casefold() for p in path.parts)
    if ("agile", "llm-chat-devlogs") in zip(parts, parts[1:]):
        return True
    if path.suffix.lower() not in {".txt", ".md", ".log"}:
        return False
    if parts[-3:-1] == ("agile", "backlog") and "coding session" in parts[-1]:
        return True
    # Recognise copies without scanning the entire repository or following paths in the log.
    if path.is_file():
        from horus.proposals.intake import MAX_INPUT_BYTES

        try:
            with path.open("rb") as stream:
                sample = stream.read(MAX_INPUT_BYTES)
        except OSError:
            return True
        return is_transcript(sample.decode("utf-8-sig", errors="replace"), document=True)
    return False


def reconstruct(data: bytes) -> dict:
    """Identify candidate operator turns. A label is never proof of authorship or a current goal."""
    from horus.proposals.intake import MAX_INPUT_BYTES, MAX_LINES, build_intake
    from horus.tui.rendering.ansi import sanitize_terminal_output

    if len(data) > MAX_INPUT_BYTES:
        raise ValueError(f"log exceeds {MAX_INPUT_BYTES} bytes")
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise ValueError("expected a UTF-8 text log") from None
    if not text.strip() or "\x00" in text:
        raise ValueError("empty or binary log")
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if lines[-1] == "":
        lines.pop()
    if len(lines) > MAX_LINES:
        raise ValueError(f"log exceeds {MAX_LINES} lines")

    # Neutralize terminal escapes first. Keep one output line per input line, even for key blocks.
    safe, private = [], False
    for line in lines:
        clean = sanitize_terminal_output(line, redact=False, tab_width=0)
        private |= "-----BEGIN " in clean and "PRIVATE KEY-----" in clean
        safe.append("[REDACTED]" if private or _SECRET.search(clean) else clean)
        if "-----END " in clean and "PRIVATE KEY-----" in clean:
            private = False
    intake = build_intake("", "\n".join(safe), provenance="saved_log")
    if intake.limit_error:
        raise ValueError(intake.limit_error)
    candidates = []
    model_turns = 0
    pending = False
    fenced = False
    inert = set(intake.inert_lines)
    for number, line in enumerate(intake.lines, 1):
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            pending = False
            continue
        if fenced or not line.strip():
            continue
        if match := _ROLE.match(line):
            role = match["role"].lower()
            model_turns += int(role in _MODELS)
            pending = role in _USERS
            line = line[match.end():]
        elif match := _PROMPT.match(line):
            pending = not line[match.end():].startswith("Message from @")
            line = line[match.end():]
        # Re-check command markers after stripping either speaker label.
        if match and line and build_intake("", line, provenance="saved_log").inert_lines:
            inert.add(number)
        if not pending or not line.strip():
            continue
        pending = False
        if number in inert:
            continue
        if "[REDACTED" not in line:
            candidates.append({"line": number, "excerpt": line.strip()[:240]})
    return {
        "schema": "horus.devlog/1",
        "source_sha256": hashlib.sha256(data).hexdigest(),
        "bytes": len(data),
        "lines": len(lines),
        "authority": "evidence_only",
        "operator_candidates": candidates[-_MAX_QUOTES:],
        "omitted_candidates": max(0, len(candidates) - _MAX_QUOTES),
        "model_turns": model_turns,
        "inert_command_lines": sorted(inert),
        "redacted_lines": sum(a != b for a, b in zip(lines, intake.lines)),
        "actions": [],
        "edit_targets": [],
    }


def render(record: dict) -> str:
    result = ["Saved conversation · read-only evidence · no actions or edits authorized",
              f"SHA-256 {record['source_sha256']} · {record['lines']} lines"]
    if record["operator_candidates"]:
        result.append("Candidate operator excerpts (unverified, oldest first)")
        for item in record["operator_candidates"]:
            result.append(f"  L{item['line']} | {item['excerpt']}")
    else:
        result.append("No reliable operator excerpt. Intent remains unresolved.")
    result.append("State the current objective and allowed target files separately.")
    return "\n".join(result)


def review(text: str) -> str:
    try:
        return render(reconstruct(text.encode("utf-8")))
    except ValueError:
        return "Conversation withheld: invalid or oversized log. No actions or edits authorized."


def review_submission(text: str, pasted: tuple[str, ...], *, proposal_allowed: bool = False) -> str:
    """Keep recognized transcripts out of dispatch, including recalled and edited pastes."""
    from horus.proposals.intake import split_submission, wants_proposal

    typed, evidence, _ = split_submission(text, pasted)
    if not is_transcript(text) and not any(is_transcript(block) for block in pasted):
        return ""
    if proposal_allowed and evidence and wants_proposal(typed, "") == "yes":
        # Only text independently typed outside a paste can opt into the existing planner.
        return ""
    return review(evidence or text)


def _run(args: argparse.Namespace) -> int:
    from horus.proposals.intake import MAX_INPUT_BYTES
    from horus.security import is_forbidden_secret_name

    try:
        if args.log == "-":
            data = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            path = Path(args.log)
            if not path.is_file() or any(is_forbidden_secret_name(p.name) for p in (path, path.resolve())):
                raise ValueError("expected a readable non-secret text file")
            with path.open("rb") as stream:
                data = stream.read(MAX_INPUT_BYTES + 1)
        record = reconstruct(data)
    except (OSError, ValueError) as exc:
        print("devlog: " + ("cannot read input" if isinstance(exc, OSError) else str(exc)), file=sys.stderr)
        return 2
    print(json.dumps(record, ensure_ascii=False, sort_keys=True) if args.json else render(record))
    return 0


def register_cli(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("devlog", help="Review a saved LLM conversation offline as read-only evidence")
    parser.add_argument("log", metavar="FILE", help="UTF-8 log or - for stdin")
    parser.add_argument("--json", action="store_true", help="emit a deterministic evidence record")
    parser.set_defaults(func=_run)
