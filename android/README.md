# HORUS for Android

A client of `horus serve --repo <folder>`: sessions, live replies and tool results, engineering
tasks, stop, changes, "HORUS" on selected text, and a button that starts the server in Termux.

## Quantum Agent Lab and Quantinuum Nexus

[Download the latest Lab Preview from GitHub](https://github.com/quantum-osiris/horus/releases?q=Lab+Preview).
The preview builds the main HORUS app with a separate Android package ID
(`org.horus.app.lab`) and signing certificate. You only need this APK for the lab.
It can coexist with stable HORUS and Google AI Edge Gallery. Android keeps each
app's settings separate. No data migration or uninstall is required.

### Update both on a Fold 8

1. Install the new Lab Preview APK over Preview 306 once. If you use stable
   HORUS, keep it installed and open **HORUS (Lab Preview)** for this channel.
2. Open Termux once. Follow the [one-time Termux setup](#install-the-github-apk)
   below if external commands are disabled. Skip the stable APK download.
3. In Lab Preview, open **Workstation Setup → App updates**. Tap
   **Install or sync Termux CLI** to match the APK you just installed. Grant
   the Termux command permission when prompted. Restart open HORUS sessions.
4. When the next signed Lab build is available, tap **Update both** and
   confirm the Android installer. Allow installation from Termux if prompted.

Both apps can manage the same Termux CLI. Use the channel you want the CLI to
follow. Syncing from an older app can select an older CLI. The signed update
checks the APK digest before changing the CLI and stops before opening the
installer if CLI verification fails. An Android installation that you cancel
can leave the CLI ahead of the app. Use **Reopen installer** to finish.

### Quantum Agent Lab features

- **Quantum → Lab → Open Quantum Agent Lab** opens the local two-qubit simulator.
  Compare four preparations across XX, YY and ZZ. Counts stay on the phone.
  The simulation gives ideal probabilities. A match in one basis cannot certify entanglement.
- **Source → Open in IDE** opens a draft in this same app. Choose `dna::}{::lang`
  or OpenQASM 3. Review before running. No cloud connection is needed for the editor or simulation.
- **Open Quantum** in the workbench lists eligible targets from your [configured HORUS node](../docs/open-quantum-lab.md).
  **Upload and preview cost** sends the compiled circuit to Open Quantum. Compare the quote hash in the
  operator terminal, decide there, then tap **Refresh status** for the job ID and Neon receipt hash.
- **Workstation Setup → Quantum Agent Lab · Sign in to Nexus** opens the Nexus tab.
  Enter the private lab pairing key and tap **Connect and save**. This saves the
  selected fixture to Neon through Vercel and enables sync for this session.
  The pairing key grants access to the shared lab, including its linked project.
  It is supplied separately by the operator. Never paste it into chat or a GitHub issue.
- Tap **Sign in to Quantinuum Nexus**, then **Open Quantinuum in browser**.
  Match the device code before approving. Return to HORUS, pick a US Nexus project,
  and tap **Use this project**. If you already paired this service in the previous
  lab, the linked project should appear after connecting. The service encrypts the
  refresh token and resolves the project at request time. No manual Nexus environment variables are needed.
- **Upload circuit to Nexus** asks for confirmation. It uploads a circuit, with
  no job submission. Check Nexus before retrying an unconfirmed upload.
  **End pairing session** clears local access. **Disconnect Nexus** removes the
  saved server connection for the lab. Revoke access separately at Quantinuum if needed.

The app ships a single local document in `app/src/main/assets/quantum-lab/`.
Its 12 circuit sources match the repository's Bell fixtures in
`quantum-research/dna_research_library_v1/dna_research_library/expert/`.
The device approval service and circuit catalog are versioned in the
[build 62 server source](https://github.com/quantum-osiris/horus/releases/download/edge-lab-1.0.25-62/HORUS-Edge-Lab-62-source.zip).

### Lab Preview publishing

From `android/` in a clean, full-history checkout, set `HORUS_LAB_SIGNING_DIR`
to the private directory containing the existing Lab keystore and password file.
Keep them outside the repository. Run `./publish-lab-release.sh --build`, then
`python check-quantum-lab.py [path-to-apk]` with Playwright and Chromium installed.
Use `./publish-lab-release.sh --publish` on the verified main revision. This
creates a GitHub prerelease and preserves the stable release and mirror.

Lab Preview checks the 20 most recent GitHub releases. It accepts a non-draft
Lab prerelease only when the Lab signature binds the version, CLI commit and
APK digest, the tag and file name match that version, and GitHub reports
the same digest. The stable signing key and feed remain separate. Preview 306
predates this updater and needs a manual APK installation once.

## Install the GitHub APK

1. On Android 13 or newer, [download HORUS.apk](https://raw.githubusercontent.com/quantum-osiris/horus/android-downloads/HORUS.apk).
   Open it, allow installs from your browser or file manager if prompted, then tap **Install**.
   The APK can run without Termux. Termux is needed to manage the local CLI.
2. To use the joint updater, install [Termux from F-Droid](https://f-droid.org/packages/com.termux/)
   if needed and open it once. If external commands are already enabled, skip this command.
   Otherwise paste this once at the Termux shell prompt.

   ```bash
   mkdir -p ~/.termux && printf '\nallow-external-apps=true\n' >> ~/.termux/termux.properties && termux-reload-settings
   ```

3. In HORUS, tap the gear → **Workstation Setup** → **App updates** →
   **Install or sync Termux CLI**. Allow **Run commands in Termux environment**.
   Only grant this to trusted apps. It allows running commands as your Termux user.
   HORUS installs missing Git, curl, Python and pip packages, then installs the CLI
   with its console dependencies if absent. Python 3.12 or newer is required.
4. When HORUS shows **Update both**, tap it. The card shows progress. Allow installs from
   Termux if prompted and confirm **Update** in Android. If the installer is blocked or
   cancelled, use **Reopen installer**. Restart open CLI sessions to use the new code.

**Switching from a local build** — Android requires matching signing keys. If your
installed HORUS uses the Termux debug key, keep using the local builder to preserve
its private app data, or save important settings and data before uninstalling that
copy once and installing the GitHub APK. Uninstalling HORUS deletes its app data.
Keep Termux installed. Its files live separately.

The GitHub build shows **Android app**, **Latest main** and **GitHub APK**. The
last entry is the update target. A commit on main becomes available after publication.
The installed app verifies a signed record binding the Android version, Git commit and
APK SHA-256. It rejects older releases. The bundled Termux script checks out that exact
commit and verifies the downloaded APK before changing the CLI. Android checks the
signer at installation. If the APK is already current, sync only updates the CLI.
The [CLI selection rules](#which-cli-gets-updated) also apply to GitHub releases.

## Neon AI Gateway

1. If you're on 0.3.282, open the [signed GitHub download](https://raw.githubusercontent.com/quantum-osiris/horus/android-downloads/HORUS.apk)
   once and tap **Update**. That build only looks for release attachments.
   On 0.3.305 or newer, tap **Update both** when the banner appears.
   After a manual APK upgrade or a fresh install, open **Workstation Setup → App updates**
   and tap **Install or sync Termux CLI** once. Restart open HORUS terminal sessions
   to load the new CLI.
2. Under **Workstation Setup → Neon AI Gateway**, tap **Sign in**, or run
   `horus gateway login` at the Termux shell. Enter your existing `ai_gateway:invoke`
   credential for **quantum-agent-lab-dev → development** at the hidden prompt.
   Use only a credential whose origin and scope you have verified. Do not put a token
   in the chat, command line, a project file, or the APK. Login checks access to
   the development model list and resets this device to a zero USD daily limit.
3. Start a new **Chat**, tap the current model at the top, choose **Load Neon models**
   and select a model. Free models appear first. The header shows when cloud chat is
   selected. Start a new chat to return to local inference. **Check usage** shows
   the local day's totals in UTC without a network call.
4. In Termux, `horus gateway` opens the local and Neon picker. For scripts,
   `horus gateway models` lists current enabled and priced text models.
   `horus gateway ask --model free` reads one message from stdin. The equivalent
   interactive slash command is `/gateway free <message>`. An exact free ID also works.
   `horus gateway status` shows the shared device totals and `horus gateway logout`
   removes the local credential, retaining usage history. Signing out does not revoke
   the Neon credential or cancel work already submitted.

Only a message explicitly sent in Neon mode goes to the hosted model. Do not include
private information. Neon and its providers may retain messages. Each turn stands
alone. HORUS sends no transcript, attachments, clipboard, memory, or repository data
automatically. Answers are unverified text and cannot run tools or qualify THOTH.
The keyboard, agent loop, and automatic routing do not fall back to the gateway.

HORUS intersects the development branch's enabled models with released text models in
[Neon's pricing catalog](https://neon.com/models.json) before each request. The
`free` option prefers `deepseek-v4-1-flash-1214-fast`, then `kimi-k3-1-pro-fast`,
only at verified zero rates. Missing pricing or loss of free eligibility blocks the
affected choice. There is no automatic retry or paid fallback.

**Daily limit** opens a confirmation prompt in Termux (`horus gateway budget`).
Only a positive limit and an explicit selection in a picker allow paid calls.
The bridge cannot change the limit. Rates shown are conservative upper estimates
per million tokens, including the highest published text tier. HORUS reserves
estimated input bytes plus framing and the output allowance before dispatch.
It uses reported token counts to settle the estimate, rounded up to microdollars.
Lost or uncertain replies keep their reservation until UTC rollover. This is a
device-side estimate. Provider billing, price changes in flight and other devices
can differ. The organization balance is managed separately by Neon.

The Termux user owns `~/.local/share/horus-gateway/` (mode 700).
The login is a mode-600 `development.key` file in private storage, accessible to
processes running as that Termux user. The SQLite ledger stores counts, model IDs
and cost estimates. Android sends a bounded JSON request over Termux stdin and
receives the result through a private one-use callback. No web server is needed.

## Publish a signed release

From a clean, full checkout of the latest main with JDK 17, Android SDK 37, build tools
36.0.0, OpenSSL, and GitHub CLI with repository contents write access, run
`android/publish-release.sh --publish`. Use `--build` for local verification only.
The output is in `android/build/github/`. Each new commit gets a higher version code
from its reachable commit count. Release tags are `android-<full commit>`.

Keep the original `horus.p12` (alias `horus`) and `store.pass` in a private directory
outside the repository, default `~/.local/share/horus-android-signing/` or set
`HORUS_SIGNING_DIR`. Back up both securely. Losing this key breaks in-place updates.
The publisher checks the certificate and public key, disables local key injection,
verifies the APK, signs the update metadata, and publishes the APK and checksum.
Publishing is a separate maintainer step after pushing main.

If release attachments are unavailable, use `android/publish-release.sh --mirror`.
It publishes a compressed, signed APK and signed version record on the separate
`android-downloads` branch, pins a copy with `android-file-<commit>`, and creates
a release with a direct download link. This leaves the last attachment-based release
available to older clients. From 0.3.305, HORUS checks both sources and chooses the
highest verified Android version. Conflicting records at the same version are rejected.

## Build and install on the phone

On Android 13 or newer, run this from any directory in Termux for both the first build and updates.

```bash
horus android update
```

If the command is missing, update your HORUS CLI once. For a Git-based editable install,
run `git pull --ff-only` in your HORUS checkout on `main`. For a standard Termux Python
install, run these commands once.

```bash
pkg install -y python python-pip
python -m pip install --force-reinstall --no-deps https://github.com/quantum-osiris/horus/archive/refs/heads/main.zip
horus android update
```

This minimal install needs Python 3.12 or newer. The updater works without the optional
console and service dependencies. It downloads the [Termux installer](build-horus-termux.sh)
from the official repository each time. The script installs missing Termux packages, fetches the latest
`main`, prints its commit ID, and builds the debug app with JDK 17 and Termux's native
`aapt2`. Allow several GB of free space. Review the Android SDK license when prompted.
After verifying the APK signature, the script opens Android's installer. Allow installs
from Termux if prompted, then tap **Install** or **Update**.

The checkout and SDK stay under `~/.local/share/horus-build/`. No shared storage or ADB
is required. The build skips `~/.env.local`. Keep your Termux debug keystore for updates.
If an existing installation uses another signing key, rebuild with its original key to
preserve app data.

To run the installer without installing the Python CLI, use the standalone command.

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/quantum-osiris/horus/main/android/build-horus-termux.sh) && bash -c "$script"
```

### Try a branch before it is merged

```bash
script=$(curl -fsSL https://raw.githubusercontent.com/quantum-osiris/horus/BRANCH/android/build-horus-termux.sh) && HORUS_BRANCH=BRANCH bash -c "$script"
```

Replace both `BRANCH`es. This runs the app's unit tests, builds only if they pass, and leaves the
Termux command line alone. The next ordinary update goes back to `main`. If Android says the app
conflicts with the installed one, the installed copy was signed on another machine: don't uninstall
it (that deletes its data), build the branch on that machine instead.

## Update from HORUS

These instructions apply to locally built APKs. For the GitHub release, use
[Install the GitHub APK](#install-the-github-apk).

1. Run `horus android update` once in Termux to install a build with the button.
   Use the same Termux installation and signing key for subsequent updates.
2. Set `allow-external-apps=true` in `~/.termux/termux.properties` and run
   `termux-reload-settings`. Only grant the Termux command permission to apps you trust.
   Apps with this permission can run commands as your Termux user.
3. Tap **Update both** in the launch banner or open the gear (**Workstation Setup**)
   → **App updates** → **Update CLI and app**. On an earlier build, the existing
   **Update** or **Update HORUS** button downloads this same updater.
   Grant **Run commands in Termux environment** when prompted. If already denied,
   use **Open app settings** to grant it under **Permissions**, then retry.
4. Follow the build stages, short Git commit and sampled Gradle task names on the card.
   **Open Termux** shows the interactive session for SDK licenses and build logs.
   You can leave Setup and return to the current build.
5. After the APK signature check, HORUS updates the Termux CLI from the same
   commit and checks its installed files and launcher. Restart any open HORUS
   console or server sessions when convenient to load the new code.
6. Confirm **Update** in Android. If Android blocks the installer
   while Termux is in the background, tap **Reopen installer**. This checks the APK
   against the SHA-256 from this build before opening it again. If the APK has changed,
   start a new build. Build completion alone does not confirm installation.

When the app opens or returns to the foreground it reads the public GitHub ref for
`quantum-osiris/horus` on `main` over HTTPS. It sends no project data, credentials or
installed commit. Quick returns within one minute reuse the result. **Check again**
in Setup forces a refresh. An unavailable check never counts as up to date. You can
still try to build through Termux.

**Android app** comes from the Git checkout when Gradle built this APK. **Latest main**
comes from GitHub. HORUS compares all 40 characters and displays the first ten.
Locally modified and unknown builds are labeled separately. The running build may
fetch a newer commit than the launch check. Its commit is shown under **Build**.
Only installing the APK changes the app's installed commit. **Reinstall CLI and app**
updates both components even when the Android app already matches main.

### Which CLI gets updated

Local builds start `horus android update`. GitHub builds run the bundled download script.
Both use a Termux Bash login shell with a unique update ID. HORUS prefers
`~/.venvs/horus-alpha/bin/horus` when present. Otherwise it uses
`~/.local/bin` and the Termux PATH. Only the CLI in that Python environment is updated.
Running the command manually or using the standalone script without an app update ID
continues to build the APK alone.

- A pip installation is replaced from a local Git archive of the selected commit.
  The updater leaves other installed Python packages in place.
- An editable installation stays editable. Its checkout must be clean, on `main`,
  and able to fast-forward. Preserve any local edits before trying again.
- A failed build or APK signature check leaves the CLI alone. If the CLI update
  fails, HORUS stops before opening the Android installer. **Open Termux** shows
  the error. If installation is cancelled after a successful CLI update, the CLI
  stays updated and **Reopen installer** retries the Android step.

Live progress requires the Termux `am` command. HORUS stores only progress fields
and status locally. If no completion arrives, check Termux before retrying.

## Workstation build

Run `./gradlew :app:assembleDebug` from `android/` (JDK 17+, Android SDK 37).

## Starting the server from the app

On the phone, once: set `allow-external-apps=true` in `~/.termux/termux.properties`, and allow
HORUS to run commands in Termux in the app's permissions.

## Keyboard

The main app (`org.horus.app`) hosts the HORUS Keyboard and its settings. Enable it in Android's
system keyboard settings. The older `:keyboard` module still builds a separate package with no
Internet permission and no registered input method. Installing the main app is sufficient.

Run `./gradlew test :app:lintDebug :keyboard:lintDebug` for local checks. With a test device attached,
run `./gradlew :app:connectedDebugAndroidTest :keyboard:connectedDebugAndroidTest` to check registration,
settings, haptic permission, editor behavior and the absence of a second HORUS input method.

### Split-gap deck

When the HORUS Keyboard is split on the unfolded Fold, the gap between the two halves holds a deck
(Settings > Tools in the split gap turns it off). At 120 dp or wider, the gap starts with a short
strip of actions. Tap **Decks** for the tabs or **Less** to collapse them. Results appear above the
keys while the strip is collapsed. The expanded controls depend on the gap width.

- 200 dp and wider: tabs for AI, Edit and HORUS, labelled tiles, and the result for review in the gap.
- 120 to 199 dp: the same tabs with short labels; the result opens above the keys.
- 56 to 119 dp: a column of a few buttons (✨, cursor keys, select all, paste, undo).
- Narrower, unsplit, one-handed or floating: nothing in the gap; ✨ in the toolbar still opens the panel.

AI tiles: Enhance prompt, LinkedIn post, Fix grammar, Rewrite, Shorter, Professional, Generate code,
Quantum circuit (OpenQASM 3), As prompt, Advance, Research and Analyze repo. Each works on the selection, or the whole
field when nothing is selected, and shows the result for review; nothing changes until Replace or Insert
below is tapped. A quantum circuit comes with a structure check of its text (header, registers,
measurements, gate names); it is not compiled or simulated.

Where the text goes: with an on-device model loaded, nowhere; otherwise to the PC worker on 127.0.0.1:8790
(the USB or link forward to your PC), only after a second tap on the same tile. The deck never uses the
cloud providers and adds no API keys. Edit tiles ask the app's own field to select, copy, cut, paste or
undo; in sensitive fields the deck shows nothing but a note, and in terminals it offers cursor keys only.

### What Enhance can use besides your text

Enhance prompt, LinkedIn post, Generate code and Analyze repo can take reference material along. Anything
that goes to the PC or a cloud model is listed first; tap an item to take it out, or **Show all** to read it.

| Source | How it is read | What it needs |
|---|---|---|
| Recent clips | From the encrypted clip history on the phone | Saving turned on in the clipboard drawer |
| Screenshot | On an Enhance tap, the newest one from the last 10 minutes; **+ Screenshot** takes one from the last day. ML Kit's bundled model reads the text on the phone and the picture is not sent | Access to all photos |
| Open repo | `app/src/main/assets/keyboard_context.py` runs in Termux: branch, changed file names, latest commits, README, "next" sections. Termux only by itself; elsewhere with **+ Repo & HORUS** | The "run commands in Termux" permission, `allow-external-apps=true`, and Python and Git in Termux |
| GitHub | Open pull requests and issues of that repo, with Termux's own `gh` sign-in, or the public API for a public repo. Read by Analyze repo and **+ Repo & HORUS** | `gh auth login` in Termux for a private repo |
| HORUS | Recent requests and active memory entries from `~/.horus/horus.db`, opened read-only, with their status | HORUS used in Termux |
| File or Drive | **+ File or Drive** opens Android's file picker, which lists Google Drive when its app is signed in. Text, PDF (Android 15+), pictures, and Google files that Drive hands out as text or PDF | Nothing; one file at a time |

These stay in memory only, for 30 minutes at most or until the screen goes off. Lines that look like a
secret are dropped. The Termux reader never opens `.env` files or shell history. ML Kit sends Google usage
figures about itself, not images or their text.

A keyboard can't read Termux's screen, and Android has no way for it to search all of Drive without a
Google sign-in of its own, so neither is offered.

## Fold workstation

- **Missions** opens on Chat on first use. The chat menu offers Checkpoint, Show diff and Save as
  mission. The keyboard's Task action sends a draft to Chat for review. Compare and Voice are also
  available under Missions.
- **Code** contains Editor and Terminal. Repeating a command with the same output and exit code
  moves its card to the bottom and increments the run count. Changed output gets a separate card.
- **Quantum** offers Circuits and Lab. Circuits is the DNA-Lang workbench described
  [below](#circuits-workbench). Its top bar holds the pane and example pickers, plus tier and target
  while the circuit analysis is open. Other panes keep only the pane picker.
- **EQD** holds Scorecard, Rule Lab and Copilot 2.0. **Brief** shows the daily brief.
  The gear opens Setup and search opens the command palette.
- **AI tools:** Explain, Find bugs, Write tests, Refactor, Add docs, Fix error, To OpenQASM and Ask. Each
  uses the selection, or the whole file when nothing is selected, and goes through the app's local routing:
  HORUS on the paired PC or in Termux, or Ollama in Termux. There is no cloud route. A HORUS placeholder
  answer (no model loaded) is shown as an error. Answers are shown for review; the file changes only on
  Replace, Insert below or New file, and Undo puts the previous text back. Nothing is run or tested.

## Circuits workbench

Write or open a `.dna` program or an OpenQASM 3 file, see errors on their lines, read the OpenQASM 3
that the compiler produces, and run it on the phone. The compiler is a Kotlin port of `dnalang-core`
(commit in `DnaLang.PORTED_FROM`) and needs no network, Termux or PC.

| Engine | Runs | Label |
| :--- | :--- | :--- |
| Statevector | Any flat circuit with up to 20 qubits entangled together | `IDEAL SIM` |
| Stabilizer | Clifford circuits only, up to 512 qubits | `IDEAL SIM` |
| Density matrix | Up to 10 qubits, with the gate and readout error probabilities you set | `NOISY SIM` |

The same circuit, shots and seed give the same counts as HORUS's Python simulator in a statevector run. Delays
do nothing. OpenQASM with `reset`, `ccx` or gates that depend on measured bits runs up to 13 qubits
on an older engine and is not saved as a record. Anything the readers do not understand is an error.

Every finished run becomes a `horus.experiment.v1` record in the app's private storage, in the format of
`src/horus/research/experiments.py`. **Check** verifies the record and the runs it repeats, **Run again**
saves a second record that says whether the counts match, and **Export** writes the file where you choose.
The receipt in a record shows later changes. It does not prove who made it, and no record is a hardware
result. Uninstalling the app deletes the records.

The tests in `dnalang-adapter` compare the compiler with dnalang-core on 257 programs and the simulators
with independently computed probabilities (within 1e-11). After changing a file in that package, set
`SourcePin.SHA256` to the value the failing test prints.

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
