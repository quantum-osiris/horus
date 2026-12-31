# HORUS web IDE | Neon backend and Linux terminal

**Recommendation · 23 December 2026.** Use Neon for hosted product data. Keep Supabase Auth during migration, HORUS SQLite on the workstation and anonymous runs in the browser. Start with a side-effect-free Neon project read behind `FF_NEON_SHADOW`. The current projects route calls the Supabase client directly, so changing the connection string alone cannot move it.

**First patch.** Add a typed project reader with Supabase and Neon adapters, keeping provisioning outside both readers. Compare normalized ID, tenant, revision hash and permissions after the existing authorized read. Report mismatch counts only. When shadow reads fail, serve the existing response. Once Neon owns writes, return an explicit error on persistence failure.

## 1. Inventory

**VERIFIED** means observed in the pinned source, deployment metadata, browser or identified local test. **ASSUMED** means unverified. Sections 3–9 are proposals unless explicitly marked. File references below are relative to the following snapshots.

| Evidence | Finding |
|---|---|
| VERIFIED · [IDE main](https://github.com/quantum-osiris/quantum-ide/tree/6f8c0ba3a7e195c8d9a5ec3649609bdc2c3f1d4e) | `6f8c0ba`. TypeScript 5.9.3, Next.js 16.4.5 App Router, pnpm lock, `next build` and `node scripts/run-tests.mjs`. See `README.md` 108–117, `package.json` 6–24, 54–72, `next.config.mjs` 24–30. |
| VERIFIED · Vercel and [workbench](https://www.quantumagentlab.com/workbench) | Both domain aliases pointed at READY deployment `dpl_D3ehFz96Mg6qMN9CNL7cSm6jvz5K` from `6f8c0ba`. Desktop Chrome showed `adaptive_qec.dna`, 1,024 shots, Web Worker (TypeScript), hardware=false, an ISA dry-run control and a local/cloud Copilot choice. No signed-in write or mobile retest. |
| VERIFIED · [PR 85](https://github.com/quantum-osiris/quantum-ide/pull/85) | Open at `619393d` during inspection. Its enforced production `script-src` omits Wasm compilation permission. Main has a report-only script policy. The PR’s [notebook spec AC-40–42](https://github.com/quantum-osiris/quantum-ide/blob/619393d6bef951241d0e9c93e822714027ac35d3/docs/specs/QAL-IDE-NOTEBOOK-TERMINAL-COPILOT-SPEC.md#L191-L193) disallows a hosted interactive shell. Treat both as integration constraints pending merge. |
| VERIFIED · [HORUS main](https://github.com/quantum-osiris/horus/tree/33ff4f1adef0b3fcbfc45e257088bd687f0dba76) | `33ff4f1`. Python 3.12+, setuptools, `horus.cli:main`, SQLite WAL/FTS5, Ollama provider. `pyproject.toml` 2–32, `docs/ARCHITECTURE.md` 5–40. `src/horus/server.py` 634–644 exposes dual inference, mission promotion, circuit, simulation and terminal APIs. Reuse `engine/loop.py` and `missions/authorization.py` under `src/horus`. |
| ASSUMED · operations | Applied migrations, database host, connection limits, RLS drift, privilege grants, live credentials, compiler installation, VM availability and browser performance need separate evidence. IDE `.env.local.example` documents the OSIRIS session bridge. No matching HORUS root env template was found. No secret values inspected. |

**VERIFIED · two data paths.** In the IDE, [projects GET/POST](https://github.com/quantum-osiris/quantum-ide/blob/6f8c0ba3a7e195c8d9a5ec3649609bdc2c3f1d4e/app/api/osiris/projects/route.ts#L35-L103) and PATCH at line 168 use Supabase SSR, `auth.getUser()` and PostgREST. `lib/osiris/onboarding-server.ts` 15–113 provisions organizations, membership, workspaces, projects and sync blobs. Under `app/api/osiris`, `auth/sso-lookup` 63, `onboarding` 59–102, `capabilities` 45–50, `cli` 156–318 and `copilot` 206–243 also depend on Supabase. `consume_org_quota`, `reserve_cli_run`, `transition_cli_run`, provider references and `hooks/use-osiris-cli-stream.ts` 62–114 need explicit replacements. Fifteen Supabase SQL migrations coexist with [one Neon migration](https://github.com/quantum-osiris/quantum-ide/blob/6f8c0ba3a7e195c8d9a5ec3649609bdc2c3f1d4e/db/migrations/001_neon_research_projects.sql) defining research projects, runs, artifacts and paper drafts. The research adapter (`lib/projects/research-projects.ts` 1492–1496) uses parameterized SQL via `@neondatabase/serverless` 0.10.4. No shared ORM in these paths.

**VERIFIED · worker and UI.** `components/workbench/osiris-ide-workbench.tsx` 435, 488–525 compiles before dispatch and builds v2 evidence on the UI side. `lib/quantum/sim-client.ts` 36–62 constructs a bundled module worker. `sim.worker.ts` calls [sim-protocol.ts](https://github.com/quantum-osiris/quantum-ide/blob/6f8c0ba3a7e195c8d9a5ec3649609bdc2c3f1d4e/lib/quantum/sim-protocol.ts#L22-L48). Requests carry `{id,job}` for `simulate`, `matrix` or `verify_proposal`. Replies carry `{id,ok,result,computeMs}` or `{id,ok:false,error}`. `engine.ts` 195–198, 2663 caps compile at 64 qubits, simulation at 12, exact sampling at 50,000 shots and noisy or mid-circuit trajectories at 4,096. `evidence-receipt.ts` 289, 352–400 invokes `lib/osiris/jcs.ts` and records the PRNG. The Copilot route already exposes compile, simulate, inspect, optimize, QEC and equivalence tools at 552–643.

## 2. Diagnosis

All source observations below are **VERIFIED** at the reviewed revisions. Severity estimates reflect potential impact. None establishes a production incident.

| ID | Issue and evidence | Severity | Fix |
|---|---|---|---|
| D1 | `lib/projects/research-projects-handler.ts` 26, 349–371 declares an endpoint. Neither IDE tree contains `app/api/osiris/research-projects/route.ts`. Store selection at `research-projects.ts` 2016–2084 permits generic `DATABASE_URL` or memory. | High | Mount an authenticated adapter. Require an explicit pool URL when enabled. Refuse a persistent save if unavailable. |
| D2 | Project GET can provision data. Neon research migration lacks RLS and composite tenant references. Run, artifact and project updates have separate awaits at `research-projects.ts` 1732–1810. | High | Extract a pure read. Use isolated roles, scoped keys and one transaction including the event outbox. |
| D3 | `supabase/migrations/20261130000002_dual_substrate_nodes_and_capsules.sql` 111–146 restricts authenticated edits but grants service-role access and cascades user/org deletion. `execution-receipts/route.ts` 113 checks integrity. | High | Preserve original evidence, restrict deletion, separate recording grants and anchor heads externally. |
| D4 | `sim-client.ts` 125–179 and `engine.ts` 2287 count string units. Synthetic tests admitted 66,401 UTF-8 bytes, rejected two jobs on one abort and ignored fallback=false on missing worker and error response. | High | Check encoded bytes before parsing, isolate cancellations and unify fallback policy. |
| D5 | `evidence-receipt.ts` 377, 966 writes 2Q depolarization as `dephasing` and reverses the mapping on replay. | High | Label legacy semantics explicitly. Introduce distinct v3 fields, preserve v2 bytes and fixtures. |
| D6 | `worker/osiris_capsule_handler.py` 151, 226 implements signing directly. `lib/dna-lang/index.ts` 23 and `components/11dcrsm-provider.tsx` 23 reference the proposed deletion target. | Medium | Isolate vetted signing outside the guest. Trace consumers and test compatibility before retiring experimental exports. |

**VERIFIED · local control.** [dna::}{::lang core](https://github.com/quantum-osiris/dnalang-core/tree/65a5e5a007220a8487790ec35a6f55fa21a47919) accepted a synthetic four-wire v0.5 source with zero diagnostics. The IDE declined the uncatalogued native source and accepted the emitted OpenQASM 3. Four π/4 phases give π relative phase before uncomputation. The expected `c3…c0 = 0001` occurred 1,024/1,024 times ideally and 911/1,024 with 2Q depolarization 0.02, seed 33. Counts and output hash repeated. The unsigned receipt digest verified. Thirteen qubits compiled and simulation declined. No QPU run. Python `rfc8785==0.1.4` and the IDE matched on 100 canonical byte strings and hashes. Both strict pipelines rejected 12 malformed cases. Use decimal strings for oversized integer IDs to avoid JavaScript precision loss.

## 3. Neon design

**One writer per entity.** Keep `/api/osiris/projects` as the editable workspace contract. Validate manifests and reject any cross-tenant workspace mapping. Preserve legacy research records with a scoped crosswalk `(org, origin, old_id) → project_id` and separate artifact/draft links. Never merge by title. Attach immutable revisions to each run. Replace Realtime with an authenticated, resumable event stream from a transactional outbox. Port quota reservations and idempotent debits before moving any billable operations.

| Caller | Connection | Control |
|---|---|---|
| Next.js server | `NEON_DATABASE_URL` on `-pooler`, verified TLS | Use the driver’s WebSocket Pool/Client for conditional work. One checked-out connection per transaction, release in finally. Set pool limits from measured concurrency. |
| Short serverless reads | Neon HTTP with parameterized queries | Use one driver transaction batch for context and read. Never send identity and query as separate HTTP calls. Test pinned 0.10.4 before an independent driver upgrade. |
| Migration, restore, dump, dedicated listeners | `NEON_DIRECT_URL`, direct and restricted | Separate credentials. No runtime DDL. Transaction pooling does not preserve session SET, session locks, LISTEN, persistent temp state or SQL PREPARE. Use local settings, transaction locks and bound parameters. |
| Browser, simulation worker, Linux guest, model | No DB connection | Same-origin authenticated APIs with scoped operations only. No DSNs, API keys, signing secrets or provider tokens. |

[Pooling](https://neon.com/docs/connect/connection-pooling) · [Serverless driver](https://neon.com/docs/serverless/serverless-driver) · [Postgres RLS](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)

**Identity.** Retain [Supabase Auth](https://supabase.com/docs/guides/auth/jwts) at first. Validate signature, issuer, audience, expiry, subject and session revocation. Resolve `(iss,sub)` to a stable UUID through a narrowly scoped identity service. Verify requested org against active membership on every transaction. Ignore client-supplied roles. [Neon Auth](https://neon.com/docs/auth/overview) is a later identity migration requiring account linking and session renewal. The [Data API](https://neon.com/docs/data-api/access-control) offers JWT validation and `auth.user_id()` for direct REST. Leave it disabled for the ledger. Plain SQL needs its own identity bridge. Never assume Supabase `auth.uid()` exists in Neon.

```sql
BEGIN ISOLATION LEVEL READ COMMITTED;
-- Run as the non-owner API login. Bind both UUIDs on the server.
SELECT set_config('qal.actor', $1, true), set_config('qal.org', $2, true);
SELECT project_id, name FROM qal.projects WHERE org_id = qal.tenant();
COMMIT;
```

**DDL.** The file `neon_reference.sql` in `HORUS_Neon_Checks.zip` targets a fresh PostgreSQL 15+ database. It creates principals, organizations, memberships, projects, sessions, circuit_versions, runs, run_results, copilot_proposals and audit_receipts. Explicit grants and forced RLS distinguish reader, editor, private sessions, API submissions and trusted recording under the requesting principal. Bind separate non-owner logins to `qc_api` and `qc_recorder`. Neither can bypass RLS. An arbitrary SQL interface would let callers change context. Expose only typed, parameterized operations.

**Receipt protocol.** Verify the original v2 preimage with strict JCS and check its signature status, producer and evidence independently. Preserve exact originals in restricted immutable storage. Bind the source receipt and result hashes into a new fixed-schema envelope. Lock by org/project with `pg_advisory_xact_lock`, read the head, construct the next envelope and insert result, receipt and outbox atomically. The trigger rechecks predecessor, sequence and canonical UTF-8 bytes. A CHECK recomputes SHA-256. Reject gaps and stale parents with 23514. Roll back and reread on contention. Reject a reused key with different request bytes. Mutation grants are revoked (42501), and triggers reject UPDATE, DELETE and TRUNCATE (55000).

The SQL serializer covers only the constrained envelope. General [RFC 8785](https://www.rfc-editor.org/rfc/rfc8785) validation stays in trusted code. Digests alone cannot attest hardware. Owners can disable triggers and superusers can bypass controls. Keep ownership offline, export signed chain heads daily to independent write-once storage and verify them on restore. Store only redacted metadata, scoped source revisions and evidence references. Exclude secrets, raw prompts with sensitive data, terminal transcripts by default and private material in preview datasets.

**Branches.** Use [schema-only branches](https://neon.com/docs/guides/branching-schema-only) from a sanitized baseline with synthetic identities. `pr/<id>-<sha>` expires after 72 h or closure, `exp/<slug>-<sha>` after 24 h. Set [expiration](https://neon.com/docs/guides/branch-expiration) and sweep stale endpoints daily. Isolate one Vercel preview per branch and restrict its credentials. Promote reviewed migration files and checksums through CI. Never promote preview data.

## 4. Migration and rollback

1. **Inventory.** Read applied versions, functions, grants, triggers, extensions, Auth IDs, quotas, realtime consumers, storage links and deletion policies. Classify sensitive columns. Establish a consistent snapshot plus a commit-ordered change journal before backfill.
2. **Rehearse.** Use `pg_dump -Fc --no-owner --no-acl` via a direct connection on an explicitly sanitized, allowlisted source. Install reviewed target DDL on a restricted staging branch. Use `pg_restore --data-only --no-owner --no-acl --exit-on-error` into matching staging tables. Transform using the ID crosswalk. Do not restore provider-owned schemas, credentials or Supabase-only policies. Move necessary production records only through a separately authorized protected migration path.
3. **Verify.** Reconcile per-tenant counts, sorted per-row digests, foreign keys, memberships, artifact pointers, quotas and every original receipt byte. Quarantine unmapped rows. Shadow pure reads for 24 hours and at least 1,000 comparisons. Require zero unexplained mismatches. Keep the previous system authoritative throughout.
4. **Switch.** Drain writes, replay deltas, verify the final watermark and switch a canary tenant atomically. Journal new changes for reverse replay. Stop on any authorization leak, receipt mismatch, duplicate debit or sustained error budget breach.
5. **Roll back.** Fence new writes, replay the reverse journal idempotently, reconcile hashes and quotas, restore the old reader and writer together, then reopen. If replay fails, keep writes paused. A flag flip alone could lose data.

**VERIFIED locally.** PostgreSQL 16.2 loaded the DDL with ten forced-RLS tables. In-memory PGlite passed 34 checks including wrong tenant, revoked access, private sessions, recorder separation, byte limits, stale chains and mutation. **NOT RUN** on Neon. Require simultaneous independent appenders, one genesis, no forks, retry convergence, alternating tenants on pooled connections, pool/direct parity, expired tokens, interrupted imports, reverse replay and load at twice expected peak within the connection budget.

## 5. Gaps and priorities

Each ID maps to a proposed server-enforced `FF_<ID>`, default OFF. S = localized change, M = one subsystem, L = cross-service. Existing tests remain required.

| ID | Feature and rationale | Effort | Risk | Dependency | Acceptance test |
|---|---|---|---|---|---|
| NEON_SHADOW | Compare current project reads without provisioning | M | High | ID map, RLS | 1,000 reads, no writes, no unexplained diff |
| NEON_WRITE | Atomic save, quota, receipts and outbox | L | High | Shadow parity | Fault after artifact insert rolls back all changes. Replay bills once |
| WORKER_V2 | Per-job isolation, byte and memory limits, streaming | M | High | Golden jobs | Abort A while B completes. No fallback when prohibited |
| EVIDENCE_V3 | Accurate noise fields and in-worker JCS | M | High | Worker v2 | Legacy digests unchanged, 100 valid and 12 invalid vectors pass |
| WORKBENCH_A11Y | Repair contrast, status and compact controls | S | Low | Rebase PR 85 | 360/600/821 px, keyboard-only, no clipping or unlabeled buttons |
| LINUX_PTY | Isolated interactive tools beyond presets | L | High | Revised AC-40–42, broker | TTY, resize, Ctrl-C, isolation, native round-trip and teardown pass |
| HORUS_REVIEW | Connect plans and accepted edits to evidence | M | High | Revision store, tools | Expired, wrong-tenant and stale grants never execute |

**Worker contract.** Negotiate `v2` with legacy fallback at the protocol boundary. Send job ID, revision hash, dialect, normalized options, uint32 seed, PRNG/compiler/engine versions, deadline and memory ceiling. Emit sequenced progress at ≤10 Hz, then one result, canceled or error event. Drop stale revisions. Never reseed between chunks. Keep timestamps and timing outside the stable output digest. Return canonical unsigned browser evidence with `hardware=false`. Preflight UTF-8 bytes, gates, shots and estimated live buffers including `16 × 2^n` bytes per complex128 state. Keep the current 12-qubit cap. Offer compile-only diagnostics above it. Give each busy worker one job. Terminate only that worker on timeout. Benchmark cold/warm p50/p95, UI long tasks and peak memory before enabling Wasm. Keep global CSP and OAuth behavior intact. Test isolated worker CSP separately if Wasm is introduced.

## 6. Real Linux terminal

**VERIFIED.** `app/ide-platform/terminal/page.tsx` 205–224 handles local commands and governed verbs. `app/api/osiris/workbench/terminal/route.ts` 5 lists eight commands. `lib/osiris/workbench.ts` 157 denies local access on Vercel. `lib/horus/sessions.ts` 14–48 targets local HORUS on 8775. The separate Python capsule bridge uses 8788. HORUS `workbench_api.py` 1774–1826 runs bounded diagnostics and presets. None supplies a hosted Linux PTY.

**Recommendation.** Hybrid. Keep instant browser simulation and opt-in workstation access. Start one dedicated Linux guest only when the user opens Linux. Preserve the existing hosted denial. Document a separately authorized terminal origin and update the PR’s acceptance criteria before enabling it.

Cold budgets are proposed p95 targets for time to the first usable prompt. No launch times were measured. Browser costs exclude downloads and licensing. Measure 30 cold and 30 warm launches per target device and region.

| Architecture | Execution, packages, network and persistence | Cold budget | Marginal cost and exposure |
|---|---|---|---|
| [WebContainers](https://webcontainers.io/enterprise) | Browser Node APIs, npm and virtual FS. Browser networking, export for persistence. No general Linux kernel | ≤3 s | $0 hosted CPU, commercial terms. Dependency and origin risks |
| [CheerpX / WebVM](https://cheerpx.io/licensing) | Translated x86 Linux userspace, emulated syscalls, compatible packages, browser disk, optional network relay | ≤12 s | $0 hosted CPU, vendor terms. Relay exposure and compatibility limits |
| [v86](https://github.com/copy/v86) | Emulated x86 machine, Linux guest kernel, guest packages, persisted disk overlay, optional relay | ≤25 s | $0 hosted CPU. BSD-2-Clause emulator, guest/BIOS licenses separate. Boot weight, mobile memory, Wasm CSP |
| [gVisor](https://gvisor.dev/docs/) or [Firecracker](https://firecracker-microvm.github.io/) | User-space syscall implementation versus guest Linux kernel with KVM. Pinned image, private scratch, network denied | ≤5 s prebuilt | Self-host cost = allocated host rate × hours / concurrent occupancy, plus overhead. At $0.40/h and four sessions, 5 min ≈ $0.0083 each. Sandbox escape and abuse risk |
| **Hybrid with [Vercel Sandbox](https://vercel.com/docs/sandbox)** | Browser by default, Firecracker on demand. Prebuilt toolchain, guest-local files and explicit sync | ≤5 s guest | $0 guest cost for browser-only. Example guest ≈ $0.00567 for 5 min. Requires tenant-bound broker |

[Illustrative iad1 rates](https://vercel.com/docs/sandbox/pricing) give `$0.128 × 60/3600 + $0.0212 × 2 × 5/60` for 60 active CPU seconds and 2 GB provisioned for five minutes. Excludes transfer, drive, gateway and plan charges. No VM was provisioned.

**Data path.** Lazy-load [xterm.js](https://xtermjs.org/docs/guides/security/). An authenticated WSS broker checks Origin and session ownership, then opens [a PTY](https://vercel.com/docs/sandbox/sdk/python) with `open_interactive`. Relay bounded bytes and resize frames. Recheck membership on reconnect. A browser OPFS revision manifest and guest `/workspace` share content by hash. The broker copies selected files into scratch and returns a reviewable diff against the base revision. Reject conflicts, symlinks and path escapes. Persist only accepted changes. Run the pinned `dnalang` QASM operation identified in `workbench_api.py` 1375–1399, validate emitted QASM and send the exact bytes to `runSimJob`. Include a pinned Node CLI for the same simulator inside the guest. Independently replay returned results before recording. Missing toolchains yield an unavailable state.

| Threat | Enforcement and test |
|---|---|
| Arbitrary code, escape, cross-tenant reuse | Fresh non-root guest per session. No host mounts, container socket, production data or reused writable snapshots. Tenant B must never see A’s sentinel file |
| Credential theft or exfiltration | Controller holds all authority. [Deny outbound traffic including DNS](https://vercel.com/docs/sandbox/concepts/firewall), metadata and private networks. Test a synthetic secret never reaches guest, logs or model |
| Resource abuse | Target 1 vCPU, 2 GB, 128 processes, 1 GiB scratch, 5 min idle and 15 min hard stop. Verify actual limit enforcement before access. Cap concurrent sessions and spending |
| Package poisoning | No installs on shared workers. Only reviewed, hash-pinned offline packages in disposable guests after approval. Broker fetches approved artifacts outside guest |
| Session hijack, hostile output, logging | Single-use session binding, no credentials in URLs, bounded reconnect, output backpressure, disable clipboard escapes and unsafe links. Log only actor ID, revision, action digest, exit, timing and bytes. Explicit consent and TTL for transcripts |

**Licensing.** xterm.js, Next.js and Neon JS driver are MIT. [Vercel Python SDK](https://github.com/vercel/vercel-py/blob/main/LICENSE) is MIT, the hosted service commercial. HORUS, Firecracker, gVisor, PGlite and [Python rfc8785](https://github.com/trailofbits/rfc8785.py) use Apache-2.0. PostgreSQL uses the PostgreSQL License. Linux kernel is GPL-2.0-only. Review compiler, image, firmware, model-weight and project redistribution rights before bundling private assets.

## 7. HORUS quantum copilot

On wide screens, keep the project navigator and editor beside two independent model panes with a docked Terminal, Plan and Evidence panel. On narrow screens use tabs retaining the revision, draft and job ID. Bind both panes to the same selected evidence snapshot. Use local Ollama via the paired HORUS runtime when available. A second model sees only explicitly shared context. Keep chat history opt-in, private and separate from the project’s durable decisions.

| Entry point | Behavior |
|---|---|
| Chat or command palette | Explain selection, propose a plan, compare two proposals or open a saved decision |
| Inline suggestion or code action | Present a diff, diagnostics, affected wires, assumptions and expected cost. Check base hash before applying |
| Agent plan | Show each step, tool, inputs, requested access, owner, status and result link. Only approved work becomes a HORUS mission |
| Terminal | Typed read-only tools by default. Never type model output into the user’s PTY. Bind approvals for writes, installs or network to exact arguments, target, revision, budget, expiry and one use |

**Suggestion record** carries model ID, immutable version or digest, sanitized prompt hash, source references and hashes, project revision, proposed action digest and status. **Verified result** requires deterministic validation and links the verifier version and receipt. The compiler, simulator, scoring code and release policy supply the decision. Model agreement never changes an evidence tier.

**Flow A.** “Explain the phase reversal and try 2% two-qubit noise.” Review the suggested parameters. Run the deterministic simulator. Show `Simulator · TypeScript · hardware=false · 1,024 shots · seed 33 · 2Q depolarizing 0.02 · calibration absent · layout absent · 0001 911/1,024`. Display the source and receipt digest links. Keep the ideal run separate.

**Flow B.** A second pane edits the source before an install or dispatch is approved. Invalidate the previous grant, show the revision diff and request a fresh decision. No guest action or workforce dispatch occurs. On approval, dispatch only the agreed task, scoped inputs, acceptance criteria and budget. Return evidence to that revision.

Every card, including exports and comparisons, repeats **Simulator**, **Dry run** or **Live QPU**, backend, shots, seed, noise, calibration and layout availability. Mark inapplicable fields explicitly. A dry run has no observed counts. Require independently checked provider evidence for live labels.

### Optional state palette

The supplied audit reported 3.71, 4.07 and 4.18 to 1. **ASSUMED** still present on main until remeasured. Retest those selectors first. **VERIFIED locally** with `contrast.py` using [WCAG 2.2](https://www.w3.org/TR/WCAG22/) sRGB luminance, opaque colors and no overlays.

| Token | Hex | Canvas #090D16 | Surface #111827 |
|---|---|---:|---:|
| Text | #F1F5F9 | 17.74 | 16.19 |
| Secondary | #A1B1C6 | 8.90 | 8.13 |
| Simulator | #67E8F9 | 13.40 | 12.24 |
| Dry run | #FCD34D | 13.48 | 12.30 |
| Live QPU | #C4B5FD | 10.52 | 9.61 |
| Error | #FDA4AF | 10.28 | 9.38 |
| Focus | #93C5FD | 10.78 | 9.84 |

Use text plus icons for states, no decorative glow, a 2 px solid focus ring, no text shadow, and no transitions under reduced motion. **VERIFIED** `components/workbench/dna-code-editor.tsx` 298–306 already labels its textarea and turns spellcheck off. Add autocapitalization control, icon names, polite completion announcements, two-column Noise/Shots, scrollable Genes, unbroken SHA and safe-area padding. Derive depth and ΔU from the selected pass and revision.

## 8. Release gates

1. **Storage.** Ship pure reads first. Gate writes on tenant isolation, shadow parity, contention tests, migration rehearsal and demonstrated rollback with zero missing receipts.
2. **Deterministic workbench.** Require all existing tests, 100+12 JCS controls, 20 identical pinned replays, isolated cancellation, no stale output and zero serious accessibility issues on the three target widths.
3. **Interactive workspace.** Require an approved terminal architecture amendment, 30 cold and warm samples, p95 within budget, demonstrated tenant isolation, no unauthorized execution in a denial suite and no surviving guests after deadline. Roll out by tenant behind independent switches.

## 9. Owner decisions

- Which existing research IDs correspond to editable projects, and which are independent records?
- Which processor, region, retention period and external anchoring destination are approved for private source and audit metadata?
- What are the production concurrency target, per-tenant sandbox budget and maximum acceptable cutover pause?
- Does the hosted-shell restriction permit a dedicated sandbox origin? Until resolved, keep hosted PTYs off and retain the paired local route.
