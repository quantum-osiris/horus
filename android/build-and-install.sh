#!/usr/bin/env bash
# Build the HORUS app and keyboard, then install them if the phone is connected.
set -euo pipefail
cd "$(dirname "$0")"
export JAVA_HOME="${JAVA_HOME:-$HOME/.jdks/temurin-17}" ANDROID_HOME="${ANDROID_HOME:-$HOME/Android/Sdk}"
./gradlew --no-daemon :app:assembleDebug :keyboard:assembleDebug
ADB="$(command -v osiris-adb || echo "$HOME/.local/bin/osiris-adb")"
for apk in app/build/outputs/apk/debug/*.apk keyboard/build/outputs/apk/debug/*.apk; do
    echo "installing $apk"
    "$ADB" install -r "$([[ "$ADB" == *osiris-adb ]] && wslpath -w "$apk" || echo "$apk")"
done
