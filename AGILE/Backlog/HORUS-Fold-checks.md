# Cloud verification

Scope is the isolated Android sources at 064cb84e93c26bbcde444d2d52bba37d43130edb plus the ordered patch set. No connected Fold, WSL filesystem, live chat node, or local 41e55d5 checkout was available. The parent-based debug APK is for compilation checks only. It uses a different debug signing key and contains pre-consolidation UI. No APK, keystore, SDK cache, screenshot of user content or logcat dump is shipped here.

## Tools and commands

Temurin JDK 17, wrapper Gradle 9.1.0, AGP 9.0.1, official Platform 37.0 revision 2 and Build Tools 36.0.0. The Cloud SDK was manually unpacked. Initial runs failed during setup with connectivity, home directory and SDK discovery errors. The project requests API 37. The scratch-only Gradle init script selects the explicit minor level 0 for this installation. It is included for reproducibility. Keep normal Gradle settings on a working WSL machine. No SDK license was accepted on the user's behalf. There was a warning about unavailable platform-tools. The tests below need no physical device.

From the isolated Android directory with SDK, JDK, proxy and Gradle cache configured in the environment, the final invocation was

```sh
bash ./gradlew --no-daemon --max-workers=4 -Phorus.envFile=/dev/null --init-script ../../sdk37.gradle :app:testDebugUnitTest :keyboard:testDebugUnitTest :app:assembleDebug :app:lintDebug :keyboard:lintDebug --continue --console=plain
```

Independent checks included the following commands. The first block ran on a temporary fresh parent tree. It compared all patched bytes to the build inputs after sequential application, including both versions of MainActivity.kt and OsirisSmartKeyboardService.kt across the series.

```sh
for patch in "$BUNDLE"/0*.patch; do
  git apply --check --whitespace=error "$patch" && git apply --whitespace=error "$patch" || exit 1
done
```

Only replay all six patches this way on a disposable 064cb84 copy. Never replay 04 automatically over 41e55d5. Use the WSL prompt for that port.

```sh
python3 package/test-crash-filter.py
CHROMIUM=/usr/bin/chromium python3 package/test-preview.py
sdk/build-tools/36.0.0/aapt2 dump permissions source/android/app/build/outputs/apk/debug/app-debug.apk
sdk/build-tools/36.0.0/aapt2 dump xmltree source/android/app/build/outputs/apk/debug/app-debug.apk --file AndroidManifest.xml
```

The Python filter test uses synthetic AndroidRuntime lines. The preview test used headless Playwright Chromium with the HTML loaded directly. It exercised 320×690, 370×840, 840×820 and 1320×900, including resizing the viewport to 338 px height, navigation, changing models, opening threads and sending a sample message. All passed with zero external requests and no JavaScript errors. This is a browser layout test. Device insets require an Android run.


## Final result

The Gradle invocation succeeded. Results below come from the debug test XML files and lint reports. The initial app lint run found three resource-read errors in the existing scorecard callbacks. Patch 05 addresses those by reading Compose LocalResources. No baseline was created and no check was disabled.

| Module | Passed | Failed | Errors | Skipped | Lint |
| --- | --- | --- | --- | --- | --- |
| app | 172 | 0 | 0 | 0 | 0 errors, 116 warnings, 1 hint |
| keyboard | 29 | 0 | 0 | 0 | 0 errors, 28 warnings |

- HorusChatModelTest passed 6 tests.
- HorusChatNavigationTest passed 1 test.
- KeyboardHapticsTest passed 3 tests.
- KeyboardRuntimeTest passed 3 tests.

The debug APK contained org.horus.app, android.permission.VIBRATE, the OsirisSmartKeyboardService component, and the adjustResize flag. The separate keyboard module's merged manifest contained no INTERNET permission. The isolated APK fingerprint follows for build identification only. A new WSL build will differ.

```
3f9eeacc182ebc182692b07db362da0ab709af334a7bd26ef0669ce7843ae79e  app-debug.apk
```

All six patches applied in order on the parent. The result matched all 16 affected source/test/manifest files byte for byte. This establishes patch integrity on the parent only. There is no physical-device or live-inference pass. The original keyboard failure remains unconfirmed pending a matching device trace.
