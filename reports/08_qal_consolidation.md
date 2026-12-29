# Sprint 08 · Quantum Agent Lab consolidation

**Workstream 3 · Partial closure.** Repository changes and focused checks are complete. Archive comparison remains blocked. The [cross-repository verification report](08_cross_repo_verification.md) records the full build, automated suites and browser results.

## Source and instructions

Work started from [quantum-ide 9d2f07d](https://github.com/quantum-osiris/quantum-ide/commit/9d2f07d65c31df9d04e3e862a25657f7c2f028b6). [PR #113](https://github.com/quantum-osiris/quantum-ide/pull/113) already carried the audit revision `c87d36e` into main. See [baseline reconciliation](08_baseline_reconciliation.md).

The [QAL-MES-001 v2.2 draft](https://github.com/quantum-osiris/quantum-ide/blob/2cf4972567c57d5341371b1c4c502688ed657965/QAL-Project-Instructions.md) reconstructs the standing guidance from the operator's audit and the implementation. Exact parity with the unavailable v2.1 file is unverified. The draft covers pnpm, server-only secrets, operator approval, evidence labels, dry-run defaults, quarantine controls and receipt integrity. It separates policy from completed milestones. The Next.js generated block in `AGENTS.md` is unchanged.

Two audit assumptions required correction.

- The local session proxy is `app/api/horus/sessions/[[...path]]/route.ts`. The Neon proposal bridge is a separate worker with cloud access and execution disabled. Neither the baseline nor the audit revision contains `app/api/horus/runtime` or `tests/horus-runtime-bridge.test.mjs`.
- Studio preserves versioned input. In a local `compileSource` probe, the unversioned Bell example compiled. With either a 0.4 or 0.5 header, the same noncatalog example returned `UnsupportedDialect`. The MCM-001 through MCM-007 golden fixtures reference `dnalang-core@0.4.0` and use OpenQASM 3.0. Their success does not establish arbitrary `lang dna 0.5;` support.

## Contract alignment

The full suite exposed a stale `contracts/osiris-ide-api-v1.json`. [QAL 2cf4972](https://github.com/quantum-osiris/quantum-ide/commit/2cf4972567c57d5341371b1c4c502688ed657965) incorporates the exact v1.9.0 file from `osiris-cli` revision `201619de`. Its SHA-256 is `6172b4abed387784286b33444ac4a83d3fa7dad8d22f2eaed03faf2a6a10257b`. The v1.8.0 snapshot lacked the current run status fields and local resume and approval endpoints. This change updates the declaration only. It grants no execution permission.

## Backlog and archive review

[Commit 173e7f4](https://github.com/quantum-osiris/quantum-ide/commit/173e7f4f6758cf3a56ccdbf82d8da7a1df38b771) added all six files flagged as missing in `TASKS.md`. All six remain present. The local archival snapshot was unavailable for byte comparison. No duplicate merge was needed.

Updated product wording in Copilot, council, CLI, OAuth and MCP responses or prompts. The changes preserve the legacy routes, headers, environment names, authentication realm and receipt identifiers. The README and syntax guide explain the distinction between product names, service contracts and compiler paths. Two regression tests cover the affected names and compiler boundary.

The workspace, available Git history, the audit tree, both other visible upstream branch trees (`4c77437`, `bf5ef22`), GitHub release listings and connected Google Drive filename searches yielded no matching original archives. Existing components were checked independently.

| Missing input | Checked-in implementation reviewed | Coverage |
| --- | --- | --- |
| `HORUS_Copilot_Kit.zip` | Copilot route and Neon session storage | Suggestion grounding, draft approval and session ownership |
| `HORUS_Integration.zip` | Local session proxy, integration tools and Neon proposal bridge | Local and hosted state, tool permissions, bounded proposals |
| `HORUS-0.2.0-and-BlueQubit-studies.zip` | HORUS estimates and BlueQubit circuits, queue and receipts | Offline estimates, API, flow, receipt, UI and Neon tests |

**No archive was imported.** To finish, obtain the three original ZIPs, record their SHA-256 digests, inspect paths and compare their contents in isolation against the qualified branch. Review any unique changes and rerun affected suites before accepting them. No live provider, device or hardware operation was used for these checks.

## Focused verification

Commands ran from `quantum-ide` using Bash and Node.js 24.22.3. The first three commands passed 47, 59 and 5 tests respectively, for **111 passed, zero skipped**. These checks overlap the full suite and must be counted only once. ESLint, the SYS-024 gate and whitespace validation exited successfully.

```bash
node scripts/run-tests.mjs tests/{osiris-tasks-and-branding,neon-proposal-bridge,engine-mcmr-conformance,loopback-policy,pcid-staging,staging-catalog,copilot-suggestion-grounding}.test.mjs
node scripts/run-tests.mjs tests/{horus-local-sessions,horus-approval,horus-estimate,bluequbit-api,bluequbit-circuit,bluequbit-flow,bluequbit-receipt,bluequbit-ui,neon-bluequbit,neon-copilot-sessions}.test.mjs
node scripts/run-tests.mjs tests/horus-tools.test.mjs
pnpm exec eslint app/api/osiris/{copilot,council,cli}/route.ts 'app/api/osiris/oauth/*/start/route.ts' app/api/mcp/route.ts tests/osiris-tasks-and-branding.test.mjs
bash scripts/check_brand_hygiene.sh
git diff --check
```

The [QAL task list](https://github.com/quantum-osiris/quantum-ide/blob/2cf4972567c57d5341371b1c4c502688ed657965/TASKS.md) keeps the unresolved inputs visible. Workstream 4 is deferred to Sprint 09.
