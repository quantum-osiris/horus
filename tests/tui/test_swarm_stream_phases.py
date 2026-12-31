# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Verification of the 4-phase animated ephemeral [SWARM] stream viewport, Tab sub-agent focus,
inline [Y/n] synthesis gate, and multi-line pasted command batch execution."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_workspace_app import _workspace
from textual import events

from horus.tui.runtime import HorusRuntimeController
from horus.tui.workspace.prompt import ApprovalBar
from horus.tui.workspace.stream import AgentsView


@pytest.fixture
def demo_repo(tmp_path: Path) -> Path:
    root = tmp_path / "swarm_demo"
    (root / "tests").mkdir(parents=True)
    (root / "jwt_auth.py").write_text("SECRET = 'fallback'\n")
    (root / "tests" / "test_auth.py").write_text("def test_ok():\n    assert True\n")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def test_four_phase_swarm_lifecycle_and_hitl_gate(
    demo_repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    gates = {k: threading.Event() for k in ("phase1", "phase2", "phase3", "phase4")}

    def fake_dispatch(self: Any, binding: Any, *, engine: str, policy: str, on_event: Any, **_kw: Any) -> dict[str, Any]:
        assert policy == "team"

        def emit(kind: str, **payload: Any) -> None:
            on_event({"event_type": kind, "producer": "horus.team", "payload": payload})

        # Phase 1: Lead ARCHITECT spin-up
        emit(
            "team.planning",
            planner="native_horus",
            model="agy-bonsai-2-27b:4k",
            task="Decomposing target endpoints across auth module and test suite...",
        )
        gates["phase1"].wait(10)

        # Phase 2: Sub-agent delegation & concurrent spin-up
        emit(
            "team.planned",
            planner="native_horus",
            reviewer="native_horus",
            wall_s=0.42,
            summary="Identified targets: jwt_auth.py. Delegating to [AUDITOR] and [TESTGEN].",
            parts=[
                {"id": "p_test", "role": "TESTGEN", "engine": "native_horus", "model": "agy-bonsai-2-27b:4k", "files": ["tests/test_auth.py"]},
            ],
        )
        emit("team.part.updated", part_id="reviewer", role="AUDITOR", status="ANALYZING", engine="native_horus")
        emit(
            "team.part.updated",
            part_id="p_test",
            role="TESTGEN",
            status="GENERATING",
            activity="Synthesizing fixture scaffolding for authentication harness...",
        )
        gates["phase2"].wait(10)

        # Phase 3: Tool telemetry expansion & static analysis risk found
        emit(
            "team.tool.updated",
            agent_key="reviewer",
            call_id="rg1",
            tool_name="ripgrep_search",
            target='pattern: "SECRET"',
            duration_ms=180,
            lines=["jwt_auth.py:1: SECRET = 'fallback'"],
            warning="Unpinned secret fallback detected at line 1.",
            state="RISK",
        )
        emit(
            "team.tool.updated",
            agent_key="p_test",
            call_id="fp1",
            tool_name="file_patch",
            target="target: tests/test_auth.py",
            duration_ms=290,
            lines=["+ def test_jwt_tampered_payload_rejected():", "+     assert True"],
            state="WRITING_CODE",
        )
        gates["phase3"].wait(10)

        # Phase 4: Completion & Synthesis
        (demo_repo / "jwt_auth.py").write_text("SECRET = None  # pinned\n")
        emit("team.part.updated", part_id="p_test", status="INTEGRATED", wall_s=0.88)
        emit(
            "team.review.completed",
            verdict="approved",
            reviewer="native_horus",
            summary="Auditor identified 1 credential fallback risk; regression test suite added.",
        )
        gates["phase4"].wait(10)
        return {
            "outcome": "INDEPENDENT_VERIFICATION_PENDING",
            "accepted": False,
            "changed_files": ["jwt_auth.py"],
            "diff": "--- a/jwt_auth.py\n+++ b/jwt_auth.py\n-SECRET = 'fallback'\n+SECRET = None  # pinned\n",
        }

    monkeypatch.setattr(HorusRuntimeController, "_dispatch_assignment", fake_dispatch)

    async def run() -> None:
        async with _workspace(demo_repo, tmp_path, size=(140, 45), auto_approve=True) as d:
            d.app._set_mode("swarm")
            await d.until(lambda: d.app.mode == "swarm")
            assert "Swarm Active" in d.lines()[0]

            await d.send("Fix jwt_auth.py secret fallback and add regression tests in tests/test_auth.py.")

            # Phase 1 check
            await d.until(lambda: "Planning..." in d.screen() and "[ARCHITECT]" in d.screen())
            assert "AGENTS: 1 active" in d.lines()[-1]
            gates["phase1"].set()

            # Phase 2 check
            await d.until(lambda: "Analyzing..." in d.screen() and "Generating.." in d.screen())
            assert "AGENTS: 2 active" in d.lines()[-1]
            gates["phase2"].set()

            # Phase 3 check
            await d.until(lambda: "ripgrep_search" in d.screen() and "file_patch" in d.screen())
            scr3 = d.screen()
            assert "Risk Found" in scr3 and "Writing Code" in scr3
            assert "Warning: Unpinned secret fallback detected" in scr3
            assert "+ def test_jwt_tampered_payload_rejected():" in scr3
            gates["phase3"].set()
            gates["phase4"].set()

            # Phase 4 check: Synthesis (Lead Agent) + [Y/n] HITL gate even with auto_approve=True
            await d.idle()
            scr4 = d.screen()
            assert "SYNTHESIS (Lead Agent)" in scr4
            bar = d.app.query_one(ApprovalBar)
            assert bar.is_open and "Approve patch? [Y/n] or provide guidance to swarm..." in scr4

            # Dismiss bar, then verify Tab cycles sub-agent card focus
            await d.look_at_bar()
            await d.pilot.press("tab")
            assert bar.has_focus
            await d.pilot.press("y")
            await d.idle()
            assert not bar.is_open

            d.app.composer.focus()
            await d.pilot.press("tab")
            av = d.app.query_one(AgentsView)
            assert av.has_focus and av.focused_idx == 0
            await d.pilot.press("tab")
            assert av.focused_idx == 1

    try:
        asyncio.run(asyncio.wait_for(run(), 45))
    finally:
        for g in gates.values():
            g.set()


def test_multiline_pasted_batch_executes_sequentially(demo_repo: Path, tmp_path: Path) -> None:
    other = tmp_path / "other_repo"
    other.mkdir()
    for args in (
        ["init", "-q", "-b", "main"],
        ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "--allow-empty", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=other, check=True)

    async def run() -> None:
        async with _workspace(demo_repo, tmp_path, size=(120, 35), auto_approve=True) as d:
            batch_text = f"model alpha:1\nrepo {other}\nmode swarm"
            d.app.composer.post_message(events.Paste(batch_text))
            await d.until(lambda: bool(d.app.composer.text))
            await d.pilot.press("enter")
            await d.until(lambda: d.app.snap.model == "alpha:1" and d.app.mode == "swarm", seconds=15)
            await d.idle()
            assert "other_repo:main" in d.lines()[0]

    asyncio.run(asyncio.wait_for(run(), 45))
