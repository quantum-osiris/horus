# HORUS Agile project management plan for dna::}{::lang agents

**Working edition 1.0 · 20 December 2026 · Agile Defense Systems LLC**  
**Product owner** Devin Davis · **Canonical product** [quantum-osiris/horus](https://github.com/quantum-osiris/horus) · **Delivery target** A locally verified candidate

## The operating decision

**Keep one usable HORUS product throughout development.** A user should be able to start a small repair in the terminal, change devices, lose a connection, restart the service and recover the same work with an independently checked result. The research equivalent is to reopen an experiment and explain its source, execution class, denominators, amendments and limits without asking a model to reconstruct them.

Every increment must improve one of those user journeys or remove a demonstrated obstacle. Preserve useful OSIRIS components behind explicit interfaces. Retire a path only after its replacement works on the intended substrate, rollback has been rehearsed, and unique data has been accounted for.

**The first assignment is HA-01.** Under the inspected HORUS revision, changing a verified requirement’s text or mandatory flag while retaining its key left its old receipt attached. A green result could therefore refer to a different requirement. Reproduce the failure in memory, preserve the old record and reject a changed binding or open a new pending revision. Keep identical replay idempotent. Then address duplicate admission in HA-02.

### Start in one minute

The companion archive is a Python zip application. Run it from the existing HORUS root with Python 3.12 or later. Point `KIT` to the downloaded file. The first invocation previews the local changes. The second adds missing files only. Both refuse conflicting files, symlinks or a different repository.

```bash
cd /home/osiris/src/quantum-osiris/horus
KIT="/mnt/c/Users/osiri/Downloads/HORUS_AGILE.zip"
python3 -I "$KIT" --repo .
python3 -I "$KIT" --repo . --install
```

Then run the project checks from that checkout.

```bash
python3 -I AGILE/plan.py check
python3 -I -B AGILE/tests/test_plan.py
python3 -I AGILE/plan.py brief HA-01
python3 -I -B AGILE/witness.py
```

The last command intentionally exposes open product defects. Its failure is separate from the health of the planning kit. It uses synthetic rows and the local HORUS functions in memory. Do not weaken these assertions to make the baseline green. The first three commands require no model, key, network or third-party package.

## 1. What must change after OSIRIS

The following risks come from the handoff history, the engineering baseline and targeted source checks. They motivate explicit engineering controls. The records do not establish one exclusive cause for retiring OSIRIS.

| Recurring failure | Everyday rule | Observable proof | First owner |
|---|---|---|---|
| Several folders, launchers and diverging copies | Identify the executing checkout and import path before editing. Reuse the current runtime. | CLI outside the repo, service and tests resolve the intended source revision. | Integration engineer |
| Work vanishes between assistants | Carry one accepted decision, test baseline and next action through the journal. | Another session resumes without a pasted transcript or repeated write. | Reliability engineer |
| Repeated gates halt routine work | Automatic reversible work within accepted scope. Ask once for a concrete uncovered consequence. | Repeated approvals for the unchanged action equal zero. | Runtime engineer |
| Several agents change the same resource | One writer per project during initial rollout. Serialize overlapping targets and fence stale owners. | Simultaneous claims, cancellations and late results cannot produce a second effect. | Scheduler engineer |
| A model declares victory too soon | Independent acceptance checks the actual candidate against each frozen requirement. | A wrong patch, no-op, collection error or stale receipt stays open. | EQD |
| Adding another abstraction leaves the product unusable | Ship the smallest end-to-end behavior before another subsystem. | A real invocation, negative case and rollback appear in the sprint review. | Product lead |
| Old patches, attachments and branches become the backlog | Compare each artifact with current code and assign one disposition. | A patch already present cannot be scheduled as fresh work by filename. | Intake steward |
| Simulated, archival and provider results blur together | Keep execution provenance and claim validity separate. | An invalid histogram, changed population or absent provider receipt cannot support a stronger label. | Research reviewer |
| Memory repeats a bad method | Retain only independently tested corrections with counterexamples and scope. | A fresh task tests transfer. Changed model, engine or duty triggers reassessment. | THOTH |
| Test totals hide regressions in daily use | Keep one operator journey in the release suite. Count every failed attempt and intervention. | A working terminal, resume, diff and evidence handoff are demonstrated on the named devices. | Release engineer |

## 2. Authority and documentation

| Question | Single authoritative source | Agent action |
|---|---|---|
| What product are we building? | The accepted objective and current product decisions. `CLAUDE.md` holds the master design. | Record one decision when an interface or product boundary changes. Link superseded decisions. |
| Where and how do I work? | Root `AGENTS.md` and actual repository configuration | Inspect the running entry point and local edits. The companion guide adds workflow only. |
| What should be considered next? | `AGILE/Backlog/roadmap.json` contains proposed stories and dependencies. | Use `plan.py brief HA-01`. Its role and file list are scoping hints. It grants no authority. |
| What is actually happening? | HORUS project, task, session, mission, assignment and effect records | Resolve an existing ID before creating work. Use `TASKS.md` as the human index to those records. |
| What passed? | Immutable verifier receipts, requirement links, independent EQD review and named acceptance artifacts | Follow the receipt to the exact candidate. A completed scheduler row alone is insufficient. |
| What can be learned? | THOTH and scoped professional experience | A lesson can change technique. It cannot expand allowed actions or destination. |
| What can be communicated publicly? | A reviewed claim with its supporting record and release authorization | The Lab presents evidence. QuantumOSIRIS publishes approved results and corrections. |

GitHub issues are coordination references. Reconcile their open or closed state with current behavior and evidence before scheduling work. Keep sprint reports in the existing `docs/sprints/` location. Keep raw attempts and confidential data in local HORUS storage. Link to a result instead of copying logs into several Markdown files.

### Ownership and independence

- **Product owner** sets the outcome, exclusions, destination, risk tolerance and externally consequential decisions. Routine progress requires no meeting.
- **Horus coordinator** resolves identity, dependencies, qualified owner, original snapshot and limits. It records intent before effects and carries the unresolved state across restart.
- **Implementer** owns one bounded candidate. It supplies the smallest diff, reproduction and correction. It cannot modify sealed checks, certify its own work or choose a different destination.
- **Independent verifier and EQD reviewer** build or run acceptance independently, inspect scope and check evidence for every requirement. Verification may be deterministic. Two roles using the same model do not establish independent empirical evidence.
- **THOTH** decides whether the employee has demonstrated transferable skill on unseen work. **Research reviewer** independently checks analysis populations, controls, uncertainty and limitations. **Release engineer** checks operational fit and recovery.

A single person or process can cover several duties while keeping independent review separate. On Beta, start with one heavyweight Ollama inference job at a time. On Alpha, keep input, draft, review, brief and handoff usable offline. Show the actual executing node, model and workspace. No automatic download or paid fallback.

## 3. The delivery cycle

**Proposed cadence.** Use five working days as a review interval. A sprint number is an ordering aid, never a deadline or an instruction to start a later dependency. Start with one writing assignment across the product, one independent verification in progress and one heavy model. Split work larger than one independently testable behavior. Use at most two repair attempts after the initial candidate, stop earlier on a repeated identical failure, and honor stricter mission limits. These are starting management targets. They do not change runtime configuration.

| Moment | Agent responsibility | Smallest durable output |
|---|---|---|
| Intake | Distinguish Discuss, design, engineering, experiment and publication. Reconcile existing work. | One accepted objective or a clearly labelled proposal |
| Replenishment | Choose the earliest eligible high-impact story. Prefer removing an operator blocker. | Existing task ID or a proposed scope with explicit acceptance |
| Before writing | Verify active checkout, status, actor, dependencies, budget, protections and recovery. Freeze the original. | Original snapshot reference and one owner |
| During work | Reproduce, change, check, preserve all attempts. Stop only the conflicting effect. | Candidate diff and actual outcomes |
| Handoff or interruption | Record what happened, what remains uncertain and the first safe next operation. | One journal checkpoint and a short task-index update |
| Review | Independently run acceptance on original and candidate where applicable. | Receipt, per-requirement verdict and any corrective work order |
| Sprint close | Demonstrate the daily path, examine friction, retain useful corrections and select the next block. | A short linked sprint report and at most one process change to test |

**Ready** requires one user-visible outcome, a specific baseline, existing work checked, a scoped owner, allowed changes, protected assets, dependency evidence, positive and adverse cases, a verifier, resource limits, delivery target and recovery. Resolve routine details from local evidence. A missing provider credential need not delay independent local tests.

**Done for the named destination** requires the actual candidate, all mandatory requirements independently checked, an honest account of failures and skipped checks, protected work intact, usable behavior, updated operating instructions where behavior changed, rollback evidence, and a receipt linked to the unchanged requirement revision. A requested regression must fail by assertion on the original and pass on the candidate. Missing evidence keeps the relevant claim open. A valid null result can close a research story.

**Keep work moving.** Use one small approval card only for an irreversible loss, a new external consequence or an operation outside existing authority. Show the exact effect, revision or digest, target, cost ceiling, expiry and rollback. Offer Approve, Edit scope and Deny. Existing grants survive only for their original scope and validity. A local candidate is the default destination. Repository publication, deployment, provider spending and physical execution are separate decisions. Neither these documents nor a signal from the planning tool confers permission.

## 4. Proposed delivery order

The story file holds exact acceptance behavior, adverse cases, candidate path scopes, proof requirements and rollback instructions. The dependencies below use the numeric suffix of each HA identifier.

| Story | Sprint | Deliverable | Accountable role and repository | Needs |
|---|---:|---|---|---|
| HA-01 · P0 | 1 | Freeze requirement evidence | Quality engineer · `horus` | None |
| HA-02 · P0 | 1 | Deduplicate accepted work | Scheduler engineer · `horus` | 01 |
| HA-03 · P0 | 1 | Fence interrupted writers | Reliability engineer · `horus` | 02 |
| HA-04 · P0 | 2 | Carry mission scope through every worker | Runtime engineer · `horus` | 02, 03 |
| HA-05 · P0 | 2 | Recover a real two-file repair | Integration engineer · `horus` | 04 |
| HA-06 · P0 | 2 | Reject invalid experiment evidence | Research engineer · `horus` | 01 |
| HA-07 · P1 | 3 | Preserve one circuit across tools | Compiler engineer · `dnalang-core` | 06 |
| HA-08 · P1 | 3 | Review local evidence in the Lab | Workbench engineer · `quantum-ide` | 05, 07 |
| HA-09 · P1 | 3 | Resume on the Fold without losing edits | Mobile engineer · `horus` | 05 |
| HA-10 · P1 | 3 | Protect NEXUS and ISIS input | Android engineer · `osiris-android` | 09 |
| HA-11 · P1 | 4 | Replay an archived null result | Research analyst · `osiris-cli` | 06 |
| HA-12 · P1 | 4 | Qualify the method on fresh tasks | THOTH evaluator · `horus` | 05, 08 |
| HA-13 · P1 | 4 | Prepare a correction-aware public record | Claims reviewer · `quantumosiris-site` | 08, 11 |
| HA-14 · P2 | 5 | Rehearse recovery and retirement | Release engineer · `horus` | 08, 10, 11, 12, 13 |

### Demonstrations that end each increment

1. **Reliable task identity.** Change a requirement, retransmit the same request, interrupt a writer, cancel it and send a late response. Old evidence stays attached to the old claim. Confirm one intended effect and no spend renewal. HA-01 and HA-02 have executable starting cases.
2. **A verified interrupted repair.** Deliver a fresh two-module fix using the installed local entry point. Demonstrate a protected neighbor and regression on the original after restart. Reuse the same scope checks for chat, explicit procedures and the scheduler. Independently test the research manifest repair. HA-06 can proceed after HA-01 when other work is blocked.
3. **One record across clients.** Start on Beta, interrupt after one write, reconnect on the Fold and inspect the same receipt in the Lab. Keep a local offline draft. Test NEXUS and ISIS with synthetic sensitive text. Keep separate evidence for the device and web client. Browser tests alone leave device acceptance open.
4. **Evidence and learning.** Independently reconstruct the archived Marrakesh result, show its negative conclusion in a local preview, and compare one employee method against its frozen baseline. Use one independent paired study for the selected change. Publish no unsupported advantage.
5. **Local release rehearsal.** Restore from a tested backup into an isolated target. Run the same operator journey on the recovered state. Name every item that would be retired and demonstrate fallback. The output is a reviewed local candidate and an exception list.

**Defer until the core journey is stable.** New agent loops, parallel launchers, automatic external provider submission, additional inference stacks, a replacement task database, broad model training and unsupported hardware claims. Keep exploratory work in small, time-bounded proposals with a research question and stop condition.

## 5. dna::}{::lang as an executable part of planning

The companion `AGILE/triage.dna` is a strict `lang dna 0.5;` organism. One continuous regulator evaluates eight binary observations and emits exactly one advisory signal. The companion checker parses, checks, lowers and executes the actual reference semantics from pinned `dnalang-core` modules. A 256-row compiled table keeps ordinary planning offline, including on ARM64. Changes to the source or compiled bytes invalidate the local check until reviewed.

| Priority | Observation | Signal and permitted interpretation |
|---:|---|---|
| 1 | Conflicting binding or active work on an unmet prerequisite | `RECONCILE`. Resolve the mismatch before a new attempt. |
| 2 | No snapshot or no mapped project | `INSPECT`. Check existing work. No progress is inferred. |
| 3 | Existing claimed or running task | `RESUME`. Locate the owner and inspect the journal. Never start a duplicate. |
| 4 | Paused, queued, cancelled, unavailable, denied or escalated work | `HOLD`. Check the actual reason. A cancelled task stays cancelled. |
| 5 | A prerequisite lacks matching evidence | `WAIT`. Select unrelated eligible work if possible. |
| 6 | An observed failure | `REPAIR`. Diagnose before a bounded retry. |
| 7 | Completion has missing or mismatched evidence | `REVIEW`. Repair verification first if the implementation is sound. |
| 8 | Structurally matching evidence links | `RECORDED`. The evidence is available for inspection. |
| Default | No mapped record and no higher signal | `PROPOSE`. Draft a scope after checking native tasks and local work. |

The policy reads observations. HORUS retains authority over dispatch, skills, leases and effects. The compiled table is a reviewable derivative, never a second scheduler. The snapshot mapping is a proposed integration contract. The planning tool cannot authenticate the database, confirm live state, test the content of a patch or activate a mission.

### Recovery and handoff

A decision may have several attempts. A network retry can represent the same intended effect. Preserve the distinction between request ID, accepted decision, mission, assignment, operation key, attempt and receipt. Before writing, persist the intended effect and resource reservation. After writing, retain its observed outcome. A crash in between is an unknown result.

- **Resume** the same objective against the original baseline. If files changed, preserve both versions and reconcile the operator’s edits.
- **Retry** only a confirmed safe or unperformed operation with remaining budget. **Reconcile** an unknown outcome by checking the file, journal or external job identity first.
- **Compensate** a known completed effect only within a permitted recovery path. **Replan** when intent, environment, test or scope has changed. A new version cannot inherit an old pass.
- After two unsuccessful repairs or the same failure signature twice, stop that loop. Record the smallest reproduction and distinct next hypothesis. Continue an independent story only with a free owner and scope.

## 6. Research, learning and evidence standards

Use one question and one predeclared primary outcome per study. Freeze inputs, independent units, comparator, exclusion rules, precision, budget, randomization, disconfirmation and stop conditions before results. Name the source of every reported number. Amendments are new linked records. Separate analysis code, original samples, provider identity, shot conservation and interpretation.

For the first archive replay, verify **244 × 2,048 = 499,712 circuit shots**. The ten simultaneous observations per circuit share trials. The locked four-slot, amended four-slot descriptive and all-slot Ramsey means use different populations. A-3 omitted Ramsey from its fit. Preserve the failed transfer test. No provider call is needed.

For THOTH, separate success on this task, attribution to the employee, qualification on unseen work and permission for the next assignment. Compare like tasks with matched inputs, model digest, tests, compute and operator time. Include retrieval misses and false completions. A positive component screen triggers review. A lesson may alter method only after transfer is shown. Never train on protected answers.

### Sprint scorecard

These **proposed targets** have no measured baseline yet. Report numerator and denominator, executor, revision, missing observations and one underlying evidence reference. A zero denominator means unavailable.

| Metric | Calculation | Initial decision rule |
|---|---|---|
| Duplicate effects | Duplicate successful effects / replayed operations | Zero. Reconcile immediately if nonzero. |
| Unsupported completion | Claimed complete with failed or absent mandatory evidence / claimed complete | Zero. Reopen affected claims. |
| Preserved work | Interrupted cases preserving all unrelated edits / tested interruptions | All. Any loss stops that route. |
| Handoff friction | Manual transcript pastes and repeat approvals per unchanged authorized handoff | Zero. Diagnose each exception. |
| Useful completion | Independently accepted assignments / all accepted assignments, including failures and timeouts | Establish sprint-one baseline. Compare matched task families. |
| Time to evidence | Median and slowest elapsed time from acceptance to independent verdict, with pending work aged separately | Baseline first. Improve without reducing acceptance coverage. |
| Reopened defects | Current changes reintroducing a known failure / reviewed changes | Every recurrence gets a durable reproduction and named owner. |
| Research traceability | Quantitative claims with source, population, method and limitations / quantitative claims reviewed | All before public release. |

## 7. Adoption and exit

Adopt this workflow through the existing canonical checkout. Keep local drafts intact. The installer changes only missing files under `AGILE/`. It supplies an optional root-instructions and existing-CI patch for review. Do not apply old patches by date or filename. Check the forward and reverse diffs and behavior first. Record extracted evidence and supersession before archiving anything. No cleanup is required to start.

The operator should be able to stop using this kit without losing a mission, test, assignment, receipt or correction. The planning scripts have no database write path. Remove references through an inspected diff, retain any edits and evidence, and fall back to the existing HORUS commands and records.

**Delivery boundary.** This is an engineering plan with local planning infrastructure. Applying it does not complete the product stories. The companion `AGILE/FIELD_GUIDE.md` lists inspected revisions, observed gaps, data contracts, validation commands and what still requires Beta, Alpha, Aer or live integration.
