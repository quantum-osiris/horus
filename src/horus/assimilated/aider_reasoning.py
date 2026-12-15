# Copyright 2023-2025 Aider-AI contributors (Apache-2.0)
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0
"""Reasoning tag stripping utilities for local thinking models.

Directly incorporated from ``Aider-AI/aider`` (commit ``5dc9490bb35f``,
``Apache-2.0``), ``aider/reasoning_tags.py``.
Modifications for HORUS:
- Removed unused ``aider.dump`` debug import.
- Escaped tag names with ``re.escape`` and added case-insensitive tag matching.
- Handled truncated/unclosed opening ``<tag>...`` blocks emitted when
  ``num_predict`` cuts off mid-reasoning.
- Added ``strip_all_reasoning_blocks`` convenience helper covering ``think``,
  ``thought``, and ``reasoning`` XML blocks.
"""

from __future__ import annotations

import re

REASONING_TAG = "thinking-content-" + "7bbeb8e1441453ad999a0bbba8a46d4b"
REASONING_START = "--------------\n► **THINKING**"
REASONING_END = "------------\n► **ANSWER**"


def remove_reasoning_content(res: str, reasoning_tag: str) -> str:
    """Remove ``<tag>...</tag>``, dangling ``...</tag>``, or unclosed ``<tag>...`` content."""
    if not reasoning_tag or not res:
        return res

    escaped = re.escape(reasoning_tag)
    pattern = rf"<{escaped}(?:\s[^>]*)?>.*?</{escaped}>"
    res = re.sub(pattern, "", res, flags=re.DOTALL | re.IGNORECASE).strip()

    closing_match = re.search(rf"</{escaped}>", res, flags=re.IGNORECASE)
    if closing_match is not None:
        res = res[closing_match.end() :].strip()

    opening_match = re.search(rf"<{escaped}(?:\s[^>]*)?>", res, flags=re.IGNORECASE)
    if opening_match is not None:
        res = res[: opening_match.start()].strip()

    return res


def replace_reasoning_tags(text: str, tag_name: str) -> str:
    """Replace reasoning XML tags with readable section headings."""
    if not text or not tag_name:
        return text
    escaped = re.escape(tag_name)
    text = re.sub(
        rf"\s*<{escaped}(?:\s[^>]*)?>\s*",
        f"\n{REASONING_START}\n\n",
        text,
        flags=re.IGNORECASE,
    )
    text = re.sub(
        rf"\s*</{escaped}>\s*",
        f"\n\n{REASONING_END}\n\n",
        text,
        flags=re.IGNORECASE,
    )
    return text


def format_reasoning_content(reasoning_content: str, tag_name: str) -> str:
    """Wrap reasoning content inside ``<tag_name>...</tag_name>``."""
    if not reasoning_content:
        return ""
    return f"<{tag_name}>\n\n{reasoning_content}\n\n</{tag_name}>"


def strip_all_reasoning_blocks(text: str) -> str:
    """Strip common local-model reasoning tags (``think``, ``thought``, ``reasoning``)."""
    out = text or ""
    for tag in ("think", "thought", "reasoning"):
        out = remove_reasoning_content(out, tag)
    return out
