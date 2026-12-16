# HORUS for Android

A client of `horus serve --repo <folder>`: sessions, live replies and tool results, engineering
tasks, stop, changes, "HORUS" on selected text, and a button that starts the server in Termux.

Build: `./gradlew :app:assembleDebug` (JDK 17+, Android SDK 37).

On the phone, once: set `allow-external-apps=true` in `~/.termux/termux.properties`, and allow
HORUS to run commands in Termux in the app's permissions.

## Keyboard

`./gradlew :keyboard:assembleDebug` builds `org.horus.keyboard`, the NEXUS keyboard carried over from
`osiris-android`. It has no internet permission. To hand text to HORUS, select it and choose HORUS in the
text menu. Its AI actions that relied on the OSIRIS app's broker are not connected yet.

Not here yet: a terminal inside the app, job cards, and fingerprint approval.
