#!/data/data/com.termux/files/usr/bin/bash
# SPDX-License-Identifier: Apache-2.0
# Runs from the installed APK. Arguments come only from the verified release manifest.
set -euo pipefail
umask 077
[[ ( $# == 4 || $# == 5 ) && $1 =~ ^[a-f0-9]{32}$ && $2 =~ ^[a-f0-9]{40}$ && $3 =~ ^[a-f0-9]{64}$ ]] || exit 72
[[ $4 == upgrade || $4 == sync ]] || exit 72
update_id=$1
revision=$2
digest=$3
mode=$4
package=org.horus.app
if [[ $# == 5 ]]; then
    [[ $5 =~ ^[1-9][0-9]{0,9}$ ]] && (( $5 <= 2100000000 )) || exit 72
    package=org.horus.app.lab
    lab_code=$5
fi
report_update() {
    timeout 5 am broadcast --user "${TERMUX__USER_ID:-0}" -p "$package" \
        -a "org.horus.app.BUILD.$update_id" --es event "$1" </dev/null >/dev/null 2>&1 || true
}

report_update packages
export PATH="$HOME/.local/bin:$PATH"
if [[ -x "$HOME/.venvs/horus-alpha/bin/horus" ]]; then
    # shellcheck disable=SC1091
    source "$HOME/.venvs/horus-alpha/bin/activate"
fi
missing=()
for tool in git curl python; do
    command -v "$tool" >/dev/null || missing+=("$tool")
done
command -v flock >/dev/null || missing+=(util-linux)
python -m pip --version >/dev/null 2>&1 || missing+=(python-pip)
if (( ${#missing[@]} )); then pkg install -y "${missing[@]}"; fi
python -c 'import sys; sys.exit(0 if sys.version_info >= (3,12) else "Upgrade Termux Python to 3.12 or newer.")'
root="$HOME/.local/share/horus-build"
mkdir -p "$root"
exec 9>"$root/update.lock"
flock -n 9 || { echo "Another HORUS update is running." >&2; exit 1; }
stage=$(mktemp -d "$root/release.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
repo=https://github.com/quantum-osiris/horus

report_update fetch
src="$stage/source"
git init -q "$src"
git -C "$src" fetch --depth=1 --no-tags "$repo.git" "$revision"
[[ $(git -C "$src" rev-parse --verify 'FETCH_HEAD^{commit}') == "$revision" ]] || exit 72
git -C "$src" switch -q --detach "$revision"
report_update "source:$revision"

if [[ "$mode" == upgrade ]]; then
    report_update download
    download_apk() {
        curl --proto '=https' --proto-redir '=https' --fail --location --retry 3 \
            --output "$stage/HORUS.apk" "$1"
    }
    if [[ $package == org.horus.app.lab ]]; then
        # The Lab signer authenticates the version, CLI revision and APK digest together.
        download_apk "$repo/releases/download/horus-lab-0.3.$lab_code/HORUS-Lab-Preview-$lab_code.apk" || exit 73
    else
        download_apk "$repo/releases/download/android-$revision/HORUS.apk" ||
            download_apk "https://raw.githubusercontent.com/quantum-osiris/horus/android-file-$revision/HORUS.apk" ||
            exit 73
    fi
    report_update verify
    printf '%s  %s\n' "$digest" "$stage/HORUS.apk" | sha256sum -c - || exit 72
    mv -f "$stage/HORUS.apk" "$root/HORUS.apk"
fi

report_update cli
python -P "$src/android/update-horus-cli.py" "$revision" --bootstrap || exit 70
report_update "cli-ready:$revision"
if [[ "$mode" == upgrade ]]; then
    report_update "install:$digest"
    termux-open --view --content-type application/vnd.android.package-archive "$root/HORUS.apk" || exit 71
fi
