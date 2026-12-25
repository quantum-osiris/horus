# SPDX-License-Identifier: Apache-2.0
"""CFG-001. Inspect the installed launcher and Python package without running HORUS."""

from __future__ import annotations

import importlib.util
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys


def inspect_runtime(root: Path) -> dict:
    """Record only identities and a dirty bit. Never add the checkout to sys.path."""
    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "--no-optional-locks", "-C", str(root), *args],
            stderr=subprocess.DEVNULL, timeout=30, text=True, errors="replace",
        ).strip()

    substrate = "other"
    if "/com.termux/" in sys.prefix or "/com.termux/" in os.environ.get("PREFIX", ""):
        substrate = "termux"
    elif "wsl2" in platform.release().lower():
        substrate = "wsl2"
    exe = shutil.which("horus")
    launcher = Path(exe).resolve() if exe else None
    spec = importlib.util.find_spec("horus")
    module = Path(spec.origin).resolve() if spec and spec.origin else None
    root = root.resolve()
    report = {
        "platform": substrate, "python": sys.executable, "python_version": platform.python_version(),
        "installed_command": exe, "launcher": str(launcher) if launcher else None,
        "import_path": str(module) if module else None, "root": str(root),
        "head": None, "branch": None, "dirty": None,
    }
    errors = []
    try:
        if Path(git("rev-parse", "--show-toplevel")).resolve() != root:
            raise ValueError
        report["head"] = git("rev-parse", "--verify", "HEAD")
        report["branch"] = git("branch", "--show-current") or "(detached)"
        report["dirty"] = bool(git("status", "--porcelain", "-uall"))
    except (OSError, ValueError, subprocess.SubprocessError):
        errors.append("Could not verify this Git checkout.")
    if module != root / "src/horus/__init__.py":
        errors.append("The installed Python package does not resolve to this checkout.")
    if not launcher or not launcher.is_file():
        errors.append("The horus command was not found on PATH.")
    else:
        try:
            with launcher.open("rb") as stream:
                shebang = stream.readline(1024).strip()
            if shebang != b"#!" + os.fsencode(sys.executable):
                errors.append("Launcher interpreter differs or is a wrapper. Verify it independently.")
        except OSError:
            errors.append("Cannot inspect the installed launcher.")
    return {**report, "errors": errors}


if __name__ == "__main__":
    result = inspect_runtime(Path(__file__).resolve().parents[1])
    print(json.dumps(result, sort_keys=True, indent=2))
    raise SystemExit(1 if result["errors"] else 0)
