# Copyright (c) 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""OpenAI/Codex ``*** Begin Patch`` parser and pure-Python applier.

Directly adapted from ``Aider-AI/aider`` (commit ``5dc9490bb35f``,
``Apache-2.0``), ``aider/coders/patch_coder.py``.
Modifications for HORUS:
- Decoupled from Aider's ``Coder`` base class so parsing and applying operate
  purely on strings and a caller-provided file reader.
- Pre-strips local-model reasoning tags via ``strip_all_reasoning_blocks``.
- Refuses a section that fits several places instead of taking the first one. ``@@`` narrows the
  search to the code after that line, and a repeated ``@@`` line counts as several places.
- Splits on ``\\n`` only and keeps a missing final newline, so untouched lines stay unchanged.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from horus.assimilated.aider_reasoning import strip_all_reasoning_blocks
from horus.assimilated.opencode_edit_hints import describe_location
from horus.assimilated.vibe_io import split_lines_verbatim


class DiffError(ValueError):
    """Problem detected while parsing or applying a ``*** Begin Patch`` block."""


class ActionType(str, Enum):
    ADD = "Add"
    DELETE = "Delete"
    UPDATE = "Update"


@dataclass
class Chunk:
    orig_index: int = -1
    del_lines: list[str] = field(default_factory=list)
    ins_lines: list[str] = field(default_factory=list)


@dataclass
class PatchAction:
    type: ActionType
    path: str
    new_content: str | None = None
    chunks: list[Chunk] = field(default_factory=list)
    move_path: str | None = None


@dataclass
class Patch:
    actions: dict[str, PatchAction] = field(default_factory=dict)
    fuzz: int = 0


def _norm(line: str) -> str:
    return line.rstrip("\r")


def find_context_core(lines: list[str], context: list[str], start: int) -> tuple[int, int]:
    if not context:
        return start, 0
    for i in range(start, len(lines) - len(context) + 1):
        if lines[i : i + len(context)] == context:
            return i, 0
    norm_context = [s.rstrip() for s in context]
    for i in range(start, len(lines) - len(context) + 1):
        if [s.rstrip() for s in lines[i : i + len(context)]] == norm_context:
            return i, 1
    norm_context_strip = [s.strip() for s in context]
    for i in range(start, len(lines) - len(context) + 1):
        if [s.strip() for s in lines[i : i + len(context)]] == norm_context_strip:
            return i, 100
    return -1, 0


def _matching_places(lines: list[str], context: list[str], scopes: list[int], *, scoped: bool) -> list[int]:
    """Rows where `context` fits: every one, or the first after each `@@` position."""
    found: list[tuple[int, int]] = []
    for n, start in enumerate(scopes):
        limit = scopes[n + 1] if n + 1 < len(scopes) else len(lines)
        row, fuzz = find_context_core(lines, context, start)
        while row != -1 and row < limit:
            found.append((fuzz, row))
            if scoped:
                break
            row, fuzz = find_context_core(lines, context, row + 1)
    # A looser match elsewhere does not compete with an exact one.
    strictest = min((fuzz for fuzz, _ in found), default=0)
    return sorted({row for fuzz, row in found if fuzz == strictest})


def find_context(lines: list[str], context: list[str], start: int, eof: bool) -> tuple[int, int]:
    if eof:
        if len(lines) >= len(context):
            new_index, fuzz = find_context_core(lines, context, len(lines) - len(context))
            if new_index != -1:
                return new_index, fuzz
        new_index, fuzz = find_context_core(lines, context, start)
        return new_index, fuzz + 10_000
    return find_context_core(lines, context, start)


def peek_next_section(lines: list[str], index: int) -> tuple[list[str], list[Chunk], int, bool]:
    context_lines: list[str] = []
    del_lines: list[str] = []
    ins_lines: list[str] = []
    chunks: list[Chunk] = []
    mode = "keep"
    start_index = index

    while index < len(lines):
        line = lines[index]
        norm_line = _norm(line)
        if norm_line.startswith(
            (
                "@@",
                "*** End Patch",
                "*** Update File:",
                "*** Delete File:",
                "*** Add File:",
                "*** End of File",
            )
        ) or norm_line == "***":
            break
        if norm_line.startswith("***"):
            raise DiffError(f"Invalid patch line found in update section: {line}")

        index += 1
        last_mode = mode
        if line.startswith("+"):
            mode = "add"
            line_content = line[1:]
        elif line.startswith("-"):
            mode = "delete"
            line_content = line[1:]
        elif line.startswith(" "):
            mode = "keep"
            line_content = line[1:]
        elif line.strip() == "":
            mode = "keep"
            line_content = ""
        else:
            raise DiffError(f"Invalid line prefix in update section: {line}")

        if mode == "keep" and last_mode != "keep":
            if del_lines or ins_lines:
                chunks.append(
                    Chunk(
                        orig_index=len(context_lines) - len(del_lines),
                        del_lines=del_lines,
                        ins_lines=ins_lines,
                    )
                )
            del_lines, ins_lines = [], []

        if mode == "delete":
            del_lines.append(line_content)
            context_lines.append(line_content)
        elif mode == "add":
            ins_lines.append(line_content)
        elif mode == "keep":
            context_lines.append(line_content)

    if del_lines or ins_lines:
        chunks.append(
            Chunk(
                orig_index=len(context_lines) - len(del_lines),
                del_lines=del_lines,
                ins_lines=ins_lines,
            )
        )

    is_eof = False
    if index < len(lines) and _norm(lines[index]) == "*** End of File":
        index += 1
        is_eof = True

    if index == start_index and not is_eof:
        raise DiffError("Empty patch section found.")

    return context_lines, chunks, index, is_eof


def identify_files_needed(text: str) -> list[str]:
    paths: list[str] = []
    seen: set[str] = set()
    for line in text.splitlines():
        norm_line = _norm(line)
        for prefix in ("*** Update File: ", "*** Delete File: "):
            if norm_line.startswith(prefix):
                path = norm_line[len(prefix) :].strip()
                if path and path not in seen:
                    seen.add(path)
                    paths.append(path)
    return paths


def _parse_update_file_sections(
    lines: list[str], index: int, file_content: str
) -> tuple[PatchAction, int, int]:
    action = PatchAction(type=ActionType.UPDATE, path="")
    orig_lines = split_lines_verbatim(file_content)
    current_file_index = 0
    total_fuzz = 0

    while index < len(lines):
        norm_line = _norm(lines[index])
        if norm_line.startswith(
            ("*** End Patch", "*** Update File:", "*** Delete File:", "*** Add File:")
        ):
            break
        scope_lines: list[str] = []
        while index < len(lines) and _norm(lines[index]).startswith("@@"):
            scope_line_content = lines[index][len("@@") :].strip()
            if scope_line_content:
                scope_lines.append(scope_line_content)
            index += 1

        scopes = [current_file_index]
        if scope_lines:
            scopes = [
                i + len(scope_lines)
                for i in range(current_file_index, len(orig_lines) - len(scope_lines) + 1)
                if [_norm(line).strip() for line in orig_lines[i : i + len(scope_lines)]] == scope_lines
            ]
            if not scopes:
                raise DiffError(f"Could not find scope context: {' / '.join(scope_lines)}")
            current_file_index = scopes[0]

        context_block, chunks_in_section, next_index, is_eof = peek_next_section(lines, index)
        found_index, fuzz = find_context(orig_lines, context_block, current_file_index, is_eof)
        total_fuzz += fuzz
        if found_index == -1:
            raise DiffError(
                f"Could not find patch context starting near line {current_file_index + 1}"
            )
        if context_block and not is_eof:
            places = _matching_places(orig_lines, context_block, scopes, scoped=bool(scope_lines))
            if len(places) > 1:
                named = "; ".join(describe_location(file_content, row) for row in places[:5])
                raise DiffError(
                    f"ambiguous patch context: matches {len(places)} places. Nothing was changed. Add "
                    f"surrounding lines or an `@@` line that occurs once. Candidates: {named}"
                )
        for chunk in chunks_in_section:
            chunk.orig_index += found_index
            action.chunks.append(chunk)
        current_file_index = found_index + len(context_block)
        index = next_index

    return action, index, total_fuzz


def _parse_add_file_content(lines: list[str], index: int) -> tuple[PatchAction, int]:
    added_lines: list[str] = []
    while index < len(lines):
        line = lines[index]
        norm_line = _norm(line)
        if norm_line.startswith(
            ("*** End Patch", "*** Update File:", "*** Delete File:", "*** Add File:")
        ):
            break
        if not line.startswith("+"):
            if norm_line.strip() == "":
                added_lines.append("")
            else:
                raise DiffError(f"Invalid Add File line (missing '+'): {line}")
        else:
            added_lines.append(line[1:])
        index += 1
    content = "\n".join(added_lines)
    if added_lines:
        content += "\n"
    return PatchAction(type=ActionType.ADD, path="", new_content=content), index


def parse_patch_blocks(
    text: str,
    read_file: Callable[[str], str],
) -> list[PatchAction]:
    """Parse ``*** Begin Patch ... *** End Patch`` blocks into ``PatchAction`` objects."""
    clean = strip_all_reasoning_blocks(text or "")
    if "*** Begin Patch" not in clean and not any(
        _norm(ln).startswith(("*** Update File:", "*** Add File:", "*** Delete File:"))
        for ln in clean.splitlines()
    ):
        return []

    lines = clean.splitlines()
    start_index = 0
    for idx, ln in enumerate(lines):
        if _norm(ln).startswith("*** Begin Patch"):
            start_index = idx + 1
            break

    needed = identify_files_needed(clean)
    current_files: dict[str, str] = {}
    for rel_path in needed:
        current_files[rel_path] = read_file(rel_path)

    patch = Patch()
    index = start_index
    fuzz_accumulator = 0
    while index < len(lines):
        line = lines[index]
        norm_line = _norm(line)
        if norm_line == "*** End Patch":
            break
        if norm_line.startswith("*** Update File: "):
            path = norm_line[len("*** Update File: ") :].strip()
            index += 1
            if not path:
                raise DiffError("Update File action missing path.")
            move_to = None
            if index < len(lines) and _norm(lines[index]).startswith("*** Move to: "):
                move_to = _norm(lines[index])[len("*** Move to: ") :].strip()
                index += 1
            file_content = current_files[path]
            existing = patch.actions.get(path)
            if existing is not None:
                if existing.type != ActionType.UPDATE:
                    raise DiffError(f"Conflicting actions for file: {path}")
                new_action, index, fuzz = _parse_update_file_sections(lines, index, file_content)
                existing.chunks.extend(new_action.chunks)
                if move_to:
                    existing.move_path = move_to
                fuzz_accumulator += fuzz
            else:
                action, index, fuzz = _parse_update_file_sections(lines, index, file_content)
                action.path = path
                action.move_path = move_to
                patch.actions[path] = action
                fuzz_accumulator += fuzz
            continue
        if norm_line.startswith("*** Delete File: "):
            path = norm_line[len("*** Delete File: ") :].strip()
            index += 1
            if not path:
                raise DiffError("Delete File action missing path.")
            patch.actions[path] = PatchAction(type=ActionType.DELETE, path=path)
            continue
        if norm_line.startswith("*** Add File: "):
            path = norm_line[len("*** Add File: ") :].strip()
            index += 1
            if not path:
                raise DiffError("Add File action missing path.")
            action, index = _parse_add_file_content(lines, index)
            action.path = path
            patch.actions[path] = action
            continue
        if not norm_line.strip():
            index += 1
            continue
        if norm_line.startswith("```"):
            index += 1
            continue
        raise DiffError(f"Unknown or misplaced line while parsing patch: {line}")

    patch.fuzz = fuzz_accumulator
    return list(patch.actions.values())


def apply_update_action(text: str, action: PatchAction) -> str:
    """Apply parsed ``Chunk`` updates from ``action`` onto ``text``."""
    if action.type is not ActionType.UPDATE:
        raise DiffError("apply_update_action called with non-update action")
    orig_lines = split_lines_verbatim(text)
    dest_lines: list[str] = []
    current_idx = 0
    for chunk in sorted(action.chunks, key=lambda c: c.orig_index):
        if chunk.orig_index < current_idx:
            raise DiffError(f"{action.path}: Overlapping or out-of-order chunk detected.")
        dest_lines.extend(orig_lines[current_idx : chunk.orig_index])
        num_del = len(chunk.del_lines)
        actual_deleted = orig_lines[chunk.orig_index : chunk.orig_index + num_del]
        if [_norm(s).strip() for s in chunk.del_lines] != [_norm(s).strip() for s in actual_deleted]:
            raise DiffError(
                f"{action.path}: Mismatch applying patch near line {chunk.orig_index + 1}."
            )
        dest_lines.extend(chunk.ins_lines)
        current_idx = chunk.orig_index + num_del
    dest_lines.extend(orig_lines[current_idx:])
    result = "\n".join(dest_lines)
    if dest_lines and (text.endswith("\n") or not text):
        result += "\n"
    return result
