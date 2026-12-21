# Lessons learned

- id: `20261207-lessons-learned`
- updated: 2026-12-07
- volatility: low
- tags: `lessons`, `security`, `oauth`, `adb`, `beta`, `deploy`
- related: `20261207-quantum-ide-production`, `20261207-ports-and-adb-alpha`, `20261207-dnalang-qec-providers`
- sources: DEV-ENVIRONMENT-AND-ROADMAP v0.5-v0.8 (R24-R26, P23, P24, E14); Chrome DevTools AI exports of 2026-12-07; Antigravity session log of 2026-12-07 (AUDIT-REPORTED); this skill's own sync test of 2026-12-07
- summary: Dated traps that cost real time in OSIRIS work, each with the symptom, the actual cause and the check that would have caught it.

Add a lesson when a wrong assumption cost real time. Keep the symptom, the
cause and the check; keep the date; never delete a lesson because it is fixed.

## L1 An AI diagnosis named the wrong root cause (2026-12-07, R24)

- Symptom: Zenodo OAuth ended at `?error=token_exchange`. Chrome DevTools AI
  blamed an apex vs `www` `redirect_uri` mismatch and a `via_alias`
  parameter, and printed an "inferred" `config.ts` that was not the real file.
- Cause: the server-side `POST https://zenodo.org/oauth/token` sent Node's
  default `User-Agent: node`, which the CERN edge WAF answers with `403`
  `text/html`. The HAR (`entries[83..93]`) showed authorize and `redirect_uri`
  were fine on `www`. With `User-Agent: OSIRIS-Quantum-IDE/1.0` the endpoint
  returned JSON (`400 invalid_grant`). Fixed by
  `OSIRIS_HTTP_USER_AGENT` in `94b0a31f`. VERIFIED (v0.8 E30).
- Check: treat any AI, DevTools or walkthrough diagnosis as CLAIMED. A browser
  cannot see a server-side token call, so probe the upstream yourself (status,
  content type, body shape) with the app's User-Agent and with the default
  one, and read the real source file. An HTML body where JSON was expected
  means a WAF or proxy answered, not the API. Details:
  [Quantum Agent Lab production](quantum-ide-production.md).

## L2 bash rewrote a variable named LINES (2026-12-07)

- Symptom: this skill's sync script reported "SKILL.md 30 lines" for a
  270-line file.
- Cause: with `checkwinsize`, bash resets `LINES` and `COLUMNS` to the
  terminal size after each external command.
- Check: never name a script variable `LINES`, `COLUMNS`, `RANDOM`,
  `SECONDS`, `PWD` or `OLDPWD`. Reproduce terminal-dependent bugs under
  `script` with `stty rows 30`.

## L3 Commands pasted into an interactive shell

- Trap: the operator pastes handed-over blocks into a live shell. A bare
  `exit` closes that shell, and `git check-ignore -q` with several paths, or
  with a path outside the repo, does not answer the question asked.
- Check: wrap fail-closed steps in `( set -e; ... )`; one repo per block with
  `git -C <repo>`; `git check-ignore -q` takes one in-repo path.

## L4 PowerShell 5.1 to wsl.exe or adb shell quoting (2026-12-07)

- Symptom: premature `$()` expansion, stripped quotes, `$'\r': command not
  found`.
- Cause: `CommandLineToArgvW` quoting rules and CRLF here-strings.
- Check: pipe an LF-only single-quoted here-string through stdin,
  ``(@' ... '@ -replace "`r","") | wsl -d Ubuntu -- bash -l`` (or
  `-- python3 -`), and keep arguments to simple tokens with no spaces or
  quotes. AUDIT-REPORTED (Antigravity, 2026-12-07).

## L5 Windows reaps adb.exe after each tool call

- Symptom: `Get-Process adb` empty; wireless TLS pairing lost between turns.
- Cause: Windows Job Objects kill the children of non-daemon tool shells.
- Check: keep a persistent `adb.exe server nodaemon` on 127.0.0.1:5037.
  VERIFIED (v0.8 E24). See [Ports, ADB and Node Alpha](ports-and-adb-alpha.md).

## L6 Wireless debugging ports are dynamic

- Symptom: `osiris-adb` fell back to a stale hardcoded IP and port.
- Check: `adb mdns services` separates `_adb-tls-connect._tcp` (connect) from
  `_adb-tls-pairing._tcp` (pairing). Pair only when unpaired. AUDIT-REPORTED.

## L7 Windows adb and WSL adb are separate servers

- Symptom: a forward made with Windows `adb.exe` was missing inside WSL.
- Check: run `adb forward --list` in the same environment that runs `ssh`.
  `osiris-adb` wraps Windows `adb.exe` on purpose.

## L8 Rotated Supabase keys left stale aliases (2026-12)

- Symptom: login failed with `Unregistered API key` or `Legacy API keys are
  disabled`.
- Cause: rotation disabled legacy JWT keys and old `sb_publishable_*` keys;
  only the generic variable was updated while app-prefixed aliases stayed
  stale, and `.vercel/project.json` pointed at the mirror project.
- Check: compare names, lengths and `sha256[:10]` across `.env.local` and both
  Vercel projects; update every alias in all three environments; redeploy,
  because `NEXT_PUBLIC_*` is inlined at build. Fixed and VERIFIED in v0.8
  (P23).

## L9 CRLF hash drift through /mnt/c

- Symptom: the same file hashed differently on Termux and WSL2.
- Cause: editing from a Windows path introduced CRLF.
- Check: keep checkouts on WSL2 ext4; `git diff --check`;
  `grep -c $'\r' <file>`.

## L10 A skipped instruction behind a valid hash

- Symptom: a capsule reported `11010` instead of `11000` with a valid-looking
  receipt hash.
- Cause: the worker skipped an unparsed `ccx`.
- Check: parsers reject unknown instructions; a hash proves bytes, not
  correctness. See [DNA-Lang, QEC and providers](dnalang-qec-providers.md).

## L11 A deploy uninstalled the IME (2026-12-05)

- Symptom: a certificate mismatch led a deploy to uninstall and reinstall the
  NEXUS IME, wiping app-private keys (C03 violation, kept in the audit trail).
- Check: never bypass `osiris-adb` or the deploy gate with raw adb; a signer
  mismatch stops the install.

## L12 Host memory pressure broke Windows Ollama (2026-12-05)

- Symptom: `cudaMalloc failed: out of memory` while WSL was nearly idle.
- Cause: a 14 GB WSL cap on a 16 GB host starves Windows and the GPU driver.
- Check: one heavy job at a time (SKILL.md I13). B14 stays open.

## L13 Counts from summaries

- Symptom: a walkthrough reported "95 + 12 passed" for osiris-cli; it was a
  subset, not the suite.
- Check: quote the exact command and raw counts from this session. Zero
  collected or a skipped suite is not a pass.

## L14 Raw logs carried live keys (2026-12-07)

- Symptom: a fingerprint scan of development logs shared with agents found
  several provider keys whose `sha256[:10]` matched the values v0.8 records as
  current.
- Cause: terminal sessions with env output and pasted config were saved and
  re-shared as raw logs.
- Check: never ask for raw env dumps or unredacted logs. To test a log, hash
  every token-like run and compare `sha256[:10]` with the recorded
  fingerprints; print only names and match or no match. Any match means
  rotate, then update every alias (L8), then redact the log.
