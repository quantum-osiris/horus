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

### Split-gap deck

When the HORUS Keyboard is split on the unfolded Fold, the gap between the two halves holds a deck
(Settings > Tools in the split gap turns it off). How much it shows depends on the gap width:

- 200 dp and wider: tabs for AI, Edit and HORUS, labelled tiles, and the result for review in the gap.
- 120 to 199 dp: the same tabs with short labels; the result opens above the keys.
- 56 to 119 dp: a column of a few buttons (✨, cursor keys, select all, paste, undo).
- Narrower, unsplit, one-handed or floating: nothing in the gap; ✨ in the toolbar still opens the panel.

AI tiles: Enhance prompt, LinkedIn post, Fix grammar, Rewrite, Shorter, Professional, Generate code,
Quantum circuit (OpenQASM 3), As prompt, Advance and Research. Each works on the selection, or the whole
field when nothing is selected, and shows the result for review; nothing changes until Replace or Insert
below is tapped. A quantum circuit comes with a structure check of its text (header, registers,
measurements, gate names); it is not compiled or simulated.

Where the text goes: with an on-device model loaded, nowhere; otherwise to the PC worker on 127.0.0.1:8790
(the USB or link forward to your PC), only after a second tap on the same tile. The deck never uses the
cloud providers and adds no API keys. Edit tiles ask the app's own field to select, copy, cut, paste or
undo; in sensitive fields the deck shows nothing but a note, and in terminals it offers cursor keys only.

Not here yet: a terminal inside the app, job cards, and fingerprint approval.

## Fold workstation

- **Navigation:** five places in the rail (unfolded) or the bottom bar (folded): Work (Editor, Terminal),
  AI (Agent, Compare, Voice), Quantum (Circuits, Lab), EQD and Brief. A place with more than one screen
  shows a switch under the header. Setup is the gear in the header; search opens the command palette.
- **Workstation:** one toolbar row (layout menu with posture and density, node handoff, NEXUS keys). The
  console has Terminal, AI and Log. Scorecard, Rule Lab and Copilot 2.0 are in EQD only.
- **AI tools:** Explain, Find bugs, Write tests, Refactor, Add docs, Fix error, To OpenQASM and Ask. Each
  uses the selection, or the whole file when nothing is selected, and goes through the app's local routing:
  HORUS on the paired PC or in Termux, or Ollama in Termux. There is no cloud route. A HORUS placeholder
  answer (no model loaded) is shown as an error. Answers are shown for review; the file changes only on
  Replace, Insert below or New file, and Undo puts the previous text back. Nothing is run or tested.
- **NEXUS keys:** while a system keyboard is open, the in-app dock shrinks to one row of pairs and tokens.

## Pairing with your PC

1. Once, on the PC: run `scripts/windows-link.ps1` from an elevated PowerShell (WSL only). It forwards
   port 8776 on the local network to HORUS in WSL. `-Remove` undoes it.
2. In HORUS on the PC, type `/pair`.
3. In the phone app, enter the code and tap **Pair with my PC**.

The connection is TLS with a certificate the phone pins. Each phone has its own token and can reach
only sessions and inference. `/pair list` and `/pair remove <id>` manage devices.

With the phone plugged into the PC, a paired app also works over the cable, without Wi-Fi or the
Windows forward.

To have that happen by itself, run `horus up --phone` once. The link then starts with HORUS as
`horus-link.service`, and it opens the cable tunnel (`adb reverse`) again whenever you plug the phone
in. It uses the adb server already running on the PC and never starts one. `horus up --no-phone`
turns it off. To let the phone reach other local services through the cable as well, list their
ports: `horus config set link.usb_ports 8790`. Only list services that check who is calling.

By hand: run `horus link --usb`.
