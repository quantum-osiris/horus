# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Utilities for parsing, stripping, formatting, and streaming LLM reasoning blocks.

This module handles XML-style reasoning envelopes emitted by local and frontier
reasoning models (such as ``<think>...</think>``, ``<thought>...</thought>``,
``<reasoning>...</reasoning>``, and internal content-addressed tags).

Key features:
- Repairs malformed or truncated outputs (self-closing tags, multiple dangling
  closing tags from pre-filled assistant prompts, and unclosed opening tags).
- Caches compiled regular expressions for low-overhead repeated invocation.
- Optionally protects Markdown inline and fenced code spans from accidental
  tag stripping when post-processing assistant prose.
- Extracts structured reasoning blocks alongside the clean final answer.
- Provides a stateful ``ReasoningStreamFilter`` for chunk-by-chunk SSE/Ollama
  token streaming without leaking partial tag prefixes across chunk boundaries.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import re
from typing import Iterable

# ---------------------------------------------------------------------------
# Public Constants (Backward-Compatible)
# ---------------------------------------------------------------------------

REASONING_TAG: str = "thinking-content-" + "7bbeb8e1441453ad999a0bbba8a46d4b"
REASONING_START: str = "--------------\n► **THINKING**"
REASONING_END: str = "------------\n► **ANSWER**"

DEFAULT_REASONING_TAGS: tuple[str, ...] = (
    "think",
    "thought",
    "reasoning",
    REASONING_TAG,
)

# XML-compatible tag name validator (permits letters, digits, '_', '-', '.', ':').
_VALID_TAG_NAME_RE: re.Pattern[str] = re.compile(r"^[A-Za-z_][A-Za-z0-9_.:-]*$")

# Matches closed Markdown fenced code blocks (```...``` or ~~~...~~~) and
# single-line inline code spans (`...`) so code literals can optionally be masked.
_MARKDOWN_CODE_SPAN_RE: re.Pattern[str] = re.compile(
    r"(?P<fence>(?:^|(?<=\n))[ \t]{0,3}(?P<ticks>`{3,}|~{3,})[^\n]*\n[\s\S]*?\n[ \t]{0,3}(?P=ticks)[ \t]*(?=\n|$))"
    r"|(?P<inline>`[^`\n]+`)"
)

# Upper bound for buffering unclosed opening-tag attributes during live streaming.
_MAX_STREAM_TAG_BUFFER: int = 256


# ---------------------------------------------------------------------------
# Cached Regex Builders & Internal Helpers
# ---------------------------------------------------------------------------


@lru_cache(maxsize=64)
def _compiled_tag_patterns(
    tag_name: str,
) -> tuple[
    re.Pattern[str],  # self_closing_re
    re.Pattern[str],  # paired_block_re
    re.Pattern[str],  # open_tag_re
    re.Pattern[str],  # close_tag_re
    re.Pattern[str],  # padded_open_re (for heading replacement)
    re.Pattern[str],  # padded_close_re (for heading replacement)
]:
    """Compile and cache all regular expressions needed for ``tag_name``.

    Self-closing tags (``<tag/>`` or ``<tag attr="x" />``) are explicitly
    distinguished from opening tags so they are never mistaken for unclosed
    reasoning blocks that would truncate subsequent answer text.
    """
    escaped = re.escape(tag_name)

    # Matches <tag/> or <tag attr="val" /> without matching <tag_prefix_collision/>.
    self_closing_re = re.compile(
        rf"<{escaped}(?:\s[^<>]*?)?/\s*>",
        flags=re.IGNORECASE,
    )
    # Matches a complete <tag ...>...</tag> block (excluding self-closing openers).
    paired_block_re = re.compile(
        rf"<{escaped}(?:\s[^<>]*?)?(?<!/)>(?P<body>.*?)</{escaped}\s*>",
        flags=re.DOTALL | re.IGNORECASE,
    )
    # Matches an unclosed <tag> or <tag attr="val"> (excluding self-closing />).
    open_tag_re = re.compile(
        rf"<{escaped}(?:\s[^<>]*?)?(?<!/)>",
        flags=re.IGNORECASE,
    )
    # Matches </tag> or </tag > with optional trailing whitespace.
    close_tag_re = re.compile(
        rf"</{escaped}\s*>",
        flags=re.IGNORECASE,
    )
    # Matches surrounding whitespace for readable visual section replacements.
    padded_open_re = re.compile(
        rf"\s*<{escaped}(?:\s[^<>]*?)?(?<!/)>\s*",
        flags=re.IGNORECASE,
    )
    padded_close_re = re.compile(
        rf"\s*</{escaped}\s*>\s*",
        flags=re.IGNORECASE,
    )
    return (
        self_closing_re,
        paired_block_re,
        open_tag_re,
        close_tag_re,
        padded_open_re,
        padded_close_re,
    )


def _validate_tag_name(tag_name: str) -> str:
    """Validate that ``tag_name`` is a safe, non-empty XML tag identifier."""
    if not tag_name or not isinstance(tag_name, str):
        raise ValueError("tag_name must be a non-empty string.")
    stripped = tag_name.strip()
    if not _VALID_TAG_NAME_RE.match(stripped):
        raise ValueError(
            f"Invalid reasoning tag name {tag_name!r}; expected XML-safe identifier."
        )
    return stripped


def _mask_markdown_code_spans(text: str) -> tuple[str, list[str]]:
    """Temporarily replace closed Markdown code spans with Private-Use placeholders.

    Used only when ``preserve_code_spans=True`` so literal mentions such as
    ```` `<think>` ```` inside an assistant's explanation do not trigger
    unclosed-tag truncation.
    """
    saved_spans: list[str] = []

    def _replacer(match: re.Match[str]) -> str:
        idx = len(saved_spans)
        saved_spans.append(match.group(0))
        return f"\ue000CODE_SPAN_{idx}\ue001"

    masked = _MARKDOWN_CODE_SPAN_RE.sub(_replacer, text)
    return masked, saved_spans


def _unmask_markdown_code_spans(text: str, saved_spans: list[str]) -> str:
    """Restore Private-Use placeholders back to their original Markdown code spans."""
    if not saved_spans:
        return text
    out = text
    for idx, original in enumerate(saved_spans):
        out = out.replace(f"\ue000CODE_SPAN_{idx}\ue001", original)
    return out


# ---------------------------------------------------------------------------
# Structured Extraction Data Model
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ParsedReasoning:
    """Structured separation of final answer text and model reasoning blocks.

    Attributes:
        answer: Clean response text with all targeted reasoning tags removed.
        reasoning_blocks: Ordered tuple of extracted reasoning strings.
        has_unclosed_reasoning: True if generation ended inside an unclosed tag.
    """

    answer: str
    reasoning_blocks: tuple[str, ...] = ()
    has_unclosed_reasoning: bool = False

    @property
    def reasoning(self) -> str:
        """Return all extracted reasoning blocks joined by blank lines."""
        return "\n\n".join(block for block in self.reasoning_blocks if block)


# ---------------------------------------------------------------------------
# Core Tag Extraction, Removal & Formatting Functions
# ---------------------------------------------------------------------------


def extract_reasoning_SingleTag(
    text: str,
    reasoning_tag: str,
    *,
    preserve_code_spans: bool = False,
) -> ParsedReasoning:
    """Extract reasoning blocks and clean answer text for a single ``reasoning_tag``.

    Handles four distinct cases in sequence:
    1. Empty self-closing tags (``<tag/>`` / ``<tag />``) are stripped cleanly.
    2. Well-formed ``<tag>...</tag>`` pairs are extracted in order.
    3. Dangling ``...</tag>`` prefixes (common when ``<tag>`` was pre-filled in
       the prompt template) are captured up to the *last* stray closing tag.
    4. Truncated ``<tag>...`` suffixes (when ``max_tokens`` cuts off mid-thought)
       are captured from the first unclosed opening tag to end-of-string.
    """
    if not text or not reasoning_tag:
        return ParsedReasoning(answer=text or "")

    (
        self_closing_re,
        paired_block_re,
        open_tag_re,
        close_tag_re,
        _,
        _,
    ) = _compiled_tag_patterns(reasoning_tag)

    working = self_closing_re.sub("", text)
    collected_blocks: list[str] = []
    has_unclosed = False

    # Step 1: Extract all complete <tag>...</tag> blocks.
    # If preserve_code_spans is enabled and text does NOT begin inside a tag,
    # mask closed code spans outside top-level blocks after extracting leading blocks.
    if preserve_code_spans:
        # First strip any leading paired reasoning block(s) at the top of the message
        # before masking code spans in the remaining answer body.
        while True:
            leading_match = paired_block_re.match(working.lstrip())
            if leading_match is None:
                break
            leading_ws_len = len(working) - len(working.lstrip())
            body = leading_match.group("body").strip()
            if body:
                collected_blocks.append(body)
            working = working[leading_ws_len + leading_match.end() :]

        masked, saved_spans = _mask_markdown_code_spans(working)
    else:
        masked, saved_spans = working, []

    def _collect_paired(match: re.Match[str]) -> str:
        restored_body = _unmask_markdown_code_spans(
            match.group("body"), saved_spans
        ).strip()
        if restored_body:
            collected_blocks.append(restored_body)
        return ""

    masked = paired_block_re.sub(_collect_paired, masked)

    # Step 2: Handle dangling closing tags (e.g., pre-filled <think> in prompt).
    # Use the *last* stray closing tag so multiple dangling closures do not leak.
    closing_matches = list(close_tag_re.finditer(masked))
    if closing_matches:
        last_close = closing_matches[-1]
        dangling_prefix = _unmask_markdown_code_spans(
            masked[: last_close.start()], saved_spans
        )
        # Strip any residual stray closing tags inside the captured dangling prefix.
        dangling_clean = close_tag_re.sub("\n\n", dangling_prefix).strip()
        if dangling_clean:
            collected_blocks.insert(0, dangling_clean)
        masked = masked[last_close.end() :]

    # Step 3: Handle unclosed opening tag at the tail of a truncated completion.
    opening_match = open_tag_re.search(masked)
    if opening_match is not None:
        has_unclosed = True
        unclosed_tail = _unmask_markdown_code_spans(
            masked[opening_match.end() :], saved_spans
        )
        unclosed_clean = open_tag_re.sub("", unclosed_tail).strip()
        if unclosed_clean:
            collected_blocks.append(unclosed_clean)
        masked = masked[: opening_match.start()]

    clean_answer = _unmask_markdown_code_spans(masked, saved_spans).strip()
    return ParsedReasoning(
        answer=clean_answer,
        reasoning_blocks=tuple(collected_blocks),
        has_unclosed_reasoning=has_unclosed,
    )


def extract_reasoning_content(
    text: str,
    tags: Iterable[str] | None = None,
    *,
    preserve_code_spans: bool = False,
) -> ParsedReasoning:
    """Extract structured reasoning and clean answer text across multiple tag names.

    Args:
        text: Raw model output string.
        tags: Tag names to extract. Defaults to ``DEFAULT_REASONING_TAGS``.
        preserve_code_spans: When True, closed Markdown inline/fenced code spans
            in the answer body are protected from accidental tag stripping.

    Returns:
        A ``ParsedReasoning`` instance containing the stripped answer, all
        extracted reasoning segments, and truncation metadata.
    """
    if not text:
        return ParsedReasoning(answer="")

    target_tags = tuple(dict.fromkeys(tags if tags is not None else DEFAULT_REASONING_TAGS))
    current_answer = text
    all_blocks: list[str] = []
    any_unclosed = False

    for tag in target_tags:
        if not tag:
            continue
        parsed = extract_reasoning_SingleTag(
            current_answer,
            tag,
            preserve_code_spans=preserve_code_spans,
        )
        current_answer = parsed.answer
        all_blocks.extend(parsed.reasoning_blocks)
        any_unclosed = any_unclosed or parsed.has_unclosed_reasoning

    return ParsedReasoning(
        answer=current_answer,
        reasoning_blocks=tuple(all_blocks),
        has_unclosed_reasoning=any_unclosed,
    )


def remove_reasoning_content(
    res: str,
    reasoning_tag: str,
    *,
    preserve_code_spans: bool = False,
) -> str:
    """Remove ``<tag>...</tag>``, dangling ``...</tag>``, or unclosed ``<tag>...`` content.

    Also strips empty self-closing ``<tag/>`` markers without truncating
    following answer content.
    """
    if not reasoning_tag or not res:
        return res

    return extract_reasoning_SingleTag(
        res,
        reasoning_tag,
        preserve_code_spans=preserve_code_spans,
    ).answer


def replace_reasoning_tags(text: str, tag_name: str) -> str:
    """Replace reasoning XML tags with readable section headings.

    Empty self-closing tags (``<tag/>``) are removed cleanly so they do not
    produce orphaned ``THINKING`` headings without a matching ``ANSWER`` marker.
    """
    if not text or not tag_name:
        return text

    (
        self_closing_re,
        _,
        _,
        _,
        padded_open_re,
        padded_close_re,
    ) = _compiled_tag_patterns(tag_name)

    cleaned = self_closing_re.sub("", text)
    cleaned = padded_open_re.sub(f"\n{REASONING_START}\n\n", cleaned)
    cleaned = padded_close_re.sub(f"\n\n{REASONING_END}\n\n", cleaned)
    return cleaned


def replace_all_reasoning_tags(
    text: str,
    tags: Iterable[str] | None = None,
) -> str:
    """Replace all configured reasoning tags with readable section headings."""
    if not text:
        return text

    target_tags = tuple(dict.fromkeys(tags if tags is not None else DEFAULT_REASONING_TAGS))
    out = text
    for tag in target_tags:
        if tag:
            out = replace_reasoning_tags(out, tag)
    return out


def format_reasoning_content(
    reasoning_content: str,
    tag_name: str = REASONING_TAG,
) -> str:
    """Wrap reasoning content inside ``<tag_name>...</tag_name>``.

    Raises:
        ValueError: If ``tag_name`` is empty or contains invalid XML tag syntax.
    """
    safe_tag = _validate_tag_name(tag_name)
    if not reasoning_content:
        return ""
    return f"<{safe_tag}>\n\n{reasoning_content}\n\n</{safe_tag}>"


def strip_all_reasoning_blocks(
    text: str,
    *,
    extra_tags: Iterable[str] | None = None,
    preserve_code_spans: bool = False,
) -> str:
    """Strip common local-model and internal reasoning tags from ``text``.

    Strips ``think``, ``thought``, ``reasoning``, ``REASONING_TAG``, and any
    caller-supplied ``extra_tags``.
    """
    if not text:
        return ""

    tags: list[str] = list(DEFAULT_REASONING_TAGS)
    if extra_tags is not None:
        for tag in extra_tags:
            if tag and tag not in tags:
                tags.append(tag)

    out = text
    for tag in tags:
        out = remove_reasoning_content(
            out,
            tag,
            preserve_code_spans=preserve_code_spans,
        )
    return out


# ---------------------------------------------------------------------------
# Incremental Token-Stream Filter (SSE / Ollama Chunk Safe)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class StreamChunk:
    """Incremental delta emitted by ``ReasoningStreamFilter``.

    Attributes:
        answer: Visible user-facing answer characters decoded in this step.
        reasoning: Internal model reasoning characters decoded in this step.
    """

    answer: str = ""
    reasoning: str = ""


class ReasoningStreamFilter:
    """Stateful incremental parser for live token streams (Ollama / vLLM / SSE).

    Safely buffers partial tag prefixes across arbitrary chunk boundaries
    (including single-character chunks) so ``<think>`` or ``</think>`` markers
    never leak into the visible answer stream.
    """

    def __init__(
        self,
        tags: Iterable[str] | None = None,
        *,
        initial_active_tag: str | None = None,
    ) -> None:
        raw_tags = tags if tags is not None else DEFAULT_REASONING_TAGS
        validated = tuple(
            dict.fromkeys(_validate_tag_name(t).lower() for t in raw_tags if t)
        )
        if not validated:
            raise ValueError("At least one reasoning tag must be configured.")

        self._tags: tuple[str, ...] = validated
        self._active_tag: str | None = (
            _validate_tag_name(initial_active_tag).lower()
            if initial_active_tag
            else None
        )
        self._buffer: str = ""

    @property
    def in_reasoning(self) -> bool:
        """Return True while the stream is currently inside an open reasoning block."""
        return self._active_tag is not None

    def _is_potential_open_or_close_prefix(self, buf: str) -> bool:
        """Return True if ``buf`` (starting with ``<``) can still complete a watched tag."""
        if len(buf) > _MAX_STREAM_TAG_BUFFER:
            return False
        if buf in ("<", "</"):
            return True

        lower = buf.lower()
        if lower.startswith("</"):
            rest = lower[2:]
            for tag in self._tags:
                if tag.startswith(rest):
                    return True
                if rest.startswith(tag) and rest[len(tag) :].strip() == "":
                    return True
            return False

        # Opening or self-closing prefix starting with '<'
        rest = lower[1:]
        for tag in self._tags:
            if tag.startswith(rest):
                return True
            if rest.startswith(tag):
                suffix = rest[len(tag) :]
                if not suffix:
                    return True
                if suffix.startswith("/") and suffix[1:].strip() == "":
                    return True
                if suffix[0].isspace():
                    return True
        return False

    def _is_potential_active_close_prefix(self, buf: str, active_tag: str) -> bool:
        """Return True if ``buf`` can still complete ``</active_tag>``."""
        if len(buf) > _MAX_STREAM_TAG_BUFFER:
            return False
        if buf in ("<", "</"):
            return True

        lower = buf.lower()
        if not lower.startswith("</"):
            return False

        rest = lower[2:]
        if active_tag.startswith(rest):
            return True
        if rest.startswith(active_tag) and rest[len(active_tag) :].strip() == "":
            return True
        return False

    def feed(self, chunk: str) -> StreamChunk:
        """Ingest the next streamed text delta and return decoded answer/reasoning deltas."""
        if not chunk:
            return StreamChunk()

        self._buffer += chunk
        answer_parts: list[str] = []
        reasoning_parts: list[str] = []

        while self._buffer:
            if self._active_tag is None:
                lt_idx = self._buffer.find("<")
                if lt_idx == -1:
                    answer_parts.append(self._buffer)
                    self._buffer = ""
                    break

                if lt_idx > 0:
                    answer_parts.append(self._buffer[:lt_idx])
                    self._buffer = self._buffer[lt_idx:]

                # Check if another '<' appears before '>' (e.g., "< 5 <think>").
                gt_idx = self._buffer.find(">")
                next_lt = self._buffer.find("<", 1)
                if next_lt != -1 and (gt_idx == -1 or next_lt < gt_idx):
                    answer_parts.append(self._buffer[:next_lt])
                    self._buffer = self._buffer[next_lt:]
                    continue

                if gt_idx != -1:
                    candidate = self._buffer[: gt_idx + 1]
                    matched_tag = False
                    for tag in self._tags:
                        (
                            self_closing_re,
                            _,
                            open_tag_re,
                            close_tag_re,
                            _,
                            _,
                        ) = _compiled_tag_patterns(tag)
                        if self_closing_re.fullmatch(candidate) or close_tag_re.fullmatch(
                            candidate
                        ):
                            self._buffer = self._buffer[gt_idx + 1 :]
                            matched_tag = True
                            break
                        if open_tag_re.fullmatch(candidate):
                            self._active_tag = tag
                            self._buffer = self._buffer[gt_idx + 1 :]
                            matched_tag = True
                            break

                    if not matched_tag:
                        answer_parts.append(candidate)
                        self._buffer = self._buffer[gt_idx + 1 :]
                    continue

                # No '>' yet: hold buffer only if it can still form a watched tag.
                if self._is_potential_open_or_close_prefix(self._buffer):
                    break
                answer_parts.append(self._buffer[0])
                self._buffer = self._buffer[1:]

            else:
                # Currently inside an active reasoning tag.
                active = self._active_tag
                lt_idx = self._buffer.find("<")
                if lt_idx == -1:
                    reasoning_parts.append(self._buffer)
                    self._buffer = ""
                    break

                if lt_idx > 0:
                    reasoning_parts.append(self._buffer[:lt_idx])
                    self._buffer = self._buffer[lt_idx:]

                gt_idx = self._buffer.find(">")
                next_lt = self._buffer.find("<", 1)
                if next_lt != -1 and (gt_idx == -1 or next_lt < gt_idx):
                    reasoning_parts.append(self._buffer[:next_lt])
                    self._buffer = self._buffer[next_lt:]
                    continue

                if gt_idx != -1:
                    candidate = self._buffer[: gt_idx + 1]
                    _, _, _, close_tag_re, _, _ = _compiled_tag_patterns(active)
                    if close_tag_re.fullmatch(candidate):
                        self._active_tag = None
                    else:
                        reasoning_parts.append(candidate)
                    self._buffer = self._buffer[gt_idx + 1 :]
                    continue

                if self._is_potential_active_close_prefix(self._buffer, active):
                    break
                reasoning_parts.append(self._buffer[0])
                self._buffer = self._buffer[1:]

        return StreamChunk(
            answer="".join(answer_parts),
            reasoning="".join(reasoning_parts),
        )

    def flush(self) -> StreamChunk:
        """Flush any residual buffered characters when the stream terminates."""
        if not self._buffer:
            return StreamChunk()

        leftover = self._buffer
        self._buffer = ""
        if self._active_tag is not None:
            return StreamChunk(reasoning=leftover)
        return StreamChunk(answer=leftover)


# ---------------------------------------------------------------------------
# Self-Verification Harness
# ---------------------------------------------------------------------------


def _run_self_tests() -> None:
    """Verify edge-case parsing, formatting, code-span preservation, and streaming."""
    # 1. Standard paired, dangling, unclosed, and self-closing cases
    assert remove_reasoning_content("<think>secret</think>Hello", "think") == "Hello"
    assert remove_reasoning_content("dangling 1</think>dangling 2</think>Answer", "think") == "Answer"
    assert remove_reasoning_content("Keep prefix<think>unclosed tail", "think") == "Keep prefix"
    assert remove_reasoning_content("<think />Full answer kept", "think") == "Full answer kept"
    assert remove_reasoning_content("<thinking>not think tag</thinking>", "think") == "<thinking>not think tag</thinking>"

    # 2. Internal REASONING_TAG formatting & stripping
    wrapped = format_reasoning_content("step 1\nstep 2")
    assert REASONING_TAG in wrapped
    assert strip_all_reasoning_blocks(f"{wrapped}\nFinal output") == "Final output"

    # 3. Code-span protection when post-processing Markdown answers
    md_sample = (
        "<think>Plan explanation</think>\n"
        "Use `<think>` and `</think>` in your parser:\n"
        "```xml\n<think>example</think>\n```"
    )
    preserved = strip_all_reasoning_blocks(md_sample, preserve_code_spans=True)
    assert "Plan explanation" not in preserved
    assert "`<think>`" in preserved
    assert "<think>example</think>" in preserved

    # 4. Structured extraction
    parsed = extract_reasoning_content("<think>first</think>Answer<thought>unclosed")
    assert parsed.answer == "Answer"
    assert parsed.reasoning_blocks == ("first", "unclosed")
    assert parsed.has_unclosed_reasoning is True

    # 5. Character-by-character streaming verification
    raw_stream = "Math x < 5 and <think attr='1'>step < 2</think >Final!"
    stream_filter = ReasoningStreamFilter()
    ans_acc: list[str] = []
    rea_acc: list[str] = []
    for ch in raw_stream:
        delta = stream_filter.feed(ch)
        ans_acc.append(delta.answer)
        rea_acc.append(delta.reasoning)
    tail = stream_filter.flush()
    ans_acc.append(tail.answer)
    rea_acc.append(tail.reasoning)

    assert "".join(ans_acc) == "Math x < 5 and Final!"
    assert "".join(rea_acc) == "step < 2"


if __name__ == "__main__":
    try:
        _run_self_tests()
        print("All reasoning_tags self-tests passed.")
    except Exception as exc:  # pragma: no cover
        raise SystemExit(f"Self-test failure: {exc}") from exc