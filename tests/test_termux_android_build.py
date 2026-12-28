# SPDX-License-Identifier: Apache-2.0
"""Exercise the Termux installer with a local Git remote and fake Android tools."""

import hashlib
import os
from pathlib import Path
import subprocess
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "android/build-horus-termux.sh"
REPO = "https://github.com/quantum-osiris/horus.git"
pytestmark = pytest.mark.skipif(os.name != "posix", reason="Termux runs Bash on Android")


def git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True).strip()


def tool(path: Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
    path.chmod(0o700)


@pytest.fixture
def phone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    remote = tmp_path / "remote"
    remote.mkdir()
    git(remote, "init", "-q", "-b", "main")
    git(remote, "config", "user.name", "Test")
    git(remote, "config", "user.email", "test@example.invalid")
    tool(remote / "android/gradlew", """
[[ "$*" == *"-Phorus.envFile=/dev/null"* && "$*" == *":app:assembleDebug"* ]]
[[ "$*" != *":app:testDebugUnitTest"* ]] || touch "$HOME/tested"
[[ "$*" == *"-Pandroid.aapt2FromMavenOverride=$PREFIX/bin/aapt2"* ]]
echo 'private diagnostics'
echo '> Task :app:preBuild UP-TO-DATE'
echo '> Task :app:compileDebugKotlin'
for n in {3..10}; do echo "> Task :app:task$n"; done
[[ -z ${FAIL_BUILD:-} ]]
echo '> Task :app:packageDebug'
mkdir -p app/build/outputs/apk/debug
git rev-parse HEAD > app/build/outputs/apk/debug/app-debug.apk
""")
    (remote / "android/update-horus-cli.py").write_text("""
import os
from pathlib import Path
import sys

if os.getenv('FAIL_CLI'):
    sys.exit(1)
with (Path.home() / 'cli-updates').open('a') as log:
    print(sys.argv[1], sys.executable, file=log)
""")
    (remote / "android/.gitignore").write_text("app/build/\nlocal.properties\n")
    git(remote, "add", ".")
    git(remote, "commit", "-qm", "first")

    prefix = tmp_path / "usr"
    sdk = tmp_path / "sdk"
    for name in ("platforms/android-37.0/android.jar", "platforms/android-37.0/package.xml",
                 "build-tools/36.0.0/lib/apksigner.jar", "platform-tools/source.properties"):
        path = sdk / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("fixture")
    tool(prefix / "bin/aapt2", '[[ "$1" == version ]]')
    tool(prefix / "lib/jvm/java-17-openjdk/bin/javac", '[[ "$1" == -version ]]')
    tool(prefix / "lib/jvm/java-17-openjdk/bin/java", '[[ "$3" == verify && -s "$4" && -z ${BAD_APK:-} ]]')
    tool(prefix / "bin/termux-open", """
[[ "$1 $2 $3" == "--view --content-type application/vnd.android.package-archive" ]]
[[ -z ${FAIL_INSTALLER:-} ]]
cat "$4" >> "$HOME/opened"
""")
    monkeypatch.delenv("HORUS_SOURCE", raising=False)
    monkeypatch.delenv("HORUS_ANDROID_UPDATE_ID", raising=False)
    monkeypatch.delenv("HORUS_ANDROID_PYTHON", raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("HORUS_ANDROID_HOME", str(sdk))
    monkeypatch.setenv("PREFIX", str(prefix))
    monkeypatch.setenv("PATH", str(prefix / "bin") + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", f"url.{remote.as_uri()}.insteadOf")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", REPO)
    return remote


def run_build(**env: str) -> subprocess.CompletedProcess:
    return subprocess.run(["bash", str(SCRIPT)], env={**os.environ, **env}, capture_output=True, text=True, timeout=30)


def test_updates_to_latest_main_and_preserves_edits(phone: Path) -> None:
    opened = phone.parent / "opened"
    first = git(phone, "rev-parse", "HEAD")
    result = run_build()
    assert result.returncode == 0, result.stderr
    git(phone, "commit", "--allow-empty", "-qm", "second")
    second = git(phone, "rev-parse", "HEAD")
    result = run_build()
    assert result.returncode == 0, result.stderr
    assert opened.read_text().splitlines() == [first, second]
    assert not (phone.parent / "cli-updates").exists()

    local = phone.parent / ".local/share/horus-build/main/android/gradlew"
    local.write_text("local edits")
    assert run_build().returncode != 0
    assert local.read_text() == "local edits"
    assert opened.read_text().splitlines() == [first, second]


def test_a_branch_is_tested_then_built_and_the_next_update_is_main_again(phone: Path) -> None:
    main = git(phone, "rev-parse", "HEAD")
    git(phone, "checkout", "-qb", "feat/try-it")
    git(phone, "commit", "--allow-empty", "-qm", "on the branch")
    branch = git(phone, "rev-parse", "HEAD")
    git(phone, "checkout", "-q", "main")
    tested = phone.parent / "tested"

    result = run_build(HORUS_BRANCH="feat/try-it")
    assert result.returncode == 0, result.stderr
    assert f"feat/try-it at {branch}" in result.stdout
    assert tested.exists()
    assert not (phone.parent / "cli-updates").exists()
    tested.unlink()
    assert run_build().returncode == 0
    assert not tested.exists()
    assert (phone.parent / "opened").read_text().splitlines() == [branch, main]


@pytest.mark.parametrize("env", [{"HORUS_BRANCH": "../x"}, {"HORUS_BRANCH": "-x"}, {"HORUS_BRANCH": "a b"},
                                 {"HORUS_BRANCH": "missing"},
                                 {"HORUS_BRANCH": "feat/x", "HORUS_ANDROID_UPDATE_ID": "a" * 32}])
def test_a_branch_that_cannot_be_built_installs_nothing(phone: Path, env: dict[str, str]) -> None:
    assert run_build(**env).returncode != 0
    assert not (phone.parent / "opened").exists()


def test_first_run_installs_missing_jdk_and_keeps_installer_interactive(phone: Path) -> None:
    prefix = phone.parent / "usr"
    jdk = prefix / "lib/jvm/java-17-openjdk"
    jdk.rename(prefix / "jdk-package")
    tool(prefix / "bin/pkg", """
[[ "$*" == "install -y openjdk-17" ]]
mv "$PREFIX/jdk-package" "$JAVA_HOME"
""")
    result = run_build()
    assert result.returncode == 0, result.stderr
    assert (phone.parent / "opened").read_text().strip() == git(phone, "rev-parse", "HEAD")


def test_never_opens_an_old_or_unverified_apk(phone: Path) -> None:
    result = run_build()
    assert result.returncode == 0, result.stderr
    assert run_build(FAIL_BUILD="1").returncode != 0
    assert run_build(BAD_APK="1").returncode != 0
    phone.rename(phone.parent / "offline")
    assert run_build().returncode != 0
    assert len((phone.parent / "opened").read_text().splitlines()) == 1


def run_cli(phone: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "horus", "android", *args],
        cwd=phone.parent, capture_output=True, text=True, timeout=30,
    )


def test_app_update_reports_only_progress_for_this_build(phone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    run_id = "ab" * 16
    monkeypatch.setenv("HORUS_ANDROID_UPDATE_ID", run_id)
    monkeypatch.setenv("TERMUX__USER_ID", "0")
    monkeypatch.setenv("TEST_INSTALLER", str(SCRIPT))
    tool(phone.parent / "usr/bin/curl", 'cat "$TEST_INSTALLER"')
    tool(phone.parent / "usr/bin/am", 'echo "$*" >> "$HOME/events"')
    result = run_cli(phone, "update")
    assert result.returncode == 0, result.stderr
    assert "private diagnostics" in result.stdout
    revision = git(phone, "rev-parse", "HEAD")
    digest = hashlib.sha256(f"{revision}\n".encode()).hexdigest()
    prefix = f"broadcast --user 0 -p org.horus.app -a org.horus.app.BUILD.{run_id} --es event "
    events = [
        "packages", "fetch", f"source:{revision}", "gradle", "task:1:app:preBuild",
        "task:2:app:compileDebugKotlin", "task:10:app:task10", "task:11:app:packageDebug",
        "verify", "cli", f"cli-ready:{revision}", f"install:{digest}",
    ]
    assert (phone.parent / "events").read_text().splitlines() == [prefix + event for event in events]
    assert (phone.parent / "opened").read_text().strip() == revision
    assert (phone.parent / "cli-updates").read_text().strip() == f"{revision} {sys.executable}"


def test_app_update_preserves_build_and_signature_failures(phone: Path) -> None:
    tool(phone.parent / "usr/bin/am", 'echo "$*" >> "$HOME/events"')
    assert run_build().returncode == 0
    assert run_build(HORUS_ANDROID_UPDATE_ID="invalid id").returncode == 0
    assert not (phone.parent / "events").exists()
    assert run_build(HORUS_ANDROID_UPDATE_ID="a" * 32, FAIL_BUILD="1").returncode != 0
    assert "event verify" not in (phone.parent / "events").read_text()
    assert run_build(HORUS_ANDROID_UPDATE_ID="b" * 32, BAD_APK="1").returncode != 0
    events = (phone.parent / "events").read_text()
    assert "event verify" in events and "event install" not in events
    assert not (phone.parent / "cli-updates").exists()
    assert len((phone.parent / "opened").read_text().splitlines()) == 2


def test_missing_progress_receiver_does_not_break_installer(phone: Path) -> None:
    tool(phone.parent / "usr/bin/am", "exit 1")
    result = run_build(HORUS_ANDROID_UPDATE_ID="a" * 32)
    assert result.returncode == 0, result.stderr
    assert (phone.parent / "opened").read_text().strip() == git(phone, "rev-parse", "HEAD")


def test_rejects_concurrent_update_before_touching_either_component(phone: Path) -> None:
    import fcntl

    root = phone.parent / ".local/share/horus-build"
    root.mkdir(parents=True)
    with (root / "update.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        result = run_build(HORUS_ANDROID_UPDATE_ID="a" * 32)
        assert result.returncode != 0 and "Another HORUS update" in result.stderr
        assert not (root / "main").exists()


def test_cli_failure_prevents_install_and_installer_failure_is_separate(phone: Path) -> None:
    tool(phone.parent / "usr/bin/am", 'echo "$*" >> "$HOME/events"')
    env = {"HORUS_ANDROID_UPDATE_ID": "a" * 32}
    assert run_build(**env, FAIL_CLI="1").returncode == 70
    events = (phone.parent / "events").read_text()
    assert "event cli" in events and "cli-ready" not in events and "event install" not in events
    assert not (phone.parent / "opened").exists()
    assert run_build(**env, FAIL_INSTALLER="1").returncode == 71
    assert not (phone.parent / "opened").exists()
    assert (phone.parent / "cli-updates").read_text().split()[0] == git(phone, "rev-parse", "HEAD")


def test_previous_app_and_cli_follow_the_launchers_interpreter(phone: Path) -> None:
    python = phone.parent / "old-cli/bin/python"
    tool(python, f'touch "$HOME/selected"\nexec "{sys.executable}" "$@"')
    (phone.parent / "usr/bin/horus").write_text(f"#!{python}\n")
    (phone.parent / "usr/bin/horus").chmod(0o700)
    result = run_build(HORUS_ANDROID_UPDATE_ID="c" * 32)
    assert result.returncode == 0, result.stderr
    assert (phone.parent / "selected").exists()


def test_android_update_from_outside_a_checkout(phone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_INSTALLER", str(SCRIPT))
    tool(phone.parent / "usr/bin/curl", """
[[ "${!#}" == https://raw.githubusercontent.com/quantum-osiris/horus/main/android/build-horus-termux.sh ]]
cat "$TEST_INSTALLER"
""")
    result = run_cli(phone, "update")
    assert result.returncode == 0, result.stderr
    first = git(phone, "rev-parse", "HEAD")
    git(phone, "commit", "--allow-empty", "-qm", "new main")
    result = run_cli(phone, "update")
    assert result.returncode == 0, result.stderr
    opened = phone.parent / "opened"
    assert opened.read_text().splitlines() == [first, git(phone, "rev-parse", "HEAD")]
    monkeypatch.setenv("BAD_APK", "1")
    assert run_cli(phone, "update").returncode != 0
    assert len(opened.read_text().splitlines()) == 2


def test_android_update_refuses_partial_download_and_non_termux(phone: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    tool(phone.parent / "usr/bin/curl", """
touch "$HOME/fetched"
echo 'touch "$HOME/executed"'
exit 22
""")
    assert run_cli(phone, "update", "--help").returncode == 0
    assert run_cli(phone).returncode == 2
    assert run_cli(phone, "update", "--unexpected").returncode == 2
    monkeypatch.delenv("PREFIX")
    refused = run_cli(phone, "update")
    assert refused.returncode != 0 and "Termux" in refused.stderr
    assert not (phone.parent / "fetched").exists()
    monkeypatch.setenv("PREFIX", str(phone.parent / "usr"))
    assert run_cli(phone, "update").returncode == 22
    assert (phone.parent / "fetched").exists()
    assert not (phone.parent / "executed").exists()

    tool(phone.parent / "usr/bin/curl", """echo 'touch "$HOME/executed"'""")
    assert run_cli(phone, "update").returncode == 1
    assert not (phone.parent / "executed").exists()
