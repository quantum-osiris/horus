#!/data/data/com.termux/files/usr/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Build the latest main in Termux private storage and open Android's installer.
# HORUS_BRANCH=<name> tries an unmerged branch instead: its unit tests must pass first, and the
# HORUS command line in Termux is left as it is. The next ordinary update goes back to main.
set -euo pipefail
umask 077

die() { printf '%s\n' "$*" >&2; exit 1; }

if [[ -z "${PREFIX:-}" ]] || ! command -v termux-open >/dev/null; then
    die "Run this script in Termux."
fi

# Only an app-initiated build has a per-run action. Never forward raw terminal output.
update_id=${HORUS_ANDROID_UPDATE_ID:-}
[[ "$update_id" =~ ^[0-9a-f]{32}$ ]] || update_id=
report_update() {
    [[ -n "$update_id" ]] || return 0
    timeout 5 am broadcast --user "${TERMUX__USER_ID:-0}" -p org.horus.app \
        -a "org.horus.app.BUILD.$update_id" --es event "$1" </dev/null >/dev/null 2>&1 || true
}

report_update packages
export JAVA_HOME="$PREFIX/lib/jvm/java-17-openjdk"
export PATH="$JAVA_HOME/bin:$PATH"
missing=()
for tool in git curl unzip aapt2; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
[[ -x "$JAVA_HOME/bin/javac" ]] || missing+=(openjdk-17)
if (( ${#missing[@]} )); then
    pkg install -y "${missing[@]}"
fi
"$JAVA_HOME/bin/javac" -version
aapt=$(command -v aapt2)
"$aapt" version

repo=https://github.com/quantum-osiris/horus.git
HORUS_SOURCE_SET=${HORUS_SOURCE:+yes}
root="$HOME/.local/share/horus-build"
branch=${HORUS_BRANCH:-main}
[[ "$branch" =~ ^[A-Za-z0-9][A-Za-z0-9._/-]*$ && "$branch" != *..* ]] || die "HORUS_BRANCH is not a branch name."
[[ "$branch" == main || -z "$update_id$HORUS_SOURCE_SET" ]] || die "HORUS_BRANCH can't be combined with an in-app update or HORUS_SOURCE."
src="${HORUS_SOURCE:-$root/main}"
export ANDROID_HOME="${HORUS_ANDROID_HOME:-$root/sdk}"
export ANDROID_SDK_ROOT="$ANDROID_HOME"
mkdir -p "$root" "$ANDROID_HOME"
exec 9>"$root/update.lock"
flock -n 9 || die "Another HORUS update is running. Check Termux before retrying."

# The APK build never switches a caller-supplied checkout.
report_update fetch
if [[ -z "${HORUS_SOURCE:-}" && ! -e "$src" ]]; then
    mkdir "$src"
    git -C "$src" init -q
fi
[[ -d "$src/.git" ]] || die "Expected a Git checkout at $src."
changes=$(git -C "$src" status --porcelain)
if [[ -n "$changes" || -e "$src/android/local.properties" ]]; then
    die "Local changes or android/local.properties found in $src. Preserve them before retrying."
fi
if [[ -n "${HORUS_SOURCE:-}" ]]; then
    revision=$(git ls-remote --exit-code "$repo" refs/heads/main | cut -f1)
else
    git -C "$src" fetch --depth=1 --no-tags "$repo" "refs/heads/$branch"
    revision=$(git -C "$src" rev-parse --verify 'FETCH_HEAD^{commit}')
    git -C "$src" switch --quiet --detach --no-overwrite-ignore "$revision"
fi
head=$(git -C "$src" rev-parse --verify HEAD)
[[ "$head" == "$revision" ]] || die "Expected main at $revision. Update $src or unset HORUS_SOURCE."
printf 'Building quantum-osiris/horus %s at %s\n' "$branch" "$revision"
report_update "source:$revision"

# Google's command-line tools 20 use a Java SDK manager that runs on OpenJDK 17.
sdk_ready() {
    [[ -s "$ANDROID_HOME/platforms/android-37.0/android.jar" &&
       -s "$ANDROID_HOME/platforms/android-37.0/package.xml" &&
       -s "$ANDROID_HOME/build-tools/36.0.0/lib/apksigner.jar" &&
       -s "$ANDROID_HOME/platform-tools/source.properties" ]]
}
if ! sdk_ready; then
    report_update sdk
    tools="$ANDROID_HOME/cmdline-tools/20.0"
    if [[ ! -s "$tools/bin/sdkmanager" ]]; then
        mkdir -p "$ANDROID_HOME/cmdline-tools"
        stage=$(mktemp -d "$ANDROID_HOME/cmdline-tools/stage.XXXXXXXX")
        archive="$stage/tools.zip"
        curl --proto '=https' -fL --retry 3 -o "$archive" https://dl.google.com/android/repository/commandlinetools-linux-14742923_latest.zip
        printf '%s  %s\n' '04453066b540409d975c676d781da1477479dde3761310f1a7eb92a1dfb15af7' "$archive" | sha256sum -c -
        unzip -q "$archive" -d "$stage"
        mv "$stage/cmdline-tools" "$tools"
        unlink "$archive"
        rmdir "$stage"
    fi
    echo "Review the Android SDK license when prompted."
    REPO_OS_OVERRIDE=linux bash "$tools/bin/sdkmanager" --sdk_root="$ANDROID_HOME" \
        "platforms;android-37.0" "build-tools;36.0.0" "platform-tools"
    sdk_ready || die "SDK installation incomplete. Check the SDK license prompt and network, then rerun."
fi

cd "$src/android"
export GRADLE_OPTS="${GRADLE_OPTS:-} -Dorg.gradle.native=false -Dorg.gradle.vfs.watch=false"
gradle_tasks=(:app:assembleDebug)
[[ "$branch" == main ]] || gradle_tasks=(:app:testDebugUnitTest :app:assembleDebug)
assemble_app() {
    bash ./gradlew --no-daemon --max-workers=2 --console=plain \
        -Dorg.gradle.jvmargs="-Xmx2048m -Dfile.encoding=UTF-8 -Dorg.gradle.native=false" \
        -Porg.gradle.java.installations.paths="$JAVA_HOME" \
        -Porg.gradle.java.installations.auto-download=false \
        -Pkotlin.compiler.execution.strategy=in-process \
        -Pandroid.aapt2FromMavenOverride="$aapt" \
        -Phorus.envFile=/dev/null "${gradle_tasks[@]}"
}
if [[ -n "$update_id" ]]; then
    report_update gradle
    # Keep the full log in the Termux session. pipefail preserves Gradle's exit status.
    assemble_app 2>&1 | {
        tasks=0
        while IFS= read -r line || [[ -n "$line" ]]; do
            printf '%s\n' "$line"
            if [[ "$line" =~ ^\>\ Task\ (:[a-zA-Z0-9_:-]+) ]]; then
                task=${BASH_REMATCH[1]}
                ((tasks += 1))
                if (( tasks == 1 || tasks % 10 == 0 )) || [[ "$task" == :app:compileDebugKotlin || "$task" == :app:packageDebug ]]; then
                    report_update "task:$tasks$task"
                fi
            fi
        done
    }
else
    assemble_app
fi
apk="$PWD/app/build/outputs/apk/debug/app-debug.apk"
report_update verify
"$JAVA_HOME/bin/java" -jar "$ANDROID_HOME/build-tools/36.0.0/lib/apksigner.jar" verify "$apk"
digest=$(sha256sum "$apk")
printf '%s\n' "$digest"

# Existing Android launchers already set a unique update ID. Keep standalone APK builds independent.
if [[ -n "$update_id" ]]; then
    report_update cli
    echo "Updating the HORUS CLI from the verified Android build's commit..."
    python_bin=${HORUS_ANDROID_PYTHON:-}
    if [[ -z "$python_bin" ]]; then
        # Older CLIs do not forward sys.executable. Follow a pip launcher, including symlinks.
        python_bin=python
        launcher=$(command -v horus || true)
        if [[ -f "$launcher" ]] && IFS= read -r first < "$launcher" && [[ "$first" =~ ^#!(/.*/python[0-9.]*)$ ]]; then
            python_bin=${BASH_REMATCH[1]}
        fi
    fi
    if ! "$python_bin" -P "$src/android/update-horus-cli.py" "$revision"; then
        echo "The CLI update failed. Android's installer was not opened." >&2
        exit 70
    fi
    report_update "cli-ready:$revision"
fi
report_update "install:${digest%% *}"
echo "Opening Android's installer. Confirm Install or Update on your phone."
termux-open --view --content-type application/vnd.android.package-archive "$apk" || {
    status=$?
    [[ -n "$update_id" ]] && exit 71
    exit "$status"
}
