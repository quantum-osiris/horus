# HORUS Engineering Takeover v2 — Phase E BlueQubit Integration Report

**Date (UTC):** `2026-12-21`
**Session Paid Spend:** **`$0.00`** (`0` paid API submissions; default `dry_run=True`)
**SDK Verified Locally:** `bluequbit 0.20.0b1` (`horus/.venv`), `bluequbit 0.19.1b1` (`/home/osiris/.venvs/osiris`)

---

## 1. Account & Balance Verification (Read-Only, Secrets Redacted)

| Source Env Var | SHA-256[:12] Fingerprint | Verified Account | Remaining Balance | Promo Details | Hard Session Budget Caps (Inferred from 25%/70%/30% Rule) |
|---|---|---|---|---|---|
| `quantum-ide/.env.local` (`BLUE_QUBIT_API_KEY`) | `46bfea9532cb` | `osiris.dnalang@gmail.com` | **`4488` cents (`$44.88`)** | `$10.12` (`1012c`) used of `$55.00` promo (expires `2027-01-02T23:59:59Z`) | Per-run `<= 1122c ($11.22)`; 70% cumulative cap `<= 3141c ($31.41)`; 30% reserve floor `>= 1347c ($13.47)` |
| `horus/.env.local` (`BLUEQUBIT_API_TOKEN`) | `8e84b0280c4a` | `devin@quantumosiris.com` | **`0` cents (`$0.00`)** | `has_promo: False` | Paid execution refused (`0` balance) |

---

## 2. BlueQubit SDK `0.20.0b1` Capabilities, Limits & Pricing

### Verified SDK Metadata (`bluequbit.job_metadata_constants`)
- **All `DEVICE_TYPES` (`12`):** `cpu`, `gpu`, `mps.cpu`, `mps.gpu`, `pauli-path`, `pauli-path.gpu`, `pennylane.cpu`, `pennylane.cpu.adjoint`, `pennylane.gpu`, `pennylane.gpu.adjoint`, `quantum`, `tensor-network`.
- **Free vs Paid Classification (`bluequbit.io` docs & pricing summary):**
  - Free-tier devices: `cpu`, `mps.cpu`, `pauli-path` (plus CPU PennyLane modes) — docs list daily/runtime quotas (e.g., CPU up to 50k jobs/day / 60m; MPS.CPU / PPS.CPU up to 1k jobs/day / 15m).
  - Paid/Standard+ devices: `gpu`, `mps.gpu`, `pauli-path.gpu`, `quantum`, `tensor-network`. Docs list Standard ($20/mo with $25 monthly credits) unlocking GPU & hardware (`quantum`), with pay-as-you-go GPU baselines around $3/hr or per-job + per-shot rates (note: SDK `BQClient.estimate(qc, device)` returns authoritative server-side `estimated_cost` in cents / 100 USD).
- **Hard SDK Bounds Verified in `job_metadata_constants`:**
  - `MAX_QUBITS_WITH_STATEVEC = 16` (for `shots=None` statevector mode without sampling)
  - `MAXIMUM_SERIALIZED_CIRCUIT_SIZE = 10_000_000` bytes
  - `MAXIMUM_NUMBER_OF_SHOTS`: `100_000` (`cpu`, `gpu`, `pauli-path`, `pauli-path.gpu`, `quantum`, `tensor-network`, `pennylane.*`); `1_000_000` (`mps.cpu`, `mps.gpu`)
  - `MAX_TWO_QUBIT_GATE_COUNT`: `10_000` (`mps.cpu`, `pauli-path`)
  - `QUEUED_CPU_JOBS_LIMIT = 10`, `MAXIMUM_NUMBER_OF_JOBS_FOR_RUN = 50`, `MAXIMUM_NUMBER_OF_BATCH_JOBS = 500`
  - **Compatibility Defect Observed & Avoided:** Dynamic attribute access to `bluequbit.BlueQubitEstimatorV1` raises `AttributeError` against Qiskit `2.6.3` (`BaseEstimator` removed in Qiskit 2.x). `bluequbit_adapter.py` reads `job_metadata_constants` & `version` directly and never triggers `BlueQubitEstimatorV1`.

---

## 3. Peaked Portal Challenge Standing & Rules

- **User-Provided Leaderboard Evidence (`media_1797869412227_4cbb1c40.jpg`):**
  - Portal URL: `app.bluequbit.io/hackathons/oEOtLSSrPSVH60Ah` ("Peaked Portal — Peaked Portal for battle testing our hardest peaked circuits")
  - Observed Rank: **Rank `6`** (`devin davis`), **Score `2570/2570`**, Time Penalty `180345.83h`, `12` submissions, last submitted `Dec 10, 2026, 11:50 PM`.
- **Challenge Rules & Compliance (`bluequbit.io` Peaked Portal rules):**
  - Circuits are downloaded as `.qasm` from Problems; participants recover the hidden high-probability peak bitstring and submit it via Submissions.
  - Native BlueQubit simulators as well as external classical/quantum simulation tools (Qiskit, tensor-network/MPS, structure-exploiting solvers) are explicitly permitted; BlueQubit cloud devices are optional.
  - **No automatic or unauthorized leaderboard submission:** `bluequbit_adapter.py` implements zero hackathon submission endpoints and defaults to `dry_run=True`.

---

## 4. Implementation & Offline Verification

| Component | Artifact | Behavior & Tier |
|---|---|---|
| Local-First Peaked Solver | `src/horus/research/peaked_solver.py` | OpenQASM 2.0/3.0 & `.dna` cascade (`IDEAL SIM`, `hardware=False`): `product_lightcone` ($O(n)$, solves 36q+ zero-2Q circuits linearly), `clifford_stabilizer` (`StabilizerState`, 26q+ Clifford in polynomial time), `statevector_exact` (`<= 18q`), `mps_aer` (`AerSimulator(MPS)`). Sets `cloud_needed=False` when locally resolved. |
| BlueQubit Adapter | `src/horus/integrations/bluequbit_adapter.py` | `.dna -> QASM` via `dna_to_qasm`, strict pre-submission validation (device whitelist, broker-alias `"quantum"` refusal without `allow_hardware=True`, qubit/shot/size/`10_000` 2Q-gate/gate-set caps), capability discovery (token `sha256[:12]` only), cost estimate in integer cents, `dry_run=True` default, 6-gate `BudgetLedger` enforcement before any paid spend, bounded retry polling (`submit -> poll -> fetch -> reconcile`), RFC 8785 / Ed25519 `SignedReceipt` (`CLOUD SIM` or `HARDWARE`, never `IDEAL SIM` for remote), and `ProvenanceArchive`. |
| Mocked Unit Suites | `tests/test_peaked_solver.py`, `tests/test_bluequbit_adapter.py` | **5 + 5 = 10 tests passed** (part of `13 passed in 3.67s` with `test_shared_research_contracts.py`; zero live network calls). |
| `.dna` Dry-Run Smoke Check | `P4_a20_X.dna` via `BlueQubitAdapter.run_circuit(dry_run=True)` | Exited cleanly: `status=DRY_RUN`, `tier=IDEAL SIM`, `spent_cents=0`, `local_method=statevector_exact`, signed archive written in temp dir. |
