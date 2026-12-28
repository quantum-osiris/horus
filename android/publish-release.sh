#!/usr/bin/env bash
# SPDX-License-Identifier: Apache-2.0
# Maintainer command. No signing credentials are passed to Gradle or included in the APK.
set -euo pipefail
umask 077
cd "$(dirname "$0")"
repo=quantum-osiris/horus
keydir=${HORUS_SIGNING_DIR:-$HOME/.local/share/horus-android-signing}
tools="${ANDROID_HOME:?Set ANDROID_HOME}/build-tools/36.0.0"
out="$PWD/build/github"
die() { echo "$*" >&2; exit 1; }
[[ ${1:-} == --build || ${1:-} == --publish || ${1:-} == --mirror ]] || die "Use --build, --publish or --mirror."
[[ -z $(git status --porcelain) ]] || die "Use a clean checkout."
[[ $(git rev-parse --is-shallow-repository) == false ]] || die "Full history required for versionCode."
revision=$(git rev-parse --verify HEAD)
code=$(git rev-list --count HEAD)
tag="android-$revision"
check_main() {
    [[ $(gh api "repos/$repo/git/ref/heads/main" --jq .object.sha) == "$revision" ]] ||
        die "Publish only from the latest main."
}
if [[ $1 != --build ]]; then
    check_main
    [[ -z $(git ls-remote --tags "https://github.com/$repo.git" "refs/tags/$tag") ]] || die "Tag already exists."
fi
mkdir -p "$out"
cert=65bff32a889dbc3b3c61bccbe33cc8066c87272586cbe48af64b5b42ccecfc4a
store="$keydir/horus.p12"
pass="$keydir/store.pass"
openssl pkcs12 -in "$store" -passin "file:$pass" -nokeys -clcerts |
    openssl x509 -outform DER > "$out/signer.der"
echo "$cert  $out/signer.der" | sha256sum -c -
openssl x509 -inform DER -in "$out/signer.der" -pubkey -noout | cmp horus-release.pub -

./gradlew --max-workers=3 --console=plain -Dorg.gradle.jvmargs=-Xmx4g \
    -Phorus.envFile=/dev/null -Phorus.releaseCode="$code" :app:assembleRelease
[[ $(git rev-parse HEAD) == "$revision" && -z $(git status --porcelain) ]] || die "Checkout changed during build."
config=app/build/generated/source/buildConfig/release/org/horus/app/BuildConfig.java
grep -Fq "HORUS_REVISION = \"$revision\";" "$config"
for name in GEMINI_KEY MISTRAL_KEY WORKER_TOKEN; do grep -Fq "HORUS_$name = \"\";" "$config"; done
grep -Eq 'HORUS_RELEASE_KEY = "[a-zA-Z0-9+/=]{500,}";' "$config"
"$tools/apksigner" sign --ks "$store" --ks-key-alias horus --ks-pass "file:$pass" \
    --out "$out/HORUS.apk" app/build/outputs/apk/release/app-release-unsigned.apk
"$tools/zipalign" -c -P 16 4 "$out/HORUS.apk"
"$tools/apksigner" verify --verbose --print-certs "$out/HORUS.apk" | tee "$out/verify.txt"
grep -Fxq "Signer #1 certificate SHA-256 digest: $cert" "$out/verify.txt"
"$tools/aapt2" dump badging "$out/HORUS.apk" > "$out/badging.txt"
grep -Fq "package: name='org.horus.app' versionCode='$code'" "$out/badging.txt"
if grep -q '^application-debuggable' "$out/badging.txt"; then die "Debuggable APK."; fi
(cd "$out" && sha256sum HORUS.apk > HORUS.apk.sha256)
digest=$(cut -d' ' -f1 "$out/HORUS.apk.sha256")

# Sign the exact ASCII payload consumed by GitHubRelease.kt. Key material stays in a pipe.
payload="horus-android-v1 $code $revision $digest"
signature=$(openssl pkcs12 -in "$store" -passin "file:$pass" -nocerts -nodes |
    openssl dgst -sha256 -sign /dev/stdin <(printf %s "$payload") | openssl base64 -A)
printf %s "$payload" | openssl dgst -sha256 -verify horus-release.pub \
    -signature <(printf %s "$signature" | openssl base64 -d -A)
download="https://github.com/$repo/releases/download/$tag/HORUS.apk"
if [[ $1 == --mirror ]]; then
    download="https://raw.githubusercontent.com/$repo/android-file-$revision/HORUS.apk"
fi
cat > "$out/notes.md" <<EOF
[Download HORUS.apk]($download) for Android 13 or newer.

Install the APK, then open **Workstation Setup → App updates**. Use **Install or sync Termux CLI** once, then **Update both** when a new APK is available. Android asks you to confirm installation. See the [Termux setup and migration notes](https://github.com/$repo/blob/$revision/android/README.md) before switching from a locally signed build.

For optional [Neon chat](https://github.com/$repo/blob/$revision/android/README.md#neon-ai-gateway), open **Workstation Setup → Neon AI Gateway → Sign in**. Only the message you send goes to the selected model. Ollama remains the default.

Built from [${revision:0:10}](https://github.com/$repo/commit/$revision). APK SHA-256 \`$digest\`.

<!-- $payload $signature -->
EOF
if [[ "$1" == --publish ]]; then
    check_main
    gh release create "$tag" --repo "$repo" --target "$revision" --latest \
        --title "HORUS Android 0.3.$code" --notes-file "$out/notes.md" \
        "$out/HORUS.apk" "$out/HORUS.apk.sha256"
elif [[ "$1" == --mirror ]]; then
    check_main
    # Keep signed binaries in a separate tree. Only fast-forward the download branch.
    cd ..
    [[ $(wc -c < "$out/HORUS.apk") -lt 104857600 ]] || die "APK exceeds GitHub's file size limit."
    printf '<!-- %s %s -->\n' "$payload" "$signature" > "$out/update.txt"
    ref=refs/heads/android-downloads
    parent=()
    if git ls-remote --exit-code origin "$ref" >/dev/null; then
        git fetch --no-tags origin "$ref"
        parent=(-p "$(git rev-parse FETCH_HEAD)")
    fi
    tree=$(
        for file in HORUS.apk HORUS.apk.sha256 update.txt; do
            printf '100644 blob %s\t%s\n' "$(git hash-object -w "$out/$file")" "$file"
        done | git mktree
    )
    mirror=$(git commit-tree "$tree" "${parent[@]}" -m "Signed HORUS 0.3.$code from $revision")
    git push --atomic origin "$mirror:$ref" "$mirror:refs/tags/android-file-$revision"
    curl -fsSL --proto '=https' --proto-redir '=https' --retry 3 "$download" | cmp "$out/HORUS.apk" -
    # Leave the last attached APK accessible to clients that only understand GitHub assets.
    gh release create "$tag" --repo "$repo" --target "$revision" --latest=false \
        --title "HORUS Android 0.3.$code" --notes-file "$out/notes.md"
fi
