# SPDX-License-Identifier: Apache-2.0
"""Profile rules must survive a command reading files without naming them in its arguments."""

import os

import pytest

from horus import sandbox_os, workspace_scan
from horus.engine.tools import Toolbox
from horus.job.lock import LockUnavailable, run_locked
from test_restrictions_profile import EDIT_FRIENDLY, _repo, _turn_on

PROFILE = EDIT_FRIENDLY + """
[tools.bash]
permission = "ask"
allowlist = ["python3 inspect_files.py"]

[tools.read_file]
permission = "ask"
sensitive_file_patterns = ["**/vault/**"]
"""

needs_bwrap = pytest.mark.skipif(not sandbox_os.probe_bwrap_sandbox()["available"], reason="needs bubblewrap")


@pytest.fixture
def workspace(tmp_path):
    repo = _repo(tmp_path)
    (repo / ".git").mkdir()
    (repo / ".git" / "history").write_text("older bytes")
    (repo / "public.txt").write_text("public text")
    (repo / "alias").symlink_to("vault/notes.txt")
    os.link(repo / "vault" / "notes.txt", repo / "second-name")
    (repo / "inspect_files.py").write_text(
        "from pathlib import Path\n"
        "for name in ('public.txt', 'vault/notes.txt', 'alias', 'second-name', '.git/history'):\n"
        "    try: print(Path(name).read_text().strip())\n"
        "    except (FileNotFoundError, PermissionError): pass\n"
    )
    return repo


@needs_bwrap
@pytest.mark.parametrize("via", ["toolbox", "job", "verification"])
def test_indirect_reads_respect_profile_and_file_aliases(tmp_path, workspace, via):
    _turn_on(tmp_path, PROFILE)
    if via == "toolbox":
        status, out = Toolbox(workspace).run_command("python3 inspect_files.py").split("\n", 1)
        rc = int(status.removeprefix("exit="))
    elif via == "job":
        rc, out = run_locked("python3 inspect_files.py", workspace, ())
    else:
        rc, out, err, _ = sandbox_os.run_in_os_sandbox(
            ["python3", "inspect_files.py"], workspace, workspace_read_only=True,
            ro_subpaths=[workspace / "vault" / "notes.txt", workspace / ".git"],
        )
        assert not err
    assert rc == 0 and out.strip() == "public text"
    assert (workspace / "vault" / "notes.txt").read_text() == "vault text\n"


@needs_bwrap
def test_without_profile_keeps_existing_access(workspace):
    result = Toolbox(workspace).run_command("python3 inspect_files.py")
    assert result.startswith("exit=0") and result.count("vault text") == 3


@needs_bwrap
def test_incomplete_inventory_blocks_before_launch(tmp_path, workspace, monkeypatch):
    _turn_on(tmp_path, PROFILE)
    monkeypatch.setattr(workspace_scan, "MAX_FILES", 1)
    with pytest.raises(sandbox_os.SandboxUnavailableError, match="scan"):
        sandbox_os.run_in_os_sandbox(["python3", "inspect_files.py"], workspace)
    with pytest.raises(LockUnavailable, match="scan"):
        run_locked("python3 inspect_files.py", workspace, ())


def test_direct_sandbox_cannot_fall_back_under_profile(tmp_path, workspace, monkeypatch):
    _turn_on(tmp_path, PROFILE)
    monkeypatch.setattr(sandbox_os, "probe_bwrap_sandbox", lambda: {"available": False})
    with pytest.raises(sandbox_os.SandboxUnavailableError, match="unavailable"):
        sandbox_os.run_in_os_sandbox(["python3", "inspect_files.py"], workspace)
