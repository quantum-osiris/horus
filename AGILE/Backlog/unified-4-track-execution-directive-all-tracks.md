# Copy-Paste Operator Directive for the Waiting Antigravity Agent

Paste the fenced block below directly into your waiting Antigravity chat prompt. It resolves the unsaved `Untitled-1` buffer inline, prevents the `tool:ask_question` permission error from recurring, and sequences **all four tracks** (`4 -> 1 -> 3 -> 2`) with strict `HA-10`, `SYS-021`, `SYS-024`, and `HorusJobCardGate` guardrails.

```text
Execute ALL four tracks in dependency order: Track 4 -> Track 1 -> Track 3 -> Track 2.

Operational rules for this run:
- Do NOT invoke `tool:ask_question` (it fails permission checks in this session); proceed autonomously through the four phases and emit plain-markdown verification checkpoints.
- `Untitled-1` was an unsaved scratch buffer; all required architectural contracts from it are specified inline below, so do not block on `Untitled-1`.
- Keep git commits on feature branches (or uncommitted clean diffs if working on `main` without a branch), preserve pre-existing user edits, never execute `install.py` from zip archives, never push live SQL migrations to remote Neon/Supabase without pausing, and keep live cloud/QPU submissions (`bq.run()`, `SamplerV2.run()`) latched off.

======================================================================
PHASE 1 (TRACK 4 + HA-10 BACKLOG): HORUS RELIABILITY & AGILE FOUNDATION
Target repo: horus @ fd7d665
======================================================================
1. Update `AGILE/Backlog/roadmap.json` so `HA-10` ("Protect NEXUS and ISIS input") targets `horus` (`android/keyboard`) instead of `osiris-android`, matching `quantum-ide/docs/Agile-Project-Management` (L83-L85).
2. Re-run `python3 AGILE/plan.py check` and `python3 AGILE/witness.py` to confirm AGILE backlog invariants, `W3` bounded traversal, and `W5`/`HA-03` writer fencing all pass.
3. Run the `horus` pytest suite verifying `src/horus/assimilated/aider_reasoning.py` (`ParsedReasoning` + `ReasoningStreamFilter`) across all 9 `strip_all_reasoning_blocks` call sites, and ensure `<think>` / reasoning blocks are stripped before any `.dna` compiler intake or file-writer sink.

======================================================================
PHASE 2 (TRACK 1): SYSTEM-WIDE CAPTURE BROKER & HA-10 INPUT PRIVACY
Target repos: horus @ fd7d665 (src/horus/ + android/)
======================================================================
1. Unified HORUS Capture Broker (`127.0.0.1:8775` `/api/inbox/captures` and `/api/inbox/captures/{id}/qualify`):
   - Accept captures from all three authorized Android surfaces plus Web/CLI:
     (a) NEXUS `Compile DNA` explicit user gesture,
     (b) Android selection toolbar (`Intent.ACTION_PROCESS_TEXT`),
     (c) Android Share Sheet (`Intent.ACTION_SEND` via ephemeral `ContentResolver` stream/text).
   - Stamp `surface_trust = "SOVEREIGN_LOCAL"` on local operator gestures (`"UNTRUSTED_EXTERNAL"` on remote webhooks, rejecting `mode == "advance"` or `mutates_governance == true` with HTTP 403), while treating captured document text as `"UNTRUSTED_SOURCE_TEXT"`.
   - Enforce SYS-021 sanitization and JCS hash-chaining:
     * Enforce `Content-Length <= 65536` bytes (reject chunked `Transfer-Encoding` with HTTP 411 and `> 65536` bytes with HTTP 413).
     * Strip Trojan Source bidi controls (`U+202A..U+202E`, `U+2066..U+2069`), zero-width chars (`U+200B..U+200F`, `U+FEFF`), and C0/C1 controls (retaining TAB/LF); normalize/escape `U+0085`, `U+2028`, `U+2029` so JSONL `splitlines()` never splits a record.
     * Encode `timestamp_ns` and `monotonic_nonce` as base-10 decimal strings, keep `stable_device_id` (`android:RFGLA2L296N`) distinct from `device_class_id` (`node_alpha_fold8`), and persist chain tips across restarts (rejecting replayed nonces with HTTP 401).
   - Preserve the immutable sanitized source capture alongside every generated artifact, check proposals against SYS-024 retracted constants (`51.843`, `0.97871`, `2.176435e-8`, `negentropy gap`) and SYS-025 (`ast.parse` blocking `eval`, `exec`, `compile`, `__import__`), and qualify `.dna` proposals out-of-model through `dnalang-core` (`COMPILER_VERIFIED_DNA` with LCID/PCID vs `PROPOSED_UNVERIFIED_DRAFT` with compiler diagnostics).

2. `HA-10` Keyboard & Fold 8 Bridge Isolation (`horus/android`):
   - In `PrivacyInputFilter` / keyboard input handling, mask `InputType.TYPE_MASK_CLASS` (`0x0000000F`) and `InputType.TYPE_MASK_VARIATION` (`0x00000FF0`) separately (catching `0x81`, `0x90`, `0xE0`, number password `0x10`), honor `IME_FLAG_NO_PERSONALIZED_LEARNING` (`0x01000000`), block password/OTP/credit-card autofill hints, fail closed when `editorInfo == null` or `inputType == 0`, keep telemetry empty, never poll `ClipboardManager` or bind `AccessibilityService`, keep outbound `INTERNET` out of the IME process, and zero selection buffers in `onFinishInput()`.
   - Keep IME port `127.0.0.1:8765` strictly on-device (never `adb forward` or `reverse` `8765`); route Fold 8 -> Node Beta inbox sync over `127.0.0.1:8775` / `8080` with offline JSONL spooling.
   - Do NOT uninstall existing Fold 8 APKs; preserve signing certificate SHA-256 `94b33f7cb98c709205b4ae5a86a7bf8d10e09f57377f528e40efadf1a8152f5a`.

======================================================================
PHASE 3 (TRACK 3): DNA-LANG QPU QUALIFICATION (A1 + E1) & HEAVYHEXMPS
Target repos: dnalang-core @ f9cf3ba + horus @ fd7d665
======================================================================
1. Extract `HORUS_DNA_QPU_Starter.zip` into an isolated staging folder first (inspect before copying), then implement and verify offline qualification increments:
   - **A1:** 4-wire GHZ state preparation, relative phase sensitivity verification, and exact uncompute return-to-|0000> check.
   - **E1:** Multi-round repetition-code (`d = 3, 5, 7`) syndrome coverage, shot conservation (`sum(counts) == shots`), and distance-scaling logical error suppression.
2. Integrate `HeavyHexMPS` (32Q-36Q bounded-cutwidth MPS amplitude + Born-rule split-sample purity engine) and `HorusJobCardGate` from `BlueQubit AI.txt` into `horus` (keeping `[project] dependencies = []` pure stdlib via lazy optional imports), ensuring two hardening fixes are present:
   - In `_consume_nonce`, open the POSIX nonce ledger in `"a+b"` mode, acquire `fcntl.LOCK_EX`, `seek(0)` and re-read persisted nonces *under the lock* before appending and calling `os.fsync()`, closing the multi-process TOCTOU replay window.
   - Mutate test `HorusJobCard` instances via `dataclasses.replace(base_card, ...)` rather than `HorusJobCard(**{**base_card.to_dict(), ...})`.
   - Enforce `hardware: False` on all simulator receipts, free-tier routing on `cpu`/`mps.cpu`/`pps.cpu` (`shots: None` and zero integer count fields on `pps.cpu` `PAULI_EXPECTATION`), single-use `JobCard` (`max_cost_usd`) gating on `gpu`/`mps.gpu`, and physical QPU targets blocked in offline simulation mode.

======================================================================
PHASE 4 (TRACK 2): QUANTUM-IDE /STUDIO, COMPILER PRECISION & BYOK
Target repo: quantum-ide @ 15bd95e
======================================================================
1. Unpack `QuantumAgentLab_Compiler_Checks.zip` to a temp dir, apply `measurement-precision.patch`, and verify `npm test` passes.
2. Apply `docs/QuantumAgentLab_Studio (1).patch` (11 files, +1,327 lines adding `/studio`, Bloch sphere, histograms, and responsive Fold layout), resolving the 4-line conflict at `components/layout/osiris-top-nav.tsx:39` so `/studio` is added while preserving post-PR #69 Quantinuum removal and existing HORUS links.
3. Surgically extract `HORUS_Integration.zip` to a temp staging directory (`install.py` MUST remain excluded and unexecuted):
   - Wire HORUS Capture UI through a server-side loopback proxy (`app/api/horus/inbox/[[...path]]/route.ts` -> `http://127.0.0.1:8775/api/inbox/...`, mirroring `app/api/horus/sessions/[[...path]]/route.ts` with `127.0.0.1` host validation, HTTP 411 chunked-transfer rejection, and 65,536-byte cap) so bearer tokens never enter browser storage.
   - Integrate BlueQubit BYOK using server-side AES-256-GCM vaulting, `BLUEQUBIT_API_TOKEN` naming, `hardware: false` simulator labeling, and discriminated `BITSTRING_COUNTS` vs `PAULI_EXPECTATION` (`shots: null`) validation.
   - Check `lib/osiris/providers/ibm-ionq.ts` and replace retired `api.quantum-computing.ibm.com` with `https://quantum.cloud.ibm.com` if still present; verify zero retired Quantinuum/QCCD or retracted SYS-024 strings enter the tree from zip templates.
   - Stage `ACCOUNT-RLS.sql` alongside `audit/proposed-migrations/20261220000001_org_member_role_guard.sql` as reviewed migration files without running against production DBs.
4. Run full verification across all touched repos:
   - `horus`: `python3 AGILE/plan.py check`, `python3 AGILE/witness.py`, and `pytest`
   - `dnalang-core`: `pytest` (including A1 + E1 qualification suites)
   - `quantum-ide`: `npx tsc --noEmit`, `npm test`, and Playwright verification of `/studio` and `/ide-platform/editor` at desktop (`1440x900`), Fold 8 inner (`821x986`), and Fold 8 cover (`475x1060`) viewports.
```