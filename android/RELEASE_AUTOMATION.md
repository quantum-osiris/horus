# Automatic signed releases for HORUS Android

Install the publisher once on the Linux or WSL machine holding the original Android release key. It runs separately from the product checkout. The service never updates its own code. No signing credentials are shared with GitHub Actions or Gradle. Updating the APK and CLI on a phone still requires tapping **Update both** and accepting Android's installer.

## Phone

- Existing GitHub builds on 0.3.282 only see releases with an APK attachment. If **Update both** cannot find 0.3.305, use the [signed 0.3.305 download](https://raw.githubusercontent.com/quantum-osiris/horus/android-file-b93c61234fb3d7b0bc8da8dd9eb115e07f021b48/HORUS.apk). For an existing install, expect **Update**. After a manual APK update, use **Workstation Setup → App updates → Install or sync Termux CLI** once. Restart open CLI sessions.
- If Android reports a conflict, stop. Keep both HORUS and Termux installed. A debug build usually requires its original signer. No command here uninstalls an app, clears its data, or migrates between signers. The manifest disables Android backup. Export important local settings first where possible.
- From 0.3.305 onward, both published attachments and signed mirrors are supported. The signed manifest selects the exact Git revision for the CLI. An editable installation must be clean on main and fast-forwardable. If installation is canceled, the CLI can already be ahead. Use **Reopen installer**, confirm **Update**, and reopen HORUS. Sync only if the two revisions still differ.
- The app and keyboard keep their existing preference stores. Signing continuity and the store checks reduce risk. No device migration or data recovery is guaranteed.

## Signing machine

Use an ordinary account with Node.js 18 or newer, Git, GitHub CLI authenticated for repository contents and releases, curl, unzip, util-linux (flock), OpenSSL, Bubblewrap with user namespaces, user systemd, JDK 17, Android SDK 37 with build tools 36.0.0, and system Python 3.12+ with venv support. The transient test environment downloads pytest. Gradle downloads build dependencies. The timer needs a running machine and user manager. It cannot wake a stopped WSL distribution. Configure gh for the signing account. The installer never writes tokens into the unit files.

Keep the original private horus.p12 (alias horus) and store.pass with owner-only access in ~/.local/share/horus-android-signing or set HORUS_SIGNING_DIR. Set JAVA_HOME and ANDROID_HOME if needed. Keep a secure backup of the original key. Do not paste or publish either file. The signer must match the certificate and public key used in 0.3.282.

**Trust boundary.** The owner of main controls what is signed, including CLI source. Restrict write access and review merges. The agent requires forward ancestry and runs the build in a disposable Bubblewrap environment with network for dependencies. Only the source checkout is writable there, apart from temporary sandbox files. It binds system packages, selected system configuration, JDK and SDK read-only. It has access to the host network, including loopback. Keep signing material outside those paths and protect local network services. Use a dedicated signing machine where feasible.

## Run

Review the pinned publisher file on this branch. From a directory containing release-agent.cjs, check the current target without publication.

```bash
node release-agent.cjs --self-test
node release-agent.cjs --check
```

To verify and attach an existing current signed mirror only, run `node release-agent.cjs --promote`. Requires authenticated gh, Android build tools and a JDK. This path does not touch the signing key and refuses to build an unreleased main. If GitHub won't accept uploads, the verified mirror remains the update source for clients from 0.3.305.

To enable unattended publication, run `node release-agent.cjs --install`. It checks persistent GitHub CLI authentication, exercises the build sandbox with the JDK, SDK paths and Python venv, copies this reviewed file into ~/.local/share/horus-android-release/publisher.cjs, refuses to overwrite different local files, installs two systemd user units, enables the timer and requests the first run immediately. The timer checks every 15 minutes after the previous run ends. For a single cycle without a timer use `node release-agent.cjs --once`.

```bash
systemctl --user status horus-android-release.timer
journalctl --user -u horus-android-release.service -n 40 --no-pager
```

The preflight does not compile the app or verify GitHub write access. Verify the signed version, Git ref, published digest and in-place install separately. Check the first run for missing dependencies or a restricted account.

## Publication behavior

1. Read the signed release and download branch. Reject mismatched or conflicting records. Skip a current, already attached release.
2. When main advances, use a disposable full main checkout and count reachable commits for versionCode. Check ancestry, release public key, preference store names, keyboard component and empty injected credentials. Run CLI updater tests, app and keyboard unit tests and a release build. No permanent worktree is created.
3. Verify org.horus.app, release version, pinned signing certificate, alignment, and the packaged keyboard context and updater scripts against the source. Sign the version, full commit and SHA-256 in the existing HORUS format.
4. Recheck main and atomically push the download branch and its versioned mirror tag. Files at or above the GitHub 100 MiB Git blob limit require manual attachment publication. Refuse concurrent mirror changes, non-fast-forward history and replacement of existing tags.
5. Verify the pinned public mirror again. Create the matching release when absent. Attach the checksum and APK without overwriting existing files. Check asset digests and the publicly downloaded APK before promoting to latest. If an attachment upload is interrupted, the next timer run can reuse the signed mirror. A changed main stops stale promotion. GitHub operations and Android installation are separate transactions.
6. Already published assets and notes are preserved. A conflicting asset requires investigation. An active draft for the same tag must be reconciled by its owner.

Stop future checks with `systemctl --user disable --now horus-android-release.timer`. Let an active publication finish and inspect its result. Do not delete tags, signing files, phone settings or the Termux environment. A corrective release must use a newer version code.
