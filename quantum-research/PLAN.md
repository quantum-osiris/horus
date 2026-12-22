# Quantum Agent Lab | BlueQubit QPU integration plan

**Scope** · A proposed implementation sequence for the original HORUS circuits. This document grants no authority to spend, dispatch, deploy, rotate credentials or publish results.

**Recommended first release** · Add a read-only **HORUS studies** view in the [Workbench](https://www.quantumagentlab.com/workbench). Load the original 22 circuits and reproduce their published CPU and hardware comparison. Keep paid submission disabled until BlueQubit can identify and bind a specific physical backend and supply the telemetry required by Quantum Agent Lab. A valid key alone cannot satisfy that condition.

## Personal key setup today

1. Sign in to [Integrations](https://www.quantumagentlab.com/ide-platform/integrations) in the owning account and select the intended workspace. Check for any pending BlueQubit requests before rotating a key. Rotation cancels pending work tied to the old version or puts already marked work into review.
2. Open **Personal BlueQubit account**. For a first connection select **Connect your own account**, enter a private alias and the key on that HTTPS page, then choose **Save personal key**. For an existing connection choose **Rotate personal key** and **Replace key**.
3. Select **Test connection**. Confirm **Connection verified**, the expected fingerprint and a fresh timestamp. The test performs a limited provider search without submitting a circuit. Verification lasts 24 hours. If the worker is offline or the service is disabled, stop and record the displayed status. Keep the legacy organization key and IBM credential unchanged. Never paste a key into a circuit, ticket or chat.

The signed-in vault was inaccessible during planning. No key was saved, tested or transmitted. Deployment status alone cannot establish whether the private worker, database or account entitlements are ready.

## What the live revision supports

Vercel listed both quantumagentlab.com domains on the READY production deployment of [quantum-osiris/quantum-ide at 331b971](https://github.com/quantum-osiris/quantum-ide/tree/331b971a7ed8321cf66dacf5f98f869a6dcee601). Local checks used that same revision.

| Published studies | Settings | Width | Max unitary gates | Max two-qubit gates |
| --- | ---: | ---: | ---: | ---: |
| [Kicked Ising chain](https://doi.org/10.5281/zenodo.25505106) | 11 | 18 | 541 | 210 |
| [Toric-code interference](https://doi.org/10.5281/zenodo.25505116) | 11 | 19 | 82 | 62 |

- The editor parses all 22 original OpenQASM 3 files. Its versioned DNA parser rejects these 22 noncatalog sources. The personal CPU validator rejects all 22 widths. The browser simulator and hosted CPU worker are capped at 12 qubits. The CPU path requires a zero-dollar quote.
- The hosted worker selects CPU. The older Python bridge accepts only classical devices after its policy checks. The hardware drawer stages requests. None of these paths sends a personal BlueQubit QPU job.
- The prior 22 hardware jobs used one trial and 1,000 shots per circuit. BlueQubit reported the device class as `quantum`. No chip identity or final routing was available. Show these as historical provider-reported observations with their limitations. They cannot earn the site's verified-hardware label.
- The hardware router refuses an opaque backend, fewer than 4,096 shots or fewer than five trials. The TypeScript receipt gate checks backend syntax while the router and Python verifier also exclude aliases. Align all three checks before enabling hardware.

## Implementation sequence

### 1. Import and replay the two published studies

**Scope** · Add a study catalog and read-only comparison view alongside the existing editor. Use the attached `circuit-inventory.csv`, `fixtures/` and the two v2.0 replication ZIPs linked above. Keep the original CPU controls available.

- In `lib/quantum/engine.ts` and a dedicated catalog importer, recognize the pinned source and manifest hashes. For this release, accept only the 22 approved source and OpenQASM pairs. Edited inputs return to draft status. Keep the existing browser and CPU limits.
- Pin `dnalang-core` at `65a5e5a007220a8487790ec35a6f55fa21a47919`. Recompile in an isolated qualification job. Compare ordered instructions, angles, wires and every terminal measurement against Qiskit and the published inputs. Retain distinct digests for DNA, canonical IR, original QASM, IDE re-export and provider submission. All 22 IDE re-exports changed the byte digest despite matching instructions.
- Store complete count maps in private, size-bounded objects. Pass a scoped object reference, length and SHA-256 through the API. The largest CPU histogram contains 20,608 outcomes and occupies 474,149 canonical JSON bytes. The current gateway caps a request at 131,072 bytes. Verify before parsing, reject duplicate keys and preserve every shot.
- Recompute the original comparison with the archived analysis, including 720,896 simulator shots, 22,000 hardware shots, 90 paired differences and 12 contrasts. Display the zero-time bit-order discrepancy and 0/11,000 correct torus data words. Keep bit reversal exploratory and separate.

**Exit test** · Every published ID, source digest, histogram total and comparison agrees. Corrupt inputs fail. Replay requires no private key, no external submission and no simulated replacement for missing hardware observations.

### 2. Establish the provider capability before building paid dispatch

**Scope** · Add a read-only capability check behind the personal account panel. Extend `lib/bluequbit/router.ts` with a server-owned hardware profile. Keep **Test connection** independent of hardware eligibility.

Require provider-confirmed entitlement, support for hosted personal credentials, a named target selectable before submission, target capacity, a shot-specific price, job retrieval and physical routing records. Verify that the account and backend can return physical depth, physical two-qubit count, SWAP count and dynamical-decoupling sequence. A user-entered chip name, input layout or local transpilation cannot supply this evidence.

**Exit test** · An opaque `quantum` response produces `ANOM-UNKNOWN-BACKEND` and zero submissions. If BlueQubit cannot provide target binding and telemetry, ship replay only. Do not silently route to another platform. A different provider or a change to the existing qualification policy requires its own decision.

### 3. Add a separately approved paid workflow

**Scope** · Add a dedicated QPU preview, API, database migration and isolated worker. Leave `/api/bluequbit`, the CPU worker, CPU receipts and organization-key exclusions intact.

- Reuse authenticated workspace and SSO checks from `lib/bluequbit/server.ts`. Resolve the personal key version for the authenticated owner in that workspace. Require a fresh test and a permitted Tier 3 role. Never place the key in the browser after saving, a job payload, a receipt, an analytics event or a log.
- Extend `app/api/osiris/approvals/route.ts` with an explicit study approval. Bind the actor, organization, workspace, credential version, frozen study digest, target, jobs, exact shots and trials, price quote, currency, maximum spend and expiry. Use RFC 8785 and SHA-256, the existing signed approval with one-use ID and a privileged capsule signed by an independently trusted Ed25519 key. The existing default approval lifetime is 300 seconds. Expire at the earlier of token or quote expiry.
- Show each study, total jobs, total shots, price, cap and provider disclosure before **Approve hardware run**. Estimation can transmit programs to the provider. Require explicit consent before that transfer. Use exact currency units and reject absent prices, stale versions, changed inputs or quote increases.
- Reconcile migrations against the deployed database first. `supabase/review/bluequbit_personal.sql` is a review candidate. Its CPU monthly ceilings of 16,384 shots per user and 49,152 per workspace cannot cover this plan. Establish independent paid limits and apply the organization ceiling. Atomically consume approval and reserve shots and money before queueing. Do not increase CPU quotas.
- Give each circuit and trial a unique identity. Recheck eligibility, quote and remaining reservation before each dispatch. Persist intent and a durable submission marker before the provider call. Store the returned provider ID immediately. A lost acknowledgement enters review with the hold intact. Never automatically resubmit a marked job. A rotated key blocks remaining work and cannot switch an existing job to the new account.

**Exit test** · A duplicate approval, two concurrent requests, a stale quote, key rotation, worker timeout or partial outage cannot produce a second paid submission or exceed the authorized reservation. No live spend during automated tests.

### 4. Verify evidence and release in stages

Re-fetch each job by its bound provider ID. Check target, tag, width, shots, cost and the unprocessed Qiskit input, including the SDK's serialized dictionary form. Accept complete integer histograms with high-index bit first and exact totals. Preserve missing fields as unknown. Quarantine mismatches and unresolved billing.

Keep one immutable observation per trial. Sign an aggregate manifest covering raw records, routing sidecars, job IDs, input digests and analysis. Extend both `lib/quantum/evidence-receipt.ts` and `worker/osiris_receipt_verifier.py`. Preserve the claims firewalls and the public proof refusal in `lib/quantum/evidence-taxonomy.ts`. A valid integrity digest or operator signature alone cannot attest to the provider.

Before data collection, specify the independent trial unit, matched simulator controls, randomization, primary contrasts and uncertainty calculation. The existing release gate requires a nondegenerate bootstrap interval and matched-baseline permutation p-value. A deterministic control may have zero variance. Retain the observation and withhold qualification where the gate fails. Never split one histogram into artificial trials or repeat until a result passes.

**Rollout** · Qualify on offline fixtures, then test an isolated staging database and worker with mocked billing and access failures. Enable live quoting for one authorized workspace only after capability checks. Require a new approved campaign before dispatch. To roll back, disable new previews, approvals and dispatch while retaining readback, reservations and manual reconciliation for submitted jobs.

## Scale and spending decision

| Case | Jobs | Hardware shots | Cost status |
| --- | ---: | ---: | --- |
| Historical v2.0, 22 × 1,000 | 22 | 22,000 | $15.84 reported, completed |
| Earlier 22 × 4,096 estimate | 22 | 90,112 | $44.88 historical estimate, no completed shots |
| Proposed qualification, 22 × 5 × 4,096 | 110 | 450,560 | Fresh quote and new approval required |

The proposal assumes one job per circuit per independent trial. At the earlier 22-circuit estimate, five repetitions would total **$224.40** by arithmetic alone. This projection carries no spending authorization and may differ from current pricing. The original circuits stay unchanged. Five trials constitute a new acquisition protocol. Simulator controls, retries and any additional diagnostics require explicit accounting.

See [verification notes](VERIFICATION.md) for commands, checks and limitations.
