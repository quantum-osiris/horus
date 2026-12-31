# [DRAFT — DO NOT SEND OR PUBLISH] BlueQubit Technical Integration & Benchmark Note

**Target Repository:** `horus` (`horus/takeover-2026-12-21`) + `quantum-ide` (`/reproducibility`)  
**SDK Compatibility Verified:** `bluequbit 0.20.0b1` (Qiskit `2.6.3`, Qiskit-Aer `0.18.4`)  
**Tier Classification:** All benchmarks reported here are `IDEAL SIM` (`hardware = false`, `$0.00` spent).

---

## 1. Architecture Overview

1. **Compiler -> OpenQASM Bridge (`dna_to_qasm`)**: Compiles `.dna` programs via `dnalang 0.4.0` or HORUS `toolchain`, binding source digest, compiler pin, and OpenQASM SHA-256 into `ExperimentManifest`.
2. **Pre-Flight Validator (`validate_submission`)**: Enforces `bluequbit.job_metadata_constants` limits offline (`MAXIMUM_SERIALIZED_CIRCUIT_SIZE = 10_000_000`, `MAX_QUBITS_WITH_STATEVEC = 16`, device-specific `MAXIMUM_NUMBER_OF_SHOTS`, `MAX_TWO_QUBIT_GATE_COUNT = 10_000` on `mps.cpu`/`pauli-path`) and rejects opaque broker alias `"quantum"` when `allow_hardware=False`.
3. **Budget Governance (`BudgetLedger`)**: Append-only RFC 8785 hash-chained `budget.jsonl` refusing any non-zero estimate unless balance is read (`osiris.dnalang@gmail.com`: `4488` cents verified read-only), `free_baseline_sufficient=False`, no un-reconciled prior job exists, and `estimate_cents` obeys `<= 25%` per run (`<= 1122c`), `<= 70%` pool (`<= 3141c`), and `>= 30%` reserve (`>= 1347c`).
4. **Local-First Cascade (`solve_peaked_qasm`)**: Runs `product_lightcone` -> `clifford_stabilizer` -> `statevector_exact` -> `mps_aer` locally; blocks redundant paid execution if a clear peak (`p >= max(0.05, 2*p2)`) is resolved locally unless explicit cross-tier calibration override is supplied.
5. **Artifact Bundle (`ProvenanceArchive` + `SignedReceipt`)**: Writes `manifest.json`, `raw_counts.json`, `environment_lock.json`, `analysis_hash.txt`, and `Ed25519`-signed `receipt.json` verifiable offline via `python -m horus.research.contracts verify-receipt`.

## 2. Reproducibility & Verification Commands (`$0.00` Spend)

```bash
cd /home/osiris/src/quantum-osiris/horus
.venv/bin/python -m pytest -p no:cacheprovider -o addopts="" -ra \
  tests/test_shared_research_contracts.py tests/test_peaked_solver.py tests/test_bluequbit_adapter.py
.venv/bin/python scripts/research_portfolio/run_portfolio.py --study H1
.venv/bin/python -m horus.research.contracts verify-receipt \
  /home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885/portfolio_archives/H1/receipt.json
```

All H1 positive peaked (`30/30`), negative unpeaked (`30/30`), and unit conformance (`13/13`) checks passed locally at `$0.00` cost.
