# SPDX-License-Identifier: Apache-2.0
"""Run the APK's bundled script with a local Git remote and stub the Termux boundary."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "android/app/src/main/assets/update-release.sh"
REPO = "https://github.com/quantum-osiris/horus"
APK = b"test release"
DIGEST = hashlib.sha256(APK).hexdigest()
pytestmark = pytest.mark.skipif(os.name != "posix", reason="Termux runs Bash on Android")


def run_update(home: Path, revision: str, *, digest: str = DIGEST, mode: str = "upgrade"):
    assert SCRIPT.is_file(), "The GitHub APK needs a self-contained Termux installer"
    return subprocess.run(
        ["bash", str(SCRIPT), "a" * 32, revision, digest, mode],
        cwd=home, text=True, capture_output=True, timeout=20,
    )


@pytest.fixture
def release(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    def tool(name: str, script: str) -> None:
        path = tmp_path / "bin" / name
        path.write_text("#!/bin/bash\nset -eu\n" + script)
        path.chmod(0o700)

    remote = tmp_path / "remote"
    (remote / "android").mkdir(parents=True)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin/python").symlink_to(sys.executable)
    # Environments running tests without pip should not try to install a system package.
    tool("pkg", '[[ "$*" == "install -y python-pip" ]]')
    tool("am", 'echo "${!#}" >> "$HOME/events"')
    tool("curl", """
if [[ "${USE_MIRROR:-}" ]]; then
    [[ "${!#}" == "https://raw.githubusercontent.com/quantum-osiris/horus/android-file-$EXPECTED/HORUS.apk" ]] || exit 22
else
    [[ "${!#}" == "https://github.com/quantum-osiris/horus/releases/download/android-$EXPECTED/HORUS.apk" ]]
fi
while [[ $1 != --output ]]; do shift; done
printf "test release" > "$2"
""")
    tool("termux-open", """
[[ "$*" == "--view --content-type application/vnd.android.package-archive $HOME/.local/share/horus-build/HORUS.apk" ]]
[[ -f "$HOME/cli" ]]
echo opened > "$HOME/installer"
""")
    (remote / "android/update-horus-cli.py").write_text("""
import os, sys
from pathlib import Path
assert sys.argv[1:] == [os.environ['EXPECTED'], '--bootstrap']
assert not os.getenv('FAIL_CLI')
Path.home().joinpath('cli').write_text(sys.argv[1])
""")
    def git(*args: str) -> str:
        return subprocess.check_output(["git", "-C", str(remote), *args], text=True).strip()

    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    git("add", ".")
    git("commit", "-qm", "release")
    revision = git("rev-parse", "HEAD")
    # Main has moved on. Neither half of the update should use it.
    (remote / "android/update-horus-cli.py").write_text("raise SystemExit(1)")
    git("commit", "-qam", "new change")
    monkeypatch.setenv("PATH", str(tmp_path / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("EXPECTED", revision)
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{remote.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", REPO + ".git")
    return revision


def test_download_and_cli_use_signed_commit_even_when_main_moves(tmp_path, release):
    proc = run_update(tmp_path, release)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "installer").exists()
    assert (tmp_path / "cli").read_text() == release
    assert (tmp_path / ".local/share/horus-build/HORUS.apk").read_bytes() == APK
    assert (tmp_path / "events").read_text().splitlines() == [
        "packages", "fetch", f"source:{release}", "download", "verify", "cli",
        f"cli-ready:{release}", f"install:{DIGEST}",
    ]


def test_pinned_github_mirror_uses_identical_checks(tmp_path, release, monkeypatch):
    monkeypatch.setenv("USE_MIRROR", "1")
    assert run_update(tmp_path, release, digest="0" * 64).returncode == 72
    assert not (tmp_path / "cli").exists()
    proc = run_update(tmp_path, release)
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "installer").exists()
    assert (tmp_path / "cli").read_text() == release


def test_sync_only_skips_download_and_installer(tmp_path, release):
    proc = run_update(tmp_path, release, mode="sync")
    assert proc.returncode == 0, proc.stderr
    assert (tmp_path / "cli").read_text() == release
    assert not (tmp_path / "installer").exists()
    assert "download" not in (tmp_path / "events").read_text()


def test_invalid_digest_stops_before_cli_or_installer(tmp_path, release):
    assert run_update(tmp_path, release, digest="0" * 64).returncode == 72
    assert not (tmp_path / "cli").exists()
    assert not (tmp_path / "installer").exists()
    assert not (tmp_path / ".local/share/horus-build/HORUS.apk").exists()


def test_cli_failure_keeps_installer_closed(tmp_path, release, monkeypatch):
    monkeypatch.setenv("FAIL_CLI", "1")
    assert run_update(tmp_path, release).returncode == 70
    assert not (tmp_path / "installer").exists()


def test_invalid_arguments_stop_before_any_fetch(tmp_path, release):
    assert run_update(tmp_path, release + "; exit 0").returncode == 72
    assert run_update(tmp_path, release, mode="wrong").returncode == 72
    assert not (tmp_path / "events").exists()
