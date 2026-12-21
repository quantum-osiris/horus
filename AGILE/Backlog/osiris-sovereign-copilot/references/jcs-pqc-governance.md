# Canonical JSON, receipts and ledgers

- id: `20261207-jcs-pqc-governance`
- updated: 2026-12-07
- volatility: medium
- tags: `governance`, `receipts`, `security`
- related: `20261207-governance-authority`, `20261207-open-defects`, `20261207-ports-and-adb-alpha`
- sources: root AGENTS.md (sections 8-10) and osiris-cli AGENTS.md v6.0.0 (2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.7-v0.8 (P17-P18, B13, B16, C08, E25); planning documents for the PQC envelope (CLAIMED)
- summary: How OSIRIS canonicalizes, hashes and chains evidence (RFC 8785, golden Bell parity, JSONL ledgers), the schema registry with implementation status, and what is and is not true about keys and post-quantum signatures.

## RFC 8785 (JCS)

- Python: `rfc8785.dumps(obj)` (pinned `==0.1.4` in osiris-qec, `>=0.1.4`
  elsewhere). osiris-governance names its RFC 8785 payloads
  `OSIRIS-CANONICAL-JSON-V1`. From AGENTS.md.
- osiris-cli also carries a pure-Python `jcs_canonicalize` fallback for when
  `rfc8785` cannot be imported offline (`bluequbit_adapter.py`,
  `mobile_cli_worker.py`, `vaultmind_gate.py`; B16, v0.8). Any fallback must
  match `rfc8785` byte for byte: test it against the golden vectors below,
  never only against itself.
- The rules: object keys sorted by UTF-16 code units; numbers in ECMA-262
  shortest form, so `1.0` and `1` serialize the same in Python, TypeScript and
  Kotlin; no insignificant whitespace; strict UTF-8; reject duplicate keys,
  NaN and Infinity. Never hash `json.dumps(sort_keys=True)` output.
- Kotlin, Python and TypeScript must agree byte for byte. The SYS-021 golden
  Bell parity check is the reference fixture: seed 42, 1024 shots, counts
  `00: 494`, `11: 530`, `output_sha256` starting `75aaceb7`, `receipt_sha256`
  starting `6b51f3e2`, across the osiris-edge-bridge JVM and Node Beta Python.
  From AGENTS.md.
- `record_hash` and `capsule_sha256` are self-hashes over the canonical JSON
  of every field except the hash itself.

## Ledgers

- Append-only SHA-256 hash-chained JSONL under `$OSIRIS_HOME` (default
  `~/.osiris/`): `living/exchanges.jsonl` (`verify_chain`, O(1)
  `verify_chain_tail`, `osiris_cli/chain_lock.py`), `genome_ledger.jsonl`,
  `tasks/task_runs.jsonl`, `bench/results.ledger.jsonl`,
  `retrieval/ledger.jsonl`. From osiris-cli AGENTS.md section 1.
- Reuse `dnalang/ledger.py`, `osiris_cli/genome_ledger.py` or the governance
  `ReplayAdapter`. Never add a parallel SQLite, `/tmp` or in-memory store.
- On Alpha, the NEXUS IME keeps an RFC 8785 ledger (tail
  `sha256:4cca30ec...afdfb` at v0.8 E25) and the edge bridge its own chain.
- A hash chain proves integrity, not who wrote it, and it does not stop
  whole-chain replacement. Signatures and independently kept checkpoints do.
- Appends must be atomic, serialized and crash-recoverable. Durable sync is
  still open (B13 in [Open defects](open-defects.md)).
- INV-13: pure governance packages do no file, network or subprocess I/O. A
  static AST test enforces it (`osiris-governance/tests/test_replay_governor.py`).
  Put I/O in adapters.

## Schema registry (root AGENTS.md section 10)

| Schema | Purpose | Status |
|---|---|---|
| `osiris.sync.v1` | Node Alpha and Node Beta sync ledger entries | Implemented (osiris-android ledger; validator `alpha_beta_sync.py` in osiris-governance) |
| `osiris.evidence-bundle.v2` | Capsule receipt bundle from the Quantum Agent Lab worker | Implemented in `quantum-ide/worker/` |
| `osiris.execution-capsule.v1` | Execution capsule preimage (RFC 8785, issuer, expiry, scope) | Implemented in `quantum-ide/lib/osiris/capsule.ts` |
| `OSIRIS-CANONICAL-JSON-V1` | Governance name for RFC 8785 payloads | Implemented (osiris-governance) |
| `osiris.proposal.card.v1` | Operator proposal card | Specified |
| `osiris.approval.biometric_grant.v1` | Single-use Fold biometric grant | Specified |
| `osiris.runtime.verified_ack.v1` | Signed runtime ACK | Specified |
| `osiris.optimization.victory_audit.v1` | BGAO victory audit | Specified |

A schema marked Implemented must have a conformance test. A schema marked
Specified must never appear in a receipt, ledger, UI badge or status line as if
it were live. What the Specified approval objects contain:
[Authority, gates and execution classes](governance-authority.md).

`osiris.sync.v1` hardening (v0.7 P17-P18): shared strict validators for
creation and replay fixed four defects. Replay turned `"false"` into True for
`explicit_export_approved`, accepted `seq: true` as 1, did not type-check
`exit_status`, and compared timestamps as text. Still open (B13): persistent
replay protection, a durable queue, signed receipts, nonce- and expiry-bound
authorization, concurrent writers.

## Keys and signatures

- Report key protection exactly as `KeyInfo.getSecurityLevel()` reports it. A
  software-managed key is never `hardware_backed: true`. Symmetric AES keys
  cannot produce attestation chains; only asymmetric keys can.
- The edge bridge signs with a pinned Ed25519 key (`21ca5f99453d4ae2...`,
  v0.8 E25). Uninstalling the app destroys that key.
- Post-quantum status: osiris-cli has `vaultmind_gate.py` and
  `tests/test_vaultmind_pqc_pipeline.py`, and v0.8 C08 calls the BlueQubit Tier
  3 check a "VaultMind/PQC gate". Planning and sales documents describe dual
  ML-DSA-65 and Ed25519 envelopes (CLAIMED). Whether any receipt is actually
  ML-DSA-signed is not established here: read the module and its tests before
  describing a receipt as post-quantum signed, and quote what they show.
- Vault secrets (BYOK and OAuth tokens) are AES-256-GCM encrypted server-side.
  See [Ports, ADB and Node Alpha](ports-and-adb-alpha.md) for on-device keys.
