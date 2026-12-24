# Benchmark harness (generated circuits only)

These scripts produced the numbers in
[`../BENCHMARK-2026-12-23.md`](../BENCHMARK-2026-12-23.md) (generator v2),
[`../BENCHMARK-V3-2026-12-23.md`](../BENCHMARK-V3-2026-12-23.md) (generator v3) and in the
generator's calibration tables. **Never point them at the nine held-out sample
circuits.**

| Script | What it does |
|---|---|
| `run_hqp4.sh` | Runs the published level-4 solver network-free (`unshare -rn`) with a clean environment and a time cap applied through its own watchdog. |
| `run_peak.sh` | Runs the candidate from an extracted `Enigma_Peak_Solver.zip` the way its Dockerfile does (`python -B -E`, one BLAS thread), network-free. |
| `score.py` | Decodes a run's solution block and compares it with the generator's `peaked_state` (both bit orders). It also collects each solver's logged confidence: the candidate's selected-trial weight, and hqp4's top1/top2 ratio and excision stages. It prints no bitstrings. |
| `probe_measure.py` | Calls the solver's `measure_D` exactly as `mkred_multi.py` does, at a planted centre and `tau`, with the log on. It was used for the masking calibration. |
| `calib_residual.py` | v3: per mirror block, searches the masking angle so that the solver's own `mkred_multi.py`, at the planted centre and `tau`, reports an excision model error in a target band. `--measure` repeats the measurement on a finished circuit. |
| `run_v3_case.sh` | v3: one case end to end. It calibrates, generates, measures, runs both solvers on a lone copy of the QASM, and scores them. `EPS="a b"` with the target `fixed` skips the calibration. |
| `collect_v3_rows.py` | v3: collects the case directories into `results/v3/rows.jsonl` and prints the report's tables. |

Environment variables: `HQP4_SRC` and `HQP4_ENV` for `run_hqp4.sh`, and
`PEAK_SOLVER` and `PEAK_PY` for `run_peak.sh`. Each script's header lists them.
`probe_measure.py` runs with its working directory set to the solver's `hqp4`
directory and `PYTHONPATH` set to `hqp4/winner`. It imports the solver's AGPL
modules at run time and copies none of them.

```bash
python3 -I ../generator/hqp_gen.py --n 52 --seed 201 --out c/gen_n52_s201
./run_peak.sh c/gen_n52_s201.qasm runs/peak_s201 4 1800
./run_hqp4.sh c/gen_n52_s201.qasm runs/hqp4_s201 1800
python3 -I score.py runs/peak_s201 c/gen_n52_s201_meta.json peak
python3 -I score.py runs/hqp4_s201 c/gen_n52_s201_meta.json hqp4
```

## `results/`

| File | What it holds |
|---|---|
| `scores_bench.jsonl` | One line per run: both solvers on seeds 201–205 |
| `scores_acceptance.jsonl` | Both solvers on the seed-101 default and band circuits |
| `provenance_bench_s2xx.json` | What hqp4-v7's undo and excision took from each benchmark circuit, by role |
| `provenance_accept_*_s101.json` | The same for the two acceptance circuits |
| `provenance_v1_s101.json` | The same for generator v1 (seed 101), the trace behind the v2 fixes |
| `calib_concentration.json` | Every row of the concentration table |
| `circuits.sha256` | SHA-256 of each generated circuit used |
| `v3/` | The v3 benchmark's records (rows, calibration, traces, scores, hashes, host load); its README lists them |

None of these files holds a bitstring. Circuits regenerate byte-for-byte from
their seeds with `../generator/hqp_gen.py`.

All runs are `CLASSICAL_SIMULATOR`, CPU only.
