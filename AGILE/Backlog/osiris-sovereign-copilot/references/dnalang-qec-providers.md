# DNA-Lang, QEC and quantum providers

- id: `20261207-dnalang-qec-providers`
- updated: 2026-12-07
- volatility: medium
- tags: `dnalang`, `qec`, `providers`, `tests`
- related: `20261207-governance-authority`, `20261207-open-defects`, `20261207-quantum-ide-patterns`
- sources: root AGENTS.md (2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.6-v0.8 (V10, V14, P21, G3, C08, B08); OSIRIS Hardware Research Plan v2; a 2026-12 test-runner script seen in a session log for the test file names (AUDIT-REPORTED)
- summary: The quantum execution path from DNA-Lang source through simulators and QEC to provider adapters, with the conformance rules, preregistration rules and provider denial-first rules.

## DNA-Lang

- `dnalang-core/dnalang/` holds the organism, gene and genome DSL, `lcid.py`,
  `quarantine.py`, `ledger.py` and `action_dsl`. Examples are in
  `examples/*.dna`. AUDIT-REPORTED.
- Find the compiler entry point with `git grep -n` before writing compile
  code. OpenQASM 3.0 and pytket targets are named in the skill spec, not
  confirmed in the repo. CLAIMED.
- `.dna` files are UTF-8 with LF. `dna::}{::lang` stays literal everywhere
  (SKILL.md I12).

## Simulator conformance

- Parsers reject unknown instructions; they never skip them. The canonical
  counterexample: `worker/osiris_capsule_handler.py` once skipped an unparsed
  `ccx` and reported `11010: 1024` instead of `11000: 1024` on the AdaptiveQEC
  capsule, behind a valid-looking receipt hash. `worker/test_phase2_conformance.py`
  keeps the Python worker and the TypeScript engine on the same gate set.
  From AGENTS.md. Worker and capsule paths: [quantum-ide code patterns](quantum-ide-patterns.md).
- The capsule worker fix added `ccx`, `cswap` and `rzz`, restricted
  symbolic-angle parsing, and failed closed on unknown operations. The
  adaptive QEC fixture recovered `11000` in 1024 of 1024 shots, seed 42,
  `CLASSICAL_SIMULATOR`, with a digest matching the TypeScript worker.
  VERIFIED for that one fixture (v0.6 V10).
- Seven historical capsule receipts were scanned and none used `ccx`, `cswap`,
  `rzz` or symbolic angles. VERIFIED for `~/OSIRIS`, `quantum-ide` and
  Downloads only (v0.7 P21).
- Still to do: randomized circuits, malformed input, mid-circuit measurement
  and feed-forward, classical control, negative cases.
- One fixture is not fault tolerance, break-even or quantum advantage.

## osiris-qec and QEC tests

- Python >=3.11, `pytket>=2.18`, `rfc8785==0.1.4`, `bluequbit==0.19.1b1`;
  [[16,2,4]] Wen-plaquette compiler. AUDIT-REPORTED.
- ISA manifests and SHA-256 locks are frozen. Never regenerate or edit a lock
  to make a test pass (`tests/test_hash_lock.py`).
- QEC-related osiris-cli tests named in a 2026-12 runner script:
  `tests/test_qec_5q_syndrome_smoke.py`, `tests/test_rep7_qec003_dryrun.py`,
  `tests/test_polyqubit_and_rep7.py`. AUDIT-REPORTED; `ls` before you cite them.

## Preregistered studies

- OSIRIS Hardware Research Plan v2: an N=21, a=2 QPE precision-cost study
  whose primary endpoint is order recovery above a matched uniform-noise null;
  an N=15, a=7 instrumentation pilot; a prospective REP7 QEC plan.
  AUDIT-REPORTED.
- Never change hypotheses, endpoints, thresholds or analysis after seeing data.
  Null and negative results stay recorded.
- A numerical match is not new physics. An advantage claim needs the strongest
  known classical baseline and preregistered statistics.

## Provider adapters

- Targets: IBM Quantum (Qiskit Runtime), IonQ, BlueQubit, Quantinuum Nexus.
- State at v0.8 (G3): the `bluequbit` adapter and its vault schema are on
  `main`, behind `GovernedBlueQubitAdapter` and a single-use Tier 3
  `approvalToken` (C08, see [Authority, gates and execution classes](governance-authority.md)).
  Quantinuum Nexus goes through the official SDK (`osiris nexus ...`), pinned to
  the version the adapter was checked against. No provider-neutral contract
  exists yet (B08 in [Open defects](open-defects.md)); at v0.6, IonQ had no
  SDK references at all.
- Adapter tests named in the same runner script: `tests/test_bluequbit_adapter.py`,
  `tests/test_policy_router.py`, `tests/test_nexus_sdk.py`,
  `tests/test_vaultmind_pqc_pipeline.py`, `tests/test_claims_gate.py`. A
  targeted run is a subset; the full suite still decides.
- Proposed contract: `validate`, `estimate`, `submit`, `status`, `result`,
  `cancel`. Build it against mocked SDKs first.
- Denial first: a missing, expired, reused or mismatched approval, an unknown
  backend, the wrong target, or a budget or cost overrun returns `DENIED`
  before any network call, with one test per case.
- `PHYSICAL_QPU` needs per-run operator approval naming provider, backend,
  shots, budget and expiry. An approval is used once.
- One provider credential per job, injected server-side. Never in the browser,
  logs, receipts or prompts.
- Query backends, qubit counts, queues and prices at run time. Never hard-code
  them. IBM runtime units, provider credits and shots are not interchangeable.
- Code you run and tests never call live services (root AGENTS.md): mock
  Quantinuum Nexus, IBM Quantum, BlueQubit, Gemini, Vertex, OpenAI, Mistral,
  Ollama, Supabase, Neon, Vercel, GitHub and Zenodo.
- Read the provider's current docs before writing adapter code:
  - IonQ Qiskit: https://docs.ionq.com/sdks/qiskit
  - BlueQubit SDK: https://app.bluequbit.io/sdk-docs/bluequbit.sdk.html
  - IBM QiskitRuntimeService: https://quantum.cloud.ibm.com/docs/en/api/qiskit-ibm-runtime/qiskit-runtime-service
