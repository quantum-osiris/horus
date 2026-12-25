import os
from pathlib import Path

from horus import workspace_scan
from horus.workspace_scan import WorkspaceScan


def test_scan_starts_below_an_unopenable_root(tmp_path, monkeypatch):
    """Android refuses open('/'); scanning must start at the first openable ancestor."""
    (tmp_path / "a.py").write_text("x = 1\n")
    real_open = os.open

    def guarded(path, flags, *args, **kwargs):
        if kwargs.get("dir_fd") is None and Path(path) == Path("/"):
            raise PermissionError(13, "Permission denied", "/")
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(workspace_scan.os, "open", guarded)
    names = [Path(p).name for p in WorkspaceScan(tmp_path).files()]
    assert "a.py" in names
