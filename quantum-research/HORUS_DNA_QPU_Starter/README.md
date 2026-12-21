# HORUS circuit qualification examples

Use the prompt in `HORUS_DNA_QPU_Agent_Prompt.md` to assign the work. These examples give the receiving agent an independently checkable first increment. They are review candidates outside the product trees. Keep the existing 141-reference corpus intact. The optional replay uses the two local source trees only when explicitly requested.

## Reproduce

Unpack in a fresh directory. From the folder that contains this file, run the standard-library check with Python 3.10 or newer.

```bash
python3 -I -B verify.py
```

On Windows use `py -3 -I -B verify.py`. Add `--details` for every predicted and observed distribution. The default checks file integrity, replays ten emitted OpenQASM programs and checks three mutations. It reports compiler and agent checks as NOT_RUN. To also exercise the pinned Python modules from trusted local checkouts on WSL2, use the following command if the paths match.

```bash
python3 -I -B verify.py --sources "$HOME/src/quantum-osiris/dnalang-core" "$HOME/src/quantum-osiris/osiris-cli"
```

The optional path refuses different module bytes. It reads the listed files and executes the matching Python sources in this process, bypassing package initialization. Use trusted checkouts only. The file list checks consistency within this packet. It carries no external signature. To test a newer compiler, create a separate comparison with its own version record and retain these expectations.

## What ran

The recorded comparison used CPython 3.12.16 on Linux, selected [dnalang-core files](https://github.com/quantum-osiris/dnalang-core/tree/65a5e5a007220a8487790ec35a6f55fa21a47919/dnalang) and the [dialect E compiler](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/dna_lang.py). Module hashes and the document content ID are in `expected/versions.json`. No compiler or third-party Python package is bundled.

| Check | Observed scope |
|---|---|
| Strict circuit front end | 10/10 parsed, passed semantic checks and IR validation, and emitted matching OpenQASM 3 bytes |
| Independent ideal comparison | 10/10 distributions match at total variation distance at most 1e-10. Maximum observed about 3.33e-16 |
| Negative controls | All three changes detected. Reversing the Y-arm phase and swapping two destinations each gave TVD about 1. Removing one parity coupling gave TVD 0.5 |
| Experiment document | The dialect E compiler validated `agent/plan.dna` and produced the recorded content ID |
| Advisory regulator | All 64 binary snapshots produced exactly the expected advisory signal with no other effects |
| Outside this run | Full package initialization, full repository suites, target mapping, scheduling, noise, timed pulses, service integration, independent human approval and device runs |

## How to read the examples

- `circuits/` contains ten new strict 0.5 examples. `emitted/` contains the corresponding unoptimized logical OpenQASM. The verifier deliberately supports only the flat, terminal-readout subset used here. It starts from zero and cannot certify general equivalence.
- `ghz4_phase_*` uses four phase rotations, inverse entangling gates and X or Y analysis on q0. Signs can be invisible to X. Never use Z populations alone to claim coherent GHZ preparation.
- The six repetition cases build on the existing [distance-5](https://github.com/quantum-osiris/dnalang-core/blob/65a5e5a007220a8487790ec35a6f55fa21a47919/research_library/expert/rep5_syndrome_x2.dna) and [distance-7](https://github.com/quantum-osiris/dnalang-core/blob/65a5e5a007220a8487790ec35a6f55fa21a47919/research_library/expert/rep7_syndrome_x3.dna) preparations. They fill the six internal single-X positions absent at that revision. Only these added positions were exercised here. Recheck the baseline arms separately.
- The syndrome uses qubits d through 2d−2. Each adjacent bit pair contributes its XOR. A coherent preparation gives two complementary data strings with identical syndrome and equal probabilities. With q0 least significant, `rep5_syndrome_x1` should yield `001100010` and `001111101`, each with probability 0.5. A single round does not establish logical error suppression.
- `observations/isolated_replay.json` records the detailed ideal run. `run_sheet.json` is deliberately incomplete. The target, schedule, hardware shots and estimated cost remain unknown. No execution authority, provider request or hardware evidence is included.
- `agent/AGILE.md` explains the proposed backlog and advisory policy. `DIRECTOR_REVIEW.md` traces the design constraints to concrete failure cases. No files in this example update the active queue, policies or evidence ledger.
