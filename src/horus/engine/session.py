# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""JSONL session persistence: every LLM turn, tool call, result and error is appended.

Resume replays the latest bounded context checkpoint and only later events.
Legacy sessions without a checkpoint retain their original full replay path.
"""

from __future__ import annotations

import copy
import json
import time
from pathlib import Path
from typing import Any, Iterator

from horus.engine.context import tool_result_fingerprint


MAX_STORED_TOOL_RESULT_CHARS = 65_536


class Session:
    def __init__(self, path: Path, *, task: str = "", model: str = "", agent: str = "horus-engine"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.agent = agent
        self.task = task
        self.model = model
        self._result_index: dict[str, str] | None = None
        if not self.path.exists():
            self._append({"event": "session_start", "agent": agent, "task": task,
                          "model": model, "ts": time.time()})

    def _append(self, record: dict[str, Any]) -> None:
        # iterencode avoids constructing a second full JSON string for large
        # tool payloads; the JSONL file remains the single evidence journal.
        with self.path.open("a", encoding="utf-8") as fh:
            for chunk in json.JSONEncoder(ensure_ascii=False, default=str).iterencode(record):
                fh.write(chunk)
            fh.write("\n")
            fh.flush()

    def event(self, event: str, **fields: Any) -> None:
        self._append({"event": event, "ts": time.time(), **fields})

    def record_applied_action(self, action_key: str, tool_name: str, summary: str) -> None:
        self.event("applied_action", action_key=action_key, tool_name=tool_name, summary=summary)

    def _iter_records(self) -> Iterator[dict[str, Any]]:
        """Stream records, tolerating one truncated trailing write."""
        if not self.path.exists():
            return
        with self.path.open("r", encoding="utf-8", errors="replace") as fh:
            pending: str | None = None
            for line in fh:
                if pending is not None:
                    yield from self._parse_line(pending)
                pending = line
            if pending is not None:
                yield from self._parse_line(pending)

    @staticmethod
    def _parse_line(line: str) -> Iterator[dict[str, Any]]:
        if not line.strip():
            return
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            # Malformed intermediate lines and a truncated final line are both
            # ignored, matching the legacy crash-tolerance behaviour.
            return
        if isinstance(rec, dict):
            yield rec

    def _tool_result_index(self) -> dict[str, str]:
        if self._result_index is None:
            index: dict[str, str] = {}
            for rec in self._iter_records():
                if rec.get("event") != "tool_result" or rec.get("deduplicated"):
                    continue
                content = str(rec.get("content") or "")
                digest = str(rec.get("content_sha256") or tool_result_fingerprint(
                    str(rec.get("name", "")), content,
                ))
                index.setdefault(digest, str(rec.get("call_id", "")))
            self._result_index = index
        return self._result_index

    def record_tool_result(self, name: str, call_id: str, ok: bool, content: str) -> dict[str, Any]:
        """Append a unique payload or a content-addressed duplicate reference.

        Payloads over 64 KiB are explicitly head/tail truncated in the journal;
        the hash covers the original bytes and truncation metadata is never
        silent.  Duplicate payloads retain their original journal record.
        """
        digest = tool_result_fingerprint(name, content)
        index = self._tool_result_index()
        reference = index.get(digest)
        truncated = len(content) > MAX_STORED_TOOL_RESULT_CHARS
        stored = content
        if truncated:
            head = MAX_STORED_TOOL_RESULT_CHARS // 2 - 1_024
            tail = MAX_STORED_TOOL_RESULT_CHARS // 2 - 1_024
            stored = (
                content[:head]
                + f"\n[... {len(content) - head - tail} chars truncated; sha256={digest} ...]\n"
                + content[-tail:]
            )
        record: dict[str, Any] = {
            "name": name,
            "call_id": call_id,
            "ok": bool(ok),
            "content": stored,
            "content_sha256": digest,
            "original_content_chars": len(content),
            "content_truncated": truncated,
        }
        if reference is not None:
            record.update({
                "content": (
                    f"[deduplicated result sha256={digest}; "
                    f"identical to tool_call_id={reference}; payload retained in session journal]"
                ),
                "deduplicated": True,
                "reference_call_id": reference,
                "content_truncated": truncated,
            })
        else:
            index[digest] = call_id
        self.event("tool_result", **record)
        return record

    def tool_result_payload(self, digest: str) -> dict[str, Any] | None:
        """Selectively retrieve a stored payload by its full-content hash."""
        for rec in self._iter_records():
            if rec.get("event") == "tool_result" and rec.get("content_sha256") == digest:
                if rec.get("deduplicated"):
                    reference = rec.get("reference_call_id")
                    for candidate in self._iter_records():
                        if (candidate.get("event") == "tool_result"
                                and candidate.get("call_id") == reference):
                            return candidate
                return rec
        return None

    def record_context_checkpoint(self, messages: list[dict[str, Any]], state: dict[str, Any]) -> None:
        self.event(
            "context_checkpoint",
            messages=copy.deepcopy(messages),
            state=copy.deepcopy(state),
        )

    def latest_checkpoint_state(self) -> dict[str, Any]:
        state: dict[str, Any] = {}
        for rec in self._iter_records():
            if rec.get("event") == "context_checkpoint" and isinstance(rec.get("state"), dict):
                state = copy.deepcopy(rec["state"])
        return state

    def applied_action_keys(self) -> dict[str, dict[str, Any]]:
        """Return map of action_key -> applied_action event record for idempotent resume."""
        applied: dict[str, dict[str, Any]] = {}
        for rec in self._iter_records():
            if rec.get("event") == "applied_action" and rec.get("action_key"):
                applied[str(rec["action_key"])] = rec
        return applied

    @staticmethod
    def _message_from_record(rec: dict[str, Any]) -> dict[str, Any] | None:
        ev = rec.get("event")
        if ev == "llm_turn":
            msg: dict[str, Any] = {"role": "assistant", "content": rec.get("content", "")}
            tcalls = rec.get("tool_calls") or []
            if tcalls:
                msg["tool_calls"] = tcalls
            return msg
        if ev == "tool_result":
            msg = {
                "role": "tool",
                "name": rec.get("name", ""),
                "tool_call_id": rec.get("call_id", ""),
                "content": rec.get("content", ""),
            }
            for key in ("content_sha256", "deduplicated", "reference_call_id", "content_truncated", "ok"):
                if key in rec:
                    msg[key] = rec[key]
            return msg
        if ev in ("user_message", "system_message"):
            msg = {"role": "user" if ev == "user_message" else "system",
                   "content": rec.get("content", "")}
            if rec.get("context_error_summary"):
                msg["context_error_summary"] = True
            return msg
        return None

    @staticmethod
    def _repair_interrupted_tool_calls(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Place an explicit interruption result before any non-tool successor.

        This is replay-only evidence, not a fabricated successful tool output.  It
        keeps provider tool-call/result adjacency intact after a mid-turn crash.
        """
        repaired: list[dict[str, Any]] = []
        pending: list[dict[str, Any]] = []

        def flush_interruptions() -> None:
            nonlocal pending
            for call in pending:
                function = call.get("function") if isinstance(call.get("function"), dict) else {}
                name = str(function.get("name") or call.get("name") or "tool")
                call_id = str(call.get("id") or f"interrupted-call-{len(repaired)}")
                if not call.get("id"):
                    call["id"] = call_id
                content = (
                    "ERROR: tool call was interrupted before a result was recorded; "
                    "inspect current file and process state before any retry"
                )
                repaired.append({
                    "role": "tool",
                    "name": name,
                    "tool_call_id": call_id,
                    "content": content,
                    "content_sha256": tool_result_fingerprint(name, content),
                    "ok": False,
                    "interrupted": True,
                })
            pending = []

        for message in messages:
            role = message.get("role")
            if role == "assistant":
                flush_interruptions()
                repaired.append(message)
                calls = message.get("tool_calls") or []
                pending = [call for call in calls if isinstance(call, dict)]
                continue
            if role == "tool" and pending:
                call_id = str(message.get("tool_call_id") or "")
                match_index = next(
                    (index for index, call in enumerate(pending)
                     if str(call.get("id") or "") == call_id),
                    None,
                )
                if match_index is None:
                    match_index = next(
                        (index for index, call in enumerate(pending) if not call.get("id")),
                        None,
                    )
                if match_index is not None:
                    call = pending.pop(match_index)
                    if not call.get("id") and call_id:
                        call["id"] = call_id
                    repaired.append(message)
                    continue
                flush_interruptions()
                repaired.append(message)
                continue
            if pending:
                flush_interruptions()
            repaired.append(message)
        flush_interruptions()
        return repaired

    def messages(self) -> list[dict[str, Any]]:
        """Replay the latest checkpoint plus subsequent events, or legacy full replay."""
        msgs: list[dict[str, Any]] = []
        checkpoint: list[dict[str, Any]] | None = None
        after_checkpoint: list[dict[str, Any]] = []
        for rec in self._iter_records():
            if rec.get("event") == "context_checkpoint":
                raw_messages = rec.get("messages")
                checkpoint = copy.deepcopy(raw_messages) if isinstance(raw_messages, list) else []
                after_checkpoint = []
                msgs = []
                continue
            if checkpoint is not None:
                after_checkpoint.append(rec)
                continue
            msg = self._message_from_record(rec)
            if msg is not None:
                msgs.append(msg)
        if checkpoint is not None:
            msgs = checkpoint
            for rec in after_checkpoint:
                msg = self._message_from_record(rec)
                if msg is not None:
                    msgs.append(msg)
        return self._repair_interrupted_tool_calls(msgs)

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        last: dict[str, Any] = {}
        for rec in self._iter_records():
            counts[rec.get("event", "?")] = counts.get(rec.get("event", "?"), 0) + 1
            last = rec
        return {"path": str(self.path), "events": counts, "last_event": last}
