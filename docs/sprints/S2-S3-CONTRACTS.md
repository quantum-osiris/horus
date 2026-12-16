# S2 (Browser) / S3 (Windows Bridge) Contracts — `horus.s2.*` / `horus.s3.*`

Status: **contract implemented and test-covered** on `feat/s2-s3-bridge-contracts`.
Enforcement code: `src/horus/engine/bridge_contracts.py` (request side, fail-closed,
stdlib-only) + `src/horus/engine/bridge_receipts.py` (verifier-receipt side, RFC 8785
JCS hash chain). Tests: `tests/test_bridge_contracts.py` (maps 1:1 to the gates below).

All three workstreams (S1 engine, S2 browser, S3 Windows bridge) emit the single
`horus.verifier-receipt.v1` receipt schema. Nanosecond timestamps and monotonic nonces
are decimal strings (I-JSON safe above 2^53−1); `U+0085`, `U+2028`, `U+2029` are escaped
as `\uXXXX` before JSONL append.

## 1. Shared receipt (`horus.verifier-receipt.v1`)

Emitted by every verification step. Core S1-parity rules:

- **Non-vacuous collection (G-RCPT-02):** `verdict=PASS` requires `collected_count >= 1`
  and `passed_count == collected_count`; zero-collected is `INVALID_VACUOUS`.
- **Honest attestation (G-RCPT-04):** `attestation_class` is `endpoint_observed_heuristic`
  everywhere; hardware/kernel claims need a separate verifier, never self-report.
- **Artifact lineage (G-RCPT-03):** PASS requires non-empty `source_digests` of SHA-256
  post-action state (sanitized DOM tree / screenshot bytes / file or UIA-tree digests).
- **Hash chain (G-RCPT-01):** `event_hash = sha256(JCS(preimage))` with `prev_hash` linkage;
  replayed or decremented `monotonic_nonce` rejected.
- **S3 surface rule:** `S3_WINBRIDGE` rejects `surface_trust=UNTRUSTED_EXTERNAL`.

## 2. S2 — Browser substrate (`horus.s2.browser-req.v1`)

Headless/headed Chromium worker inside an S1-style minimal-mount `bwrap` namespace
(scrubbed env, ephemeral `--user-data-dir` on tmpfs, no `~/.ssh` / `~/.osiris/keys` /
host cookies). All rendered content is `surface_trust=UNTRUSTED_EXTERNAL`.

- **Transport:** loopback only (`127.0.0.1:8792` or Unix socket); wildcard binds rejected
  at startup (G-CONT-01, `validate_loopback_endpoint`).
- **Framing:** single-line NDJSON or HTTP body `<= 65536` bytes (`validate_framing`);
  oversized DOM dumps go to the bind-mounted scratch dir and are referenced by relative
  path + SHA-256 in `source_digests`.
- **Actions:** `navigate | click | fill | select | evaluate_readonly_probe |
  capture_snapshot | run_dom_assertions` — nothing else.
- **Navigation/SSRF firewall:** `file:`, `chrome:`, `data:`, link-local metadata IPs and
  privileged ports (8022/8080/8765/8788/8790/11434) blocked unless the exact origin is
  in `allowed_origins` (loopback dev servers only).
- **Prompt-injection quarantine:** DOM text passes the `Sys021TextSanitizer` (bidi
  controls, zero-width) and stays `UNTRUSTED_EXTERNAL`; it cannot mutate
  `allowed_origins`, self-advance the loop, or dispatch shell/S3 commands.
- **Password/OTP redaction:** `fill` against a password/OTP-like selector is accepted
  but flagged `input_value_redacted` — the value never reaches logs or receipt digests.
- **Assertions (G-RCPT-02):** `run_dom_assertions` requires `>= 1` typed
  `DomAssertionSpec` (`selector_exists | text_contains | url_matches |
  http_status_in | console_error_free`); `timeout_ms <= 30000`.
- **Stall guard (G-GUARD-01):** 3 identical consecutive `guard_fingerprint(action, …)`
  with unchanged `dom_snapshot_sha256` trips the S1 stall abort.

## 3. S3 — Windows host bridge (`horus.s3.winbridge-req.v1`)

Least-privilege capability broker on the Windows host, paired over loopback to the WSL2
orchestrator. `bwrap` cannot wrap native Win32 GUI processes, so S3 is a broker, not a
sandbox.

- **Transport/auth:** bind `127.0.0.1:8794` only; firewall drops non-loopback ingress.
  Every request carries an Ed25519 signature (or per-boot 256-bit HMAC) over the JCS
  canonical body + `monotonic_nonce` + `timestamp_ns`; clock skew > 30 s and replayed
  nonces get `401`. HTTP/1.1 `Content-Length <= 65536` (411 on chunked, 413 above).
- **Capabilities:** `probe_health | fs_read_scoped | fs_write_scoped |
  proc_spawn_allowlisted | uia_inspect_tree | uia_invoke_control |
  window_capture_region`. **No arbitrary shell strings** — `powershell -Command`,
  `Invoke-Expression`, `reg add` etc. are not in the schema.
- **Path containment (G-CONT-02):** `relative_path` is canonicalized strictly inside
  `workspace_root_win` (`_canonical_within_root`, Windows mode): `..` escapes, UNC
  shares, and `\\?\` device namespaces fail closed with `403 PATH_OUTSIDE_SANDBOX`.
  At execution time `GetFinalPathNameByHandleW` re-resolves reparse points.
- **Allowlisted exec:** `proc_spawn_allowlisted` takes an `executable_id` allowlist
  key (`^[A-Za-z0-9_.-]+$`), never a raw path or command line, plus structured `argv`.
- **UIA redaction:** `ControlType.Edit` nodes with `IsPassword == true` are masked
  before hashing or returning tree snapshots (matches Node Alpha `PrivacyInputFilter`).
- **Assertions (G-RCPT-02):** every S3 request carries `>= 1` `WinAssertionSpec`
  (`exit_code_equals | file_sha256_equals | uia_element_present |
  window_title_matches`).

## 4. Release gates (test-enforced)

| Gate | Rule | Disposition |
|---|---|---|
| G-CONT-01 | loopback-only binds; privileged ports blocked | `STARTUP_ABORT` / `403` |
| G-CONT-02 | paths resolve strictly inside workspace; no UNC/device/reparse escape | `SANDBOX_VIOLATION` (`403`) |
| G-RCPT-01 | JCS `event_hash` chain + anti-replay nonce | `NONCE_REPLAY` / `JCS_MISMATCH` (`401`) |
| G-RCPT-02 | `collected_count >= 1`, assertions non-empty | `INVALID_VACUOUS` |
| G-RCPT-03 | PASS requires non-empty SHA-256 `source_digests` | `DIGEST_MISMATCH` |
| G-RCPT-04 | `attestation_class = endpoint_observed_heuristic` only | `SYS024_CLAIM_REJECTED` |
| G-GUARD-01 | 3 repeated fingerprints with unchanged state digests → stall abort | `HALTED_STALL_GUARD` |

## 5. Running the contract tests

```bash
cd horus && PYTHONPATH=src python -m pytest tests/test_bridge_contracts.py tests/test_bridge_receipts.py -q
```
