# SPDX-License-Identifier: Apache-2.0
# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
"""JSONL session persistence: every LLM turn, tool call, result and error is appended.

Resume = load all events, rebuild the chat message list, continue the loop.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any


class Session:
    def __init__(self, path: Path, *, task: str = "", model: str = "", agent: str = "horus-engine"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.agent = agent
        self.task = task
        self.model = model
        if not self.path.exists():
            self._append({"event": "session_start", "agent": agent, "task": task,
                          "model": model, "ts": time.time()})

    def _append(self, record: dict[str, Any]) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False, default=str) + "\n")

    def event(self, event: str, **fields: Any) -> None:
        self._append({"event": event, "ts": time.time(), **fields})

    def messages(self) -> list[dict[str, Any]]:
        """Replay session into an Ollama-style message list."""
        msgs: list[dict[str, Any]] = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            ev = rec.get("event")
            if ev == "llm_turn":
                msgs.append({"role": "assistant", "content": rec.get("content", ""),
                             "tool_calls": rec.get("tool_calls", [])})
            elif ev == "tool_result":
                msgs.append({"role": "tool", "name": rec.get("name", ""),
                             "tool_call_id": rec.get("call_id", ""),
                             "content": rec.get("content", "")})
            elif ev == "user_message":
                msgs.append({"role": "user", "content": rec.get("content", "")})
            elif ev == "system_message":
                msgs.append({"role": "system", "content": rec.get("content", "")})
        return msgs

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        last: dict[str, Any] = {}
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            rec = json.loads(line)
            counts[rec.get("event", "?")] = counts.get(rec.get("event", "?"), 0) + 1
            last = rec
        return {"path": str(self.path), "events": counts, "last_event": last}
