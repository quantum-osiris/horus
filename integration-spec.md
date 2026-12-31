# Fitting into HORUS

Read against main b93c612 on 29 Dec 2026. Paths are under `src/horus/` unless they start with a folder of the repository.

| Needed capability | Existing part | What was needed | Gap | Change | Interface | Verification |
|---|---|---|---|---|---|---|
| Corpus ingestion | capture.py, inbox_captures.py, proposals/intake.py | read logs of 100,000+ lines and say what is missing | existing readers take one paste or one capture | new devlog/source.py | source.read(path) | test_devlog.py; every line accounted for |
| Conversation parser | none for foreign logs; sessions.py holds HORUS sessions | split copies from seven tools into turns | absent | new devlog/parse.py | split_turns, breaks from a reader | one test per format |
| Forward and backward reading | none | no later knowledge in the forward record | absent | new devlog/intent.py, reconcile.py | records, backward | test that a later line never enters an earlier record |
| Intent reconstruction | proposals/planner.py plans one live request | one checked record per logged prompt | the planner extracts and refines requirements of one live paste with a local model; it does not read a conversation or what came later | new schema horus.devlog.intent-record | intent-record.schema.json | 191 of 191 records match |
| Prompt preprocessing | proposals/intake.py redacts and splits typed words from pasted text; proposals/planner.py extracts per chunk | find limits, permissions and unknowns | permissions in one prompt that contradict each other are not listed | new devlog/intent.py | authority, unknowns | tests with contradicting pastes |
| Response analysis | quality/ checks HORUS's own work | say only what the reply shows | cannot judge a foreign log | devlog marks RESPONDED_NOT_GRADED | reply status | test that no log yields VERIFIED |
| Prompt postprocessing | proposals/planner.py critiques and refines a live plan | a clearer prompt that adds no permission | works on a plan to run, not on a prompt to reuse | new devlog/refine.py, to_intake | bundle.to_intake | test that intake treats it as pasted evidence |
| Refinement limit | quality/bounded_loop.py (code improvement with freeze and regression gates) | three rounds, stop on no gain | it judges code by commands, not a text | own small loop, limit 3 | refine.MAX_ROUNDS | limit, no-gain and reject tests |
| Knowledge extraction | memory/service.py, gaps/analyzer.py | capabilities with evidence | nothing brings entries from old logs | registry stays a file; saving to memory is a later, approved step | notes.capabilities | class rejected without a check |
| Architecture reconciliation | proposals/planner.py reconciles chunks of one paste | pairs of conflicting statements across logs | absent across logs | devlog/reconcile.py | contradictions | rule tests plus reader entries |
| Provenance | engine/bridge_receipts.py (canonical JSON) | digest of every input and stage | none; reused | calls jcs_dumps | manifest.json | verify detects a changed byte |
| Verification | quality/acceptance.py, quality/verifier.py | outcomes checked outside the log | none; reused | no second verifier | horus run --accept-with | stays with HORUS |
| Model-independent execution | inference/, engines/ | a model may propose a rewrite | none; reused | optional hook, off by default | refine.model_improver(chat) | tested with a stand-in, not a real model |
| DNA-Lang | AGILE/triage.dna; dnalang-core parser | steps and limits as a checked file | HORUS does not run system-v1 | AGILE/devlog.system as specification | dnalang system check | exit codes in 5-dnalang/parser-output.txt |
| Command | cli.py optional modules | one entry in the existing CLI | none | one line added | horus devlog | help and exit-code tests |

## What stays with HORUS

Approval, execution, verification, memory and model choice. The log reader has no runtime of its own, starts nothing, and writes only to the folder named with `--out`.

## Plan

| Step | Result | State |
|---|---|---|
| 1 | Reader, schema, template, command and tests as one patch | GENERATED; tests executed on a clean checkout |
| 2 | Pull request on HORUS | waits for the operator's yes |
| 3 | Read native transcripts from Node Beta (DL-03) | PROPOSED |
| 4 | Warn about a paste that contradicts the typed line (DL-04) | PROPOSED |
| 5 | Compare a local model with the rules on 20 fixed prompts (DL-06) | PROPOSED |

Undo: revert the one commit. No database, setting or stored record changes.
