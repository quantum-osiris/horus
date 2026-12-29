# Sprint 08 closure

**29 December 2026 · Partial closure.** Three workstreams ran in parallel. The available source changes and independent verification are published on `feat/sprint-08-qualification` in both repositories. Recovery of the original Sprint 07 material, specification-level comparisons and phone qualification remain open. Neither main branch was advanced by this publication.

| Workstream | Delivered | Still open |
| --- | --- | --- |
| [1. Baseline and Node Alpha](08_baseline_reconciliation.md) | Integrated the keyboard branch with the unified HORUS app. Verified QAL already contained the MCMR audit tree. Built and smoke-tested a separate Sprint 08 CLI source archive on Linux. | Recover `horus/sprint-07-consolidation`, the Sprint 07 report and original sync archive. Confirm the Fold 8 revision, identity and rollback state before promotion. |
| [2. Saved-log review](08_devlog_qualification.md) | Added `horus devlog FILE --json`, read-only routing for recognized transcripts and checks on edits to saved conversations. The incident log yielded no authorized actions or targets. | Compare the independently implemented behavior to the missing HORUS-BIRE-001 v1.1.0 bundle and DL-03, DL-04 and DL-06 requirements. |
| [3. Quantum Agent Lab](08_qal_consolidation.md) | Published the reconstructed QAL-MES-001 v2.2 draft, clarified the compiler boundary, corrected product wording and synchronized the OSIRIS API contract. Checked existing Copilot, local session, proposal and BlueQubit paths. | Compare the original v2.1 instructions, three named ZIP kits and historical snapshot if recovered. No archive-import claim is made. |
| 4. Research and design kits | Deferred to Sprint 09 by operator instruction. | Terminal Recovery, Design System, Edge Gallery retrofit and MidQWest OTOC solvers. |

## Verification decision

[Cross-repository evidence and exact commands](08_cross_repo_verification.md) cover the build, test counts, first-run failures, retries, environment limits and skips.

- HORUS Python — 2,204 of 2,215 distinct Linux cases passed across runs. The four groups had two terminal failures, both resolved in focused retests. Ten SDK cases and one live Ollama case remain skipped. The Windows desktop test was excluded.
- Android — 393 JVM tests passed. Both debug builds and six adapter record checks passed.
- Quantum Agent Lab — All 1,106 Node cases passed with the pinned sibling inputs. Production builds, typecheck and SYS-024 passed. Lint reported 170 warnings and zero errors.
- Browser — 137 of 139 distinct cases passed across two configurations and an isolated timeout rerun. Two live-model session cases remain untested.
- Local integration — QAL and HORUS exchanged a synthetic transcript through the actual session proxy. The source file remained intact. The service rejected a cross-origin write and reuse of a request ID with altered content.

These results support review of the branch changes. They do not certify a physical installation, live provider execution, an operator credential or a hardware result.

## Source and rollback

| Repository | Intake revision | Source under review |
| --- | --- | --- |
| HORUS | [3d967df](https://github.com/quantum-osiris/horus/commit/3d967dfb2cda002e0f0831864c36d39b6621b313) | [212a6d2](https://github.com/quantum-osiris/horus/commit/212a6d2e8ce0e5c3cd2bdae6c86e2f6f0dca92fb) plus [the registry regression check](https://github.com/quantum-osiris/horus/commit/e726a2e03bb06004c13f131a430a29320326a0f3), [terminal test](https://github.com/quantum-osiris/horus/commit/b9b73deb949900afdba3a1850c78493995a8c28f), reports and task list |
| Quantum Agent Lab | [9d2f07d](https://github.com/quantum-osiris/quantum-ide/commit/9d2f07d65c31df9d04e3e862a25657f7c2f028b6) | [2cf4972](https://github.com/quantum-osiris/quantum-ide/commit/2cf4972567c57d5341371b1c4c502688ed657965) |

For a local trial, preserve outstanding edits and return to the intake revision to roll back. This publication installed nothing on Node Alpha and changed no database schema, signing material or production settings.
