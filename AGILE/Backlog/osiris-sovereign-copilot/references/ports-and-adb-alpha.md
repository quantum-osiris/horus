# Ports, ADB and Node Alpha

- id: `20261207-ports-and-adb-alpha`
- updated: 2026-12-19
- volatility: high
- tags: `net`, `adb`, `android`, `alpha`, `beta`, `security`
- related: `20261207-open-defects`, `20261207-governance-authority`, `20261207-lessons-learned`
- sources: DEV-ENVIRONMENT-AND-ROADMAP v0.8 (2026-12-07; sections 2-4, C01-C05, P24-P25, E24-E25), v0.5-v0.7 for older rows; root AGENTS.md section 7 (required policy); osiris-dual-node-sync skill text in the Antigravity log of 2026-12-07 (AUDIT-REPORTED); Android signer rows: `apksigner verify --print-certs` on each `base.apk` pulled from the Fold, 2026-12-19
- summary: Both nodes' hardware, every known port with its owner, required policy and last state, the reverse-tunnel exposure, the ADB and APK install rules, and Termux limits.

Live state drifts. Capture it again before acting on any row. Pairing,
reconnecting and tunnel maintenance belong to the `osiris-dual-node-sync`
skill when it is installed.

## Nodes

| | Node Beta | Node Alpha |
|---|---|---|
| Hardware | Predator workstation `osiris`: Core Ultra 9 290HX Plus (24 cores), 16,573,128,704 B RAM (about 15.4 GB usable), RTX 5070 Ti Laptop GPU (12,227 MiB) | Galaxy Z Fold 8 `SM-F971U1`, SM8850 Snapdragon 8 Elite, MemTotal 11,351,464 kB |
| OS | Windows `10.0.29712.1013`, WSL `3.0.5.0`, distro `Ubuntu` (26.04.1) | Android 17 / SDK 37, SELinux Enforcing |
| Config | `.wslconfig`: 10 GB memory, 8 GB swap (backed up to `.wslconfig.bak.20261207`); B14 closed by 3x RTX 5070 Ti + `next build` run (v0.9). | Termux. OSIRIS runs inside proot-distro. |
| Status | VERIFIED (v0.8 E1) | VERIFIED (v0.8 E2, E25) |

- Plan Alpha memory with the measured MemTotal, not the nominal 12 GB. Alpha's
  model budget is about 9.2 GB; a concurrent pull and prewarm caused HTTP 500s
  (v0.5 E9). Pull models only when asked, one at a time.
- Windows Ollama on 127.0.0.1:11434 hit `cudaMalloc failed: out of memory`
  under host memory pressure while WSL was nearly idle (v0.7 E14). The WSL snap
  Ollama listens on its own 127.0.0.1:11434. Check which one a client reaches.
  B14 is open.

## Port and trust map

Required policy is from root AGENTS.md section 7. Last state is from v0.8
(2026-12-07) unless a row says otherwise.

| Endpoint | Owner | Required policy | Last state | Status |
|---|---|---|---|---|
| Beta 127.0.0.1:5037 | Windows `adb.exe server nodaemon` (persistent) | Loopback, explicit serial | listening | VERIFIED (E24) |
| Beta 127.0.0.1:8788 | quantum-ide capsule handler `osiris_capsule_handler.py`, systemd user unit (pairing code rotated per start, 900 s tokens) | Origin allowlist, pairing nonce | listening | VERIFIED (E10, E25) |
| Beta 127.0.0.1:8790 | osiris-cli `osiris_cli.mobile_cli_worker` in WSL2 (`main` @ `44018a08`); NEXUS IME dispatch target | Loopback, authenticated, attested dispatch | listening | VERIFIED (E25, E33) |
| Beta 127.0.0.1:8765 | osiris-cli IDE API (`osiris_cli/ide_api.py`; refuses a non-loopback bind) | Origin allowlist, short-lived nonce, local approval | never forwarded; `osiris-adb` scrubs it | VERIFIED (C01, P24) |
| Beta 127.0.0.1:11434 | Ollama (Windows GPU and WSL snap) | Model allowlist, resource limits | WSL listening; Windows OOM history | partial (B14) |
| Beta 127.0.0.1:18022 -> Alpha 8022 | `osiris-adb` forward for Termux sshd | Host-key pinning | forward VERIFIED when USB or TLS attached; sshd host key not pinned | TODO |
| Beta 127.0.0.1:8080 -> Alpha 8080 | `osiris-adb` forward to the edge bridge | Signed requests, replay guard | VERIFIED when attached | VERIFIED |
| Alpha 127.0.0.1:8080 | `com.osiris.edge.bridge` (`BridgeCoreService.kt` binds 127.0.0.1) | Signed requests, replay guard, attestation | `ONLINE`/`READY`, `chain_valid: true`, head `64eb8cef...`, pinned Ed25519 `21ca5f99453d4ae2...`, signed response `ATTESTED` (`EDGE_MOBILE`) | VERIFIED (E25) |
| Alpha 127.0.0.1:8420 | on-device IME/Termux service (reported as `osiris_mobile/ime/server.py`) | Loopback, authenticated | never forwarded off-device | owner AUDIT-REPORTED |
| Alpha 127.0.0.1:11434 | Alpha Ollama | Model allowlist | listening at v0.6 | VERIFIED (v0.6) |
| Beta WSL 0.0.0.0:22 | WSL sshd inside NAT; Windows relay on loopback only | Never LAN-exposed | listening at v0.6 | VERIFIED (v0.6). Mirrored networking would expose it. |
| Wildcard source binds | old Flask apps on 0.0.0.0:5000, `livlm_service.py` on 0.0.0.0:8080 | Rebind to loopback or remove | now 127.0.0.1 in `scimitar_ion_bridge.py`, `devos_backend.py`, `livlm_service.py` (osiris-governance `af89d8a9`) | VERIFIED (C01) |

Find a port's owner by content search (`git grep -n '<port>'`), never by
guessing a file name.

## Reverse tunnels (C01, B10)

`adb reverse` opens listeners on the phone that nothing authenticates. The
`osiris-dual-node-sync` skill text keeps three reverse legs: `tcp:8788`,
`tcp:8790` and `tcp:11435 -> tcp:11434` (AUDIT-REPORTED). v0.8 marks C01
VERIFIED for loopback binds on Beta, but its second-device LAN negative test is
`TODO`, and roadmap R-04 names "unauthenticated reverse port exposure on
untrusted Wi-Fi" as the risk. Until B10 lands (see [Open defects](open-defects.md)),
report every reverse leg as an open C01 finding:

```bash
osiris-adb reverse --list
osiris-adb forward --list
```

Do not add or remove mappings without approval.

## ADB rules

- Use the WSL wrapper `~/.local/bin/osiris-adb` (it calls Windows `adb.exe`
  1.0.41; WSL's apt adb could not pair, v0.5 E8) or, on Windows,
  `%USERPROFILE%\.osiris\bin\Sync-NodeAlphaTunnels.ps1` (`-Json`, `-Watch`).
- Both pass `-s <active_serial>` on every list, bind, scrub and install call
  (C02); refuse `uninstall` and `pm clear` with exit code 2 or 3 (C03); block
  `:8765`, `:8420`, `:5555`; and report zero rebinds on a second run (P24).
  VERIFIED in v0.8 (E24). Read both scripts before running them.
- Resolve the serial at run time (`osiris-adb devices -l`). Never paste it
  into code, docs, receipts or commits. USB and Wireless TLS entries for the
  Fold are one node.
- `%USERPROFILE%\.osiris\Connect-NodeAlphaUsb.ps1` defaults to forward-only;
  reverse needs `-UnsafeAllowAlphaToBetaReverse` (v0.7 P02).
- Windows reaps `adb.exe` started inside a tool call, wireless debugging ports
  are dynamic, and Windows and WSL adb keep separate forward tables. See
  [Lessons learned](lessons-learned.md) L5-L7.

## Android installs

Each package has its own signer. Compare an APK with the pin of the package
it installs over, never with another row: these are four different keys.

| Package | Signer pin | Status |
|---|---|---|
| `org.osiris.android` NEXUS IME app (`org.osiris.android.app` namespace, `applicationId` `org.osiris.android`) | SHA-256 `6cd7ae2942f9683b6b26354b5f3bfe7d73501acaffc72af8511622d930163fad`, CN=Android Debug: the Windows debug keystore `C:\Users\osiri\.android\debug.keystore`. Build with `OSIRIS_DEV_KEYSTORE=/mnt/c/Users/osiri/.android/debug.keystore`. Verified with `apksigner` on the `base.apk` pulled from the Fold, 2026-12-19. | `firstInstallTime` 2026-12-13 06:12:49: reinstalled with this key that day, so data from before then is gone. Upgraded in place with `install -r` after `SIGNER_MATCH` on 2026-12-19 (installed APK identical to the build); 13/13 app device tests. The earlier pin `14655b0c...` (WSL key) no longer applies to this package. VERIFIED (2026-12-19) |
| `org.osiris.android.keyboard` and `org.osiris.android.keyboard.test` (`:keyboard` module) | SHA-256 `14655b0c1614b622eb6f2627dd91e93db6c190a027e5ccbf2ba94e8a47a719a9`, CN=Android Debug: the WSL2 debug keystore `/home/osiris/.android/debug.keystore`. Verified with `apksigner` on the pulled `base.apk`, 2026-12-19. | Installed 2026-12-11; upgraded in place 2026-12-19; 4/4 keyboard device tests; zero `java.net.*` and zero passive clipboard listeners in `:keyboard` (v0.9). VERIFIED (2026-12-19) |
| `org.osiris.android.nexus` | SHA-256 `457f1b8bc71fac6679535f45a520568a55550ac7f83e9fea240b9eda560695ab`, CN=OSIRIS NEXUS IME, O=Agile Defense Systems LLC. Verified with `apksigner` on the pulled `base.apk`, 2026-12-19. | Installed 2026-12-15; not built or installed from this workspace since. VERIFIED (signer only, 2026-12-19) |
| `com.osiris.edge.bridge` | SHA-256 `94b33f7cb98c709205b4ae5a86a7bf8d10e09f57377f528e40efadf1a8152f5a`, CN=OSIRIS Edge Debug. Verified with `apksigner` on the pulled `base.apk` (v0.9; again 2026-12-19). | Last updated 2026-11-27. Live on `127.0.0.1:8080`, `ledger_valid: true`, `Sys021BellParity` 77/77 JVM checks green (v0.9). Its Ed25519 vault and `bridge_ledger.jsonl` are lost if it is ever reinstalled with another key. VERIFIED (signer 2026-12-19; service state v0.9) |

- The instrumentation APK must carry its target's signer: the
  `org.osiris.android` test APK is built with the Windows key, the
  `:keyboard` test APK with the WSL key.
- Uninstalling `org.osiris.android` or `com.osiris.edge.bridge` wipes its
  app-private Ed25519 keys and `bridge_ledger.jsonl`. Never `adb uninstall` or
  `pm clear` them.
- Deploy gate `osiris-android/devops/release-gates/deploy_and_attest_nexus_ime.py`
  (`assert_adb_policy`, `assess_signing_compatibility`, `install_in_place`)
  refuses unscoped adb, `uninstall`, `pm clear` and installs without `-r`; a
  signer mismatch makes zero adb calls. VERIFIED in tests (v0.7 P19).
- On record: on 2026-12-05 a deploy uninstalled and reinstalled the IME after
  a certificate mismatch (C03 violation, since closed in the gate).
- Check a signer with `apksigner verify --print-certs <apk>` and compare it
  with the installed APK found through `pm path <package>`.
- Never call a key hardware-backed unless `KeyInfo.getSecurityLevel()` says so.

## Termux and SSH

- Pin Termux sshd's host key in Beta's `known_hosts`. Never use
  `StrictHostKeyChecking=no` or `UserKnownHostsFile=/dev/null`.
- Never sync git checkouts into `/sdcard/` (noexec, FUSE latency); keep them in
  Termux private storage.
- Neither Termux nor proot is a security boundary for hostile code.
- Before long inference or simulation on Alpha, read `dumpsys battery` and
  `dumpsys thermalservice` and stop if the phone is hot or low on battery. The
  battery and thermal matrix is not done (B18).
- IME and transport facts (`dispatchedToRuntime = true`, a live
  `IInputMethodSession`, `ACKED_BY_RUNTIME`) are never approval. See
  [Authority, gates and execution classes](governance-authority.md).
