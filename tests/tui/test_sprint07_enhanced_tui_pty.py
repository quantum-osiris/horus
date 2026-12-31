# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Sprint 07 PTY & framing tests for the enhanced HORUS TUI, 6 integrated views, branding & F6 reconciliation."""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from screen import Console, FakeOllama

from horus.tui.rendering.ansi import display_width, strip_ansi
from horus.tui.rendering.chrome import WORDMARK
from horus.tui.rendering.stream import highlight_code_line
from horus.tui.rendering.theme import RenderProfile, render_startup_banner
from horus.tui.runtime import HorusRuntimeController
from horus.tui.views.dashboard import render_dashboard_frame


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "src").mkdir(parents=True)
    (root / "src" / "circuit.py").write_text("LANG = 'dna::}{::lang'\n", encoding="utf-8")
    for args in (
        ["init", "-q", "-b", "main"],
        ["add", "-A"],
        ["-c", "user.name=t", "-c", "user.email=t@localhost", "commit", "-qm", "init"],
    ):
        subprocess.run(["git", *args], cwd=root, check=True)
    return root


def _profile(cols: int, rows: int = 34, *, tty: bool = True, unicode_ok: bool = True) -> RenderProfile:
    return RenderProfile(
        is_tty=tty,
        color_mode="truecolor" if tty else "none",
        unicode_ok=unicode_ok,
        is_termux=cols <= 56,
        columns=cols,
        rows=rows,
    )


def test_sprint07_header_branding_expanded_and_compact() -> None:
    tall = strip_ansi(
        render_startup_banner(
            _profile(100, rows=36),
            substrate_label="Node Beta · WSL2",
            repo_name="horus",
            branch="horus/sprint-07-consolidation",
            model="qwen25c-7b-16k:latest",
            engine_id="native_horus",
            mode="inline",
            context_window=16384,
            policy="team",
            session_id="hsess_sprint07",
        )
    )
    assert all(mark in tall for mark in WORDMARK)
    for required in (
        "Autonomous Engineering Workforce",
        "Educated by THOTH",
        "Qualified by Evidence",
        "Powered by dna::}{::lang",
        "Agile Defense Systems LLC · CAGE 9HUP5",
    ):
        assert required in tall, f"Missing {required!r} in expanded banner:\n{tall}"

    compact = strip_ansi(
        render_startup_banner(
            _profile(44, rows=20),
            substrate_label="Node Alpha · Termux",
            repo_name="horus",
            branch="main",
            model="qwen25c-7b-16k",
            engine_id="native_horus",
            mode="compact",
            context_window=16384,
        )
    )
    assert all(display_width(ln) <= 44 for ln in compact.splitlines())
    assert "HORUS" in compact


def test_dashboard_six_views_numeric_zero_vs_missing_and_f6_banner(repo: Path, tmp_path: Path) -> None:
    ctrl = HorusRuntimeController(
        repo=repo,
        db_path=tmp_path / "horus.db",
        use_os_sandbox=False,
        chat_fn=lambda *_a, **_k: {"content": "ok", "done": True},
    )
    try:
        prof = _profile(110, rows=28)
        # Numeric zero throughput must render as 0.0 tok/s, never Unknown
        ctrl.state.telemetry["gen_tok_s"] = 0.0
        ctrl.state.active_tab = "System"
        sys_frame = strip_ansi(render_dashboard_frame(ctrl, prof))
        assert "0.0 tok/s" in sys_frame
        assert "Context: ~" in sys_frame

        # Missing throughput must render as Unknown
        ctrl.state.telemetry["gen_tok_s"] = None
        ctrl.inspect_models_telemetry = lambda: {  # type: ignore[method-assign]
            "ollama_reachable": True,
            "models": [
                {
                    "name": ctrl.model,
                    "active": True,
                    "resident": True,
                    "residency_known": True,
                    "vram_mib": 0.0,
                    "gen_tok_s": None,
                }
            ],
        }
        sys_frame_zero_vram = strip_ansi(render_dashboard_frame(ctrl, prof))
        assert "model_vram=0.0 MiB" in sys_frame_zero_vram
        assert "Throughput       : Unknown" in sys_frame_zero_vram

        for tab, expected_heading in (
            ("Console", "Describe your engineering objective"),
            ("Missions", "ENGINEERING MISSIONS & DISPATCH QUEUE"),
            ("Workforce", "AUTONOMOUS WORKFORCE & THOTH ROLES"),
            ("Research", "SCIENTIFIC RESEARCH & dna::}{::lang CLASSICAL SIMULATION"),
            ("Evidence", "INDEPENDENT VERIFICATION RECEIPTS & GOVERNANCE"),
        ):
            ctrl.state.active_tab = tab
            frame = strip_ansi(render_dashboard_frame(ctrl, prof))
            assert expected_heading in frame, (tab, frame)
            if tab == "Workforce":
                for role_name in ("Pi (planning)", "OpenCode (implementation)", "Aider (implementation)", "Mistral Vibe (read_only_review)", "Goose (implementation)"):
                    assert role_name in frame

        # Arm proposal selftest -> visible F6 context-specific banner appears
        p = ctrl.proposals.selftest()
        ctrl.present_proposal(p)
        armed_frame = strip_ansi(render_dashboard_frame(ctrl, prof))
        assert "[PROPOSAL ARMED · F6 Approve-Once]" in armed_frame
        assert p["digest"][:12] in armed_frame
    finally:
        ctrl.close()


def test_pty_dashboard_f3_f4_views_and_unambiguous_f6_approval_replay_refusal(repo: Path, tmp_path: Path) -> None:
    """Real PTY test: F3 System, F4 Workforce, F7 Missions, F8 Research, and F6 single-use proposal gate."""
    with Console(repo, tmp_path, "--dashboard", cols=110, rows=28) as con:
        con.wait("HORUS SOVEREIGN")
        # F3 -> System
        con.keys("\x1bOR")
        con.wait("DUAL-SUBSTRATE & LIVE INFERENCE TELEMETRY")
        # F4 -> Workforce
        con.keys("\x1bOS")
        con.wait("AUTONOMOUS WORKFORCE & THOTH ROLES")
        # F7 -> Missions
        con.keys("\x1b[18~")
        con.wait("ENGINEERING MISSIONS & DISPATCH QUEUE")
        # F8 -> Research
        con.keys("\x1b[19~")
        con.wait("SCIENTIFIC RESEARCH & dna::}{::lang")

        sandbox_root = tmp_path / "horus" / "proposals" / "sandbox"
        # Unarmed F6 press must NOT switch tabs and must refuse execution cleanly
        con.keys("\x1b[17~")
        con.wait("Not approved:")
        assert not list(sandbox_root.glob("prop_*/marker.txt"))

        # Run /proposal selftest -> Enter does NOT approve; F6 approves once; 2nd F6 refuses replay
        con.keys("/proposal selftest\r")
        con.wait("Ready: press F6")
        # Pasted fake /approve does not bypass F6 hardware proposal gesture
        con.keys("\x1b[200~/approve fake\x1b[201~\r")
        time.sleep(0.3)
        assert not list(sandbox_root.glob("prop_*/marker.txt"))

        # Press F6 once after 0.8s accidental-keypress grace window -> executes selftest marker once
        time.sleep(0.9)
        con.keys("\x1b[17~")
        con.wait("Approved once")
        markers = list(sandbox_root.glob("prop_*/marker.txt"))
        assert len(markers) == 1
        marker_bytes = markers[0].read_bytes()

        # Press F6 second time -> replay refused, marker file unchanged
        con.keys("\x1b[17~")
        con.wait("Not approved:")
        assert list(sandbox_root.glob("prop_*/marker.txt")) == markers
        assert markers[0].read_bytes() == marker_bytes

        # Resize to narrow Termux width and verify clean survival + exit
        con.resize(48, 22)
        con.read(0.4)
        con.keys("/exit\r")
        assert con.proc.wait(timeout=15) == 0


def test_pty_workspace_branding_f3_f4_and_f6_gate(repo: Path, tmp_path: Path) -> None:
    """Real PTY test on default Textual workspace: branding, F3/F4 inspector, F6 proposal gate & syntax highlighting."""
    ollama = FakeOllama(["Here is `dna::}{::lang` Python:\n```python\ndef run():\n    return 42\n```"])
    sandbox_root = tmp_path / "horus" / "proposals" / "sandbox"
    with Console(repo, tmp_path, ollama=ollama.url, cols=105, rows=30, full=True) as con:
        con.wait("Ask about this project")
        txt0 = con.screen.text()
        assert "Autonomous Engineering Workforce" in txt0
        assert "CAGE 9HUP5" in txt0
        assert "dna::}{::lang" in txt0

        # F4 opens Workforce section in Inspector
        con.keys("\x1bOS")
        con.wait("WORKFORCE")
        # F3 switches Inspector to System section
        con.keys("\x1bOR")
        con.wait("SYSTEM")
        # Close inspector via Ctrl+B
        con.keys("\x02")
        con.read(0.3)

        # /proposal selftest + F6 once + F6 replay refusal in Textual workspace
        con.keys("/proposal ")
        con.read(0.25)
        con.keys("selftest\r")
        con.wait("F6 Approve rev")
        time.sleep(0.9)
        con.keys("\x1b[17~")
        con.wait("Approved once")
        markers = list(sandbox_root.glob("prop_*/marker.txt"))
        assert len(markers) == 1
        marker_bytes = markers[0].read_bytes()
        con.keys("\x1b[17~")
        con.wait("Not approved:")
        assert markers[0].read_bytes() == marker_bytes

        # Streaming + code block rendering
        con.keys("Show example\r")
        con.wait("return 42")
        con.wait("Idle")
        con.keys("/exit\r")
        con.wait(lambda: con.proc.poll() is not None, 15)
        assert con.proc.returncode == 0

    # Direct syntax highlighting check
    hl = highlight_code_line("def pulse(q): return 1", _profile(80), "python")
    assert "\x1b[" in hl and "def" in strip_ansi(hl)
