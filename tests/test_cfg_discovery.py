# SPDX-License-Identifier: Apache-2.0
"""Discovery never imports the inspected package or prints workspace contents."""

import json
import os
from pathlib import Path
import subprocess
import sys

from scripts.inspect_config_runtime import inspect_runtime


def test_discovery_records_exact_installation_and_detects_drift(tmp_path, monkeypatch):
    root = tmp_path / "checkout"
    root.mkdir()
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=test", "-c", "user.email=test@example.invalid",
                    "commit", "--allow-empty", "-qm", "baseline"], check=True)
    launcher = tmp_path / "horus"
    launcher.write_text(f"#!{sys.executable}\nraise AssertionError('never execute')\n")
    launcher.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    import horus
    initial = inspect_runtime(root)
    assert initial["head"] == subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    assert initial["installed_command"] == str(launcher)
    assert initial["import_path"] == str(Path(horus.__file__).resolve())
    assert initial["dirty"] is False and initial["errors"]  # the installed package differs
    (root / "private-filename").write_text("private-contents")
    before = (root / ".git/index").read_bytes()
    dirty = inspect_runtime(root)
    assert dirty["dirty"] and "private-" not in json.dumps(dirty)
    assert (root / ".git/index").read_bytes() == before
