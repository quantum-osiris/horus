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

## Pairing with your PC

1. Once, on the PC: run `scripts/windows-link.ps1` from an elevated PowerShell (WSL only). It forwards
   port 8776 on the local network to HORUS in WSL. `-Remove` undoes it.
2. In HORUS on the PC, type `/pair`.
3. In the phone app, enter the code and tap **Pair with my PC**.

The connection is TLS with a certificate the phone pins. Each phone has its own token and can reach
only sessions and inference. `/pair list` and `/pair remove <id>` manage devices.

With the phone plugged into the PC, a paired app also works over the cable, without Wi-Fi or the
Windows forward: run `horus link`, then `adb reverse tcp:8776 tcp:8777`.
