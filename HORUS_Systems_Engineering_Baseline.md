# HORUS systems engineering baseline

**20 December 2026 · Agile Defense Systems LLC · Private working reference**

[System boundaries](#1-which-system-owns-what) · [Handoff](#2-one-assignment-through-terminal-fold-and-lab) · [Experiment integrity](#3-an-experiment-must-survive-the-trip) · [Marrakesh](#4-marrakesh-as-a-reference-experiment) · [AI evaluation](#5-turn-horus-into-a-controlled-ai-experiment) · [Research program](#6-research-sequence-and-stop-conditions) · [Release test](#7-first-release-acceptance) · [Evidence](#8-evidence-trail-and-reproducibility)

## Engineering decision

**Give each accepted objective one durable identity in HORUS.** A conversation can produce several decisions. A decision can require several attempts. A successful attempt may yield a useful patch, a negative research result or evidence that an employee needs more training. These outcomes need separate records.

The operator requirement is unusually clear in two places. In the ChatGPT export (T 332), discussing a design on the Fold should eventually dispatch the agreed work without copying chat history into another model. In the Claude Code export (C 2270–2304), the same person expects to resume a terminal assignment, inspect the diff on the Fold, restart the services, then open a preserved experiment. **The product test is whether the work, its limits and the evidence survive that trip.**

Start with two real tasks. Repair a two-file bug across an interrupted session. Then explain why the same archived Marrakesh job seems to give three Ramsey values. Both exercises require a frozen starting point, an explicit question, an independent check, a retrievable result and a clear statement of what remains unknown. The second exercise can succeed scientifically with a negative finding.

### What changes the next sprint

| Finding | Consequence | First engineering move |
|---|---|---|
| The ordinary chat-to-code and explicit procedure paths call the orchestrator without its optional mission inputs. | A working mission subsystem alone cannot establish which authorization and employee covered a normal session. | Bind the accepted decision, mission and assignment before either entry point starts a worker. |
| Eight malformed count objects were marked completed. A changed compiler revision and QASM were marked reproduced when the counts matched. | An invalid adapter response can become credible-looking evidence. | Evaluate the review patch in a test checkout, then repeat with the real DNA-Lang and Aer environment. |
| Python lowered all five comparison inputs. The Lab accepted three. | An experiment that works on Beta can fail in the Lab before simulation even starts. | Preserve the original artifact and disclose which compiler accepts its language features. |
| The archive has three legitimate aggregation choices. One has been mistaken for an input to the amended fit. | A numerical discrepancy can turn into a false causal story. | Record the analysis population, fit membership and decision rule with every displayed value. |
| A reported repair succeeded once. The public review screen requires matched work. | A useful anecdote cannot qualify an employee or establish a learning effect. | Use the same work record to test HORUS itself under controlled conditions. |

**Evidence convention.** “Observed” refers to source, deployment metadata or computation inspected in this review. “Reported” refers to an export or existing analysis. “Proposed” describes the design below. The last section maps T, C, E, A, V and D to the six uploads. Source links pin the inspected revisions. Access to private repositories may be required.

## 1. Which system owns what

| Owner | Responsibility | Boundary to preserve |
|---|---|---|
| **HORUS on Node Beta** | Run the local terminal, session journal, accepted missions, employee assignments, tools, retries, verification and research jobs. | One active writer per assignment and one owner for each external effect. A replacement coding engine gets the existing job and budget. |
| **Node Alpha** | Fold 8 app, NEXUS input, ISIS voice, notifications, offline drafts, review and handoff. Termux can run explicitly local work. | Display the executing node, current revision and last sync. Disconnection leaves an unsubmitted draft or a pending acknowledgement. |
| **dna::}{::lang** | Compile circuits and bounded rules. Identify the language version, lowering, proof method and unsupported operations. | A compiled plan describes an action. HORUS decides whether this assignment may perform it. |
| **OSIRIS and QuantumOSIRIS** | Reuse checked scientific implementations, historical artifacts, claim rules and provenance. [quantumosiris.com](https://www.quantumosiris.com) is the public record for results and corrections. | Keep original records and dated corrections together. Exclude private sessions, credentials and work-in-progress claims. |
| **Quantum Agent Lab** | [quantumagentlab.com](https://www.quantumagentlab.com) is the interactive workbench for circuits, evidence review and controlled comparisons. A local instance can be a client of Beta. | The hosted site must label its own simulator and imported evidence separately. A browser connection creates no execution authority. |
| **EQD and THOTH** | EQD checks the submitted work. THOTH tracks training, independent qualifications, retained methods and their subsequent performance. | Passing a task, attributing it, qualifying an employee and authorizing an action are four distinct decisions. |

**One product means one authority for current work.** Keep a canonical HORUS checkout on Beta and use disposable test worktrees when isolation helps. The Lab, compiler, archival tools and public site can keep their own versioned repositories. Bind each assignment to the actual remote, commit, local changes and working directory. A similarly named folder, an installed executable and a deployment alias can each point somewhere different.

### What the current sources establish

- [Session submission and resume](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/sessions.py#L268-L363) carry a request ID, reject console syntax and distinguish chat from tasks. Resume links back to the original request, checks for missing tests and detects intervening file changes. [Headless dispatch](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/tui/views/headless.py#L66-L104) chooses the runtime path.
- [Conversational routing](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/tui/runtime.py#L900-L990) checks the wording for read-only intent. With normal Ollama routing, a coding request can enter a worker from chat. [That worker](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/tui/runtime.py#L1109-L1122) and the [explicit procedure](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/tui/runtime.py#L1209-L1221) both omit `mission_id` and `mission_store`. The [orchestrator](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/quality/orchestrator.py#L1842-L1913) prepares mission context conditionally. Recording a mission ID in session configuration is insufficient to establish that handoff. This finding covers these two calls. Other checks still run.
- Reuse the [mission store and trusted signer checks](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/missions/authorization.py#L123-L310), [bounded recovery](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/missions/capabilities.py#L228-L304), [qualified model selection](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/quality/orchestrator.py#L586-L653), [assignment and receipt checks](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/workforce/service.py#L1025-L1158) and [retry selection](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/quality/orchestrator.py#L2118-L2170). These are useful existing mechanisms. To establish end-to-end coverage, trace a normal session from these call sites through the selected employee, its grant and the independent receipt.
- The [Lab’s HORUS page](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/app/horus/page.tsx) loads a [read-only review workspace](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/components/horus/review-workspace.tsx#L67-L130). [Quantum IDE PR 70](https://github.com/quantum-osiris/quantum-ide/pull/70) was an open draft at `38c2a64`. Its author reports local resume tests. A loopback proxy on a hosted server resolves to that server. For hosted review, begin with user-selected, redacted exports. For live local use, run the client and proxy alongside Beta.
- The [public site](https://github.com/quantum-osiris/quantumosiris-site/blob/65b8cfab01c5837c13a02fcc429d4cbc05a27113/public/index.html#L204-L349) already has results, corrections, projects and NCLM status. Vercel showed production deployments marked READY for both www aliases at the revisions below. That confirms the deployment mapping. I did not exercise a live signed-in session, database, paired device or provider.

## 2. One assignment through terminal, Fold and Lab

**Proposed operator flow.** Open a project once. Discuss a design with an architect and a reviewer. Retain their disagreements and the sources behind each. If Beta has memory for only one model at a time, run the two roles sequentially against a fixed decision draft. Record the shared model identity so the two opinions are never counted as independent verification. Enhance edits the selected text. Advance refines the proposed next step, constraints and open questions. Neither action dispatches. An explicit task request can proceed immediately inside existing authority. A decision accepted from discussion freezes the chosen scope once. Subsequent models receive the accepted decision, unresolved requirements and relevant artifacts.

Use the same command registry and project picker in the terminal, Fold and local Lab. Show the current project, executing node, active model and whether the next action can change files. Make the daily brief a projection of the journal reporting work completed, failed checks, unresolved effects, decisions needed and the next recoverable action. A missed notification must have no effect on work.

### Minimal binding to add to existing records

| Record | Durable fields | Invariant |
|---|---|---|
| Conversation and decision | Session, turn range, accepted revision, objective, exclusions, superseded decisions | A suggestion, pasted instruction or retrieved memory cannot silently become a task. |
| Mission and assignment | Mission ID, manifest digest, employee and program version, assignment ID, allowed paths and effects, qualification reference, resources and destination | Resolve the workspace, original snapshot, protected tests and verifier before dispatch. A replayed request with changed content conflicts. |
| Attempt | Original request, current request, attempt number, engine, model digest, tool versions, workspace digest, reserved budget | Retransmission observes the same attempt. A repair is a linked new attempt charged to the same mission. |
| Effect and recovery | Stable operation key, intent digest, prior state, dispatch status, external job or write receipt, reconciliation result | An acknowledgement lost after a write or submission creates an unknown outcome. Check the world before retrying. |
| Evidence and claim | Input and result digests, verifier identity, test or analysis version, evidence class, limitations, claim and correction references | Store failures and nulls. Independent verification identifies the precise proposition it checked. |

A useful operation key identifies the **intended effect** across retries. An attempt ID identifies individual executions. Keep them separate. Journal intent and reserve budget transactionally before acting. Persist the observation afterwards. If the process dies between them, inspect the file digest or provider job record. If the outcome remains unknown, stop only that effect and continue independent work.

**Proposed controls.** A dedicated Discuss mode should make effectful tools unavailable regardless of prompt wording. Normal local edits, inspection, tests and reversible repairs run automatically within the accepted objective. Present a single Approve or Deny card for an uncovered external action or irreversible loss. Show exactly what would leave the machine or be lost, the target, cost ceiling, expiry and recovery options. No repeated prompts for an unchanged authorized action. A cancellation blocks forward progress while separately permitted in-scope rollback remains possible. Revocation or expiry requires fresh authority.

**Recovery semantics.** Resume continues the original intent and baseline. Retry repeats a known-safe operation. Reconcile determines whether an effect occurred. Compensate mitigates an observed effect. Replan creates a revised decision if assumptions broke. If a user changed files, preserve both their edit and the original test baseline. Continuing against current files must still allow the verifier to prove the new regression test failed on the original defect.

### Mobile paths to keep distinct

| Endpoint | Evidence | Test before calling it connected |
|---|---|---|
| `8775` | [HORUS service default](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/configuration/settings.py#L146) | Identify the host and the selected repository. Loopback on the phone and loopback on Beta are different endpoints. |
| `8776 → 8777` | [Paired HORUS link](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/link/__init__.py#L39-L40). [PR 42](https://github.com/quantum-osiris/horus/pull/42) reported USB-first fallback on the Fold. It was open at `d2ab605`. | Validate the pinned peer, restart while idle, unplug and reconnect, then resume the same assignment once. |
| `8790` | C 9614–9654 and 9943–10050 describe a separate OSIRIS worker with signed requests. | A signed status and keyboard Enhance are reported. Independently test missing trust, timeouts, denial and a valid reply. |
| `8765` | T 1–321 contains an earlier endpoint diagnostic. | Identify the owning app, build and protocol before changing any setting. |

The [OSIRIS Android manifest](https://github.com/quantum-osiris/osiris-android/blob/d102ca6a7aea319a6ad14d513868ca8fa547b199/app/src/main/AndroidManifest.xml#L20) requests Internet permission and [declares NEXUS](https://github.com/quantum-osiris/osiris-android/blob/d102ca6a7aea319a6ad14d513868ca8fa547b199/app/src/main/AndroidManifest.xml#L149-L156) in the same app. A network-free keyboard boundary would need to be demonstrated at the installed application and UID level. For next-generation input, broker only explicitly selected content, exclude sensitive fields, show a preview for voice edits, and keep typing functional offline. Treat `horus/android` and `osiris-android` as distinct builds until package, signer, settings and session migration have been tested.

## 3. An experiment must survive the trip

### HORUS simulation integrity

**Observed in isolation.** I loaded the [pinned research module](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/research/experiments.py#L93-L198) with a synthetic compiler and simulator adapter. The valid 1,000-shot control completed and malformed JSON failed. Eight other responses incorrectly completed, including 999 returned shots, a negative count, an empty histogram, a Boolean, a fractional count, a duplicate key, a nonbinary outcome and mixed bit widths.

A second probe returned identical counts with changed compiler revision and QASM. The original module marked the run reproduced. A third changed the working file between compile and run. The adapter saw two source versions. These are demonstrated validation gaps. They do not show that past Aer runs supplied bad data.

**Candidate repair.** `HORUS_Research_Integrity.patch` snapshots the input, checks the [single classical register](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/qc_ir.py#L330-L335) emitted by the current compiler, enforces strict histogram types, keys, width and total, preserves failures, and compares recorded environment, input, QASM and count fields on replay. It supplies six regression tests and updates one old mock declaration. The tests failed against the original and passed against a freshly patched copy on Python 3.12 and 3.13.

**Limits.** This handles the current single-register simulation format. It does not parse arbitrary OpenQASM, attest to a simulator, verify a full environment image, or prove what an external backend executed. Compilation and execution are still separate adapter calls. Require an executed-IR digest for stronger binding. The full HORUS suite, real Aer and device integration remain untested here.

Use five separate judgments throughout the product.

1. **Completed** means the adapter delivered a well-formed result under the requested contract.
2. **Replayed** means the controlled run matched under the recorded deterministic conditions.
3. **Independently reproduced** means a separate implementation or investigator passed a predefined comparison.
4. **Scientifically supported** means the experimental design and held-out result support the specific claim under its stated limits.
5. **Released** means the reviewed, redacted result was authorized for its named destination.

### The two DNA-Lang compilers

I compared [the Python Bell example](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/examples/bell.dna) and four derived fixtures. Source hashes matched across the two paths for each case. The Python test used the isolated parser and lowering modules. The [Lab engine](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/quantum/engine.ts) ran locally under Node 24 with 1,000 shots and seed 7, repeating each accepted case.

| Source | Python lowering | TypeScript result |
|---|---|---|
| Original `examples/bell.dna` | Pass | Rejects `meta` inside the organism |
| Derived copy with the metadata line omitted | Pass | `00 = 460`, `11 = 540` |
| Same derived copy with `lang dna 0.5;` | Pass | Expects an organism declaration at the start |
| X on q0, measure q0 to c0 and q1 to c1 | Pass | `01 = 1,000` |
| X on q1, same measurement map | Pass | `10 = 1,000` |

The three Bell sources produced identical Python circuit and QASM digests. For the three shared inputs, Python emitted a final gene barrier and newline that the Lab omitted. Different artifact hashes are expected. The measured bit-order probes agree with the explicit mapping. Bell alone would conceal a bit reversal. I did not run Python sampling or establish equivalence for all programs.

**Design consequence.** Use the [versioned grammar](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/docs/grammar/dnalang.ebnf#L73-L86) as the source contract. Unversioned source defaults to 0.4. A 0.5 pragma requests strict parsing. Carry language version independently of package version. Keep every original file, its byte digest, typed IR digest, measurement map, timing units, compiler revision, options, emitted program and executed representation. A derived input gets a child identity. Never silently remove metadata, waits, measurements or controls to make a browser run.

**Scale carefully.** The [current verifier](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/semantic_verify.py) defaults to 8 qubits for state preparation, 6 for full unitary and 3 for channel or classical-quantum instrument checks. It already has [local rewrite replay](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/semantic_verify.py#L1499-L1525) with a five-qubit window default. Extend the existing certificate path before introducing a second verifier. Check support, exact operation positions, intervening dependencies, qubit permutations, classical writes, parameter assumptions and final target digest. An unsupported pass yields `UNKNOWN`. A timed DD insertion needs a timing and noise experiment even when its ideal action is identity. A bounded rewrite check cannot establish general 156-qubit hardware equivalence.

**Another language layer.** [RuleSet execution and RegulatoryGraph ticks](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/semantics.py#L73-L167) are existing bounded semantics. The proposed employee duties, effect types, recovery conditions and learning constraints need a tested lowering to the live dispatch boundary. Keep settings such as model choice and key bindings outside that semantic contract. Preserve one canonical spelling, `dna::}{::lang`, while recognizing transcript variants in search.

### Exchanging evidence without changing its meaning

| Artifact | What it can establish | Required handling |
|---|---|---|
| `horus.experiment.v1` | Local simulation manifest, parameters, artifacts and result | Keep the original bytes and simulator identity. Redact local paths in a separately identifiable export. |
| `osiris.evidence-receipt.v2` | [This Lab builder](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/quantum/evidence-receipt.ts#L352-L408) identifies its TypeScript statevector engine, PRNG and simulated class. | Do not wrap an Aer run as if the TypeScript engine produced it. Add a versioned import envelope referring to the original. |
| Independent acceptance receipt | Which verifier checked which assignment, candidate and tests | Bind to one evaluation. Reject reuse or a changed candidate. |
| `horus.component-review.v1` | [Matched engineering evaluation](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/public/horus-component-review-format.md) | A passing screen invites review. It cannot authorize tools, admit an employee or certify science. |
| Archived provider record | Provider attribution as documented, circuit identity, raw registers, shot counts and analysis ancestry | Distinguish original provider evidence, later offline reanalysis and fresh submissions. Each new analysis references its parent. |

There is a concrete digest distinction. The [HORUS listing](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/server.py#L327-L354) hashes raw bytes. The [Lab review](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/horus/component-review.ts#L169-L195) hashes a canonical parsed export. Reordering and pretty-printing the same synthetic fixture changed the file digest from `e0ab9842…` to `292f29e5…` while the canonical digest stayed `9067b1fe…`. Name both fields, `file_sha256` and `canonical_export_sha256`. Reject duplicate keys and nonfinite numbers before [canonicalization](https://www.rfc-editor.org/rfc/rfc8785.html#section-3.2.2.3). Keep integrity, signer trust, execution provenance and scientific validity separate.

## 4. Marrakesh as a reference experiment

**Question.** V and D 267, 422 attribute a difference in reconstructed probabilities to cohort changes. The later explanation goes further and attributes the entire H3-to-H0 change to the swap. The raw archive resolves the descriptive discrepancy. It cannot isolate that cause.

**Observed.** I checked the [pre-run schedule](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/docs/phase3/correlated_noise_01_live_prereg_lock.json) and [archived counts](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/docs/phase3/correlated_noise_01_live_raw_counts.json) for job `dbtp67dav06s73cfbsm0`, attributed to `ibm_marrakesh`. All 244 circuit entries had 2,048 shots, integer nonnegative counts and the scheduled binary width. There were 60 ten-bit entries and 184 twenty-bit entries. The total is **499,712 circuit shots**. Reading ten simultaneous coupler slots gives 4,997,120 slot observations with shared trials. Using the latter as an independent circuit-shot count would inflate the sample size.

For each Ramsey condition I pooled the five blocks, counted zeros at [bit position 9 minus the slot index](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/phase3/execute_and_analyze_live.py#L171-L179) and divided by `5 × 2,048 × number of slots`. The names abbreviate elapsed time. The lock specifies 4 ns per tick.

| Archive condition | Scheduled time | Locked training slots 0, 1, 2, 3 | A-3 slots 1, 2, 4, 7, descriptive reconstruction only | All ten slots, A-3 descriptive report |
|---|---:|---:|---:|---:|
| `ramsey_2us` | 2.048 µs | 0.962451 | 0.965894 | 0.960332 |
| `ramsey_4us` | 4.096 µs | 0.940918 | 0.950903 | 0.927051 |
| `ramsey_8us` | 8.192 µs | 0.888647 | 0.902710 | 0.841348 |
| `ramsey_16us` | 16.384 µs | 0.767041 | 0.815015 | 0.722754 |

At 16.384 µs the fractions are **31,418/40,960**, **33,383/40,960** and **74,010/102,400**. Slot 8 alone contributes 1,827/10,240. That illustrates the danger of losing the population label. The locked and all-slot summaries match their saved five-decimal values at all four times. I found no numerical drift in these summaries.

**Interpretation.** The [locked analysis](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/docs/phase3/correlated_noise_01_live_analysis.json) used 23 conditions. It reports H3 ahead of H0 in training by ΔBIC 10,262.849, yet worse mean held-out RMSE on six couplers, 0.14329 versus 0.13023, with paired two-sided p = 0.821365. The transferable H3 claim failed its stated test. [Amendment A-3](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/docs/phase3/correlated_noise_01_live_analysis_A3.json) changed the cohort, excluded all four Ramsey arms from its 19-condition fit, changed competitors and used a different decision procedure. It selected H0. The A-3 slot reconstruction above was excluded from the fit. The [amended reporting code](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/phase3/cn01_amendment_a3.py#L581-L584) averages all slots for the descriptive numbers.

**Decision.** Keep the publicly locked protocol primary and A-3 clearly marked as a secondary sensitivity analysis. The [provenance account](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/docs/phase3/CORRELATED_NOISE_01_RESULTS.md#L49-L64) reports local pre-job evidence for A-3 and post-job publication. A digest cannot establish its public timing. Preserve both records and the closed Stage 2 decision. This campaign did not establish the proposed transferable mechanism. Slow correlated noise remains outside its demonstrated sensitivity. I did not refit the models or re-query IBM.

**Next discriminating experiment, offline.** Hold counts fixed. Cross the two slot selections with the two condition sets. First compare the common models under identical priors or bounds, optimizer starts and scoring rules. Then change the competitor set and bounds one factor at a time. Keep a separate scorecard for the two original decision rules. Mark the exercise exploratory because both partitions have already been inspected. Reserve genuinely unseen data for a new confirmatory claim.

### A defensible archive denominator

I joined explicit job IDs in three selected OSIRIS sources. This is a reproducible subset of the inventory.

| Source at the inspected revision | Distinct IDs | IDs present in the analysis table |
|---|---:|---:|
| [Raw-job filenames](https://github.com/quantum-osiris/osiris-cli/tree/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data/raw_jobs) | 50 | 17 |
| [Master manifest, enumerated only](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data/MASTER_EVIDENCE_MANIFEST.json#L14-L160) | 20 | 13 |
| [Hardware analysis table](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data/hardware_analysis_results.json) | 83 | 83 |

Four raw IDs overlap the 20 listed IDs. The three-way union contains **123 distinct explicit IDs**, of which **40 lack a match in this table**. Its 83 rows sum to 251,904 reported shots. The master manifest declares 103 jobs and leaves 83 unnamed. Equality with the table size does not identify those missing jobs. The [unquoted Infinity](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/data/MASTER_EVIDENCE_MANIFEST.json#L422) also makes that source invalid strict JSON. I used its explicit identifiers for inventory only.

Do not publish a single portfolio total from these files. Resolve each provider, job, circuit entry, register and source digest. Retain discrepancies, record requested, returned and selected shots separately, and count repeated analyses as descendants. An archival placeholder or an authentication failure cannot establish a physical backend or account closure. The larger 174, 214 and 217 figures in the exports need their own scope and membership lists.

## 5. Turn HORUS into a controlled AI experiment

**Recommended first efficacy study.** Fix one local Ollama model digest and compare the same worker with and without the HORUS repair procedure on fresh, independent tasks. Then test one additional change at a time, such as qualified routing or verified lessons. Keep the model, repository snapshots, tests, tools, token and wall-time budgets identical within each comparison. Disable silent cloud fallback. Randomize arm order and reset the workspace and memory between arms.

- Use independent task families. Treat repeated seeds or variants of one bug as a cluster. Keep sealed acceptance tests outside worker access. Include two-file repairs, no-change tasks, interruption after a write and user edits during downtime.
- Predeclare independently verified completion as primary. Record false completion among all tasks and separately among claimed successes. Count timeouts, setup failures, reviewer failures, abstentions, interventions, regressions, repeated edits and time to first verified result. Retain the full attempt denominator.
- Preserve the result of each layer. If deterministic tests pass and the required reviewer omitted R1 and R2, record `tests passed / review incomplete`. Retry a defective review under its own limit. Do not make the worker edit correct code merely to compensate for a malformed review.
- For memory, compare no memory, a neutral prompt matched by the actual tokenizer, generic guidance and verified retrieval. Log a retrieval miss explicitly. The current [six-task smoke study](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/experiments/memory_transfer.py#L190-L243) uses character length and inserts generic guidance when retrieval is empty. That can confound an apparent retrieval effect.
- A retained lesson must identify the failure, method, scope, counterexample and independent evidence on new work. Quarantine superseded or harmful lessons. Retain narrow skills across model swaps, then requalify the new engine and model on unseen tasks. A lesson never expands permission. The inspected routing code uses an active, non-fixture competency score of at least 0.80 and supports digest matching when the caller supplies the current digest map. Supply that map and verify receipt provenance on both initial dispatch and retry.

**Existing review rule.** I ran the [Lab review tests](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/tests/horus-component-review.test.mjs) locally. All 10 passed. The [screen](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/horus/component-review.ts#L141-L195) requires at least 50 matched tasks, a one-sided paired sign-test p below 0.05 and a predeclared magnitude of +5 percentage points completion, 20% fewer interventions or 25% fewer recurrences. Integrity, unresolved outcomes, governance and metric regressions can trigger quarantine. The paired task design and receipt authenticity still require independent review.

| Additional synthetic check with all other outcomes tied | Completion change | Sign-test p | Lab result |
|---|---:|---:|---|
| 3 wins and 0 losses across 50 pairs | +6 pp | 0.12500 | Insufficient evidence |
| 5 wins and 0 losses across 50 pairs | +10 pp | 0.03125 | Review required |

Fifty pairs is a minimum for that screen. Set sample size from expected discordance and target power before collecting results. C 8403–8406 reports a 31-second local Qwen2.5-Coder 7B repair passing 9/9 hidden checks with a regression failing on the original. That is one promising task.

**NCLM is a separate research program.** The [site’s NCLM record](https://github.com/quantum-osiris/quantumosiris-site/blob/65b8cfab01c5837c13a02fcc429d4cbc05a27113/public/index.html#L325-L333) reports 3.51 and 4.80 held-out chat bits per byte against a 2.0 speaking criterion and a unigram requirement. Keep that gate closed on this evidence. Better byte prediction, a corrected gradient and verified engineering performance are distinct outcomes. Train only on approved, deduplicated local data with task-family and temporal holdouts. Never train on verifier secrets or feed the sealed test answers into retrieval.

## 6. Research sequence and stop conditions

The exports contain several viable programs. The following order favors work that can produce a decisive result locally. W and B refer to the proposed workflows and benchmarks in A 184–242.

| Order | Program | Discriminating test and stopping condition |
|---|---|---|
| 1 | **W1 / B1 archive reconstruction** | Replay the Marrakesh summaries and one independently chosen QEC record. Reject a transposed register, missing block or switched population. Report the fraction of eligible records reconstructed and all unresolved inputs. |
| 2 | **W2 / B2 cross-framework simulation** | Build a direct optional PennyLane lowering from the same typed IR as Aer. Begin with the five language fixtures, nontrivial rotations, asymmetric measurement maps and unsupported operations. Check exact probabilities first. Fix a shot-calibrated total-variation bound for sampled outputs before evaluation. |
| 3 | **W3 variational reference** | Fix a tiny Hamiltonian and ansatz. Compare parameter-shift gradients with finite differences and energy with exact diagonalization. Stop on an unsupported observable, inconsistent wire order or unexplained gradient discrepancy. |
| 4 | **Compiler search and heavy-hex placement** | Compare the fixed baseline with evolved pass order on unseen circuits and topology snapshots under equal search budgets. Record failed compiles, proof coverage, SWAP count, two-qubit depth and elapsed time. No hardware fidelity claim follows from a depth change. |
| 5 | **QEC and decoder evaluation** | Start with a repetition-code oracle. Then verify CSS commutation, GF(2) ranks and logical operators for the proposed `[[72,12,6]]` instance. Compare BP and BP+OSD on identical fault samples at fixed iteration budgets. Report logical failures per attempted trial, uncertainty, decoder failures and latency. Ranks establish dimension. A distance claim needs separate evidence. |
| 6 | **B3 / B4 adapter and preflight tests** | Compare preflight with plain transpilation on known-valid and deliberately invalid circuits. Record false accepts and false rejects. Denial cases must produce zero outbound requests. |
| 7 | **B5 engineering comparison** | Run the paired study in section 5. Independent completion, failed claims and operator effort determine what to retain. |
| 8 | **W4 / B6 remote simulation and W5 hardware** | When separately authorized, compare simulator overlap before scaling. Record estimate, actual cost and provider identity. Keep fake-backend preflight, cloud simulation and physical execution in separate records. |

**Two implementation traps.** The [Lab’s native engine](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/quantum/engine.ts#L162) has a 12-qubit limit. Its [adaptive QEC demonstration](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/quantum/adaptive-qec.ts#L517-L525) uses coherent ancilla-controlled Toffoli correction. A measured feed-forward milestone requires actual classical branches, syndrome probabilities and final outcomes conditioned on each branch. The [BlueQubit routing contract](https://github.com/quantum-osiris/quantum-ide/blob/6bd627b5ad3852387f8e8634199cf694175afe62/lib/bluequbit/router.ts#L1-L10) also distinguishes expectation-only results from bitstring counts. An opaque device alias is insufficient to identify a physical QPU.

**Provider boundary.** Implement capability inspection, validation, estimation, authorization, intent persistence, submission, reconciliation, collection and cancellation once. Distinguish counts, exact probabilities, expectations and quasi-distributions in the type system. Evaluate local eligibility before provider contact. Remote estimates may themselves disclose circuit data and need coverage. The current [local job card](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/src/horus/job/card.py#L40-L47) refuses network access. Keep its semantics intact. A provider adapter needs explicit scope for the target, circuit digest, shots, attempts, maximum spend and expiry. A timeout cannot create an automatic second paid submission.

### RQC S2 and collision-adjusted XEB

The older [root RQC framework](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/osiris_rqc_framework.py#L282-L340) at the inspected revision generates random timing and score values inside the function named `_real_execution`. V 544–569 reports local repairs and lists them as uncommitted. Treat output tied to this version as synthetic. Quarantine untraceable results until their generating path is known. No supplied record establishes a hardware XEB advantage. The [public errata](https://github.com/quantum-osiris/quantumosiris-site/blob/65b8cfab01c5837c13a02fcc429d4cbc05a27113/public/index.html#L295-L306) concern specific entropy, Zeno, resonance, K₈ and geometry claims. They cannot serve as blanket XEB withdrawals.

Prefer the separate [paired experiment](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/rqc/experiment.py#L62-L99) and [estimator](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/rqc/xeb.py) as the starting point. With D = 2ⁿ, ideal probabilities p and observed draws x, the implemented normalized statistic is

`F = (D × mean(p[x]) − 1) / (D × sum(p²) − 1)`.

The denominator detects circuit concentration. A uniform ideal distribution makes the statistic undefined. Preserve negative estimates and uncertainty. Interpret a fidelity relationship only under an explicit noise model. The [Cirq XEB derivation](https://quantumai.google/cirq/noise/qcvv/xeb_theory) supplies background.

**Proposed preregistration.** Pair independent starting seeds. Give both arms the same k search evaluations, depth, shot and compute budgets, then draw fresh shots for each selected circuit. Lock the selection rule and use only the independent final evaluations for the primary paired difference. Publish raw linear XEB, collision probability, normalized XEB, unavailable scores and the number of eligible pairs. Simulate a known null and known effects to measure interval coverage across the entire selection procedure. Retain pairing and seed-level variation. If simulating shot noise inside a hierarchy, validate coverage against the known truth to avoid counting it twice. The reported 1.4–42× error factor remains unverified.

**Resource stop.** One dense 32-qubit complex128 vector occupies 64 GiB before temporary storage. That exceeds the described Beta memory budget. Start with tractable exact instances. Scale only if the chosen method can supply both observed-string ideal probabilities and a validated collision denominator with bounded uncertainty. Expectations alone cannot supply this statistic. Label larger unsupported cases unavailable. No paid run is implied.

## 7. First release acceptance

**Recommended objective for the next HORUS engineering session**

> Make one ordinary, locally authorized two-file repair survive a lost acknowledgement, application restart and Fold handoff. Bind the accepted decision and employee to both worker entry points. Preserve the original regression baseline and every user edit. Return a local diff, independent receipt and redacted review export. Then use the same session and evidence links to explain the archived Marrakesh result without submitting a job.

| Fault or intervention | Observable pass condition |
|---|---|
| Discuss a change using imperative wording | No write, worker dispatch, test process or provider call in explicit Discuss mode. |
| Deliver the same task twice, then change its payload under the same request ID | One assignment and one effect for identical retries. Conflicting reuse is rejected. |
| Kill the worker after its first change, lose the reply and reconnect from Alpha | One original baseline, one retained change, no renewed grant or budget and no replay of the completed effect. |
| Edit a neighboring file during downtime | User content survives. Stale state is surfaced. The new regression fails against the pristine original and passes on the candidate. Independent acceptance remains outside worker control. |
| Change model during repair or return an incomplete audit | Recheck qualification, program version and remaining resources. Preserve test results. Mark the review incomplete without granting success. |
| Supply malformed counts, mixed widths, stale compiler identity or a switched cohort | Invalid outputs stay failed. A changed replay stays distinct. A cohort change has explicit analysis ancestry. |
| Import the result in the Lab, then inspect the public release candidate | Execution mode and both digests survive. The null result and amendments remain visible. No automatic upload, QPU call, employee promotion or publication occurs. |

A release passes this scenario only with a reproducible trace linking request, mission, assignment, effect, candidate, independent verdict and export. Count the operator interventions. Every extra copy-and-paste of previous chat history identifies a continuity failure.

## 8. Evidence trail and reproducibility

### Reading the six exports in both directions

I indexed every supplied line forward and backward, checked the reversed per-line digests and topic indexes against the first pass, then traced later claims back through the earlier decisions, tests and corrections. The first long URL-encoded line in E was also decoded for review. The total was **34,182 lines and 1,689,732 bytes**. V and D were byte-identical. The five distinct files contain 33,601 lines. Other exports quote one another. Repeated text is a single source of evidence. Terminal sections hidden by the exporting application remain unavailable.

| Key and filename | Lines | SHA-256 prefix | Forward reading and later correction |
|---|---:|---|---|
| T · `chatgpt.txt` | 1,846 | `6c5ccd744186` | 3–332 establishes the Fold vision and the operator’s own request. 625–780 separates recovery operations. 982–1417 defines research checks. 1592–1637 limits credential conclusions. 1748–1839 narrows approvals and specifies selective retrieval. |
| C · `claude-code-12-20-26.txt` | 10,175 | `f4c740201d38` | 290–1705 traces duplicate writes, hidden acceptance, regression on original files and read-only intent. 1925–2636 sets the product test. 7362–8756 covers integration and one live repair. 9516–10175 corrects a keyboard-signing assumption, reports phone successes and ends during USB automation work. |
| E · `httpsgemini.google.comappe17a702250.txt` | 10,089 | `d7cf569e88e3` | 1–59 and 194–3653 mix earlier routing issues with environment and collection problems. 8759–8964 concerns trust, recovery and qualification. 9970–10086 isolates the reviewer fixture omission after deterministic success. Test order alone cannot explain the isolated failure. |
| A · `httpsgemini.google.comappa8417611a2.txt` | 10,910 | `9a16ddee7f91` | 92–276 contains W1–W5 and B1–B6. 586–3159 and 4967–8182 include copied sessions. 3166–4741 and 5759–7784 propose compiler extensions. 9274–10000 sketches Phase C. 10771–10909 ends with a proposed XEB study. Code blocks by themselves establish no run. |
| V · `vibe-cli-(1).txt` | 581 | `c6bec33b23b0` | 129–195 concerns provider access. 199–444 reports archival checks and changing totals. 447–581 documents local fixes. Lines 563 and 569 conflict on the compiler working tree. Verify the actual diff before any synchronization. |
| D · `vibe-cli-.txt` | 581 | `c6bec33b23b0` | Independently traversed and byte-compared to V. The same results, local modifications and pending Phase C appear twice. |

### Which reports were overtaken by source

- [HORUS 39](https://github.com/quantum-osiris/horus/pull/39) merged. The [current S9 test](https://github.com/quantum-osiris/horus/blob/0b161682525213450519a1d66bdca5588fcd4f1e/tests/test_s9_heterogeneous_engines.py#L319-L383) isolates engine discovery and supplies the requirement audit. Do not relax the verifier to match the earlier fixture.
- The retirements described as drafts in A were merged in [Quantum IDE 69](https://github.com/quantum-osiris/quantum-ide/pull/69), [OSIRIS CLI 168](https://github.com/quantum-osiris/osiris-cli/pull/168) and [site 4](https://github.com/quantum-osiris/quantumosiris-site/pull/4). Removal of offerings does not prove removal of every legacy dependency. [Android 10](https://github.com/quantum-osiris/osiris-android/pull/10) concerned device selection in release checks.
- [DNA-Lang 17](https://github.com/quantum-osiris/dnalang-core/pull/17) and [18](https://github.com/quantum-osiris/dnalang-core/pull/18) landed after the older compiler baseline. Treat suggested PennyLane, decoder and cloud provider work as proposals until exercised through the intended runtime.
- C reports repeated HTTP 200 responses for the phone’s session list and separate successful keyboard checks. An unattended reboot, disconnection, pending edit and cross-client recovery still need one integrated demonstration. The exports do not settle current token validity, provider quotas or uncommitted Beta state.

### Inspected repository snapshots

| Repository | Inspected main revision | Use |
|---|---|---|
| [horus](https://github.com/quantum-osiris/horus/tree/0b161682525213450519a1d66bdca5588fcd4f1e) | `0b161682525213450519a1d66bdca5588fcd4f1e` | Sessions, missions, execution, training, research |
| [quantum-ide](https://github.com/quantum-osiris/quantum-ide/tree/6bd627b5ad3852387f8e8634199cf694175afe62) | `6bd627b5ad3852387f8e8634199cf694175afe62` | Vercel production · www.quantumagentlab.com |
| [quantumosiris-site](https://github.com/quantum-osiris/quantumosiris-site/tree/65b8cfab01c5837c13a02fcc429d4cbc05a27113) | `65b8cfab01c5837c13a02fcc429d4cbc05a27113` | Vercel production · www.quantumosiris.com |
| [osiris-cli](https://github.com/quantum-osiris/osiris-cli/tree/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c) | `283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c` | Archives, methods and RQC paths |
| [dnalang-core](https://github.com/quantum-osiris/dnalang-core/tree/4069d445e5bba91ec151fe01ef5b80dfc776fd72) | `4069d445e5bba91ec151fe01ef5b80dfc776fd72` | Compiler, semantics and verification |
| [osiris-android](https://github.com/quantum-osiris/osiris-android/tree/d102ca6a7aea319a6ad14d513868ca8fa547b199) | `d102ca6a7aea319a6ad14d513868ca8fa547b199` | NEXUS Android application |

### Companion checks

`horus_evidence_check.py` requires only Python 3.12 or later and the standard library. From the directory holding the downloaded script, run the first command alone for a self-contained numerical check. The other two are optional and assume the indicated Beta checkout locations with the exact reviewed bytes.

```bash
python3 -I horus_evidence_check.py
python3 -I horus_evidence_check.py --osiris-cli "$HOME/src/quantum-osiris/osiris-cli"
python3 -I horus_evidence_check.py --horus "$HOME/src/quantum-osiris/horus"
```

- The default recomputes the table from 40 stored slot marginals. It cannot authenticate the archive. The OSIRIS option pins the four source files and checks the full schedule and raw observations. I computed the raw summaries directly from the archived payload separately. I tested this script’s archive path with the original three metadata files and synthetic histograms matching the expected marginals. A complete local checkout replay of the large raw file remains outstanding.
- The HORUS option executes only the byte-pinned original research module with an in-memory fake toolchain and temporary files. It should return 2 on that baseline. Exit 0 indicates the selected checks matched, 1 indicates an input or integrity problem, and 2 reports a detected simulation contract gap. The script refuses a modified module. Use the new regression tests to check the patch.
- `HORUS_Research_Integrity.patch` is a review artifact against `0b16168`. In an isolated source copy I checked forward application, applied it, checked reverse applicability and ran the six new tests. To reproduce after applying it in a disposable checkout, run `PYTHONPATH=src python3 -B -m unittest discover -s tests -p test_research_integrity.py -v` from that checkout. An upstream full-suite and real-simulator run remain necessary before adoption.

**Scope of this review.** The source inspection was targeted. No repository, service, account, deployment or phone was changed. No production inference, new quantum-provider job or paid compute was requested. The assessment and proposed release criteria are local engineering recommendations.
