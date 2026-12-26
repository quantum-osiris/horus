#!/usr/bin/env bash
# Build the HORUS app (which hosts the one HORUS Keyboard) and install it if the phone is connected.
#   --remove-old-keyboards   also uninstall the superseded keyboards from the phone:
#                            org.horus.keyboard, org.osiris.android, org.osiris.android.keyboard
set -euo pipefail
cd "$(dirname "$0")"
export JAVA_HOME="${JAVA_HOME:-$HOME/.jdks/temurin-17}" ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
./gradlew --no-daemon :app:assembleDebug
ADB="$(command -v osiris-adb || echo "$HOME/.local/bin/osiris-adb")"
for apk in app/build/outputs/apk/debug/*.apk; do
    echo "installing $apk"
    "$ADB" install -r "$([[ "$ADB" == *osiris-adb ]] && wslpath -w "$apk" || echo "$apk")"
done
if [[ "${1:-}" == "--remove-old-keyboards" ]]; then
    for pkg in org.horus.keyboard org.osiris.android org.osiris.android.keyboard; do
        "$ADB" uninstall "$pkg" || true
    done
fi
echo "Pick 'HORUS Keyboard' under Settings > General management > Keyboard list."
