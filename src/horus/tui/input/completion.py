# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Repository `@` file/symbol, `/` slash command, and `#` task completion under `SafePathGuard`.

Adapted from:
- `earendil-works/pi` (`0799481f2d4e`, MIT) `autocomplete.ts`: safe quoting of paths beginning
  with `!` or `/` so completed paths cannot be misparsed as shell/slash commands.
- `anomalyco/opencode` (`99632c6fec34`, MIT) `autocomplete.tsx`: subsequence fuzzy scoring.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

from horus.assimilated.vibe_io import read_safe
from horus.configuration.enforcement import active_restrictions
from horus.configuration.settings import load_settings
from horus.quality.procedures import index_repository, list_project_files, not_a_project
from horus.security import SafePathError, SafePathGuard, is_forbidden_secret_name

if TYPE_CHECKING:
    from horus.tui.input.composer import ComposerState
    from horus.tui.runtime import HorusRuntimeController

_AT_REF_RE = re.compile(r'(?<!\w)@(?:"([^"\n]+)"|([\w./:\\+-]+))')


def _fuzzy_score(query: str, candidate: str) -> int | None:
    if not query:
        return 0
    q = query.lower()
    c = candidate.lower()
    if c.startswith(q):
        return 1000 - len(c)
    if q in c:
        return 600 - c.index(q) * 2 - len(c)
    # Subsequence match
    qi = 0
    gaps = 0
    for ch in c:
        if qi < len(q) and ch == q[qi]:
            qi += 1
        elif qi > 0:
            gaps += 1
    if qi == len(q):
        return 200 - gaps
    return None


def rank(token: str, options: Sequence[str], *, limit: int = 12) -> list[str]:
    """The options that match what was typed, best first."""
    scored = [(score, option) for option in options if (score := _fuzzy_score(token, option)) is not None]
    return [option for _, option in sorted(scored, key=lambda x: (-x[0], x[1]))][:limit]


def _safe_completion_token(rel_path: str) -> str:
    if rel_path.startswith("!"):
        return f"./{rel_path}"
    if " " in rel_path:
        return f'"{rel_path}"'
    return rel_path


def complete_slash_command(prefix: str, registered_commands: Sequence[str], *, limit: int = 12) -> list[str]:
    """Fuzzy-complete `/command` names sorted by prefix priority."""
    q = prefix.strip()
    if not q.startswith("/"):
        q = "/" + q
    scored: list[tuple[int, str]] = []
    for cmd in registered_commands:
        sc = _fuzzy_score(q, cmd)
        if sc is not None:
            scored.append((sc, cmd))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [c for _, c in scored[:limit]]


def complete_at_reference(
    prefix: str,
    workspace: str | Path,
    *,
    include_symbols: bool = True,
    limit: int = 15,
) -> list[str]:
    """Complete `@file` and `@file:symbol` references while excluding secret & out-of-root paths."""
    ws = Path(workspace).expanduser().resolve()
    raw_q = prefix.lstrip("@").strip()
    scored: list[tuple[int, str]] = []

    # One bounded read of the tree: the index when symbols are wanted, else just the file list.
    # Symbols are never parsed in a home folder: that is every project at once.
    restrictions = active_restrictions()
    if restrictions.refusal(tool="read_file"):
        return []
    # The symbol index reads whole files before filtering. Under a profile use names only.
    want_symbols = (include_symbols and not restrictions.active
                    and (":" in raw_q or len(raw_q) >= 2) and not not_a_project(ws))
    idx = index_repository(ws) if want_symbols else None
    rels = idx["files"] if idx is not None else [rel for rel, _ in list_project_files(ws)[0]]
    for rel in rels:
        if is_forbidden_secret_name(rel) or restrictions.refusal(tool="read_file", path=rel):
            continue
        tok = "@" + _safe_completion_token(rel)
        sc = _fuzzy_score(raw_q, rel)
        if sc is not None:
            scored.append((sc, tok))

    if idx is not None:
        for rel, info in (idx.get("python_symbols") or {}).items():
            if is_forbidden_secret_name(rel):
                continue
            for sym in [*(info.get("classes") or []), *(info.get("functions") or [])]:
                cand = f"{rel}:{sym}"
                sc = _fuzzy_score(raw_q, cand)
                if sc is not None:
                    scored.append((sc - 15, f"@{cand}"))

    scored.sort(key=lambda item: (-item[0], item[1]))
    return [tok for _, tok in scored[:limit]]


def complete_task_reference(prefix: str, tasks: Sequence[dict[str, Any]], *, limit: int = 10) -> list[str]:
    """Complete `#task_id` references against active/scheduled tasks."""
    q = prefix.lstrip("#").strip()
    scored: list[tuple[int, str]] = []
    for t in tasks:
        tid = str(t.get("task_id") or "")
        if not tid:
            continue
        sc = _fuzzy_score(q, tid)
        if sc is not None:
            scored.append((sc, f"#{tid}"))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [tok for _, tok in scored[:limit]]


def complete_at_cursor(composer: ComposerState, controller: HorusRuntimeController) -> tuple[str, list[str]]:
    """The word before the cursor, and what it could become."""
    from horus.tui.commands.registry import command_arguments, list_command_names

    before = composer.buffer[composer.row][: composer.col]
    word = re.search(r'(?:@"[^"]*|\S*)\Z', before)
    token = word.group() if word else ""
    if token.startswith("@"):
        if not load_settings().get("appearance.file_autocomplete"):
            return token, []
        return token, complete_at_reference(token.replace('"', ""), controller.repo)
    if token.startswith("#"):
        return token, complete_task_reference(token, controller.state.tasks)
    if composer.active_mode() == "slash" and composer.row == 0:
        if token == before:
            return token, complete_slash_command(token, list_command_names())
        return token, rank(token, command_arguments(before.split()[0], controller))
    if composer.is_empty():
        return "", complete_slash_command("/", list_command_names(), limit=8)
    return token, []


def expand_safe_file_references(text: str, workspace: str | Path) -> tuple[str, list[str], list[str]]:
    """Expand `@path` or `@path:symbol` safely via `SafePathGuard`, returning `(expanded, attached, blocked)`."""
    ws = Path(workspace).expanduser().resolve()
    guard = SafePathGuard(ws)
    attached: list[str] = []
    blocked: list[str] = []
    blocks: list[str] = []
    seen: set[str] = set()

    for m in _AT_REF_RE.finditer(text or ""):
        token = m.group(1) or m.group(2).rstrip(".:")  # a sentence may end right after the name
        if token in seen:
            continue
        seen.add(token)
        rel_part, sym_part = (token.split(":", 1) if ":" in token else (token, ""))
        try:
            resolved = guard.resolve_safe(rel_part, allow_nonexistent=False)
        except SafePathError as exc:
            blocked.append(f"@{rel_part} ({exc})")
            continue
        except OSError as exc:
            # allow_nonexistent=False resolves strictly, so a missing path raises FileNotFoundError
            # (an OSError, not SafePathError); report it as unavailable instead of raising.
            reason = "not found" if isinstance(exc, FileNotFoundError) else str(exc)
            blocked.append(f"@{rel_part} ({reason})")
            continue
        if not resolved.is_file():
            blocked.append(f"@{rel_part} (not found)")
            continue
        rel_posix = resolved.relative_to(ws).as_posix()
        restrictions = active_restrictions()
        if any(restrictions.refusal(tool="read_file", path=p) for p in (rel_part, rel_posix)):
            blocked.append(f"@{rel_part} (restricted by profile)")
            continue
        try:
            body = read_safe(resolved).text[:8000]
        except OSError as exc:
            reason = "not found" if isinstance(exc, FileNotFoundError) else str(exc)
            blocked.append(f"@{rel_part} ({reason})")
            continue
        label = f"{rel_posix}:{sym_part}" if sym_part else rel_posix
        attached.append(label)
        blocks.append(f"## Referenced: {label}\n```\n{body}\n```")

    out = str(text or "")
    if blocked:
        out += "\n\n[Blocked/Unavailable References: " + "; ".join(blocked) + "]"
    if blocks:
        out += "\n\n# Attached Repository Context\n" + "\n".join(blocks)
    return out, attached, blocked
