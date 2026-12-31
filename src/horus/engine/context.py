"""Bounded, evidence-preserving context lifecycle helpers.

The JSONL session journal remains the evidence record.  This module only
bounds the live model view: duplicate tool results become hash references,
large payloads are explicitly truncated, and whole old tool rounds are dropped
before the hard pre-dispatch budget is exceeded.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import json
import math
from typing import Any, Iterable

from .profiles import get_profile


DEFAULT_CONTEXT_TOKENS = 16_384
MESSAGE_OVERHEAD_CHARS = 64
ERROR_SUMMARY_LIMIT = 10
ERROR_SUMMARY_CHARS = 1_200
TOOL_SHRINK_CHARS = 800
SMALL_CONTEXT_TOKENS = 8_192
REPOSITORY_MAP_HEADING = "# Repository map (ranked by relevance)\n```\n"
REPOSITORY_MAP_OMITTED = "(omitted: this model's context is too small for it; use the tools to find files)"


def _json_size(value: Any) -> int:
    if not value:
        return 0
    try:
        return len(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str))
    except (TypeError, ValueError):
        return len(repr(value))


def message_chars(message: dict[str, Any]) -> int:
    """Conservative character accounting, including arguments and overhead."""
    content = message.get("content")
    content_chars = len(content) if isinstance(content, str) else _json_size(content)
    return content_chars + _json_size(message.get("tool_calls")) + MESSAGE_OVERHEAD_CHARS


def measure_context(messages: Iterable[dict[str, Any]]) -> dict[str, int]:
    materialized = list(messages)
    chars = sum(message_chars(message) for message in materialized)
    return {
        "chars": chars,
        "approx_tokens": int(math.ceil(chars / 4.0)),
        "messages": len(materialized),
    }


def tool_schema_chars(tools: Iterable[dict[str, Any]] | None) -> int:
    """Conservative prompt accounting for tool definitions sent with a dispatch."""
    return sum(_json_size(tool) + MESSAGE_OVERHEAD_CHARS for tool in (tools or ()))


def tool_result_fingerprint(name: str, content: str) -> str:
    canonical = json.dumps(
        {"name": name, "content": content}, sort_keys=True, separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _is_error_result(message: dict[str, Any]) -> bool:
    if message.get("role") != "tool":
        return False
    if message.get("ok") is False:
        return True
    content = message.get("content") or ""
    upper = content.upper()
    return content.startswith("ERROR:") or any(marker in upper for marker in (
        "TRACEBACK (MOST RECENT LAST)", "RECOVERY EXHAUSTED", "VERIFICATION FAILED",
        "EXIT CODE 1", "FAILED", "FAIL:", "OOM-KILL", "TIMEOUT",
    ))


def _reference_text(digest: str, call_id: str, note: str) -> str:
    return f"[{note} sha256={digest}; tool_call_id={call_id}; payload retained in session journal]"


def deduplicate_tool_results(
    messages: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Replace duplicate payloads, retaining tool/call adjacency by reference."""
    seen: dict[str, str] = {}
    result: list[dict[str, Any]] = []
    duplicates = 0
    for original in messages:
        message = original
        if original.get("role") == "tool":
            content = original.get("content") or ""
            digest = str(original.get("content_sha256") or tool_result_fingerprint(
                str(original.get("name", "")), content,
            ))
            call_id = str(original.get("tool_call_id", ""))
            if digest in seen and not original.get("deduplicated"):
                message = dict(original)
                message["content"] = _reference_text(digest, seen[digest], "deduplicated result")
                message["deduplicated"] = True
                message["content_sha256"] = digest
                message["reference_call_id"] = seen[digest]
                duplicates += 1
            else:
                reference = (
                    str(original.get("reference_call_id") or call_id)
                    if original.get("deduplicated") else call_id
                )
                seen.setdefault(digest, reference)
        result.append(message)
    return result, duplicates


@dataclass(frozen=True)
class ContextCapacity:
    model: str
    capacity_tokens: int
    output_budget_tokens: int
    prompt_budget_tokens: int
    compact_threshold_tokens: int
    source: str

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def detect_context_capacity(
    model: str,
    *,
    num_ctx: int | None = None,
    num_predict: int = 4_096,
    max_context_length: int | None = None,
    auto_compact_threshold: int | None = None,
    probed_context_length: int | None = None,
    profile: dict[str, Any] | None = None,
) -> ContextCapacity:
    """Resolve model capacity without ever reserving negative prompt space.

    Priority is explicit model configuration, an unambiguous Ollama probe,
    the runtime ``num_ctx`` argument, the static model profile, then default.
    """
    profile = get_profile(model) if profile is None else profile
    profile_context = profile.get("context") if isinstance(profile.get("context"), dict) else {}
    candidates = (
        (max_context_length, "configuration"),
        (probed_context_length, "ollama_show"),
        (num_ctx, "runtime_num_ctx"),
        (profile_context.get("num_ctx"), "profile"),
        (profile.get("num_ctx"), "profile"),
    )
    capacity = DEFAULT_CONTEXT_TOKENS
    source = "default"
    for value, candidate_source in candidates:
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            capacity = value
            source = candidate_source
            break
    output_budget = min(max(1, int(num_predict)), max(1, capacity // 2))
    prompt_budget = max(1, capacity - output_budget)
    threshold = prompt_budget
    if isinstance(auto_compact_threshold, int) and auto_compact_threshold > 0:
        threshold = min(auto_compact_threshold, prompt_budget)
    return ContextCapacity(
        model=model,
        capacity_tokens=capacity,
        output_budget_tokens=output_budget,
        prompt_budget_tokens=prompt_budget,
        compact_threshold_tokens=threshold,
        source=source,
    )


class ContextBudgetExceeded(RuntimeError):
    """The pinned objective and error evidence cannot fit the hard budget."""

    def __init__(self, reason: str, messages: list[dict[str, Any]]):
        super().__init__(reason)
        self.reason = reason
        self.messages = messages
        self.usage = measure_context(messages)


def _error_summary(messages: list[dict[str, Any]]) -> dict[str, Any] | None:
    errors = [message for message in messages if _is_error_result(message)]
    if not errors:
        return None
    selected = errors[-ERROR_SUMMARY_LIMIT:]
    lines = [
        "UNRESOLVED TOOL ERRORS — preserve these acceptance blockers; "
        "full payloads and hashes remain in the session journal."
    ]
    for message in selected:
        content = str(message.get("content") or "")
        digest = str(message.get("content_sha256") or tool_result_fingerprint(
            str(message.get("name", "")), content,
        ))
        if len(content) > ERROR_SUMMARY_CHARS:
            head = ERROR_SUMMARY_CHARS // 2
            content = (
                content[:head]
                + f"\n[... {len(content) - ERROR_SUMMARY_CHARS} chars omitted from live summary; sha256={digest} ...]\n"
                + content[-head:]
            )
        lines.append(
            f"call_id={message.get('tool_call_id', '')} name={message.get('name', '')} "
            f"sha256={digest}\n{content}"
        )
    if len(errors) > len(selected):
        lines.append(f"[{len(errors) - len(selected)} older error results retained only in the journal]")
    return {"role": "user", "content": "\n\n".join(lines), "context_error_summary": True}


def initial_chars_per_token(capacity_tokens: int) -> float:
    """Characters assumed per token before a model has reported a count.

    Repository text measured 3.2 on Node Beta, so 4 overfills a small context and Ollama then cuts the
    start of the prompt without saying so. A large context has the slack to begin at 4 and be corrected.
    """
    return 3.0 if capacity_tokens <= SMALL_CONTEXT_TOKENS else 4.0


def repository_map_chars(prompt_chars: int, fixed_chars: int, *, maximum: int = 6_000) -> int:
    """Map size that still leaves a third of the prompt for the conversation and tool results."""
    room = prompt_chars - fixed_chars - prompt_chars // 3
    return min(maximum, room) if room >= 400 else 0


def omit_repository_map(messages: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
    """The same messages without the stored repository map, the one part tools can look up again."""
    result, changed = [], False
    for message in messages:
        content = message.get("content")
        if message.get("role") == "user" and isinstance(content, str) and REPOSITORY_MAP_HEADING in content:
            before, rest = content.split(REPOSITORY_MAP_HEADING, 1)
            body, fence, after = rest.partition("\n```\n")
            if fence and body != REPOSITORY_MAP_OMITTED:
                message = {**message, "content": before + REPOSITORY_MAP_HEADING + REPOSITORY_MAP_OMITTED + fence + after}
                changed = True
        result.append(message)
    return result, changed


def _shrink_tool_payloads(messages: list[dict[str, Any]], *, extra: int = 0) -> list[dict[str, Any]]:
    shrunk: list[dict[str, Any]] = []
    for original in messages:
        message = original
        if original.get("role") == "tool":
            content = str(original.get("content") or "")
            limit = (ERROR_SUMMARY_CHARS if _is_error_result(original) else TOOL_SHRINK_CHARS) + extra
            if len(content) > limit:
                digest = str(original.get("content_sha256") or tool_result_fingerprint(
                    str(original.get("name", "")), content,
                ))
                head = limit // 2
                message = dict(original)
                message["content"] = (
                    content[:head]
                    + f"\n[compacted tool output: {original.get('name', 'tool')} ({len(content)} chars); "
                    + f"{len(content) - limit} chars omitted from live view; "
                    + f"sha256={digest}; full or explicitly truncated payload in journal ...]\n"
                    + content[-head:]
                )
                message["content_sha256"] = digest
                message["live_truncated"] = True
        shrunk.append(message)
    return shrunk


def _drop_oldest_round(messages: list[dict[str, Any]], pinned_count: int) -> list[dict[str, Any]] | None:
    assistant_indices = [
        index for index in range(pinned_count, len(messages))
        if messages[index].get("role") == "assistant"
    ]
    if not assistant_indices:
        return None
    # The question being answered now is never dropped. Replies before it are earlier conversation, so
    # the last of those may go; replies after it are this turn's work.
    asked = next((index for index in range(len(messages) - 1, pinned_count - 1, -1)
                  if messages[index].get("current_objective")), None)
    if asked is not None and assistant_indices[0] < asked:
        following = assistant_indices[1] if len(assistant_indices) > 1 else asked
        return messages[:pinned_count] + messages[min(following, asked):]
    # Keep the newest assistant/tool round for corrective action.  Everything
    # before the second-oldest remaining assistant belongs to an older round,
    # including any user nudge between rounds.
    if len(assistant_indices) == 1:
        # Never orphan the newest tool results by removing only their call.
        return None
    drop_end = assistant_indices[1]
    kept = [message for message in messages[pinned_count:drop_end] if message.get("current_objective")]
    return messages[:pinned_count] + kept + messages[drop_end:]


def _restore_newest_results(
    working: list[dict[str, Any]], originals: dict[str, dict[str, Any]], room: int,
) -> list[dict[str, Any]]:
    """Give unused space back to the newest tool results, which the model has not read yet."""
    newest = next((i for i in range(len(working) - 1, -1, -1) if working[i].get("role") == "assistant"), None)
    if newest is None:
        return working
    cut = [i for i in range(newest + 1, len(working))
           if working[i].get("live_truncated") and str(working[i].get("tool_call_id")) in originals]
    share = room // len(cut) if cut else 0
    if share < 200:
        return working
    result = list(working)
    for index in cut:
        result[index] = _shrink_tool_payloads([originals[str(working[index].get("tool_call_id"))]], extra=share)[0]
    return result


def enforce_context_budget(
    messages: list[dict[str, Any]],
    max_chars: int,
    *,
    hard_max_chars: int | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Compact to a target while enforcing an absolute pre-dispatch hard limit.

    ``max_chars`` retains the legacy compaction-target meaning.  Pinned system
    and objective messages may exceed that target, but never ``hard_max_chars``.
    """
    hard_limit = max_chars if hard_max_chars is None else hard_max_chars
    if max_chars <= 0 or hard_limit <= 0:
        raise ValueError("context character budgets must be positive")
    target = min(max_chars, hard_limit)
    working, duplicates = deduplicate_tool_results(list(messages))
    stats = {"deduplicated": duplicates, "dropped_rounds": 0, "compactions": 0, "target_exceeded": 0}
    if measure_context(working)["chars"] <= target:
        return working, stats

    pinned: list[dict[str, Any]] = []
    if working and working[0].get("role") == "system":
        pinned.append(working[0])
    initial_user_index = next(
        (index for index, message in enumerate(working) if message.get("role") == "user"),
        None,
    )
    if initial_user_index is not None:
        pinned.append(working[initial_user_index])
    error_summary = _error_summary(working)
    if error_summary is not None:
        pinned.append(error_summary)
    flagged_summaries = [message for message in working if message.get("context_error_summary")]
    if flagged_summaries:
        pinned.append(flagged_summaries[-1])
    pinned_ids = {id(message) for message in pinned}
    remainder = [message for message in working if id(message) not in pinned_ids]
    originals = {str(message["tool_call_id"]): message for message in remainder
                 if message.get("role") == "tool" and message.get("tool_call_id")}
    working = _shrink_tool_payloads(pinned + remainder)
    stats["compactions"] += 1

    while measure_context(working)["chars"] > target:
        dropped = _drop_oldest_round(working, len(pinned))
        if dropped is None or len(dropped) == len(working):
            break
        working = dropped
        stats["dropped_rounds"] += 1
        stats["compactions"] += 1

    restored = _restore_newest_results(working, originals, target - measure_context(working)["chars"])
    if measure_context(restored)["chars"] <= target:
        working = restored

    usage = measure_context(working)
    if usage["chars"] > hard_limit:
        # Never continue with an amnesic pinned-only dispatch.  The caller
        # checkpoints the pinned objective/error state and stops explicitly so
        # a later run can resume with more capacity or a corrected objective.
        pinned_only = _shrink_tool_payloads(pinned)
        pinned_usage = measure_context(pinned_only)
        raise ContextBudgetExceeded(
            f"context requires {usage['chars']} chars after old-round compaction; "
            f"hard budget is {hard_limit}. Newest-round state was not dispatched; "
            f"pinned checkpoint requires {pinned_usage['chars']} chars",
            pinned_only,
        )
    if measure_context(working)["chars"] > target:
        stats["target_exceeded"] = 1
    return working, stats
