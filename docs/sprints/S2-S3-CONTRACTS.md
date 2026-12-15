# S2 (Browser) / S3 (Windows Bridge) shared contracts — S1-aligned

Status: **proposed contract**, packaged for drop-in once `sprint/s1-engine-containment`
merges to `main`. Validator implemented and tested at `src/horus/engine/bridge_receipts.py`
(zero-dep, minimal RFC 8785 JCS) with contract tests in `tests/test_bridge_receipts.py`.

## 1. Shared verifier receipt — `horus.verifier-receipt.v1`
Single RFC 8785 JCS-canonicalized NDJSON receipt per verification step across S1/S2/S3.
Fields: `schema`, `workstream` (S1_ENGINE|S2_BROWSER|S3_WINBRIDGE), `verdict`,
`attestation_class` (only `endpoint_observed_heuristic` allowed until a hardware/kernel
verifier exists), `containment_profile`, `collected_count`, `passed_count`,
`cursor_or_target`, `payload_sha256`, `source_digests` (non-empty SHA-256 map on PASS),
`prev_hash`, `monotonic_nonce` (decimal string), `timestamp_ns` (decimal string),
`surface_trust`, `engine_guards`, `event_hash` = SHA-256(JCS(preimage)).

Enforced gates (see bridge_receipts.py): G-RCPT-01 hash chain + JCS hash recompute;
G-RCPT-02 non-vacuous (`PASS` requires collected≥1 and passed==collected, else
INVALID_VACUOUS); G-RCPT-03 grounded digests; G-RCPT-04 honest attestation label;
S3 never executes on UNTRUSTED_EXTERNAL.

## 2. S2 Browser substrate
- Worker: Chromium via Playwright/CDP inside an S1-style minimal-mount bwrap namespace;
  scrubbed env, ephemeral `--user-data-dir` on tmpfs; no `~/.ssh`, `~/.osiris/keys`,
  host cookies. All page content = `surface_trust: UNTRUSTED_EXTERNAL`.
- Transport: loopback only `127.0.0.1:8792` (NDJSON or unix socket in-sandbox);
  wildcard binds rejected at startup; 64 KiB per-line cap; oversized DOM dumps go to
  scratch dir referenced by relative path + SHA-256 in `source_digests`.
- Actions (`horus.s2.browser-req.v1`): navigate, click, fill, select,
  evaluate_readonly_probe, capture_snapshot, run_dom_assertions; per-task
  `allowed_origins` fail-closed allowlist; timeout ≤ 30000 ms/turn.
- Firewalls: block `file://`, `chrome://`, 169.254.169.254, and privileged local ports
  (8022, 8080, 8765, 8788, 8790, 11434) unless explicitly declared local dev origins.
- Prompt-injection quarantine: `Sys021TextSanitizer` strips bidi controls
  (U+202A–U+202E, U+2066–U+2069) and zero-width chars; untrusted text cannot mutate
  allowlists or dispatch shell/S3 actions without the S1 CapabilityGapAnalyzer gate.
- Stall guard: SHA-256(JCS({action,target_url,selector,input_value})) repeated 3× with
  unchanged `dom_snapshot_sha256` → `HALTED_STALL_GUARD`.

## 3. S3 Windows host bridge (WSL2 ↔ Windows 11)
- Least-privilege broker on the Windows host, bound to `127.0.0.1:8794` only
  (firewall drops non-loopback ingress); WSL2 side uses loopback forwarding.
- Auth: Ed25519 signature (or per-boot 256-bit HMAC in chmod 600 shared state) over
  JCS(request body) + nonce + timestamp_ns; reject clock skew > 30 s and replayed nonces (401).
- Framing: HTTP/1.1 with explicit Content-Length ≤ 65536 (411 on chunked, 413 above),
  or single-line NDJSON ≤ 64 KiB. No arbitrary shell strings in the schema.
- Capabilities (`horus.s3.winbridge-req.v1`): probe_health, fs_read_scoped,
  fs_write_scoped, proc_spawn_allowlisted (executable_id into a static allowlist, never a
  raw command line), uia_inspect_tree, uia_invoke_control, window_capture_region.
- Path canonicalization (S1.3 lesson): `GetFullPathNameW` + `GetFinalPathNameByHandleW`
  to resolve reparse points/junctions; in-`workspace_root_win` → workspace-relative POSIX in
  receipt; escapes/UNC/`\\?\` device namespaces → `403 PATH_OUTSIDE_SANDBOX`.
- UIA password redaction: mask `ControlType.Edit` nodes with `IsPassword == true` before
  hashing/returning (matches Node Alpha PrivacyInputFilter).

## 4. Acceptance gates G-S2 / G-S3 (summary)
G-CONT-01 loopback-only exposure; G-CONT-02 fs/reparse containment probes;
G-RCPT-01 JCS + anti-replay parity; G-RCPT-02 non-vacuous assertions; G-RCPT-03
independently recomputed digests; G-RCPT-04 honest attestation; G-GUARD-01 stall/refusal/
repeat halt. Full table in the operator directive; validator enforces the receipt-side rules.

## 5. Sequencing
S2/S3 branch from `main` after the `sprint/s1-engine-containment` PR merges, so all three
workstreams emit identical receipt fields (`collected_count`, `source_digests`,
`endpoint_observed_heuristic`) and share `horus.engine.bridge_receipts` as the single
gate. No step transitions to VERIFIED without a non-vacuous receipt.
