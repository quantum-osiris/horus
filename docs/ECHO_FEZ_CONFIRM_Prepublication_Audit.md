# ECHO-FEZ-CONFIRM | Prepublication audit

**22 December 2026 · Decision — hold v1.1.0 for targeted corrections.** The reported numerical finding replicates. Retain the v1.0.0 result and its original six windows. Resolve the publication controls, reduce the strength of the timing claims and close the independent-script dependency before authorizing a release.

| Evidence | Outcome |
|---|---|
| [Published v1.0.0](https://zenodo.org/records/24988612) | 37/37 downloaded. Every size and Zenodo MD5 matched. Every SHA-256 agreed with the repository receipt and source bytes. The public record listed v1.0.0 as latest. |
| [Repository revision](https://github.com/quantum-osiris/osiris-cli/tree/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c) | 89 selected files verified against their Git blob IDs. The v1.0.0 receipt matched [PR #124](https://github.com/quantum-osiris/osiris-cli/pull/124). |
| [Repository reanalysis](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/experiments/echo_fez_confirmatory/independent_reanalysis.py) | Default and `--simulate-targets` exited 0 with empty issue lists. The simulation report matched the committed JSON byte for byte. All 240 ideal modal targets matched. |
| Separate calculation | 1,440 PUBs, 368,640 shots and 430 scalar comparisons. Zero discrepancies using the published rounding sequence. |
| Original replay | Downloaded v1.0.0 numbers, PDF, TeX and four figures rebuilt byte for byte. The legacy harness needed a stub for an unused IBM import. |
| [Existing v1.1.0 candidate](https://github.com/quantum-osiris/osiris-cli/tree/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/papers/echo_fez_confirm_six_window_v1_1_0_candidate) | All 46 non-self checksums passed. Isolated paper replay reproduced all seven outputs without stubs or outside application files. Two generator runs matched all 21 generated files in the checkout. |
| Local tests | 65 passed across five focused test modules, including P1. A changed raw-count byte caused the candidate verifier to refuse replay. The offline publisher plan matched the approval card. |

## 1. Scientific result

The estimand is within-window ranking across ten fixed placements. The sample size for the bootstrap is **six windows**. A positive difference favors the echo. The primary comparator is the better of fresh calibration and static topology in each window. Fresh calibration beat topology in all six. The secondary comparison replaces fresh calibration with the frozen score.

| Window | Echo ρ | Fresh ρ | Frozen ρ | Topology ρ | Primary Δ | Secondary Δ |
|---|---:|---:|---:|---:|---:|---:|
| W1 | .660606 | .781818 | .842424 | .030303 | −.121212 | −.181818 |
| W2 | .939394 | .696970 | .769697 | .236364 | +.242424 | +.169697 |
| W3 | .830303 | .612121 | .745455 | .248485 | +.218182 | +.084848 |
| W4 | .721212 | .660606 | .830303 | .212121 | +.060606 | −.109091 |
| W5 | .963636 | .733333 | .757576 | .248485 | +.230303 | +.206061 |
| W6 | .903030 | .684848 | .660606 | .309091 | +.218182 | +.242424 |

| Statistic | Primary | Secondary |
|---|---:|---:|
| Mean Δ | +0.141414 | +0.068687 |
| Seeded 95% percentile interval | [0.024243, 0.230303] | [−0.066667, 0.191919] |
| All 46,656 ordered bootstrap draws | [0.026263, 0.230303] | [−0.064646, 0.191919] |
| Student 95% interval | [−0.010948, 0.293776] | [−0.115415, 0.252789] |
| Two-sided exact sign test | 5/6, p = .21875 | 4/6, p = .6875 |
| Two-sided signed-rank test | p = .09375 | p = .4375 |
| Paired effect size dz | .974028 | .391535 |
| Protocol interval rule | **SUPPORTED** | **INCONCLUSIVE**, descriptive |

The primary result meets the written rule. Shared placements, one processor and exchangeability assumptions limit broader inference. The other intervals and tests illustrate how sensitive the conclusion is to the method. These jobs measured same-job ranking. Prospective selection for a future job remains untested.

**Post-hoc influence check.** I removed each placement in turn and recomputed the ranks and comparator maximum. Removing ID 7 reduced the mean primary difference to **+0.022222**. The nine other omissions yielded +0.122222 to +0.200000. This identifies sensitivity to one placement. It cannot establish a hardware fault. Retain ID 7 in the reported endpoint. Echo picked the best placement in 5/6 windows versus 4/6 for fresh calibration. Fresh CZ errors alone averaged ρ = .7313 against .6303 for frozen CZ. Treat reweighting as a new hypothesis requiring untouched windows.

**Precision.** The runner rounds each window difference to six decimals before resampling. Keeping full precision gives a seeded lower endpoint of .024242424 instead of .024242500 before final display. Two post-hoc regret values also differ in the sixth decimal if subtraction precedes rounding of the cell means. Both differences disappear under the implemented order. Neither affects either verdict. Preserve the original numbers and document the sequence.

## 2. Scientific corrections before publication

1. **Timing.** [Commit 2df624e5](https://github.com/quantum-osiris/osiris-cli/commit/2df624e51dd2e75f112a1c09627f8e5b1a252b1f) reports 30 November 14:48:44 UTC. W1 submission was 14:48:57 UTC. [PR #95](https://github.com/quantum-osiris/osiris-cli/pull/95) opened on 1 December at 07:01:31 UTC, after W2. I verified the protocol blob in the commit, PR head and merged revision. The PR merged at 09:55:11 UTC, before W3. The commit workflow lookup returned no runs. PR creation alone cannot identify the PR’s exact contents at opening. The six matching protocol hashes establish consistency of the available records. Independent pre-W1 attestation remains unverified. Qualify the title, abstract opening, methods and metadata, including “fixed in advance” and the statement that the protocol never changed. The six-window protocol contains the calibration weights. The short parent protocol omits them, although the parent implementation uses them.
2. **Calibration timing.** I confirmed six distinct property timestamps, a minimum gap of 12.1953 hours and property ages of 0.2665–1.1763 hours at submission. The candidate’s 0.27–1.18 h range is accurate. CZ values came from `backend.target`, while SX and readout used `backend.properties()`. That timestamp cannot date individual parameters. Describe C3’s external coupler, harmonic centrality and eccentricity terms more precisely than “degree.”
3. **Citations.** Both corrected titles in the PDF and TeX match DataCite for [reference 6](https://api.datacite.org/dois/10.5281/zenodo.24406426) and [reference 7](https://api.datacite.org/dois/10.5281/zenodo.24407001).
4. **Data availability.** The claim that every number comes from raw counts is too broad. P1 uses a saved result and P2 is a literal in `compute_echo_confirm_numbers.py` sourced from the protocol. Both pilots are excluded. Limit the claim to W1–W6 outcomes and specify metadata and calibration inputs. Treat provider identity, key replacement, job provenance and the `HARDWARE_ATTESTED` label as archive-reported. I did not query IBM or independently attest the device.

**Suggested title**

> A 16-CZ echo probe ranked ten qubit placements modestly better than fresh calibration scores across six windows on ibm_fez

**Suggested timing statement**

> All six archived job records contain the same protocol digest. The Git timestamp precedes W1 by 13 seconds. We verified the protocol in a pull request merged after W2 and before W3. We could not independently establish that the protocol was fixed before W1.

## 3. Reproducibility and release controls

- **Missing input.** I reconstructed the exact candidate layout. The bundled `independent_reanalysis.py` exited 1 because `experiments/echo_fez_staged/echo_fez_calibration_snapshot.json` was absent. Adding only the [pinned snapshot](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/experiments/echo_fez_staged/echo_fez_calibration_snapshot.json) restored the exact report. Its SHA-256 is `df7a01b97598e9c525d1386a3f7f1ad46e89611191182ee8f6490269f74f23d1`. All ten placement rows are identical in the sanitized manifest. My separate calculator reproduced the same results directly from that manifest. Include the snapshot for full hash verification, or explicitly separate a manifest-only mode from snapshot verification. If adding it, update the 47-file count, manifest, tests, checksums, metadata and card together.
- **Input validation.** The bundled checker rejected six of ten damaged fixtures. It returned success with zero issues on an extra PUB, a negative count offset by another bin, a malformed bitstring and a mismatched job identifier. I updated the disposable count digests when testing semantic validation. The malformed key appeared in a diagnostic counter only. The separate checker rejected all ten. Require exact index sets, nonnegative integers, five-bit keys and job identity equality. The original data passed these checks.
- **Environment reporting.** The locked run used CPython 3.14.4, NumPy 2.5.5, SciPy 1.18.1 and Qiskit 2.6.2 on Linux x86-64 with hash-verified wheels. A second run with only Qiskit changed to 2.6.3 returned `REPRODUCED` and `matches_lock=false`. Gate a strict release check on both output equality and the lock result. The reconstructed environment cannot establish the exact historical installation.
- **Legacy checksums.** The v1.0.0 list includes the legacy publisher and metadata, which were absent from the upload. It omits the uploaded renderer and itself. All receipt entries matched. Preserve the old record. The v1.1.0 plan keeps 24 files, removes 13 inherited entries from a future draft and adds 23 files, yielding 47. No draft was created.

## 4. Credential and publisher findings

| Priority | Verified behavior | Required correction |
|---|---|---|
| High | In [the publisher](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/scripts/publish_echo_confirm_v1_1_0.py), `http_call` interpolates the URL and up to 800 response characters into an error. All three mocked responses containing a synthetic marker echoed it. Normal token diagnostics passed. | Emit only allowlisted operation labels, HTTP status and safe identifiers. Test exception paths. No real token disclosure was observed in this test. |
| High | Changing the title in memory changed the metadata digest while leaving the accepted checksum approval value intact. `publish` checks file inventory without comparing remote metadata. | Bind both the file inventory and exact deposit metadata to approval. Recheck the draft’s metadata, parent and files immediately before publication. |
| High | The [credential producer](https://github.com/quantum-osiris/osiris-cli/blob/283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c/osiris_cli/ibm_credentials.py) still emits a 16-hex prefix for environment tokens and key-file bytes. The historical publisher logged a length and digest prefix with synthetic inputs. | Stop emitting stable credential derivatives. Keep the old publisher frozen. Review historical exposure privately and decide whether affected credentials need rotation. |
| Medium | The public export helper filters derived fields. Plain synthetic secret fields survived. The staged manifest and pilot export retain a credential filename and creation timestamp. | Allowlist public fields, remove unnecessary provenance identifiers and reject unexpected secret-bearing fields before packaging. |
| Medium | The local card says no publisher exists and describes a different token source. The retry guard omits `draft_incomplete`. | Regenerate the card from corrected source. Resume or reconcile an incomplete draft before authorizing another. |

**Existing payload.** All 14 credential-derived values across nine JSON derivatives were replaced. The other fields were equal. The export manifest documents eight inputs. The regenerated numbers file accounts for the other six replacements. Four distinct historical markers were present across staging, pilot and windows. These represent token or file digests and cannot establish a count of active keys. None appeared in the 47 candidate files, checked PDF streams and metadata, decompressed counts, approval card, candidate metadata or dry-run output. This targeted scan cannot rule out every secret encoding. The public v1.0.0 history remains accessible.

## 5. Scope and evidence

This was a computational replication against pinned GitHub files and downloaded public artifacts. I had seen the reported values before writing the independent calculator. It imports no repository calculations and derives the scores before the separate comparison step. It validates the QPY measurement mapping, the static graph design, exact count totals and timestamp consistency. The raw device calibration service and original WSL environment were outside this check.

All executions used disposable copies with clean environments and blocked sockets. The original source inventory was checked again. No IBM access, real credential use, Git mutation, external write, draft, publication or key rotation occurred. The companion verification kit contains the independent code, comparison results, per-window data and test evidence. It is separate from the publication payload.
