# HORUS S11 benchmark: amendment 1

Amends `PREREGISTRATION.md`, which is unchanged. Written before any run of the new engine on the
benchmark suite. `FREEZE-3.json` pins the files that now apply.

## Why

The first benchmark run (`runs/bench1-superseded`) was stopped after 25 of 265 runs because the operator
directed engine changes after the first freeze. `analyze.py` was never run on it. The progress lines of
those runs were seen: completion flag, hidden-check count, turns and final state. Its results are not
evidence, and are not merged with the new run.

## What changed

| Item | Before | Now | Reason |
|---|---|---|---|
| Engine for B, C, D | working tree on `b52c214` | commit on `sprint/s11-engine-verification`, named in `FREEZE-3.json` | Operator instruction |
| `check_behavior` | could fall back to the host without `bwrap` | runs only inside `bwrap`, 30 s limit | Operator instruction |
| Early process exit in a check | counted as a pass | counted as a failure | Defect found in review |
| Objective that says input must be rejected | gate needed a named error type | gate needs at least one `raises` case | Operator instruction |
| Overwrite guard | new file under 50% of old size | old file at least 500 characters, and a lost top-level definition or under 35% | Operator instruction |
| Lessons in C and D | pasted into the objective | passed with `--context-file` | Lesson wording such as `KeyError` was being read as a task requirement, which confounded C−B and D−C |

Unchanged: the question, conditions A and B0, model, sampling options, turn and time limits, seed, all 53
tasks and their held-out tests, outcomes, analysis and verdict rules.

## Added limit

The original order was engine first, tasks second. That no longer holds: the suite existed, and its author
had seen 25 progress lines, when these changes were made. The changes come from the operator's instruction,
a code review and the five development tasks. No suite file or suite transcript was opened while making
them. Independent authorship would still be stronger.
