# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Regression tests for parameterized audit probes (positive + fail-closed checks)."""

from __future__ import annotations

import importlib.util
import subprocess
from pathlib import Path

import pytest


def _load(rel: str):
    path = Path(__file__).resolve().parents[1] / rel
    spec = importlib.util.spec_from_file_location(path.stem, path)
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_parameterized_probes_reject_bad_head_and_dirty_guard(tmp_path: Path) -> None:
    probe = _load("scripts/audit_probes/probe_parameterized.py")
    rt_probe = _load("scripts/audit_probes/runtime_probe_parameterized.py")
    horus_root = Path(__file__).resolve().parents[1]

    with pytest.raises(ValueError, match="HEAD mismatch"):
        probe.verify_repo_pin(horus_root, "0" * 40, allow_dirty=True)

    with pytest.raises(ValueError, match="HEAD mismatch"):
        rt_probe.run_runtime_probe(tmp_path, horus_root, expected_head="0" * 40, allow_dirty=True)


def test_parameterized_probe_detects_a_real_uncommitted_edit(tmp_path: Path) -> None:
    """The checkout under test can be clean, including in GitHub Actions."""
    probe = _load("scripts/audit_probes/probe_parameterized.py")

    def git(*args: str) -> str:
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    git("init", "-q")
    tracked = tmp_path / "example.txt"
    tracked.write_text("original\n", encoding="utf-8")
    git("add", "example.txt")
    git("-c", "user.name=Test", "-c", "user.email=test@example.invalid",
        "commit", "--no-gpg-sign", "-qm", "clean fixture")
    head = git("rev-parse", "HEAD")
    assert probe.verify_repo_pin(tmp_path, head, allow_dirty=False)["dirty_count"] == 0

    tracked.write_text("modified after commit\n", encoding="utf-8")
    with pytest.raises(ValueError, match="dirty worktree"):
        probe.verify_repo_pin(tmp_path, None, allow_dirty=False)
    assert probe.verify_repo_pin(tmp_path, head, allow_dirty=True)["dirty_count"] == 1
