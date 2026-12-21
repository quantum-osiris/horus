# Copyright (c) 2026 Earendil Inc.
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: MIT
"""Context overflow detection and truncated-turn tool-call rejection.

Directly ported from ``earendil-works/pi`` (commit ``0799481f2d4e``, ``MIT``):
- ``packages/ai/src/utils/overflow.ts`` (``OVERFLOW_PATTERNS``,
  ``NON_OVERFLOW_PATTERNS``, ``isContextOverflow``)
- ``packages/agent/src/agent-loop.ts`` (``failToolCallsFromTruncatedMessage``)

Modifications for HORUS:
- Translated regex tables and truncation check into stdlib Python >=3.12 helpers
  adapted to Ollama/OpenAI chat dicts (``done_reason == "length"`` /
  ``stop_reason == "length"``).
"""

from __future__ import annotations

import re
from typing import Any

OVERFLOW_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pat, re.IGNORECASE)
    for pat in (
        r"prompt (?:is )?too long",
        r"prompt exceeds max length",
        r"prompt exceeds (?:the )?max(?:imum)? context length",
        r"(?<![a-z0-9_])request_too_large(?![a-z0-9_])",
        r"decoded body exceeds \d+ bytes",
        r"input is too long for requested model",
        r"exceeds the context window",
        r"exceeds (?:the )?(?:model'?s )?maximum context length(?: of [\d,]+ tokens?|\s*\([\d,]+\))",
        r"context window exceeded",
        r"input token count.*exceeds the maximum",
        r"maximum prompt length is \d+",
        r"reduce the length of the messages",
        r"maximum context length is \d+ tokens",
        r"exceeds (?:the )?maximum allowed input length of [\d,]+ tokens?",
        r"input \(\d+ tokens\) is longer than the model'?s context length \(\d+ tokens\)",
        r"exceeds the limit of \d+",
        r"exceeds the available context size",
        r"greater than the context length",
        r"context window exceeds limit",
        r"exceeded model token limit",
        r"too large for model with \d+ maximum context length",
        r"prompt has [\d,]+ tokens?, but the configured context size is [\d,]+ tokens?",
        r"model_context_window_exceeded",
        r"prompt too long; exceeded (?:max )?context length",
        r"range of input length should be",
        r"context[_ ]length[_ ]exceeded",
        r"too many tokens",
        r"token limit exceeded",
        r"^(?:[\w -]+ API error \(413\):|413(?:\s|:|$))",
    )
)

NON_OVERFLOW_PATTERNS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(pat, re.IGNORECASE)
    for pat in (
        r"^(?:Throttling error|Service unavailable):",
        r"rate limit",
        r"too many requests",
    )
)


def is_context_overflow_error(message: str) -> bool:
    """Return True if *message* indicates context-window overflow (excluding rate limits)."""
    text = (message or "").strip()
    if not text:
        return False
    if any(p.search(text) for p in NON_OVERFLOW_PATTERNS):
        return False
    return any(p.search(text) for p in OVERFLOW_PATTERNS)


def is_truncated_turn(response: dict[str, Any]) -> bool:
    """Return True if the model hit generation length truncation (``done_reason == 'length'``)."""
    reason = str(
        response.get("done_reason")
        or response.get("stop_reason")
        or response.get("finish_reason")
        or ""
    ).strip().lower()
    return reason == "length"
