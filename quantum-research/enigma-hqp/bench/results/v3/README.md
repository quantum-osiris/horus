# v3 benchmark results (2026-12-23)

Generated circuits only, `CLASSICAL_SIMULATOR`. No circuit, label or answer bitstring is
stored here. Every circuit regenerates from its seed and masking angles (`rows.jsonl`), and
`circuits.sha256` holds the SHA-256 of the QASM each solver was given. The report is
[`../../../BENCHMARK-V3-2026-12-23.md`](../../../BENCHMARK-V3-2026-12-23.md).

| File | What it is |
|---|---|
| `rows.jsonl` | One row per case, written by `bench/collect_v3_rows.py`: seed, angles, calibration and measured excision errors, exact top-1 and ratio, zero-CZ collapse, the mask-deletion bound and the measured mask-free Hamming, and both solvers' scores (Hamming, wall time, CZ left, readout; hqp4-v7's rounds, MPS stage and any long-cap rerun) |
| `calib/<case>.json` | The masking-angle search (`bench/calib_residual.py`): every probe's angle, verdict and model error |
| `measure/<case>.json` | The same measurement on the trained circuit, at the planted centres |
| `traces/<case>.json` | `generator/trace_provenance.py` on hqp4-v7's run: CZ by role after each stage. Missing for `B_2e-4_s312`, `B_1e-3_s312`, `B_5e-3_s311` and `B_5e-3_s312`, where the tool's replay of the cuts did not match the solver's circuit and it stopped |
| `scores/<case>_peak.json`, `scores/<case>_hqp4.json` | `bench/score.py` output for each solver |
| `scores/<case>_peak_trials.json` | The candidate's trials (profile, CZ left, local loss, readout, weight), without its answer |
| `scores/<case>_hqp4_cap14400.json` | hqp4-v7 reruns with the validator's 14,400 s cap, each as the only benchmark job: seed 305 (`A_s305`) and seed 311's 2e-4 circuit (`B_2e-4_s311`) |
| `hqp4_console/<case>_<run>.txt` | hqp4-v7's console lines (its log masks bitstrings), local paths shortened, trailing whitespace removed |
| `regen_check.json` | Every circuit regenerated with the committed generator and compared byte for byte |
| `circuits.sha256` | SHA-256 of each case's QASM and tag file, as given to the solvers |
| `tool_hashes.txt` | SHA-256 of the generator and bench scripts used, with the times they changed |
| `host_load.log` | Load average, CPU and memory pressure and swap, once a minute from Regime B on, through seed 305's rerun |
| `host_load_B_2e-4_s311_cap14400.log` | The same, plus available memory, during seed 311's rerun |
| `validation_n20.json` | The six exact n = 20 checks |
| `calib_concentration.json` | Core concentration, layer 1 band-trained against frozen |

Case names: `A_s<seed>` (Regime A), `B_<target>_s<seed>` (Regime B sweep),
`Bx_eps0.6_s311` (masks fixed at 0.6 rad), `B_core160_s311` (160-CZ core).

`<work>/` in the copied text stands for the scratch directory the runs used, and `<retry>/`
for the private directory of seed 311's rerun.
