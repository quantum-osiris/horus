# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Runs one task with the official Antigravity SDK. HORUS starts this inside its sandbox.

It runs under the SDK's own Python, so it imports nothing from HORUS. The sandbox has no network:
port 11434 in here leads only to the unix socket on which HORUS answers for the chosen model.
Reads {"prompt", "model", "socket", "workspace"} on stdin and prints one JSON object per line.
"""

from __future__ import annotations

import asyncio
import json
import sys
import tempfile
from typing import Any

PORT = 11434


def say(event: str, **fields: Any) -> None:
    print(json.dumps({"event": event, **fields}, default=str), flush=True)


async def _copy(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except ConnectionError:
        pass
    finally:
        writer.close()


async def run(task: dict[str, str]) -> int:
    from google.antigravity import Agent, CapabilitiesConfig, CompactionConfig, LocalOpenAIAgentConfig
    from google.antigravity.hooks import policy
    from google.antigravity.types import AgentBehavior, BuiltinTools, Text, ToolCall, ToolResult

    async def forward(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        up_reader, up_writer = await asyncio.open_unix_connection(task["socket"])
        await asyncio.gather(_copy(reader, up_writer), _copy(up_reader, writer))

    relay = await asyncio.start_server(forward, "127.0.0.1", PORT)
    config = LocalOpenAIAgentConfig(
        model=task["model"],
        base_url=f"http://127.0.0.1:{PORT}/v1",
        workspaces=[task["workspace"]],
        save_dir=tempfile.mkdtemp(),
        # The sandbox is the boundary, so every tool the agent is given may run unattended.
        policies=[policy.allow_all()],
        capabilities=CapabilitiesConfig(
            agent_behavior=AgentBehavior.MINIMAL,
            enable_subagents=False,
            enabled_tools=[
                BuiltinTools.VIEW_FILE,
                BuiltinTools.LIST_DIR,
                BuiltinTools.SEARCH_DIR,
                BuiltinTools.FIND_FILE,
                BuiltinTools.CREATE_FILE,
                BuiltinTools.EDIT_FILE,
                BuiltinTools.RUN_COMMAND,
            ],
        ),
        compaction_config=CompactionConfig(token_threshold=10_000),
    )
    async with relay, Agent(config) as agent:
        say("ready")
        reply = await agent.chat(task["prompt"])
        text: list[str] = []
        async for chunk in reply.chunks:
            if isinstance(chunk, (str, Text)):
                text.append(chunk if isinstance(chunk, str) else chunk.text)
            elif isinstance(chunk, ToolCall):
                say("tool_call", name=str(chunk.name))
            elif isinstance(chunk, ToolResult):
                say("tool_result", name=str(chunk.name), error=str(getattr(chunk, "error", None) or "")[:300])
        usage = reply.usage_metadata
        say(
            "done",
            text="".join(text)[-2000:],
            prompt_tokens=getattr(usage, "prompt_token_count", None) or 0,
            completion_tokens=(getattr(usage, "candidates_token_count", None) or 0)
            + (getattr(usage, "thoughts_token_count", None) or 0),
        )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(asyncio.run(run(json.load(sys.stdin))))
    except Exception as exc:  # the parent reads one line, not a traceback
        say("error", message=f"{type(exc).__name__}: {exc}"[:800])
        sys.exit(1)
