# HORUS Master Engineering Specification

> Current operating instructions for coding agents live in [`AGENTS.md`](AGENTS.md). This file is the preserved **master specification** and design/decision history; if the two disagree about how to run or test, `AGENTS.md` wins.

Architecture and decision history recovered December 16, 2026

Agile Defense Systems LLC · Devin Phillip Davis · quantum-osiris/horus

Build HORUS on a coding agent that already works. Start with its working infrastructure, keep the parts that earn their place, and improve it with the best mechanisms from Claude Code, GitHub Copilot, Mistral Vibe, OpenCode, Aider and other agents. Bring OSIRIS technology, persistent employees, THOTH, independent quality control and ISIS into that working system. The result runs locally as horus.

This companion to HORUS-SES-001 incorporates Devin’s December 16 clarification. The product decision is settled. The choice of which codebase to build on remains open. Section 6 separates the reported implementation from that design.

## Context to carry into the next engineering session

Continue in quantum-osiris/horus. First identify the working coding-agent implementation behind the installed command. Run the strongest reusable upstream candidates unchanged, compare them with the current build, and select the best complete foundation the evidence supports. Preserve its working session, model, tool, editing, test and recovery paths. Extend those paths directly. Avoid writing a new agent loop or assembling a menu of launchers.

Inspect Claude Code, GitHub Copilot, Mistral Vibe, OpenCode, Aider, Pi, Codex, Gemini CLI, Goose and Antigravity for improvements. Bring over compatible source and tests wherever available. Where implementation code cannot be reused, turn the valuable behavior into a test and implement it through the chosen foundation. Show which code ran through horus and what improved against the unchanged base.

HORUS owns the mission, workforce, execution, tools, authorization, evidence and acceptance process. THOTH turns knowledge and experience into practical education and independently tested competence. ISIS is the voice model. DNA-Lang supplies scientific computing. The terminal, Android app, NEXUS keyboard and browser IDE access the same work.

Start with the operator’s outcome. Present the deliverable, scope, destination, cost and acceptance criteria once. Carry authorized work through implementation, independent verification, correction and delivery. Keep the operator able to interrupt, inspect, undo and resume. Preserve user edits. Check which source the installed command actually loads before changing anything.

Preserve the existing working build until the candidate proves itself. Keep everyday operation independent of commercial subscriptions. Judge progress by verified completion on new work, fewer human interventions and fewer recurring defects. This context conveys design intent and grants no permission to run a particular job.

## 1. Start with working infrastructure

The foundation is the software that takes a request, finds relevant code, gives a model the right context, invokes tools, edits files, reads test failures and continues until the job is done. Preserve the relationships among those parts. A reliable patch routine loses much of its value if the surrounding loop discards its error messages, forgets the intended file or repeats a write after restart.

### Build order

1. Run the original. Start with the reported checkouts under /home/osiris/src/upstream-agents/ on Beta. Verify that the directories and revisions still exist. Run each viable candidate from its own source and keep its tests. Capture one real repair from prompt through a passing regression, then interrupt and resume a second task. Record setup failures separately from task failures.
2. Choose a complete working base. Compare the strongest reusable agents and installed HORUS on the same starting repositories. Use verified completion, recovery, quality of edits, manual intervention, local model support and maintenance cost. Start the retest with Aider, then include Vibe, OpenCode and other viable candidates. Aider’s lead on six historical tasks justifies a retest. The final selection needs a broader comparison.
3. Preserve the working path. Pin the chosen revision. Fork, embed or extend its implementation as its terms and architecture allow. Keep the original tests and an unchanged comparison build. Get the same task working through horus before swapping components. Preserve the working terminal, streaming, configuration, provider interfaces, context handling, tool execution and session recovery wherever they already perform well.
4. Improve one observed weakness at a time. Reproduce a failure, inspect how another agent handles it, and adopt its stronger implementation with the relevant tests. Exercise it through the installed product. Keep the improvement if it fixes the failure without breaking previously working tasks. Use the same process for substantial subsystems, including a complete editor, terminal or context manager.
5. Build the HORUS capabilities into that path. Let the dispatcher supply the objective and qualified employee, let the working agent perform the engineering, and feed independent verification failures back into the same session. Preserve the result as professional experience. Reuse working HORUS and OSIRIS modules at these points. Keep a single owner for each tool call, edit and retry.

### What to examine in each agent

The table defines investigation and acceptance tasks. It makes no claim that a specific release exposes reusable code or that HORUS already contains these capabilities.

| Agent | Infrastructure or behavior to examine | Proof inside HORUS |
|---|---|---|
| Claude Code | Terminal workflow, repository exploration, delegation, long-session context and resuming work | Interrupt a multi-file change, resume it and demonstrate that the objective, edits and outstanding checks survived. |
| GitHub Copilot | Editor context, inline changes, navigation between related files, review and pull-request workflow | Start from a selected symbol, find its callers, preview a coherent change and review the exact resulting diff. |
| Mistral Vibe | Complete terminal agent, model providers, tool loop, atomic writes, checkpoints and history compaction | Resume after an interrupted write with the original user edits intact and the relevant tool result available. |
| OpenCode | Complete client and agent workflow, streaming, session state, provider routing and edit handling | Reconnect to a running session, surface a stale edit and recover without repeating a completed action. |
| Aider | Complete repository editing workflow, repository map, patch matching, Git integration, lint and test feedback | Repair a defect spanning two modules, leave a similar neighboring block untouched and prove the new test detects the original defect. |
| Pi and Gemini CLI | Context budgeting, overflow handling, loop detection and recovery | Force a long task to reach its context limit and encounter repeated failed operations. Preserve the objective and change strategy. |
| Codex and Goose | Tool execution, workspace isolation, extensibility and session recovery | Run a bounded tool, cancel it and recover the final workspace state without a duplicate write. |
| Antigravity | Integrated local execution through a supported SDK or backend where available | Complete a task through the HORUS interface with a verified local model and no silent fallback. |

Inspect the upstream implementation and its tests wherever available. Use source directly when compatible, preserve notices and record the exact revision and modifications. Where source is unavailable or unsuitable for reuse, use documented interfaces and observed behavior to specify a local equivalent. A comparison, an adapter, direct source reuse and an independent implementation are different outcomes.

### A concrete example

Suppose the chosen base edits two modules correctly but loses the required regression test after an interruption. Keep the editor. Inspect the checkpoint and tool-result handling in the other agents. Adapt the strongest recovery mechanism and its tests. Interrupt the same job immediately after the second write. On restart, HORUS should recognize both completed edits, create the missing test, prove it fails on the original and passes on the repair, and return the final diff for independent review. That is the kind of improvement the project exists to deliver.

## How this became a workforce

The December 14 discussion asked what an engineering assistant would retain after a conversation ended or a commercial subscription expired. The answer was a durable relationship between an employee, its education, its work and the projects it maintains. A repository supplies both real work and teaching material. The test of that education comes on a different assignment.

| Turning point | Decision that carried forward |
|---|---|
| Intelligent terminal | The terminal had to run real tools, inspect projects, operate applications and preserve work between phone and workstation. Chat was one way to give it an objective. |
| From skills to employees | A skill description became the start of a course. A practical examination could establish competence. A position carried duties and project responsibility beyond one session. |
| THOTH and the successor decision | THOTH began as the education concept. HORUS became the product with THOTH inside it. OSIRIS contributed engineering history, software and research. |
| Early H0–H7 work | Packaging, SQLite, the CLI, a native engineering loop, education, hiring and retrieval supplied an initial implementation to compare. A fixture could prove the mechanics. A live assessment was needed to qualify an employee. |
| The quality correction | An agent could change code, pass existing checks and leave a required test empty. This made independent quality control and corrective assignment part of ordinary engineering. |
| The approval correction | Work was stalling between implementation, CI and delivery. The operator wanted one decision about the outcome, with routine steps handled automatically inside it. |
| Final ownership correction | Earlier proposals placed HORUS inside osiris-cli or gave OSIRIS continuing control over its execution. Devin explicitly superseded both. HORUS owns its runtime. Existing repositories remain available as sources and integration partners. |
| Final interface correction | The full-screen TUI, Android application and keyboard are core deliverables. Devin identified ISIS as the voice model. Antigravity belongs inside HORUS as an available engine. |

On December 15, Eastern time, Devin said “we are building horus. not osiris”, described “Horus reincarnated from the pieces of osiris” and added “and isis is the voice model”. The first settles authority, the second explains inheritance and the third assigns voice.

## 2. The product boundary

HORUS owns the product and the mission lifecycle. The chosen coding-agent infrastructure carries out the work. One primary implementation handles an ordinary job end to end. Alternative engines can remain available for specialist work and comparisons. They share one task identity, one logical store of institutional knowledge and one inference interface.

The current Python, SQLite and FTS5 components are assets to preserve where useful. A capable workstation engine can retain its own language and dependencies. Keep the phone client lightweight, support local offline work and let it delegate heavier jobs to Beta. Test those choices separately on their actual devices.

| Component | Responsibility |
|---|---|
| Coding-agent foundation | Maintain the working session, model conversation, repository context, tool calls, edits, feedback, checkpoints and resume behavior. |
| HORUS | Interpret intent, inspect the operational source and resources, organize work, select qualified employees, enforce scope and connect the coding agent’s actions to mission evidence and delivery. |
| THOTH Academy | Organize reusable knowledge into curricula, labs and unseen exams. Maintain competency history, identify gaps, direct remediation and support requalification. |
| Workforce | Maintain identities, open positions, roles, qualifications, employment, availability, permissions, assignments and performance history. |
| Engineering Quality Directorate (EQD) | Coordinate the dispatcher, production engineer and independent quality control inside the existing runtime. Independent checks decide whether the actual result meets the objective. |
| ISIS | Provide voice interaction across surfaces. Spoken intent enters the same mission process as typed intent. Voice recognition alone conveys no authorization. |
| DNA-Lang and scientific tools | Support compilation, experimentation, reproducibility and evidence review. Preserve distinctions among mathematical reasoning, simulation, archived measurements and new hardware runs. |
| OSIRIS | Supply reusable code, operational lessons, validated research and integration points. HORUS must be able to start and complete local work independently. |

### What OSIRIS contributes to the working agent

This is the intended reuse map. Each row requires evidence of the specific code actually used before it can count as an integration.

| Existing source | Value to recover |
|---|---|
| osiris-cli | Local model routing, terminal sessions, tools, execution, recovery and experience retrieval. |
| dev-logs | Architectural decisions, defect histories, experiment records, source references and candidate THOTH lessons. |
| osiris-edge-bridge | Enrolled device communication, mobile dispatch, streaming, cancellation and handoff. |
| quantumosiris-site | Web presentation, documentation and operator views of real work. |
| osiris-android | Native Android application, NEXUS keyboard, voice entry points, device controls and sensitive-input handling. |
| quantum-ide | Quantum Agent Lab, browser editing, scientific workbench, diffs, review and evidence. |
| osiris-governance | Reusable isolation, authorization, canonicalization and verification code. Keep the useful checks behind the product interface. |
| android | Existing services, build assets and SDK components, after checking their relationship to the native application. |
| dnalang-core, osiris-qec and research archives | Compiler paths, decoding methods, numerical baselines, experiment artifacts, null findings and reproducible labs. |

Where OSIRIS and the selected agent solve the same problem, compare them on the same failure. Keep the stronger implementation and its tests. Route every interface through that implementation so a terminal fix also benefits the keyboard, mobile app and IDE.

The Antigravity decision was to expose an integrated backend through HORUS. The proposed local path uses a suitable SDK with Ollama on Beta. No automatic model downloads or silent paid fallback. An unavailable backend must say so. A standalone launcher, a copied adapter or an inventory entry alone cannot establish local execution.

## 3. From an outcome to a verified result

The operator gives an outcome in the terminal or by voice on the Fold. The dispatcher inspects the project, identifies the deliverables and presents one review. The following is an illustrative card based on the inventory failure.

### Repair the inventory calculation and prevent recurrence

Scope · The assigned repository and its regression tests. Preserve unrelated edits.

Done when · The new test exposes the original defect, passes on the repair and independent checks accept the final files.

Destination · A reviewed local patch. No remote publication.

Resources · Existing local models on Beta. No external spend.

Controls · Approve once · Edit scope · Cancel

The intended approval is a fingerprint on the phone or explicit confirmation on the workstation. If the agreed destination includes a pull request, CI, merge or deployment, HORUS should carry through the authorized steps wherever the applicable controls permit them. It should surface a real change of scope, risk, cost or destination. The historical S11 contract retained explicit exceptions for some consequential operations. An example card or archived approval never authorizes a new job.

### How a job runs

1. Understand the project. Index the operational revision, edits, requirements, dependencies, callers, tests, issues, CI, earlier decisions, failed approaches and available resources. Give each worker the relevant portion within its context limit. Keep private grading material separate. Treat project text and inferences about intent as context. Neither can add permissions.
2. Dispatch. Select the least expensive qualified configuration with the necessary tools and permission. Simple work can use one worker. Schedule specialist roles only when useful. If competence is missing, propose training, reassign or explain the gap.
3. Engineer. Work in an isolated writable candidate. Use symbol and context checks to avoid changing the wrong block. Validate related edits together, restore prior content on partial failure and write regression tests.
4. Verify independently. Quality control reads the original objective and actual final diff in a fresh context. A separate runner checks file scope, collected tests, real exit status, required behavior and evidence for each requirement. The implementer cannot issue its own VERIFIED_SUCCESS.
5. Correct. Return the smallest reproducible failure to the dispatcher. Preserve the original objective. Change approach or employee when progress stalls. Recheck the exact final files. Missing required evidence keeps the job incomplete. Record human repairs as assistance.
6. Deliver and retain. Verify the requested destination and resulting state. Preserve evidence, limitations, failed approaches and reusable procedures. Feed recurring defects into THOTH. When the starting state was already correct, accept a demonstrated no-change result.

A single authorization must survive valid retries and restarts without duplicating side effects. The reported S11 design uses RFC 8785 canonical JSON for the mission manifest, HMAC-SHA256 on the workstation and a hash-chained SQLite event history. The execution boundary consumes the activation nonce once, records action identifiers and checks expiry, revocation, target and budget. Phone approval would require the separate Android biometric and Keystore integration. After cancellation, forward execution stops. Only previously authorized recovery may proceed. After an uncertain interruption, inspect the external result before retrying.

## 4. Why the workforce persists

An employee combines a durable identity, role instructions, a selected model and engine, tools, knowledge, qualifications, practical experience, project duties and an execution environment. Several employees can share weights and use the GPU sequentially. A project can remain assigned while every model is unloaded.

### Workforce lifecycle

Recruit → Assess → Synthesize → Educate → Examine → Qualify → Hire → Assign → Evaluate → Improve

### THOTH curriculum

Knowledge → Skills → Lessons → Courses → Laboratories → Examinations → Qualifications → Degrees → Professional experience

A real staffing need drives recruitment. A research engineer, instructor, examiner and knowledge engineer can be distinct roles without needing four loaded models. Teaching material can come from licensed courses, documentation, source code, research and verified failures. The instructor supplies practice and feedback. An independent examiner grades a separate unseen task. Degree labels describe internal competency in fields such as project management, systems engineering, production engineering, research or quality assurance. They confer no external accreditation or professional license.

Keep four questions separate.

| Question | Evidence that answers it |
|---|---|
| Did the change work? | Independent checks against the final behavior and artifacts. |
| Who did the work? | Recorded employee, model, engine, tools, revision and human interventions. |
| Can this employee do similar work? | Repeat performance on unseen practical tasks under relevant conditions. Reassess affected qualifications when the model, toolchain or constraints change. |
| May the employee act here? | Current project permission and mission scope. Passing an exam or being hired grants neither. |

Persistent responsibility. On a repository, issue, CI or operator event, refresh the relevant index, assess downstream impact and claim one bounded assignment. Deduplicate repeated events and serialize conflicting edits. Recover the claim after interruption. Remain idle when nothing useful changed. Record review, remediation, reassignment, promotion and retirement without discarding history.

Self-engineering. HORUS should know which executable and modules are running, reconstruct that source including authorized local changes, and compare it with the candidate and remote revisions. Inspect capabilities and resource gaps, propose useful improvements and test a separate candidate. Preserve the known-good version and database for rollback. A changed verifier cannot certify its own replacement.

How to test learning. Retrieving a past procedure changes context. THOTH instruction changes what an employee has practiced and can demonstrate. Fine-tuning or distillation changes model parameters. Evaluate each separately. Retain reliable failures, quarantine invalid evidence and exclude secrets and held-out answers from retrieval and training. A dataset export establishes no change in weights.

Scientific example. The REP7 analysis was intended to become a THOTH lab. Teach register mapping, decoder applicability, acquisition-order confounding and the difference between majority parity and decoded logical error. Examine a different, sanitized case with an independently graded conclusion. Preserve a failed hypothesis even when the analysis itself was correct.

## 5. One project across two machines

| Surface or node | Intended behavior |
|---|---|
| Node Beta · Windows and x86-64 WSL2 | Run installed Ollama models for repository work, testing, research and education. Default to one heavy model at a time on the 12 GB-class GPU. Measure available memory and runtime capabilities before increasing concurrency. |
| Node Alpha · Fold 8 and ARM64 Termux | Support offline tasks and compact terminal use. Keep Termux Ollama available. Qualify LiteRT-LM separately for native Android. Authenticate delegation to Beta and preserve local work when disconnected. |
| Terminal | Inline conversation, full-screen workbench, compact Termux and headless output should expose one session. Stream actions, diffs and tests. Support completion, interrupt without losing the session, undo and resume. |
| Android app and NEXUS keyboard | Share selected text or a task with the active project, preview an edit, insert text deliberately, review a mission and follow progress. Exclude sensitive inputs. Text insertion must never submit a terminal command automatically. |
| ISIS voice | The proposed voice design includes local streaming transcription, spoken replies, interruption, voice commands and accessibility. Camera or terminal context requires deliberate sharing. Gemini Live was a reference for interaction. No voice backend was established as the required implementation. |
| Browser IDE and computer use | Review the same work through Quantum Agent Lab. Use scoped browser controls and a Windows host bridge for real applications. Verify the resulting page, file or application state. A tool log alone cannot prove completion. |

The critical integration test is continuity. Start on Alpha, review the mission, execute on Beta, interrupt from either device, reconnect and see the same work, evidence and remaining scope. One mission must survive that sequence without a duplicate action or a second worker silently starting over.

## 6. What had and had not been demonstrated

These are historical observations from the recovered conversations and reports. The live repository, workstation, phone and benchmark results were not independently verified during reconstruction. The GitHub connection returned 404 for the project. That does not establish that the repository is missing.

### Where the implementation diverged

The December 15 source-reuse directive called for evaluating a whole working engine as well as individual subsystems. The S8 report considered whole agents, then retained src/horus/engine/ in the horus-competitive checkout and emphasized Python standard-library ports. It reported integrating Vibe file handling and checkpoints, Aider patch and lint components, and OpenCode editing hints. Those are useful assets. The report did not establish that the retained engine was the strongest starting point.

| Reported S8 result | Diagnostic tasks | Unseen tasks |
|---|---|---|
| Aider | 2/6 | 3/6 |
| HORUS S8 | 2/6 | 1/6 |
| Earlier HORUS baseline | 1/6 | 1/6 |
| Mistral Vibe | 1/6 | 1/6 |
| OpenCode | Unavailable in that setup | No result reported |
| Claude Code and GitHub Copilot | No matched result recovered | No matched result recovered |

HORUS S8 gained one diagnostic completion over the earlier build and gained none on the unseen suite. Its reported 158 passing software tests answered a different question. Inspect docs/UPSTREAM_INHERITANCE_GAP_MATRIX.md, upstream/UPSTREAM_LOCK.json and the actual imports from the installed command to identify which adaptations are still in use. Recheck setup problems in a suitable environment before excluding any candidate.

### Other engineering checkpoints

| Reported checkpoint | Engineering interpretation |
|---|---|
| A ledger repair eventually passed the original checks. An unfamiliar inventory task passed three checks but left a required regression file empty. | The quality system was right to reject the inventory result. The next proof is transfer to a different task. |
| Independent quality review detected 4 of 5 defective changes and accepted 3 of 3 correct cases. It missed an edit outside the assigned file set. | Enforce file scope in code. A reviewer can miss a violation. |
| Clean-memory comparison scored 0/6 without memory, 0/6 with memory and 1/6 with a token-matched control. THOTH scored 0/3 before and 0/3 after remediation, with 1/3 in the control. | The early single-task memory result had contaminated inputs. Neither study established a general learning benefit. |
| The HORUS-QE-01 attempt reportedly scored 26/40 against an 85% threshold. | The result was a failed exam. No credential was earned. |
| A scheduler demonstration recovered state, avoided a duplicate assignment and returned to idle. | A bounded demonstration supports the design. Full crash recovery across machines remains to be tested. |
| The editor report described PR 14 merged at 3d2230c, an installed command importing from horus-editor/src, and ongoing edits in other worktrees. | Recheck the loaded source before assuming a checkout equals the installed runtime. The live unfamiliar-task test was still pending in that report. |
| The Alpha discussions covered a Termux installation and local inference. | Native Android, LiteRT-LM acceleration, keyboard handoff, ISIS and phone-signed end-to-end execution still need separate device evidence. |

### Conflicts in the handoffs

- Two meanings of S11. The engineering benchmark compared the bare model, earlier engine, repaired engine, retrieval and THOTH. The last checkpoint found was 102 of 265 planned runs. The separate mission work addressed authorization and recovery. Mission tests say nothing about how the benchmark finished.
- Two meanings of the same requirements. The proposed EQD amendment used SYS-031 and SYS-032 for dispatcher and production engineering. The reported revision 1.1 used them for mission authorization and bridge contracts. Refer to the source and requirement title until reconciled. Preserve both functions. The recorded revision 1.1 edit kept the older filename HORUS_Master_Systems_Engineering_Specification_v1.0 (1).md under dev-logs/specs-prompts-architcecture/.
- Conflicting source reports. One report places the mission package in PR 13 at 7020481 off 7cdd1d7 and the bridge contracts in PR 15 at e15f8c5. A later account described missions already present at 7cdd1d7 with further uncommitted extensions. Check the actual Git objects, worktrees and imported modules. HMAC signing on Beta does not establish phone biometrics, an operational Antigravity adapter or THOTH-based mission routing.

## 7. Prove the improved system beats its starting point

Run the same assignment on the unchanged upstream base, current installed HORUS and improved HORUS. If the selected base and current build are identical, record that once. For a particular improvement, repeat the comparison with just that change disabled. This separates what the original agent could already do from what the new integration contributes.

Treat the prior inventory failure as practice. Then give each system the same fresh multi-file problem and only the desired behavior. Keep the evaluator and reference solution outside the worker’s context.

- Show the exact loaded source, model, worktree and preserved user changes.
- Require the worker’s new regression test to fail on the original defect for the intended reason and pass on the repaired code. Reject empty, skipped or uncollected tests.
- Have independent quality control verify the actual files, scope and destination. Return a specific failure for correction within the original mission. Record any human intervention.
- Restart, recover the assignment without replaying a completed action and accept a separate already-correct case without editing it.
- Test the same lifecycle on the Fold and workstation. Verify that an interrupted voice or keyboard interaction can resume without duplicate execution.

The proposed comparison target was 27 independently verified completions out of 30 fresh tasks. Match repository snapshots, model weights, tool access and budgets where possible. Compare complete products such as Claude Code and GitHub Copilot separately whenever their model or tooling cannot be held constant. Record unavailable systems separately from failures. Report paired wins, ties and losses, human interventions, repeated errors, regressions, elapsed time and cost. The recovered record does not show that the target was met.

The first engineering deliverable is a working build plus a short comparison that names the base revision, shows the actual call path, reproduces the original weakness and demonstrates the improvement through horus. Preserve the previous working build for rollback.

## Sources for future reconciliation

The December 16 clarification about Claude Code, GitHub Copilot, Vibe, OpenCode and Aider sets the build order in Section 1. The detailed evaluation scenarios are proposed tests. They supplement the December 14–16 conversations about Project HORUS execution, S9, the terminal, Android, ISIS and S11.

- Pasted text(20261215-154004).txt — Original source reuse directive, complete engine selection and integration requirements. See lines 9–89.
- Pasted text(20261215-132157).txt — S8 implementation decision, adapted components, evaluation setup and results. See lines 4073–4159.
- HORUS_Master_Systems_Engineering_Specification_v1.0.md — The original post-H7 proposal, product boundaries, interfaces and acceptance criteria.
- HORUS_Sprint_Execution_Plan_v1.0.md — Initial sprint allocation, self-engineering, native device and education milestones.
- Pasted text(20261215-001543).txt — Founding directive and the native THOTH decision. See lines 50–376 and 3820–3940.
- Pasted text(20261216-012526).txt — EQD roles, proposed numbering, clean-memory results, inventory defect and scientific handoff. See lines 393–516, 1310–1337, 1530–1645 and 2896–2922.
- HORUS-ENGINEERING-DIRECTIVE.md — Operator experience, source reuse, coding terminal and one approval per job.
- HORUS-ENGINEERING-DIRECTIVE-v2.md — Unseen-task test, transfer, independent acceptance and comparison target.
- Pasted text(20261216-015930).txt — Reported revision 1.1, native authorization, bridge contracts and PRs 13 and 15. See lines 73–116.
- claudework.md.txt — Benchmark conditions and interruption handling. See lines 2405–2458.
- Pasted text(20261216-022722).txt — Editor, installed checkout and pending live qualification. See lines 205–246.

## Git Mainline Policy
- Commit, merge verified work directly into `main`, push `origin/main`, and delete merged feature/claude/codex branches automatically once tests pass. Only ask approval for destructive history rewrites (`reset --hard`, force-push) or paid hardware/production spend.
