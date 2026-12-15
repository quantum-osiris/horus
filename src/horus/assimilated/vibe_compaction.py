# Copyright 2025 Mistral AI
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Conversation compaction and tool-adjacency helpers.

Directly adapted from ``mistralai/mistral-vibe`` ``v2.25.5`` (commit
``c069ffa1e12f``, ``Apache-2.0``):
- ``vibe/core/compaction/context.py``
- ``vibe/core/utils/tokens.py``

Modifications for HORUS:
- Converted message objects from Vibe Pydantic ``LLMMessage`` instances to
  OpenAI/Ollama message dictionaries so ``horus.engine`` retains a stdlib-only core.
- Added ``drop_oldest_intermediate_round`` to preserve both ``messages[0]``
  (system prompt) AND ``messages[1]`` (initial ``# Objective`` + repo map) during
  agent loop compaction.
"""

from __future__ import annotations

import math
import re
from typing import Any, Sequence

_APPROX_BYTES_PER_TOKEN = 4
_TRUNCATION_MARKER = "\n\n[... truncated ...]\n\n"

_SUMMARY_OPEN = "<summary>"
_SUMMARY_CLOSE = "</summary>"
_SUMMARY_RE = re.compile(
    rf"{re.escape(_SUMMARY_OPEN)}(.*?){re.escape(_SUMMARY_CLOSE)}", re.DOTALL
)


def approx_token_count(text: str) -> int:
    """Approximate token count (~4 bytes per token)."""
    return math.ceil(len(text) / _APPROX_BYTES_PER_TOKEN)


def truncate_middle_to_tokens(text: str, max_tokens: int) -> str:
    """Shrink ``text`` to fit in ``max_tokens`` by dropping the middle."""
    if max_tokens <= 0:
        return ""
    max_chars = max_tokens * _APPROX_BYTES_PER_TOKEN
    if len(text) <= max_chars:
        return text
    available = max_chars - len(_TRUNCATION_MARKER)
    if available <= 0:
        return text[:max_chars]
    head = available // 2
    tail = available - head
    return text[:head] + _TRUNCATION_MARKER + text[-tail:]


def extract_summary(text: str) -> str | None:
    """Extract content enclosed in ``<summary>...</summary>`` tags if non-empty."""
    match = _SUMMARY_RE.search(text or "")
    if match is None:
        return None
    return match.group(1).strip() or None


def drop_oldest_round(messages: Sequence[dict[str, Any]]) -> list[dict[str, Any]] | None:
    """Return copy of ``messages`` without the oldest post-system round.

    Preserves the opening system prompt (index 0) and drops the first full
    user-prompt + assistant/tool-response exchange so tool-call / tool-result pairs
    are never split. Returns ``None`` when only the system prompt and latest round remain.
    """
    if len(messages) <= 2:
        return None
    index = 1 if messages[0].get("role") == "system" else 0
    while index < len(messages) and messages[index].get("role") == "user":
        index += 1
    while index < len(messages) and messages[index].get("role") != "user":
        index += 1
    if index >= len(messages):
        return None
    head = [messages[0]] if messages[0].get("role") == "system" else []
    return [*head, *messages[index:]]


def drop_oldest_intermediate_round(
    messages: Sequence[dict[str, Any]],
) -> list[dict[str, Any]] | None:
    """Drop the oldest intermediate round while pinning system + initial user objective.

    Preserves ``messages[0]`` (system) and ``messages[1]`` (initial user objective +
    repo map when present), dropping the oldest assistant/tool/nudge exchange after
    ``messages[1]`` so the task objective is never lost during compaction.
    """
    if len(messages) <= 3:
        return None
    start_pin = 2 if (
        messages[0].get("role") == "system" and messages[1].get("role") == "user"
    ) else (1 if messages[0].get("role") == "system" else 0)
    if start_pin >= len(messages) - 1:
        return None

    index = start_pin
    while index < len(messages) and messages[index].get("role") == "user":
        index += 1
    while index < len(messages) and messages[index].get("role") != "user":
        index += 1
    if index >= len(messages):
        return None
    return [*messages[:start_pin], *messages[index:]]


def reorder_for_tool_adjacency(
    messages: Sequence[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Move messages that fell between an assistant ``tool_calls`` turn and its tool results."""
    result: list[dict[str, Any]] = []
    index = 0
    total = len(messages)
    while index < total:
        message = messages[index]
        result.append(message)
        index += 1
        if message.get("role") != "assistant":
            continue
        tool_calls = message.get("tool_calls") or []
        if not isinstance(tool_calls, list) or not tool_calls:
            continue
        pending = {
            str(tc.get("id"))
            for tc in tool_calls
            if isinstance(tc, dict) and tc.get("id") is not None
        }
        if not pending:
            continue
        displaced: list[dict[str, Any]] = []
        while index < total and pending:
            following = messages[index]
            index += 1
            call_id = following.get("tool_call_id")
            if following.get("role") == "tool" and call_id is not None and str(call_id) in pending:
                result.append(following)
                pending.discard(str(call_id))
            else:
                displaced.append(following)
        if displaced:
            result.extend(reorder_for_tool_adjacency(displaced))
    return result
