# SPDX-License-Identifier: Apache-2.0
"""The same original ASCII mark fits the terminal, the hosted workspace and plain replies."""

from horus.tui.rendering.ansi import display_width, strip_ansi
from horus.tui.rendering.chrome import HeaderFacts, render_header
from horus.tui.rendering.theme import RenderProfile


def test_ascii_header_includes_eye_and_runtime_metadata_without_wrapping():
    facts = HeaderFacts("Node Alpha", "sample", "demo", "test-model", "native_horus", "inline")
    profile = RenderProfile(True, "none", False, False, 100, 24)
    header = render_header(profile, facts)
    assert "( @ )" in header
    assert header.isascii()
    for field in ("Node Alpha", "sample (demo)", "test-model", "Independent Agentic Workforce", "Governed by Design"):
        assert field in header
    for width in range(57, 105):
        for unicode_ok in (True, False):
            p = RenderProfile(True, "ansi16", unicode_ok, False, width, 24)
            lines = strip_ansi(render_header(p, facts)).splitlines()
            assert {display_width(line) for line in lines} == {min(width - 1, 96)}
    for p in (RenderProfile(True, "none", True, False, 100, 17), RenderProfile(False, "none", True, False, 100, 40)):
        assert "( @ )" not in render_header(p, facts)


def test_ascii_art_scales_in_whole_shapes():
    from horus.tui.rendering.banner import horus_banner

    assert "( @ )" in horus_banner()
    assert len(horus_banner(40).splitlines()) >= 4
    assert "HORUS" in horus_banner(24)
    for width in range(120):
        art = horus_banner(width)
        assert art.isascii()
        assert all(len(line) <= width and line == line.rstrip() for line in art.splitlines())


def test_hosted_welcome_reflows_while_typing_and_leaves_the_draft_alone(tmp_path, monkeypatch):
    from pathlib import Path

    import pytest

    pytest.importorskip("textual")
    monkeypatch.syspath_prepend(str(Path(__file__).parent))
    from screen import Console

    repo = tmp_path / "workspace"
    repo.mkdir()
    with Console(repo, tmp_path, cols=80, rows=24, full=True, extra_env={"HORUS_QAL_TERMINAL": "1"}) as c:
        c.wait("Ask OSIRIS or type /assist and a question")
        c.wait("( @ )")
        assert "<( @ )>  HORUS" in c.screen.text()
        c.keys("unsent draft")
        c.wait("unsent draft")
        for width, height, full in ((44, 18, False), (96, 32, True), (96, 16, False), (96, 28, True)):
            c.resize(width, height)
            c.wait(lambda: "unsent draft" in c.screen.text() and "Ask OSIRIS" in c.screen.text())
            assert ("( @ )" in c.screen.text()) == full
        assert "<.____( @ )" in c.screen.text()
        c.keys("\x11")
        c.wait(lambda: c.proc.poll() is not None)
        assert c.proc.returncode == 0
