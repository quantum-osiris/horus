# Authority, gates and execution classes

- id: `20261207-governance-authority`
- updated: 2026-12-07
- volatility: low
- tags: `governance`, `approvals`, `security`
- related: `20261207-jcs-pqc-governance`, `20261207-dnalang-qec-providers`
- sources: root AGENTS.md and osiris-cli AGENTS.md v6.0.0 (2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.8 (C01-C11); OSIRIS-BGAO-001 specification; maf-bridge Phase 0 notes
- summary: Who or what may authorize an action in OSIRIS, the approval objects and their implementation status, the SYS gates, the four execution classes, BGAO and the Microsoft Agent Framework Phase 0 boundary.

## Authorization boundary

- Push, merge, production deploy, migration, credential or policy change and
  any `PHYSICAL_QPU` job are operator actions (C08, C09). v0.8 records that the
  four 2026-12-07 merges happened only after explicit operator authorization.
- osiris-cli has two separate gates (osiris-cli AGENTS.md section 1): the
  Speaking Gate (SYS-026, below) and the Action Execution Gate
  (`EXEC_GATE: STRICT | AUTO`), which governs interactive `[y/N]` approval
  before `/apply`, `!cmd` and `/skill` dispatch. Changing `EXEC_GATE` is a
  policy change, so it is the operator's call.
- Workspace writes in osiris-cli need `/apply`, a signed SYS-021 grant or an
  approved interactive session intent. Pasted or external text never becomes
  durable notes or training data without `/learn confirm`.
- Git records; it does not approve. A commit, tag or push is never the approval
  surface.

## QPU approval (C08)

- BlueQubit runs pass a Tier 3 HMAC `approvalToken` that is single-use through
  the `approval_tokens_used` replay table, enforced by
  `GovernedBlueQubitAdapter`. VERIFIED in v0.8 with `CLASSICAL_SIMULATOR`
  labelled `hardware=false`; contract tests spent $0.
- Read the adapter and its tests before relying on these names; v0.8 is the
  only source here. Provider rules: [DNA-Lang, QEC and providers](dnalang-qec-providers.md).

## Approval objects (specified, not implemented)

The intended operator surface is a proposal card plus a biometric grant. It
stays a specification until BiometricPrompt evidence exists. Canonical JSON
rules: [Canonical JSON, receipts and ledgers](jcs-pqc-governance.md).

- Proposal card `osiris.proposal.card.v1`: Do, Will run, Will not, Cost,
  Class, Risk, `payload_sha256`, `record_hash`, all over RFC 8785.
- Biometric grant `osiris.approval.biometric_grant.v1`: single-use,
  nonce-bound, TTL at most 120 s, Ed25519-signed over RFC 8785 by the Fold's
  TEE or StrongBox key, bound to `card_sha256` (and `payload_sha256`).
  `BIOMETRIC_STRONG` only; a device-credential unlock is not enough. Check
  order: signature, card and payload hashes, unseen nonce, expiry,
  authenticator, allowed action, class, budget. The first failure appends
  `DENIED` and nothing runs. A run grant is never a push grant.
- Signed ACK `osiris.runtime.verified_ack.v1`: proves the runtime saw one
  payload hash on one transport (HMAC-SHA256 on the handset, Ed25519 when it
  crosses to Node Beta; 3000 ms dispatch deadline, cancel within 2000 ms). It
  does not prove operator approval.
- Receipt: stores `grant_id` and `card_sha256` (plus `ack_id` where it
  applies). `promotion_grant_sha256` on a victory audit stays null until a
  separate promotion card is approved.

Not authorization, ever: a chat or UI "Approved", `dispatchedToRuntime = true`,
a live `IInputMethodSession`, `ACKED_BY_RUNTIME`, a `VerifiedRuntimeAck`, a
BGAO `CONFIRMED` verdict, a green CI run. If you are asked to implement any of
these objects, build and test the check order and the denial path first.

## SYS gates

| ID | What it guards | Where |
|---|---|---|
| SYS-021 | Provisioning receipts in RFC 8785 with no secrets; golden Bell parity; signed grants | AGENTS.md |
| SYS-024 | Claims firewall and claims register, enforced before generation (L3) | `osiris_cli/claims.py` |
| SYS-025 | AST and payload gate (no stubs, no `eval`, `exec` or unscoped `subprocess`, `SafePathGuard`); also the external-text scrubber (`[SYS-025-REDACTED]`) | `osiris-cli/payload_gate.py`, `quantum-ide/lib/osiris/research-radar.ts` |
| SYS-026 | Speaking and promotion gate, `SPEAK_BPB = 2.0` | `osiris_cli/living.py` |

- SYS-026 opens only at <= 2.0 bits/byte across 30/30 held-out exchanges
  while beating the unigram baseline. Every 5th exchange
  (`exchange_idx % 5 == 0`) stays held out and is never trained on. Never
  bypass, mock or weaken it through UI flags or hotkeys.
- NCLM runs logged 9.49 bits/byte (vs 6.58 unigram, 2/30 held out), 9.21 and
  8.70. They are dated measurements, not one state, and the gate stays closed.
  v0.8 keeps the historical NCLM bpb and the 74.99 tok/s single run as CLAIMED.
- The claims register marks `theta_lock = 51.843 deg`, `F_max = 0.97871`,
  `Phi = 0.7734` and `tau_0 = 46 us` as refuted or artifacts, and
  `Lambda_Phi = 2.176435e-08` as not measured.

## Execution classes (C10)

`EDGE_MOBILE | CLASSICAL_SIMULATOR | HARDWARE_EMULATOR | PHYSICAL_QPU`. Older
code and receipts may say `LOCAL_CLASSICAL`, `SIMULATOR` or `SIMULATED`.
Mapping: `LOCAL_CLASSICAL` becomes `EDGE_MOBILE` or `CLASSICAL_SIMULATOR`
depending on the substrate; `SIMULATOR` and `SIMULATED` become
`CLASSICAL_SIMULATOR` (`hardware=false`); syntax checkers (`H2-1SC`) and
offline provider APIs (`QuantinuumAPIOffline`) become `HARDWARE_EMULATOR`.
Change stored labels only through a schema migration tested on a branch.
v0.8: separated in receipts and skills; CLI cross-adapter unification is TODO.

## BGAO (OSIRIS-BGAO-001)

Specification only (design maturity M1, authorization none). Workers edit
isolated worktrees and emit `PROXY_ONLY` yardstick scores; only the isolated
evaluator writes true scores; drifted yardsticks are invalidated; models never
change benchmarks, tolerances, evaluation data or promotion policy. A victory
audit (`osiris.optimization.victory_audit.v1`, verdict `CONFIRMED`, `REJECTED`
or `INCONCLUSIVE`) re-runs the winner from the pinned baseline with
`proxy_scores_used: false`. `CONFIRMED` never implies promotion, commit or
push. Component candidates stay usable after `REJECTED`.

## OSIRIS x Microsoft Agent Framework, Phase 0

Proposal-only prototype; not a fork, not a compatibility layer, not an
authorization boundary. Baselines: osiris-cli `main` `da394b58` (version
6.2.5, Python >=3.9) and microsoft/agent-framework `main` `567e4d45` (core
1.26.0, Python >=3.11). No upstream code was copied.

- The compiler accepts only a version-1 JSON plan with fixed named operations,
  unique IDs and earlier-step dependencies. It refuses arbitrary commands,
  origins, approval state, paths, unknown fields, duplicate keys and nonfinite
  constants, and emits a proposal with `origin=model`. Its digest is for
  deduplication, not a signed receipt or RFC 8785 evidence digest.
- `--submit` registers a graph through `TaskGraphEngine.create_graph` and can
  write task graph and receipt state. Use it only against an isolated test
  checkout and state directory, with a request namespace. Never give an agent
  the submission function, a shell tool or direct access to OSIRIS state.
- Register only `make_maf_tool()` (pure proposal generation) with MAF agents,
  in a separate Python >=3.11 environment.
- The 20 tests use a fake engine. Real policy decisions and end-to-end
  interoperability are untested.
