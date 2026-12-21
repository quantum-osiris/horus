# Instructions for HORUS project management agents

Treat this folder as an offline example. Read the active checkout's instructions and open stories first. Map the five proposals in `backlog.json` onto existing work by experiment, arm and objective. Carry the original IDs as references. Do not launch a second scheduler or copy the pending stories straight into a live queue.

## Work a story

1. **Plan.** Bind a stable request ID to the project, requirement revision, circuit or experiment document, acceptance checks, allowed paths and budget. Freeze a digest of those values. Return the existing task for an identical retry. Report a conflict if the same ID carries a different payload. Require an intent ID before scheduling.
2. **Assign.** Confirm dependencies and a single active owner. Record which implementation, fixture and reviewer are independent. THOTH qualification, if available, identifies an eligible worker. The worker cannot accept its own change.
3. **Implement.** Establish a failing control and a passing control. Change only the assigned paths. Keep the originals and frozen expectations. Capture the candidate digest, environment, command, exit code and raw diagnostics.
4. **Review.** An independent verifier compares against the frozen controls and maps each required check to its evidence. Record incomplete coverage as INDETERMINATE. Request the missing review, retaining the worker receipt. A change to behavior, mandatory status, compiler, artifact or oracle reopens the affected requirements.
5. **Resume.** Store a checkpoint after each bounded increment with task ID, parent digest, current candidate, last completed action, remaining checks and rollback location. On restart, compare the current state before resuming. Run unrelated unlocked work while another task waits. After a possible external effect, reconcile before any retry.
6. **Report.** Keep the implementation outcome, independent review, experiment status and claim decision distinct. Escalate only at an actual permission boundary. Respect any repository-specific checkpoints. This example grants no network, service, credential or hardware access.

## How to use the two agent files

`plan.dna` is a dialect E document. Use the existing `osiris-cli/dna_lang.py` validator and compare its content ID with `expected/versions.json`. Its constraints are declarations. File hashes in the run sheet and integrity list identify the separate circuit inputs.

`advice.dna` is a strict 0.5 regulator. Supply a fresh snapshot of all six numeric bits. The adapter should reject missing fields, booleans, non-binary numbers, inconsistent combinations and stale receipt digests before use. The 64-row test checks raw priority logic, including contradictory input combinations. It does not implement the adapter, authenticate inputs or dispatch tasks.

| First condition met | Advisory output | Agent response |
|---|---|---|
| No current binding | INSPECT | Identify the project, intent and candidate. |
| Bound, inputs unacceptable | RECONCILE | Repair conflicts or restore missing prerequisites. |
| Inputs accepted, no run | RUN_OFFLINE | Select the authorized local test command. |
| Local checks failed | REPAIR | Reproduce the failure and return the smallest repair. |
| Review incomplete | REQUEST_REVIEW | Preserve the run and list missing independent evidence. |
| Review complete with a failure | REPAIR | Open a correction tied to the failed requirement. |
| All six inputs true | REPORT_OFFLINE | Report bounded offline results. Hardware authority remains zero. |

Input order is `bound`, `inputs_ok`, `has_run`, `checks_ok`, `review_complete`, `review_passed`. A dispatched action must still pass HORUS's existing execution checks.

## Acceptance evidence

For each requirement, attach one record with revision, case ID, candidate digest, check family A-J, expected output, observed output, tolerance, verdict, reviewer, command, exit code, timestamp and artifact digest. Each row receives PASS, FAIL, NOT_RUN or justified NOT_APPLICABLE. A dependency can close only for the same candidate and required scope. Missing mandatory checks keep acceptance open.

For Node Alpha, start with the standard-library replay on the unpacked packet. On Node Beta, use the pinned source replay and the independent project environment. Record results separately. Match digests before comparing runs. Never pool repeated executions on the same inputs as new trials.
