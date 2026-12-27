# SPDX-License-Identifier: Apache-2.0
"""Update the Termux CLI that requested this APK, using its exact Git revision."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, distribution
from importlib.util import find_spec
import json
from pathlib import Path
import re
import shutil
import site
import subprocess
import sys
import sysconfig
import tempfile
from urllib.parse import unquote, urlsplit

REPO = "https://github.com/quantum-osiris/horus.git"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def update_editable(root: Path, revision: str) -> None:
    """Keep the existing editable link and any unrelated checkout untouched."""
    if not (root / ".git").exists() or git(root, "branch", "--show-current") != "main":
        raise RuntimeError(f"Editable HORUS at {root} must be on main. Switch branches manually first.")
    if git(root, "status", "--porcelain"):
        raise RuntimeError(f"Preserve your local edits in {root} before updating.")
    if git(root, "rev-parse", "HEAD") != revision:
        # The APK cache is shallow. Fetch the pinned commit and its ancestry directly.
        git(root, "fetch", "--no-tags", "--no-write-fetch-head", REPO, revision)
        try:
            git(root, "merge-base", "--is-ancestor", "HEAD", revision)
        except subprocess.CalledProcessError as exc:
            raise RuntimeError(f"Cannot fast-forward {root}. Check for local commits or shallow history.") from exc
        git(root, "merge", "--ff-only", "--no-overwrite-ignore", revision)
    if git(root, "rev-parse", "HEAD") != revision:
        raise RuntimeError("Editable CLI checkout did not reach the requested commit.")


def update_package(source: Path, revision: str, user_install: bool, *, fresh: bool = False) -> None:
    # Do not build from a moving branch or leave pip build files in the Android checkout.
    with tempfile.TemporaryDirectory(prefix="horus-cli-") as tmp:
        archive = Path(tmp) / f"horus-{revision}.zip"
        git(source, "archive", "--format=zip", "--prefix=horus/", "-o", str(archive), revision)
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "install",
            *([] if fresh else ["--no-deps", "--force-reinstall"]),
            *(["--user"] if user_install else []), str(archive),
        ], check=True)


def update(source: Path, revision: str, *, bootstrap: bool = False) -> None:
    if not re.fullmatch("[0-9a-f]{40}", revision) or git(source, "rev-parse", "HEAD") != revision:
        raise RuntimeError("The Android source changed during the build.")
    if git(source, "status", "--porcelain"):
        raise RuntimeError("Local changes appeared in the build checkout. Preserve them before retrying.")
    fresh = False
    try:
        dist = distribution("horus")
    except PackageNotFoundError:
        # Never replace an unknown launcher or shadow a different checkout on first install.
        if not bootstrap or shutil.which("horus") or find_spec("horus") is not None:
            raise
        update_package(source, revision, False, fresh=True)
        fresh = True
        dist = distribution("horus")
    packages = Path(dist.locate_file("")).resolve()
    # Android Python builds can disable the user site entirely.
    user_site = site.getusersitepackages()
    user_install = user_site is not None and packages == Path(user_site).resolve()
    if not user_install and packages != Path(sysconfig.get_path("purelib")).resolve():
        raise RuntimeError("HORUS is outside the active Python installation.")
    scripts = Path(site.getuserbase()) / "bin" if user_install else Path(sysconfig.get_path("scripts"))
    launcher = shutil.which("horus")
    if not launcher or not (scripts / "horus").is_file() or not (scripts / "horus").samefile(launcher):
        raise RuntimeError("The horus launcher and Python environment do not match.")
    spec = find_spec("horus")
    if spec is None or not spec.origin:
        raise RuntimeError("Cannot locate the active HORUS package.")
    package = Path(spec.origin).resolve().parent
    direct = json.loads(dist.read_text("direct_url.json") or "{}")
    if direct.get("dir_info", {}).get("editable"):
        url = urlsplit(direct.get("url", ""))
        root = Path(unquote(url.path)).resolve()
        if url.scheme != "file" or package != root / "src/horus":
            raise RuntimeError("Active HORUS code does not match the registered editable checkout.")
        update_editable(root, revision)
    elif package == packages / "horus":
        if not fresh:
            update_package(source, revision, user_install)
    else:
        raise RuntimeError("Another checkout shadows the installed HORUS package.")

    # HORUS versions can share the same package version number. Check the actual installed code.
    for name in git(source, "ls-files", "--", "src/horus/*.py", "src/horus/studio_core.js").splitlines():
        installed = package / Path(name).relative_to("src/horus")
        if installed.read_bytes() != (source / name).read_bytes():
            raise RuntimeError(f"Installed file does not match the Android build: {name}")
    subprocess.run([launcher, "android", "update", "--help"], check=True, stdout=subprocess.DEVNULL)
    print(f"Updated the Termux CLI to {revision}. Restart open HORUS sessions to use it.")


if __name__ == "__main__":
    try:
        update(Path(__file__).resolve().parents[1], sys.argv[1], bootstrap=sys.argv[2:] == ["--bootstrap"])
    except (OSError, ValueError, PackageNotFoundError, RuntimeError, subprocess.CalledProcessError) as exc:
        sys.exit(f"HORUS CLI update failed: {exc}")
