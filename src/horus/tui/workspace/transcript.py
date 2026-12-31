# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""The conversation as a list of blocks, built from protocol events. Knows nothing about drawing.

Every name, state and time in a block comes from an event. A reply that merely ends never makes a
block say "verified": that takes the outcome of an independent check.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from horus.protocol.events import ProtocolEvent

_THINK_TAG_RE = re.compile(r"</?(?:think|thinking|reasoning)>", re.IGNORECASE)
_TEST_FILE_RE = re.compile(r"(?:^|/)(?:tests?/|test_[^/]*$|[^/]*(?:_test|\.test|\.spec|Test)\.[^/]+$)")

WAITING, PLANNING, ANALYZING, RUNNING, TOOL, GENERATING, WRITING_CODE, RISK, DONE, STOPPED = (
    "Waiting",
    "Planning...",
    "Analyzing...",
    "Running",
    "Running Tool",
    "Generating..",
    "Writing Code",
    "Risk Found",
    "Completed",
    "Stopped",
)
ACTIVE_STATES = frozenset({PLANNING, ANALYZING, RUNNING, TOOL, GENERATING, WRITING_CODE})


@dataclass(eq=False)
class Block:
    revision: int = 0  # goes up when there is something new to draw


@dataclass(eq=False)
class Said(Block):
    """What the operator sent."""

    text: str = ""
    remote: bool = False


@dataclass(eq=False)
class Answer(Block):
    text: str = ""
    done: bool = False


@dataclass(eq=False)
class Thinking(Block):
    text: str = ""
    started: float = 0.0
    seconds: float | None = None  # None while it is still going

    @property
    def steps(self) -> int:
        return len([p for p in re.split(r"\n\s*\n", self.text.strip()) if p.strip()])


@dataclass(eq=False)
class ToolUse(Block):
    call_id: str = ""
    name: str = ""
    target: str = ""
    status: str = RUNNING  # RUNNING | "OK" | "ERROR" | "DENIED" | STOPPED
    started: float = 0.0
    seconds: float | None = None
    exit_code: int | None = None
    output: str = ""
    diff: str = ""
    own: bool = False  # the operator ran it with `!`


@dataclass(eq=False)
class Notice(Block):
    kind: str = "info"  # a callout kind: info | note | warning | danger
    text: str = ""


@dataclass(eq=False)
class Output(Block):
    """What a command printed. May carry colours (SGR)."""

    text: str = ""
    ok: bool = True


@dataclass(eq=False)
class Patch(Block):
    files: list[str] = field(default_factory=list)
    diff: str = ""


@dataclass
class AgentToolEntry:
    call_id: str
    name: str
    target: str = ""
    seconds: float | None = None
    lines: list[str] = field(default_factory=list)
    warning: str = ""


@dataclass
class Agent:
    key: str
    role: str
    engine: str
    model: str = ""
    state: str = WAITING
    task: str = ""
    activity: str = ""
    tools: list[AgentToolEntry] = field(default_factory=list)
    collapsed: bool = False
    started: float | None = None
    seconds: float | None = None


@dataclass(eq=False)
class Agents(Block):
    agents: list[Agent] = field(default_factory=list)
    gate: str = ""  # the final outcome, once there is one
    gate_text: str = ""

    @property
    def running(self) -> int:
        return sum(1 for a in self.agents if a.state in ACTIVE_STATES)

    def find(self, key: str) -> Agent | None:
        return next((a for a in self.agents if a.key == key), None)


def role_for(files: list[str]) -> str:
    """A worker that only writes tests is a test generator; any other writes code."""
    return "TESTGEN" if files and all(_TEST_FILE_RE.search(f) for f in files) else "CODER"


class Transcript:
    def __init__(self) -> None:
        self.blocks: list[Block] = []

    def add(self, block: Any) -> Any:
        self.blocks.append(block)
        return block

    def clear(self) -> None:
        self.blocks.clear()

    @property
    def agents(self) -> Agents | None:
        """The crew of the request that is running or ran last, if it had one."""
        for block in reversed(self.blocks):
            if isinstance(block, Agents):
                return block
            if isinstance(block, Said):
                return None
        return None

    @property
    def last_agents(self) -> Agents | None:
        return next((b for b in reversed(self.blocks) if isinstance(b, Agents)), None)

    def recap(self, scrollback: list[dict[str, Any]], *, items: int = 12) -> None:
        """The end of a resumed session."""
        recent = [i for i in scrollback if i.get("role") in ("operator", "assistant", "error")][-items:]
        for item in recent:
            text = str(item.get("text") or "").strip()
            if item["role"] == "operator":
                self.add(Said(text=text))
            elif item["role"] == "assistant":
                self.add(Answer(text=text, done=True))
            else:
                self.add(Notice(kind="danger", text=text))

    def reconcile(self, incomplete: bool) -> None:
        self.add(Notice(kind="warning", text=(
            "This folder could not be scanned completely. Questions work; /checkpoint is needed before changes."
            if incomplete else "Files changed since this session stopped. Run /checkpoint to accept them as they are.")))

    # Events

    def apply(self, ev: ProtocolEvent, now: float, *, remote: bool = False) -> None:
        p, et = ev.payload, ev.event_type
        if et == "message.submitted":
            if remote:  # the operator's own message was shown when they sent it
                self.add(Said(text=str(p.get("text") or ""), remote=True))
        elif et == "reasoning.delta":
            self._think(str(p.get("delta") or ""), now)
        elif et == "stream.delta":
            self._finish_thinking(now)
            answer = self._open(Answer)
            if answer is None:
                answer = self.add(Answer())
            answer.text += str(p.get("delta") or "")
            answer.revision += 1
        elif et == "stream.completed":
            self._finish_thinking(now)
            self._complete(p, now)
        elif et in ("tool.proposed", "tool.executing"):
            self._close_text(now)
            self.add(ToolUse(call_id=str(p.get("call_id") or ev.correlation_id), name=str(p.get("tool_name") or "tool"),
                             target=str(p.get("command") or p.get("target") or ""), started=now,
                             own=ev.producer == "horus.shell"))
            self._runner_state(TOOL, str(p.get("tool_name") or ""), now)
        elif et == "tool.completed":
            self._finish_tool(p, ev, now)
            self._runner_state(RUNNING, "", now)
        elif et == "auth.requested":
            self._close_text(now)
        elif et == "worker.progress":
            self._progress(str(p.get("engine_id") or "engine"), str(p.get("detail") or ""), now)
        elif et == "task.updated" and (ev.task_id or p.get("task_id")) and p.get("status") == "EXECUTING":
            self._runner(str(p.get("engine_id") or "engine"), now, model=str(p.get("model") or ""))
        elif et == "team.planning":
            self._planning(p, now)
        elif et == "team.planned":
            self._plan(p, now)
        elif et == "team.part.updated":
            self._part(p, now)
        elif et == "team.tool.updated":
            self._agent_tool(p, now)
        elif et == "team.review.completed":
            self._review(p, now)
        elif et == "verification.completed":
            self._verified(p, ev, now)
        elif et == "session.reconcile_required":
            self.reconcile(str(p.get("observed_sha") or "") == "incomplete")
        elif et in ("session.configuration_changed", "request.effects"):
            self.add(Notice(kind="info", text=str(p.get("message") or "Settings changed since this session started.")))
        elif et == "execution.cancelled":
            self.settle(now, STOPPED)
            if remote:
                self.add(Notice(kind="warning", text="Another device stopped the work."))
        elif et == "error.structured":
            self._close_text(now)
            self.add(Notice(kind="danger", text=f"[{p.get('code') or 'ERROR'}] {p.get('message') or ''}".strip()))

    def settle(self, now: float, state: str = "ERROR") -> None:
        """The request is over: nothing may still look as if it runs."""
        self._close_text(now)
        for block in self.blocks:
            if isinstance(block, ToolUse) and block.status == RUNNING:
                block.status, block.seconds = state, now - block.started
                block.revision += 1
            elif isinstance(block, Agents):
                for agent in block.agents:
                    if agent.state in ACTIVE_STATES or (agent.state == WAITING and state == STOPPED):
                        self._set(block, agent, STOPPED, now)

    # Parts of a turn

    def _open(self, kind: type) -> Any:
        last = self.blocks[-1] if self.blocks else None
        if not isinstance(last, kind):
            return None
        finished = last.seconds is not None if isinstance(last, Thinking) else last.done
        return None if finished else last

    def _think(self, delta: str, now: float) -> None:
        block = self._open(Thinking)
        if block is None:
            if not delta.strip():
                return
            self._close_text(now)
            block = self.add(Thinking(started=now))
        block.text = _THINK_TAG_RE.sub("", block.text + delta)
        block.revision += 1

    def _finish_thinking(self, now: float) -> None:
        block = self._open(Thinking)
        if block is not None:
            block.seconds = now - block.started
            block.revision += 1

    def _close_text(self, now: float) -> None:
        self._finish_thinking(now)
        answer = self._open(Answer)
        if answer is not None:
            answer.done = True
            answer.revision += 1

    def _complete(self, p: dict[str, Any], now: float) -> None:
        text = str(p.get("content") or "").strip()
        crew = self.agents
        if p.get("outcome") and crew is not None:
            self._gate(crew, str(p["outcome"]), text, now)
            return
        answer = self._open(Answer)
        if answer is None:
            if not text:
                return
            answer = self.add(Answer())
        # The accepted answer replaces what was streamed: the loop may have cleaned it.
        answer.text, answer.done = text or answer.text, True
        answer.revision += 1

    def _finish_tool(self, p: dict[str, Any], ev: ProtocolEvent, now: float) -> None:
        call_id = str(p.get("call_id") or ev.correlation_id)
        use = next((b for b in reversed(self.blocks) if isinstance(b, ToolUse) and b.call_id == call_id), None)
        if use is None:
            self._close_text(now)
            use = self.add(ToolUse(call_id=call_id, name=str(p.get("tool_name") or "tool"),
                                   target=str(p.get("command") or p.get("target") or ""), started=now,
                                   own=ev.producer == "horus.shell"))
        use.status = "DENIED" if p.get("denied") else ("OK" if p.get("ok", True) else "ERROR")
        use.seconds = int(p.get("duration_ms") or 0) / 1000
        use.exit_code = int(p["exit_code"]) if p.get("exit_code") is not None else None
        use.output = str(p.get("output") or p.get("summary") or "")
        use.diff = str(p.get("diff") or "")
        use.revision += 1

    # Agents

    @staticmethod
    def _set(crew: Agents, agent: Agent, state: str, now: float) -> None:
        if state in ACTIVE_STATES:
            if agent.started is None or agent.state not in ACTIVE_STATES:
                agent.started, agent.seconds = now, None
        elif agent.started is not None and agent.seconds is None:
            agent.seconds = now - agent.started
        agent.state = state
        if state not in ACTIVE_STATES:
            agent.activity = ""
        crew.revision += 1

    def _runner(self, engine: str, now: float, *, model: str = "") -> tuple[Agents, Agent]:
        """The card of the one engine that works when there is no team."""
        crew = self.agents
        if crew is None:
            self._close_text(now)
            crew = self.add(Agents())
        agent = next((a for a in crew.agents if a.engine == engine), None) or crew.find("runner")
        if agent is None:
            agent = Agent(key="runner", role="RUNNER", engine=engine, model=model)
            crew.agents.append(agent)
            self._set(crew, agent, RUNNING, now)
        return crew, agent

    def _runner_state(self, state: str, activity: str, now: float) -> None:
        crew = self.agents
        agent = crew.find("runner") if crew else None
        if crew is not None and agent is not None and agent.state in ACTIVE_STATES:
            self._set(crew, agent, state, now)
            agent.activity = activity

    def _progress(self, engine: str, detail: str, now: float) -> None:
        crew, agent = self._runner(engine, now)
        if agent.state in ACTIVE_STATES:
            agent.activity = detail
            crew.revision += 1

    def _planning(self, p: dict[str, Any], now: float) -> None:
        """Phase 1: Lead ARCHITECT spin-up before sub-agent delegation."""
        self._close_text(now)
        crew = self.agents or self.add(Agents())
        arch = crew.find("planner")
        if arch is None:
            arch = Agent(
                key="planner",
                role="ARCHITECT",
                engine=str(p.get("planner") or "native_horus"),
                model=str(p.get("model") or ""),
            )
            crew.agents.insert(0, arch)
        self._set(crew, arch, PLANNING, now)
        arch.task = str(p.get("task") or "Decomposing target endpoints and test suite...")
        arch.activity = str(p.get("activity") or "")
        crew.revision += 1

    def _plan(self, p: dict[str, Any], now: float) -> None:
        self._close_text(now)
        crew = self.agents or self.add(Agents())
        prev_arch = crew.find("planner")
        arch_elapsed = (
            float(p["wall_s"])
            if p.get("wall_s") is not None
            else (now - prev_arch.started if prev_arch and prev_arch.started is not None else None)
        )
        crew.agents = []
        parts = [part for part in p.get("parts") or [] if isinstance(part, dict)]
        arch = Agent(
            key="planner",
            role="ARCHITECT",
            engine=str(p.get("planner") or ""),
            state=DONE,
            task=str(p.get("summary") or f"planned {len(parts)} part{'s' * (len(parts) != 1)}"),
            seconds=arch_elapsed,
        )
        crew.agents.append(arch)
        for part in parts:
            files = [str(f) for f in part.get("files") or []]
            role = str(part.get("role") or role_for(files))
            crew.agents.append(Agent(key=str(part.get("id") or ""), role=role, engine=str(part.get("engine") or ""),
                                     model=str(part.get("model") or ""), task=", ".join(files)))
        crew.agents.append(Agent(key="reviewer", role="AUDITOR", engine=str(p.get("reviewer") or ""),
                                 task="independent review of the combined change"))
        crew.revision += 1

    def _agent_tool(self, p: dict[str, Any], now: float) -> None:
        """Phase 3: Attach live tool invocation, stdout/diff lines, and warnings to a sub-agent card."""
        crew = self.agents or self.add(Agents())
        key = str(p.get("agent_key") or p.get("part_id") or "")
        agent = crew.find(key)
        if agent is None:
            return
        call_id = str(p.get("call_id") or f"t_{len(agent.tools) + 1}")
        entry = next((t for t in agent.tools if t.call_id == call_id), None)
        if entry is None:
            entry = AgentToolEntry(
                call_id=call_id,
                name=str(p.get("tool_name") or "tool"),
                target=str(p.get("target") or ""),
            )
            agent.tools.append(entry)
        if p.get("duration_ms") is not None:
            entry.seconds = float(p["duration_ms"]) / 1000.0
        elif p.get("seconds") is not None:
            entry.seconds = float(p["seconds"])
        if p.get("lines"):
            entry.lines = [str(ln) for ln in p["lines"]][:8]
        if p.get("warning"):
            entry.warning = str(p["warning"])
        badge = str(p.get("state") or "")
        state_map = {
            "ANALYZING": ANALYZING,
            "TOOL": TOOL,
            "GENERATING": GENERATING,
            "WRITING_CODE": WRITING_CODE,
            "RISK": RISK,
            "DONE": DONE,
        }
        if badge in state_map:
            self._set(crew, agent, state_map[badge], now)
        crew.revision += 1

    def _part(self, p: dict[str, Any], now: float) -> None:
        crew = self.agents or self.add(Agents())
        key = str(p.get("part_id") or p.get("id") or "")
        files = [str(f) for f in p.get("files") or []]
        agent = crew.find(key)
        if agent is None:
            agent = Agent(key=key, role=str(p.get("role") or role_for(files)), engine=str(p.get("engine") or ""), task=", ".join(files))
            crew.agents.append(agent)
        agent.engine = str(p.get("engine") or agent.engine)
        agent.model = str(p.get("model") or agent.model)
        status = str(p.get("status") or "")
        state = {
            "RUNNING": RUNNING,
            "ANALYZING": ANALYZING,
            "TOOL": TOOL,
            "GENERATING": GENERATING,
            "WRITING_CODE": WRITING_CODE,
            "INTEGRATED": DONE,
            "PLANNED": WAITING,
            "CANCELLED": STOPPED,
        }.get(status, RISK)
        self._set(crew, agent, state, now)
        if p.get("activity"):
            agent.activity = str(p["activity"]).strip()[:200]
        if p.get("wall_s") is not None:
            agent.seconds = float(p["wall_s"])
        if state == RISK:
            agent.activity = str(p.get("error") or status).strip()[:200]
        reviewer = crew.find("reviewer")
        workers = [a for a in crew.agents if a.role not in ("ARCHITECT", "AUDITOR")]
        if reviewer is not None and reviewer.state in (WAITING, RISK) and workers and all(a.state == DONE for a in workers):
            self._set(crew, reviewer, RUNNING, now)  # nothing else is left before the review

    def _review(self, p: dict[str, Any], now: float) -> None:
        crew = self.agents or self.add(Agents())
        agent = crew.find("reviewer")
        if agent is None:
            agent = Agent(key="reviewer", role="AUDITOR", engine=str(p.get("reviewer") or ""))
            crew.agents.append(agent)
        approved = str(p.get("verdict") or "") == "approved"
        self._set(crew, agent, DONE if approved else RISK, now)
        agent.activity = str(p.get("summary") or p.get("verdict") or "").strip()[:200]

    def _gate(self, crew: Agents, outcome: str, text: str, now: float) -> None:
        good = outcome in ("VERIFIED_SUCCESS", "INDEPENDENT_VERIFICATION_PENDING", "INTERNAL_CHECKS_PASSED")
        for agent in crew.agents:
            if agent.state in ACTIVE_STATES:
                self._set(crew, agent, DONE if good else RISK, now)
        crew.gate, crew.gate_text = outcome, text
        crew.revision += 1

    def _verified(self, p: dict[str, Any], ev: ProtocolEvent, now: float) -> None:
        outcome = str(p.get("outcome") or "FAILED")
        receipt = str(ev.evidence_id or p.get("verification_receipt_id") or "")
        if outcome == "VERIFIED_SUCCESS" and not (
            p.get("qca_verdict") == "accepted" and p.get("deterministic_all_passed") and receipt
        ):
            outcome = "FAILED"  # the same rule as the session state: no receipt, no success
        text = f"QCA {p.get('qca_verdict') or 'gave no verdict'} · {f'receipt {receipt}' if receipt else 'no receipt'}"
        crew = self.agents or self.add(Agents())
        self._gate(crew, outcome, text, now)
