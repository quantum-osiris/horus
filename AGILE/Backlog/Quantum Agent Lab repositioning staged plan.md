# Quantum Agent Lab repositioning: staged plan

Dec 19, 2026 · @devin

## Where things stand

Three draft PRs remove the remaining Quantinuum offerings. Nothing is merged or deployed, and no hardware or cloud job was run.

| Repo | PR | What it removes | Tests run here |
| --- | --- | --- | --- |
| quantum-ide (Quantum Agent Lab) | [#69](https://github.com/quantum-osiris/quantum-ide/pull/69) | Nexus console page, 3 Quantinuum API routes, Nexus adapter, consulting Helios/Guppy package, H2-1SC/H2-1E/Helios targets and copy, Startup Partner opportunity | 543 tests: 542 pass, 0 fail, 1 skipped; tsc clean |
| osiris-cli | [#168](https://github.com/quantum-osiris/osiris-cli/pull/168) | Quantinuum framing in README and POLICY; walkthrough moved to docs/legacy; Track A pitch moved to attic | Targeted only (28 pass); full suite needs deps not installed here |
| quantumosiris-site | [#4](https://github.com/quantum-osiris/quantumosiris-site/pull/4) | “Nexus approval and hardware attestation” board card | verify\_site.py: SITE\_VERIFIED |

Kept on purpose: research history, Zenodo titles, errata, archived records, trademark and not-affiliated notices, and simulator guards that stop syntax-checker runs from claiming hardware.

### Evidence rules this plan follows

- A spec, an implementation, a test result and a claim are four different things. Each row below says which one it is.
- Status words: **IMPLEMENTED** (code exists), **TESTED\_OFFLINE** (tests ran here, offline), **ARCHIVED\_HARDWARE** (past job records committed or on Zenodo), **PLANNED** (not built).
- Passing tests are not production certification. Zero collected tests is not verification.
- Models propose, policy authorizes, adapters execute, evaluators measure. A run being approved does not approve the interpretation of its result.

## Provider inventory today

IBM Quantum is the only provider with hardware evidence, and all of it is archived; PennyLane has no code at all, and BlueQubit has an adapter with no committed run. Counts below come from offline runs in this session (network blocked, no keys), not from earlier reports.

| Provider | Code that exists | Tests (offline, this session) | Evidence status | Biggest gap |
| --- | --- | --- | --- | --- |
| IBM Quantum | osiris-cli: read-only credential checks, Aer and fake-backend analysis (qdecode, xtop005 arms), \~15 `experiments/*/stage_and_harvest_*.py` scripts gated by `--submit`. dnalang-core: `backends/aer.py`, `backends/ibm.py` | osiris-cli, 68 provider-related files: 766 pass, 60 fail, 55 skipped, 22 collection errors (mostly missing networkx). dnalang-core: 0 collected (missing rfc8785) | ARCHIVED\_HARDWARE: 217 unique job IDs in osiris-cli JSON (ibm\_fez 86, ibm\_marrakesh 19, ibm\_kingston 7, ibm\_torino 2, 103 unnamed); plus local Aer simulation | No CLI command submits to IBM; `osiris quantum simulate` returns hard-coded peaks |
| BlueQubit | osiris-cli `GovernedBlueQubitAdapter` (real SDK import, single-use Tier 3 token); CLI reaches only `bluequbit-route`, which plans and runs nothing. quantum-ide “BlueQubit” worker runs an in-house simulator capped at 16 qubits and never calls BlueQubit | osiris-cli adapter tests: 0 collected (networkx). quantum-ide BlueQubit-related files: 30/30 pass | SIMULATION only; no BlueQubit job ID or receipt anywhere | Adapter not wired to a run command; quantum-ide label overstates what runs |
| PennyLane | None. Named only in docs, AGENTS.md and a replication protocol | None | None | Everything: dependency, adapter, conversion, tests |

Other findings that bear on the plan:

- osiris-cli’s `providers/__init__.py` imports `providers/quantinuum.py`, which needs networkx. Every import of the providers package pulls in Quantinuum code, so it should become a lazy optional import before any new provider lands.
- Re-analysis of archived ibm\_marrakesh job `dbtp67dav06s73cfbsm0` comes out about 4e-4 off its stored values (tolerance 1e-9), likely from numpy/scipy versions. Pinned analysis environments are needed before archived results are used as benchmark baselines.
- The BlueQubit token variable differs between repos (`BLUEQUBIT_API_KEY` vs `BLUEQUBIT_API_TOKEN`), and so do the qubit limits.
- quantum-ide’s IBM connection test calls the legacy `api.quantum-computing.ibm.com` host; it needs checking against IBM’s current API before anyone relies on it.
- quantum-ide’s BlueQubit quota migration is not called anywhere, and its access rules let any workspace member raise their own spending cap.

## HORUS as an independent platform

HORUS is an independent autonomous engineering platform. It is not an integration, wrapper or dependency of any other system, and it stands on its own engineering merits. It owns its runtime: missions, memory, the independent verifier and its own provider adapters. Useful OSIRIS pieces are reimplemented in HORUS with provenance, under the Dec 18 rule that new implementation goes in quantum-osiris/horus; HORUS does not import or call the OSIRIS repos. Quantum SDKs enter only as optional extras (for example `horus[ibm]`, `horus[pennylane]`, `horus[bluequbit]`), so the stdlib-only core stays intact.

| Piece (source today) | Destination in HORUS | Status |
| --- | --- | --- |
| exec-canon-1 receipt chain and `ledger verify` (osiris-cli) | Evidence store for every quantum run | IMPLEMENTED in osiris-cli; port PLANNED |
| Single-use Tier 3 approval token bound to circuit hash, target, shots (osiris-cli, quantum-ide) | Mission authorization for any QPU submission | IMPLEMENTED in both; port PLANNED |
| SYS-024 claims firewall (osiris-cli `claims.py`) | Report and site text gate | IMPLEMENTED; port PLANNED |
| CapabilityGovernor and canonical JSON, RFC 8785 subset (osiris-governance) | Policy decision before an adapter runs | IMPLEMENTED in osiris-governance; port PLANNED |
| `GovernedBlueQubitAdapter` (osiris-cli) | First provider behind the new contract | IMPLEMENTED, untested here (0 collected) |
| IBM analysis code: qdecode, Aer and fake-backend checks (osiris-cli) | IBM workflow evaluators | TESTED\_OFFLINE (passing subsets) |
| `backends/aer.py`, `backends/ibm.py` and the circuit compiler (dnalang-core) | Circuit source for every workflow | IMPLEMENTED; tests not run here |
| Web workbench and BYOK vault (quantum-ide) | Optional client of the HORUS API; HORUS runs without it | IMPLEMENTED; interoperability PLANNED |
| Quantinuum modules, `orchestration_departments.py` planner | Not ported; stay as legacy record | Retired from new work |

*Diagram: HORUS authorizes, verifies and records; providers only execute (target architecture · HORUS core between the front end and three provider adapters)*

Requests can come from any client with a dna::}{::lang circuit; HORUS authorizes, runs its own adapter, verifies and records. Adapter labels show today’s status.

### Stages

1. **Stage 0, cleanup (now).** Merge the three draft PRs. Make osiris-cli’s Quantinuum import lazy so the providers package no longer needs networkx. Pin numpy and scipy for archived-result re-analysis.
2. **Stage 1, provider contract in HORUS.** One contract for all providers: `validate`, `estimate`, `submit`, `status`, `result`, `cancel`, as already proposed in osiris-cli’s agent docs. Denial first: a missing, expired, reused or mismatched approval, an unknown backend or a budget overrun returns DENIED before any network call, with one test per case, against mocked SDKs.
3. **Stage 2, first workflows** (next section), simulator-only until you approve a paid or hardware run.
4. **Stage 3, benchmarks** with fixed baselines and success criteria set before any run.
5. **Stage 4, site rebuild** that shows only what Stages 1 to 3 have evidence for.

## First practical workflows per provider

Five workflows, ordered so the first two need no money, no keys and no hardware. Each one ends in a receipt, and each has an acceptance test written before it is built. All are PLANNED.

| # | Provider | Workflow | Acceptance test | Needs your yes |
| --- | --- | --- | --- | --- |
| W1 | IBM Quantum | Re-analyse an archived IBM job (for example QEC-001, job `dbtl2vb2kf8s73c9a0d0` on ibm\_fez) in a pinned environment and compare to the stored values | Re-derived values match the stored record within a tolerance fixed in advance; mismatch is recorded, not tuned away | No |
| W2 | PennyLane + Qiskit | Same dna::}{::lang circuit run on PennyLane `default.qubit` and Qiskit Aer; compare output distributions | Total variation distance under a preset bound on a fixed circuit set; conversion fails closed on unsupported ops | No (adds `pennylane` as an optional extra) |
| W3 | PennyLane | Small variational workflow with parameter-shift gradients checked against finite differences and an exact classical answer | Gradients agree within a preset tolerance; energy compared to exact diagonalization, not to a claim | No |
| W4 | BlueQubit | Cloud simulation for sizes past a laptop, cross-checked against Aer where sizes overlap | Distributions agree on overlapping sizes; cost estimate shown before submit; adapter denies without a token | Yes, for any paid cloud run |
| W5 | IBM Quantum | Aer and fake-backend pre-flight, then a token-gated `qiskit-ibm-runtime` submission and harvest into a receipt | Pre-flight receipt is SIMULATED; hardware receipt carries the provider job ID; no submit without a single-use token | Yes, plus rotated IBM credentials |

Two fixes come before W4 and W5:

- quantum-ide’s “BlueQubit” worker runs an in-house simulator. It should either call the BlueQubit SDK or be renamed so its label says what runs.
- quantum-ide’s IBM connection test should be checked against IBM’s current API host before it is used to validate a key.

## How dna::}{::lang connects

dna::}{::lang does two jobs, and both feed reproducibility: it is the single circuit source for every provider, and it is how HORUS employee duties are written down and checked outside the model.

**1. Circuit source (dnalang-core, exists today).** An `organism` / `gene` / `genome` program lowers to a flat IR and then to Qiskit and OpenQASM 3. Plan:

- Hash the canonical IR once, and bind that hash into every receipt: source hash, IR hash, provider, backend, shots, job ID.
- Add a PennyLane lowering from the same IR, so W2 compares two frameworks on byte-identical input.
- Keep unsupported ops failing closed, so a circuit never silently changes between providers.

**2. Employee duties (HORUS, decided in principle, form open).** Each repeated instruction becomes a compiled rule that a check outside the model enforces. A lesson may change which allowed method is tried first. It never widens scope, weakens acceptance or grants credentials.

- Open question from Dec 18: how dna::}{::lang enters the stdlib-only HORUS core. The options are an optional `horus[dna]` extra, a vendored stdlib-only compiler subset, or an offline compile to the mission manifest.
- Small rename to decide: dnalang-core’s `NexusProvenanceCapsule` (schema `nexus-provenance-capsule/1.0`) is local code with a Quantinuum-specific name. A neutral `ProvenanceCapsule` could be added beside it so old capsules still verify.

## Benchmark plan

The differentiation to measure is trustworthiness of the engineering loop, not quantum speed: how often a claimed result reproduces, how often an agent’s “done” survives an independent test, and how reliably bad or unapproved jobs are stopped before they cost anything. No benchmark here makes a quantum advantage claim. Every threshold below is fixed and recorded before its first run, and misses are published as negative results.

| ID | What is measured | Baseline | Success criterion (set before running) | Status |
| --- | --- | --- | --- | --- |
| B1 | Share of archived IBM records whose stored values re-derive in a pinned environment | Today’s environment, where at least one record is off by about 4e-4 | Stated tolerance per metric; report re-derived over attempted, with every miss listed | PLANNED |
| B2 | PennyLane vs Aer agreement on a fixed dna::}{::lang circuit set | Exact statevector probabilities | Total variation distance within the sampling-noise bound for the shot count used | PLANNED |
| B3 | Governance denial coverage: missing, expired, reused or mismatched token; unknown backend; budget overrun | None (no provider contract yet) | Every enumerated case returns DENIED with zero network calls, counted by the mocked SDK | PLANNED |
| B4 | Pre-flight catch rate on a corpus of deliberately broken circuits, plus false rejects on a valid corpus | Qiskit transpile alone | Higher catch rate than the baseline with false rejects at or under a preset ceiling | PLANNED |
| B5 | HORUS engineering: verified success rate and false-success rate (claimed done, hidden test fails) on a matched task set | Same local model and tasks without HORUS (ties to the R002 bake-off) | False-success rate lower than baseline; verified success not worse beyond a preset margin | PLANNED |
| B6 | BlueQubit agreement with Aer on overlapping sizes, and cost and wall time per circuit above them | Aer on the same circuits where it fits | Agreement within the B2 bound; cost and time reported, with no advantage claim | PLANNED; paid runs need your yes |

B1, B2, B3 and B4 need no money and no hardware, so they can run first.

## Website sections tied to demonstrable capabilities

The site rebuild shows a section only when its evidence exists, and labels the evidence on the page. Four sections can go live now; the provider and benchmark sections wait for Stages 1 to 3.

| Section | What it shows | Evidence behind it | Ready now? |
| --- | --- | --- | --- |
| Published evidence ledger (`/verify`) | Zenodo records, verdicts, errata and negative results | ARCHIVED\_HARDWARE (IBM) and SIMULATED records, each labelled | Yes |
| Corrections | Withdrawn claims and errata, kept visible | Published errata records | Yes |
| Workbench | Local compile and statevector / depolarizing simulation with SHA-256 receipts | IMPLEMENTED; quantum-ide suite 542/543 pass offline | Yes |
| Governed execution | Single-use approval tokens, BYOK vault, simulated-vs-hardware separation | IMPLEMENTED; no live run through the platform yet, stated on the page | Yes, with that statement |
| Providers: IBM Quantum | Archived runs now; platform submission after W5 | ARCHIVED\_HARDWARE; W5 PLANNED | Archived part only |
| Providers: PennyLane | Cross-framework check (W2) and variational workflow (W3) | PLANNED | No |
| Providers: BlueQubit | Cloud simulation cross-checked against Aer (W4) | PLANNED; current worker is an in-house simulator | No |
| Benchmarks | B1 to B6 with thresholds shown before results | Methodology now; results after each run | Methodology only |
| HORUS engineering review (`/horus`) | Verified vs claimed success on matched tasks | B5 PLANNED | Page exists; results later |

Copy rules for the rebuild:

- The `/ide-platform` tier examples are illustrative and don’t match real osiris-cli commands. Replace each with a command that exists, or label it planned.
- Every number on a page links to the record it came from. No shot totals until the sources agree (they currently disagree: 978,944 / 1,642,496 / 2,326,528 / 2,542,528).
- No partner, endorsement or integration wording for any vendor without a written agreement.

## Decisions and approvals

All three PRs are merged. Everything after them can wait for its stage.

- [ ] Merge quantum-ide [#69](https://github.com/quantum-osiris/quantum-ide/pull/69). Merged Dec 19 and live on quantumagentlab.com.
- [ ] Merge quantumosiris-site [#4](https://github.com/quantum-osiris/quantumosiris-site/pull/4). Merged Dec 19 and deployed to quantumosiris.com. The Vercel project isn’t connected to the repo, so a merge alone doesn’t deploy.
- [ ] Merge osiris-cli [#168](https://github.com/quantum-osiris/osiris-cli/pull/168). Merged Dec 19 after CI passed.
- [ ] Decide when to retire osiris-cli’s Quantinuum code paths (`verify`, `run`, `bench`, the Nexus client, the `quantinuum` and `guppy-ladder` CI jobs): now, or after an IBM / Aer pre-flight replaces them.
- [ ] Decide on the OLCF QCUP Track B proposal, which asks for Quantinuum HQC as well as IBM time: keep, reword around IBM, or withdraw.
- [ ] Approve rewriting `orchestration_departments.py`, the internal planner that still ranks Quantinuum opportunities first.
- [ ] Allow installing osiris-cli’s listed dependencies (`networkx`, `rfc8785`, `rich`) here so the full suite can run, or rely on CI.
- [ ] Rotate the IBM Quantum, BlueQubit and other keys that were shared in chat before any W4 or W5 run.
- [ ] Approve each paid BlueQubit cloud run and each IBM hardware run individually, with target, shots and budget named.
- [ ] Pick how dna::}{::lang enters HORUS: `horus[dna]` extra, vendored subset, or offline compile to the mission manifest.
- [ ] Small follow-ups: the horus keyboard shortcut that types `osiris verify --target H2-1SC --dry-run`, and dnalang-core’s `NexusProvenanceCapsule` name.

The Vercel routing rule “Take down Quantinuum page (temporary)” can stay after #69 merges. The page itself no longer exists, so the rule only covers old links.
