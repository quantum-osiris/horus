# HORUS S11 benchmark: preregistration

Written before any benchmark task was authored and before any benchmark run. The freeze record
(`FREEZE.json`) pins this file, the engines, the harness, the analysis script and the tasks.

## Question

Does the repaired HORUS engine complete more engineering tasks than the same local model used
without it?

## Conditions

| ID | Meaning |
|---|---|
| A | Unassisted: one completion containing the task and every repository file |
| B0 | HORUS engine as committed at `d0345ee`, before the S11 repairs |
| B | HORUS engine with the S11 repairs |
| C | B plus lessons retrieved for the task at hand |
| D | C plus the THOTH horus-qe-01 public lesson summaries |

All conditions use `agy-qwen3-8b-16k:16k` at the digest in each receipt, temperature 0.1, 16,384
context, 4,096 output tokens per completion, thinking off. One attempt per task per condition, never
retried. Engine conditions get at most 12 turns and 40 minutes. Task order, and condition order within
each task, are shuffled with seed 20261215.

An interrupted benchmark resumes by skipping runs that already have a receipt; a run cut off before its
receipt was written starts again from a clean copy. The analysis is run once, after every task has all
five conditions.

## Population

At least 50 new tasks across Python, TypeScript, Kotlin, quantum SDK integration, security and
governance, repository maintenance, statistical analysis and multi-file repair.

Task admission, checked by machine before the freeze: the reference solution passes every held-out
test, and the untouched repository fails. Every behaviour a held-out test checks must be stated in the
instruction or shown in the repository.

## Outcomes

- **Primary:** verified completion. All held-out tests pass in a clean, network-less sandbox, with
  protected files restored first.
- **Primary comparison:** B minus A, paired by task.
- **Secondary comparisons:** B minus B0, C minus B, D minus C. Holm-adjusted across the three.
- **Descriptive only:** tokens, turns, false completions (the engine reports a passing check but the
  held-out tests fail), protected files changed, results per domain.

## Analysis

Exact two-sided McNemar test, and a 95% percentile bootstrap interval over tasks (10,000 resamples,
seed 20261215). `analyze.py` works only from receipts and recomputes every receipt hash.

Infrastructure failures (model server or harness errors) count as failures in the main analysis. The
same comparisons are repeated without the affected tasks as a sensitivity check.

| Verdict for a comparison | Rule |
|---|---|
| SUPPORTED | difference at least +10 points and interval entirely above 0 |
| REGRESSION | interval entirely below 0 |
| INCONCLUSIVE | anything else |

A component is not proposed for admission unless its comparison is SUPPORTED. Every result is reported,
including negative ones.

## Known limits, stated in advance

- **Power is low.** With about 50 pairs, only differences of roughly 20 points or more are likely to be
  detected. INCONCLUSIVE does not mean "no difference".
- **Latency is not compared.** Another local agent shares the same Ollama model during the runs, so
  wall-clock time mostly measures queueing.
- **The task author also wrote the S11 repairs.** The engine is frozen before any task is written and is not
  changed afterwards, but independent authorship would be stronger.
- **Recurring-error reduction is not measured.** The ACT-04 recurrence metric matched keywords such as
  `str` and `type` in log lines; it is not valid evidence and is not reused.
- **Operator interventions are zero by design.** The harness never intervenes, so this benchmark cannot
  show a reduction in them.
- The repairs were developed on the five ACT-04 tasks. Those are excluded from this population.
