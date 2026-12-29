#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Maintainer-only Lab Preview publisher. Stable HORUS has a separate signer and feed.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
[[ ${1:-} == --build || ${1:-} == --publish ]] || { echo "Use --build or --publish." >&2; exit 2; }
repo=quantum-osiris/horus
keydir=${HORUS_LAB_SIGNING_DIR:?Set HORUS_LAB_SIGNING_DIR to the private Lab signing directory}
tools=${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0
store=$keydir/lab.p12
pass=$keydir/pass
out="$PWD/build/lab-release"
cert=c42497647ffa3d5dcf82daed6d014c11a53513468a9c655325cd9415b9dc0d78
[[ $(git rev-parse --is-shallow-repository) == false ]]
rev=$(git rev-parse HEAD)
code=$(git rev-list --count HEAD)
tag=horus-lab-0.3.$code
name=HORUS-Lab-Preview-$code.apk
check_tree() {
    [[ $(git rev-parse HEAD) == "$rev" ]] && git diff --quiet HEAD -- :/ &&
        [[ -z $(git ls-files --others --exclude-standard -- .) ]] ||
        { echo "Build from a clean Android tree and a fixed commit." >&2; exit 1; }
}
check_tree
mkdir -p "$out"
openssl pkcs12 -in "$store" -passin "file:$pass" -nokeys -clcerts |
    openssl x509 -outform DER > "$out/signer.der"
echo "$cert  $out/signer.der" | sha256sum -c -
openssl x509 -in "$out/signer.der" -inform DER -pubkey -noout | cmp horus-lab-release.pub -
"${GRADLE_BIN:-./gradlew}" --console=plain --max-workers=2 -Phorus.envFile=/dev/null \
    -Phorus.labCode="$code" :app:testDebugUnitTest :app:assembleRelease
check_tree
config=app/build/generated/source/buildConfig/release/org/horus/app/BuildConfig.java
grep -Fq "HORUS_REVISION = \"$rev\";" "$config"
for field in GEMINI_KEY MISTRAL_KEY WORKER_TOKEN; do
    grep -Fq "HORUS_$field = \"\";" "$config"
done
pub=$(openssl pkey -pubin -in horus-lab-release.pub -outform DER | openssl base64 -A)
grep -Fq "HORUS_RELEASE_KEY = \"$pub\";" "$config"
"$tools/apksigner" sign --ks "$store" --ks-key-alias lab --ks-pass "file:$pass" \
    --v4-signing-enabled false --out "$out/$name" app/build/outputs/apk/release/app-release-unsigned.apk
"$tools/zipalign" -c -P 16 4 "$out/$name"
"$tools/apksigner" verify --verbose --print-certs "$out/$name" > "$out/verify.txt"
grep -Fx "Signer #1 certificate SHA-256 digest: $cert" "$out/verify.txt"
"$tools/aapt2" dump badging "$out/$name" > "$out/badging.txt"
grep -Fq "package: name='org.horus.app.lab' versionCode='$code' versionName='0.3.$code-lab'" "$out/badging.txt"
if grep -q '^application-debuggable' "$out/badging.txt"; then exit 1; fi
unzip -p "$out/$name" assets/update-release.sh | cmp app/src/main/assets/update-release.sh -
(cd "$out" && sha256sum "$name" > "$name.sha256")
digest=$(cut -d' ' -f1 "$out/$name.sha256")
payload="horus-android-lab-v1 $code $rev $digest"
# Only the public signature leaves this pipe.
signature=$(openssl pkcs12 -in "$store" -passin "file:$pass" -nocerts -nodes |
    openssl dgst -sha256 -sign /dev/stdin <(printf %s "$payload") | openssl base64 -A)
printf %s "$payload" | openssl dgst -sha256 -verify horus-lab-release.pub \
    -signature <(printf %s "$signature" | openssl base64 -d -A)
cat > "$out/notes.md" <<NOTES
[Download $name](https://github.com/$repo/releases/download/$tag/$name) for Android 13 or later.

This is the unified HORUS Lab Preview with Quantum Agent Lab, Nexus sign-in and a signed Termux updater. Install over Lab Preview 306 or alongside stable HORUS. Keep Termux installed. Settings stay separate between stable and preview. Both can manage the same CLI.

1. Install the APK. Open Termux once and complete the [one-time Termux setup](https://github.com/$repo/blob/$rev/android/README.md#install-the-github-apk) if needed.
2. In HORUS (Lab Preview), open **Workstation Setup → App updates → Install or sync Termux CLI**. Grant the Termux command permission if prompted. Restart open HORUS sessions.
3. When a newer signed Lab release appears, tap **Update both** and confirm the Android installer. If Android asks, allow installs from Termux.

App and CLI source [${rev:0:10}](https://github.com/$repo/commit/$rev). APK SHA-256 \`$digest\`.

<!-- $payload $signature -->
NOTES
if [[ "$1" == --publish ]]; then
    check_tree
    [[ $(gh api "repos/$repo/git/ref/heads/main" --jq .object.sha) == "$rev" ]]
    [[ -z $(git ls-remote --tags origin "refs/tags/$tag") ]]
    gh release create "$tag" --repo "$repo" --target "$rev" --prerelease --latest=false \
        --title "HORUS Lab Preview 0.3.$code" --notes-file "$out/notes.md" "$out/$name" "$out/$name.sha256"
fi
