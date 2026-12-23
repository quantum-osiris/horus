# HORUS Engineering Takeover v2 — Phase H Preregistered Research Portfolio

**Date (UTC):** `2026-12-22`
**Execution Spend:** **`$0.00`** (`0` paid API calls; H1 and H2 executed locally under `IDEAL SIM`; H3 held deferred pending operator approval)
**Preregistration Lock (`horus/reports/prereg/prereg_lock.json`):** `3555bca28040cad96855ec9a45f22b2ce85208cfc728f1cbcb43e697674ec49e` (locked `2026-12-22T02:34:44Z` **before** running `scripts/research_portfolio/run_portfolio.py`)

---

## 1. Study H1 — Peaked-Circuit Classical Solvers vs Null & Negative Controls (`IDEAL SIM`)

- **Preregistration JCS SHA-256:** `3667a7a4e1296d15f611851a43067d0e8ec55b705a5ed9e1ff720ffcba92b1c2` (`reports/prereg/H1_peaked_solvers_plan.json`)
- **Design:** Interleaved alternating schedule (`seed = 20261221`) pairing `N = 30` peaked positive circuits across `product` (`12q..40q`), `clifford` (`12q..32q`), and `entangled_shallow` (`8q..14q` exact statevector, `16q..20q` Aer MPS `shots=1024`) against `N = 30` negative controls (`15` uniform Hadamard $H^{\otimes n}$, `15` random non-mirror unpeaked brickwork circuits).
- **Verified Outcomes (`$EV/logs/portfolio_results.json`):**
  - **Positive Target Bitstring Recovery:** **`30/30` (`100%`)**, two-sided **Wilson 95% CI `[0.886487, 1.0]`**, `cost_cents = 0`, `hardware = false`, `cloud_needed = False` on all 30 positive cases.
  - **Negative Control Specificity (Rejected as Unpeaked):** **`30/30` (`100%`)**, **Wilson 95% CI `[0.886487, 1.0]`**, Holm-Bonferroni adjusted `p = 9.313e-10`.

| Solver Stratum | N | Recovered | Wilson 95% CI | Mean Peak Prob | Mean Time (s) | Null Upper $p_0$ | Holm-Bonferroni Adjusted $p$ |
|---|---:|---:|---|---:|---:|---:|---:|
| `product_lightcone` (`12q..40q`) | 10 | `10` | `[0.722467, 1.0]` | `0.956280` | `0.075880` | `2.441e-4` | `3.762e-36` |
| `clifford_stabilizer` (`12q..32q`) | 10 | `10` | `[0.722467, 1.0]` | `1.000000` | `3.618561` | `2.441e-4` | `3.762e-36` |
| `statevector_exact` (`8q..14q`) | 6 | `6` | `[0.609666, 1.0]` | `0.972065` | `0.085650` | `3.906e-3` | `7.105e-15` |
| `mps_aer` (`16q..20q`, `shots=1024`) | 4 | `4` | `[0.510109, 1.0]` | `0.958496` | `0.143735` | `1.526e-5` | `1.626e-19` |

- **Signed Receipt (`$EV/portfolio_archives/H1/receipt.json`):** `tier = IDEAL SIM`, `key_id = d49fed15fe280099...`, `payload_sha256 = 0edab39009a315f09684d8ee6cd495e03a4b532614e1ba3fe45cdabbd98cfdb2` — verified exit `0` via `python -m horus.research.contracts verify-receipt` and `ProvenanceArchive.verify_bundle`.

---

## 2. Study H2 — 116-Circuit Cross-Stack Reproducibility & Perturbation Controls (`IDEAL SIM`)

- **Preregistration JCS SHA-256:** `ce065f1a2e2d8df12750bb63e8ef4f25130817757f367c3fe3f19bcfe7a89ae9` (`reports/prereg/H2_cross_stack_reproducibility_plan.json`)
- **Design:** Interleaves all `116` prospective `dna::}{::lang` circuits against independent `StabilizerState` (exclusively for the Clifford subset, using exact `probabilities_dict` `<=12q` and `sample_counts` + `Pauli("Z"*n)` expectation `>12q`) and `Statevector` (for non-Clifford) + `circuit_profile` IR/QASM checks, paired with `24` adversarial negative-control perturbations (`6` angle/phase shifts, `6` dropped gates, `6` swapped measurement targets, `6` wait delay drifts).
- **Verified Outcomes (`$EV/logs/portfolio_results.json`):**
  - **Canonical Prospective Equivalence:** **`116/116` (`100%`)**, `max_tvd = 2.8865798640254094e-15 <= 1e-12`, **Wilson 95% CI `[0.967945, 1.0]`**.
    - `P4`: `82/82` (`max_tvd = 2.7755575615628914e-16`, Wilson 95% CI `[0.955249, 1.0]`, Holm `p = 8.272e-25`).
    - `P5`: `9/9` (`max_tvd = 0.0`, Wilson 95% CI `[0.700855, 1.0]`, Holm `p = 0.001953125`).
    - `P6`: `25/25` (`max_tvd = 2.8865798640254094e-15`, Wilson 95% CI `[0.866808, 1.0]`, Holm `p = 8.941e-08`).
  - **Adversarial Perturbation Sensitivity:** **`24/24` (`100%`)** detected (`Wilson 95% CI [0.862024, 1.0]`, Holm `p = 1.192e-07`).
- **Signed Receipt (`$EV/portfolio_archives/H2/receipt.json`):** `tier = IDEAL SIM`, `key_id = c76a2cf4612acf6d...`, `payload_sha256 = b946d544f0530894ad9c135450e9c8a3d32c65661483bb94cc23234ca4f8de64` — verified exit `0` via CLI and `ProvenanceArchive.verify_bundle`.

---

## 3. Study H3 — Cloud/GPU Simulation Comparison (`DEFERRED`, `$0.00` Spent)

- **Preregistration JCS SHA-256:** `7ac40f264eb2a6587e40f4dcc75e576c3bca02466c150a2131ac179c86a201f9` (`reports/prereg/H3_cloud_hardware_deferred_plan.json`)
- Held at **`$0.00`** spend per R5 & Phase E: H1 and H2 solved all scoped local problems at `$0.00`. Paid `CLOUD SIM` (`mps.gpu`) awaits an explicit >28q non-Clifford target failing local `mps_aer` plus operator approval.

---

## 4. Historical Raw-Count Re-Audit (Marrakesh CN01 `dbtp67dav06s73cfbsm0`) & Claim Classification

- Executed parameterized raw-count recomputation (`scripts/audit_probes/cn01_recompute.py`) against live `/home/osiris/src/quantum-osiris/osiris-cli-adv2`:
  - All 6 `docs/phase3/correlated_noise_01_*` artifact SHA-256s, QPY v18 header (`244` circuits), `499,712` total circuit shots (`244 * 2,048`), and `4` analysis method files matched.
  - Note: untouched `$EV/extract/audit/horus/replay_cn01.py` failed at line 153 only because external third-party file `originals/15/horus_evidence_check.py` is absent from `OSIRIS-HORUS-P0-2026-12-21.zip`.
  - Output matched `$EV/extract/audit/horus/cn01_results.json` **100% identically (`a == b: True`)**:
    - `ramsey_2us`: `original = 0.962451`, `A3_descriptive_only = 0.965894`, `all = 0.960332`
    - `ramsey_4us`: `original = 0.940918`, `A3_descriptive_only = 0.950903`, `all = 0.927051`
    - `ramsey_8us`: `original = 0.888647`, `A3_descriptive_only = 0.902710`, `all = 0.841348`
    - `ramsey_16us`: `original = 0.767041` (`31,418/40,960`), `A3_descriptive_only = 0.815015` (`33,383/40,960`), `all = 0.722754` (`74,010/102,400`).

### Claim Classification Ledger

| Claim / Result | Classification | Basis Observed in Session |
|---|---|---|
| Study H1 local peaked solvers recover synthetic `product` (<=40q), `clifford` (<=32q), `entangled_shallow` (<=20q) while rejecting uniform/random negative controls (`IDEAL SIM`) | **VERIFIED** | `30/30` positive, `30/30` negative rejected, signed receipt `0edab390...`, `$0.00` spend. |
| Study H2 all `116` prospective `dna::}{::lang` circuits reproduce within `TVD <= 1e-12` (`max = 2.887e-15`) and detect `24/24` perturbations (`IDEAL SIM`) | **VERIFIED** | `116/116` canonical, `24/24` perturbed rejected, signed receipt `b946d544...`. |
| Marrakesh CN01 cohort-level Ramsey numerical shift (`0.962451..0.767041` vs `0.965894..0.815015` vs `0.960332..0.722754`) in archived counts | **VERIFIED** (descriptive arithmetic only; transferable H3 hypothesis failed `p = 0.821365`) | `cn01_recompute.py` exact match to raw `244` PUB histograms (`499,712` shots) in `osiris-cli-adv2`; Baseline §4 notes H3 failed held-out RMSE (`0.14329` vs `0.13023`). |
| Legacy `51.843°` resonance lock angle & synthetic `Phi = 0.7734` | **REFUTED-BY-OWN-DATA** | Quarantined in `quantum-ide/lib/quantum/workspace-data.ts` (`FIREWALL-THETA-LOCK`) and errata records after failing falsification checks. |
| Legacy `10^6` Zeno suppression claim | **REFUTED-BY-OWN-DATA** | Listed among public errata withdrawals referenced in `HORUS_Systems_Engineering_Baseline.md` §6 (`public/index.html` errata). |
| Hardware CHSH / RQC XEB quantum advantage claims in archived root scripts | **CONTRADICTED / UNSUPPORTED** | `HORUS_Systems_Engineering_Baseline.md` §6 identifies synthetic `_real_execution` RNG values and withdrawn errata; no provider-attested CHSH/XEB advantage verified. |
| Cloud GPU (`mps.gpu`) advantage on `>28q` non-Clifford peaked circuits (Study H3) | **INCONCLUSIVE / NOT RUN** | Deferred (`$0.00` spent); awaits operator approval and concrete failing local baseline circuit. |
