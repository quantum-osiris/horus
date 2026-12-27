# SPDX-License-Identifier: Apache-2.0
"""Verify selection of the active Termux environment against a local main and a disposable CLI."""

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import venv

import pytest

pytestmark = pytest.mark.skipif(os.name != "posix", reason="Termux runs on Android")
HELPER = Path(__file__).resolve().parents[1] / "android/update-horus-cli.py"


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def source(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    repo = tmp_path / "build"
    (repo / "android").mkdir(parents=True)
    shutil.copy(HELPER, repo / "android")
    package = repo / "src/horus"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    (package / "cli.py").write_text("VERSION = 1\n")
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "Local Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "add", ".")
    git(repo, "commit", "-qm", "old")
    (package / "cli.py").write_text("VERSION = 2\n")
    git(repo, "commit", "-qam", "new")

    prefix = tmp_path / "env"
    venv.EnvBuilder(symlinks=True, with_pip=False).create(prefix)
    library = prefix / f"lib/python{sys.version_info.major}.{sys.version_info.minor}/site-packages"
    metadata = library / "horus-0.1.0.dist-info"
    metadata.mkdir()
    (metadata / "METADATA").write_text("Name: horus\nVersion: 0.1.0\n")
    (tmp_path / "lib").symlink_to(library, target_is_directory=True)
    launcher = prefix / "bin/horus"
    launcher.write_text(f"#!{prefix}/bin/python\nfrom horus.cli import VERSION\nassert VERSION == 2\n")
    launcher.chmod(0o700)
    monkeypatch.setenv("PATH", str(prefix / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.delenv("PYTHONPATH", raising=False)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{repo.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "https://github.com/quantum-osiris/horus.git")
    return repo


def update(repo: Path, revision: str = "HEAD") -> subprocess.CompletedProcess:
    return subprocess.run(
        [str(repo.parent / "env/bin/python"), "-P", str(repo / "android" / HELPER.name), git(repo, "rev-parse", revision)],
        cwd=repo.parent, capture_output=True, text=True, timeout=20,
    )


def test_package_uses_pinned_archive_and_checks_installed_files(source: Path) -> None:
    library = source.parent / "lib"
    (library / "sitecustomize.py").write_text("import site\nsite.getusersitepackages = lambda: None\n")
    package = library / "horus"
    package.mkdir()
    (package / "__init__.py").write_text("")
    (package / "cli.py").write_text("VERSION = 1\n")
    # This pip stand-in runs only in the temporary venv, without contacting a package index.
    (library / "pip.py").write_text("""
from pathlib import Path
import sys, zipfile
assert sys.argv[1:-1] == ["--isolated", "install", "--no-deps", "--force-reinstall"]
with zipfile.ZipFile(sys.argv[-1]) as archive:
    Path(__file__).with_name("horus").joinpath("cli.py").write_bytes(archive.read("horus/src/horus/cli.py"))
""")
    assert update(source, "HEAD^").returncode != 0
    assert (package / "cli.py").read_text() == "VERSION = 1\n"
    result = update(source)
    assert result.returncode == 0, result.stderr
    assert git(source, "rev-parse", "HEAD") in result.stdout
    assert git(source, "status", "--porcelain") == ""
    (package / "cli.py").write_text("VERSION = 0\n")
    (library / "pip.py").write_text("pass\n")
    assert "does not match" in update(source).stderr


def test_wrong_launcher_and_changed_build_source_cannot_update_the_cli(source: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    other = source.parent / "other"
    other.mkdir()
    (other / "horus").write_text("#!/bin/sh\nexit 1\n")
    (other / "horus").chmod(0o700)
    monkeypatch.setenv("PATH", str(other) + os.pathsep + os.environ["PATH"])
    assert "do not match" in update(source).stderr
    (source / "src/horus/cli.py").write_text("local change")
    assert "Local changes" in update(source).stderr


def test_editable_install_only_fast_forwards_clean_main(source: Path) -> None:
    root = source.parent / "editable"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "fetch", "-q", str(source), git(source, "rev-parse", "HEAD^"))
    git(root, "merge", "-q", "--ff-only", "FETCH_HEAD")
    old = git(root, "rev-parse", "HEAD")
    library = source.parent / "lib"
    (library / "horus.pth").write_text(f"{root}/src\n")
    direct = library / "horus-0.1.0.dist-info/direct_url.json"
    direct.write_text(json.dumps({"url": source.as_uri(), "dir_info": {"editable": True}}))
    assert "registered editable checkout" in update(source).stderr
    assert git(root, "rev-parse", "HEAD") == old
    direct.write_text(json.dumps({"url": root.as_uri(), "dir_info": {"editable": True}}))

    git(root, "switch", "-qc", "work")
    assert update(source).returncode != 0
    assert git(root, "branch", "--show-current") == "work"
    git(root, "switch", "-q", "main")
    cli = root / "src/horus/cli.py"
    original = cli.read_text()
    cli.write_text("my local edit")
    assert update(source).returncode != 0
    assert cli.read_text() == "my local edit" and git(root, "rev-parse", "HEAD") == old
    cli.write_text(original)
    result = update(source)
    assert result.returncode == 0, result.stderr
    assert git(root, "rev-parse", "HEAD") == git(source, "rev-parse", "HEAD")
    assert json.loads(direct.read_text())["dir_info"]["editable"] is True
