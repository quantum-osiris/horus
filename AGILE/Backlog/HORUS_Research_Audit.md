# HORUS research audit | 20 December 2026

**Decision** — Suspend quantitative τ-phase claims derived from the affected histograms. Retain the Marrakesh dynamical decoupling result as a within-job observation. Preserve the null outcomes. Continue independent circuit and interface development.

## Scope

The 20 current ZIP files represent 9 distinct byte streams. The repeated groups are Marrakesh ×4, RO06/07 ×4, XTOP005 ×4 and workloads ×3. Recursive inspection recorded 620 member-file occurrences, 8 directory entries and 278 byte-distinct member files. There were no traversal failures. The separate earlier dnalang-quantum-corpus-v1.0.zip supplied the comparison data. No uploaded code was run, no provider was contacted and no hardware identity was authenticated. Format-level checks do not constitute a semantic review of every paper, program or binary.

## 1. τ-phase reconstruction

The evidence manifest and job_inventory.csv describe 103 identifiers. The CSV matches all 103 earlier result filenames and sizes. All CSV backend fields are blank. The Zenodo ZIP contains 50 raw result files, 20 of which match the corpus by ID and bytes. Only 17 of the 83 analyzed IDs have results inside that ZIP. The earlier corpus provides all 83. Claims based on 580 observations need a separate crosswalk defining the observation unit.

| Check | Outcome |
| --- | --- |
| Earlier hardware_analysis_results.json | All 83 stored histogram totals disagree with the shot field in the later analysis for those IDs |
| Zenodo hardware_analysis_results.json | All 83 totals match their stated shots. All 83 histograms differ from properly decoded data |
| Reproduction of the defect | 83 of 83 archived histograms matched exactly, including all 17 with embedded results |
| Independent correction | Two readers agreed on all 83 selected register histograms |
| Selection rule in analyze_existing_hardware.py | Score above 0.5 selected ten records spanning six 2-bit, one 3-bit and three 5-bit registers |

The archived script reads a decompressed NPY file from byte zero, including its header. It also accumulates the bytes in little-endian order. To reproduce the wide-register output I modeled a signed 64-bit accumulator with sign extension for the 127-bit records. This is an empirical reconstruction of the saved results. It does not identify the original runtime version. The loop overwrites the previous c register as it walks publications. In 22 cases the matched c register came from a publication index above zero.

The correction reads the NPY header and declared matrix, enforces uint8 shape, checks padding, and unpacks big-endian rows. A second implementation used NumPy load with pickle disabled and unpackbits. Both used the same publication and register so the comparison isolates decoding. The corrected proxy in tau_comparison.json mirrors the old estimator only for diagnosis. Wider registers use all-zero probability in that estimator. Restore the experiment-specific measurement definitions before estimating any effect.

### Three records named AIDEN_BELL_STATE_PROD

| Job | Stored even parity | Decoded even parity |
| --- | ---: | ---: |
| d45gaut63mfc73a701ug | 0.960938 | 0.974609 |
| d45gb3mn7jjs73bsk390 | 0.954590 | 0.967285 |
| d45gbb9me48c73d75490 | 0.963379 | 0.977051 |

P(00)+P(11) estimates Z-basis even parity. An equal incoherent mixture of 00 and 11 yields parity one as well. Estimating the Φ+ projector requires additional information, for example (1+XX−YY+ZZ)/4. The three named records all have archived phases above 0.5. Under the saved split, those three alone have no aligned comparison group. Selecting by measured outcome further biases an effect estimate.

The analysis code uses 46 µs, the manifest text gives 46.3 µs and the prediction document gives φ⁸ ≈ 46.978714 µs. The appendix marks 1−φ⁻⁸ > 0.99 as passing. Its actual value is 0.9787137637, which fails that assertion. Arithmetic checks alone cannot validate a physical bound. The claimed 10.09σ remains unsupported by this reconstruction. This audit leaves the physical hypothesis open.

### Integrity exceptions

- The older τ package matches 32 of 34 listed hashes. Both analyze_existing_hardware.py and hardware_analysis_results.json differ. The Zenodo package matches 101 of 101 listed hashes. A matching checksum can preserve an incorrect calculation.
- Strict JSON checks found a truncated tau_alignment_statistics.json and an Infinity value in MASTER_EVIDENCE_MANIFEST.json. Both occur in multiple packages. The file named quaternion_to_crsm_notebook.ipynb starts as Markdown and fails notebook JSON parsing.
- Before retesting, freeze the target by circuit, register and basis independently of outcomes. Specify a single period, time origin, clock precision, phase assignment and inclusion rule. Preserve all publications. Report separate backend and session estimates with blocked controls and holdout data.

## 2. Marrakesh dynamical decoupling

Job dau0q3qhcrkc73durtgg contains 20 eight-bit count tables of 512 shots each, totaling 10,240 shots. For each table, weight each outcome by its zero-bit fraction and count. Average the two replicates per condition and duration. All ten means and all interval endpoints reproduce. The manifest hash, serialized counts hash and adjacent ledger links agree. The ledger implementation required to authenticate each entry and the complete transpiled circuits were unavailable in this ZIP.

| 32 µs condition | Mean survival | Gain over simultaneous XY4×2 |
| --- | ---: | ---: |
| Idle | 0.594482 | −0.239746 |
| CPMG8 | 0.834351 | +0.000122 |
| Simultaneous XY4×2 | 0.834229 | 0 |
| Staggered XY4×2 | 0.899658 | +0.065430 |
| Staggered XY8 | 0.899780 | +0.065552 |

Both staggered arms clear the stated numeric thresholds of +0.15 over idle and +0.02 over simultaneous XY4×2. The published bootstrap endpoints equal the minimum and maximum of two replicate values in each cell. For two values the resampled mean has only three possible values. These intervals cannot characterize drift between sessions. The two staggered means differ by 0.000122, equivalent to one zero-bit observation across the two 512-shot, eight-wire tables. Retain the within-job separation and defer ranking the staggered protocols until matched independent repeats.

## 3. Other evidence

| Package | Recomputed scope | Disposition |
| --- | --- | --- |
| RO06 | 24 job IDs, 144 tables of 2,048 shots. All six listed hidden-fault error rates match to reporting precision using alternating zero/one preparations | Retain the six observations. The archived majority condition failed. Threshold selection and complete discovery of hidden faults were not independently rerun |
| RO07 | Three lock, QPY and receipt links matched. All 108 tables conserved 2,048 shots. All 57 mean rates across 19 wires and three conditions matched within 1e−10 | Use measured-set order for isolated measurements and physical indices for full width. Archived R1 and R2 are unsupported. No independent p-value reproduction |
| XTOP005 | QPY hash and job identity links agree. 216 tables × 1,000 shots. Eight point estimates agree within 0.0000021 using rounded F_used cells | At depths 1 and 3 the archived DD tests H2 and H3 pass, H1 and H4 do not. The contrasts use the supplied cells. Tomography, postselection and adjusted p-values remain unverified |
| QEC v1.2.0 | 23 of 23 hashes matched. Three distinct seed labels × 2,000 equals 6,000 trials per point | Archived simulation only. At base p=0.01 active-cycle failure is 0.1515 against 0.080333 unencoded. The lower conditional 0.048691 comes with acceptance 0.547667. No hardware inference or benchmark rerun |
| Workloads | Nine completed records and one cancelled job. The latter has an empty result. One completed record decoded as a typed sampler. Eight v0.2 Boolean payloads match the declared packed bit lengths | Preserve the cancellation. Verify bit packing and circuit mapping before deriving statistics from the eight payloads |

At 20 µs the XTOP005 recorded bare DD gains are 0.121667 and 0.176333. The corresponding encoded DD gains are 0.135407 and 0.101635. These compare DD to idle within each encoding choice. They cannot by themselves establish an encoding advantage.

## 4. HORUS engineering handoff

1. **P0 · Results ingestion** — Freeze the 83 affected cases as regression fixtures. Require exact histogram agreement with header-aware decoding, including wide bits, multiple publications and malformed input rejection. Preserve original records with explicit supersession links.
2. **P0 · Research reporting** — Separate shot conservation, decoder agreement, observable validity and independent replication. Prevent a passing conservation check from releasing a quarantined result. Bind each claim to source hash, job, publication, register, basis and analysis version.
3. **P1 · Verification** — Resolve the two stale checksums, malformed documents, missing backend crosswalk and ledger implementation. Rebuild XTOP005 cells directly from the raw tables using the frozen decoder and acceptance rule.
4. **P1 · Experiment design** — Freeze the primary DD comparison, independent session count and uncertainty method before replication. Keep τ-phase analysis exploratory until the acquisition and observable definitions are resolved.

## Offline rerun

Unpack HORUS_Audit_Evidence.zip into a fresh directory. Supply the original upload directory and the earlier corpus archive. Copies are matched by SHA-256, independent of the local names. Running the script regenerates the derived JSON files in its working directory. The original ZIPs are read only.

```bash
python3 -B recheck.py /path/to/uploads /path/to/dnalang-quantum-corpus-v1.0.zip
```

Tested with Python 3.12.16 and NumPy 2.3.5. inventory.jsonl tracks this upload batch and prior.jsonl tracks the earlier reference. format_checks.json maps member digests to format checks. tau_comparison.json contains the per-job comparison. register_index.json provides decoded marginal digests. summary.json contains the campaign checks. File hashes bind bytes only.
