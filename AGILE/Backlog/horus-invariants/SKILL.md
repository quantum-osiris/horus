---
name: horus-invariants
description: Turns standing operator instructions into checks that fail by themselves, with a ready checker for protected tests, verified-success receipts, the right Python interpreter, raw model calls and secret paths. Use it before and after any HORUS or OSIRIS engineering task that changes code, whenever about to report that tests pass or a task succeeded, and whenever the user repeats a rule ("don't delete tests", "use the venv", "never read .env", "go through ModelRouter") or asks to make a rule enforced instead of remembered.
---

# HORUS invariants

A rule repeated in chat is a rule that depends on memory. Run it as a check instead, and report the check's result, not your own opinion of the work.

| Instruction | Check | Command |
|---|---|---|
| Do not delete or weaken security tests | Protected files hashed, test count floor, skip ceiling | `lock`, then `check` |
| Never say VERIFIED_SUCCESS if tests fail | Receipt binding the tree, the locked tests and the exit code | `verify` |
| Use the venv Python | Interpreter must be a venv that imports what is needed | `preflight` |
| Do not bypass ModelRouter | Static scan for HTTP to model endpoints | `scan` |
| Never read or print keys | Path denylist, also through symlinks; children get an allowlisted environment | `path` |

`G=~/.claude/skills/horus-invariants/scripts/guard.py`, and `PY` is the project's venv interpreter. It needs `pytest`, plus `rfc8785` or an installed HORUS (run `$PY $G ...` so its canonicalizer is found).

1. **Before editing**, keep the lock outside the repository: `$PY $G lock --repo R --python $PY --pythonpath src --out ~/.horus/locks/<task>.json`. Add `--protect GLOB` for other files that must not change.
2. **Before reading an unfamiliar file**: `$PY $G path --repo R FILE`.
3. **After editing**: `$PY $G scan --repo R --allow <transport dir>`.
4. **Before saying it works**: `$PY $G verify --repo R --python $PY --pythonpath src --manifest ~/.horus/locks/<task>.json --out ~/.horus/locks/<task>.receipt.json`.

Report success only when the receipt says `VERIFIED_SUCCESS`, and only for the tree digest it names: any later edit needs a new run. If a check refuses, say which rule and why. Do not edit the lock, the checker or the protected files to get past it; if a protected test really must change, the user decides, and a new lock is made.

## What this does not stop

Running a check yourself is discipline, not enforcement. Whoever can edit the lock or skip the step can get past it. It is enforced only when something the agent cannot write to runs it: CI, a Claude Code hook, or the HORUS job supervisor after the job's sandbox has closed. Also:

- Code under test runs inside the test process and could forge the test report.
- The scan finds literal addresses only; an address assembled at run time gets through.
- The path check is a denylist and catches known secret names only.

## Adding a rule

When the user repeats a new rule, add a subcommand that fails closed, a test in `scripts/test_guard.py` that tries to break it, and a row above. If no program can decide it, say so rather than writing a check that only looks like one.
