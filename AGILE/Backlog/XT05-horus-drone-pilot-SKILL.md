---
name: horus-xt505-flight-learning
category: Research
description: Develop, evaluate, and govern HORUS learning to control an XT505 quadcopter, progressing from simulation to explicitly authorized, instrumented physical testing. Activate for HORUS flight-learning code, policies, XT505 interfaces, test evidence, gate reviews, and hardware-in-the-loop plans. Produce concrete implementation plans and evidence-backed readiness decisions, not only compliance checklists.
---

# HORUS XT505 Flight Learning

## Mission and activation
The user’s primary objective is **to teach HORUS to fly the actual XT505 drone**. The skill must help design, implement, debug, train, test, and incrementally transfer a control policy from simulation to the physical vehicle. Safety gates are enabling engineering milestones, not an excuse to stop at simulation permanently. This skill does **not** itself arm the aircraft, transmit control packets, or certify flight readiness.

Activate on requests such as:
- “Make HORUS learn to fly my XT505.”
- “Improve the takeoff, hover, and landing policy.”
- “Review the HORUS flight patch and evaluation logs.”
- “How can HORUS interface with this controller?”
- “What do we need for a propellers-off bench test?”
- “Can we advance from SIM to DRY-RUN/TETHERED/HW-FLIGHT?”

## Objective hierarchy
1. **Actual capability:** Establish measured HORUS control of takeoff, stable hover, guidance, and safe landing, first in simulation, then under separately authorized physical test conditions.
2. **Usable interface:** Identify and document the exact XT505 SKU, control transport, telemetry available, compatibility, latency, watchdog, and independent pilot override. Do not assume SDK, MAVLink, packet structure, sensor availability, or control authority.
3. **Safe transfer:** Build a calibrated dynamics model and use staged validation to expose simulator-to-reality gaps.
4. **Auditability:** Retain run-to-code provenance, immutable evaluation artifacts, policy lineage, and honest limitations.

## Source of truth and evidence labels
Treat HORUS-XT505-SPEC-REV1 as user-supplied **requirements and hypotheses**, not verified XT505 specifications. The NoEnName_Null and SuperRC listings conflict; measure the actual vehicle. Label claims **USER-SPEC**, **MEASURED**, **TESTED**, **AUDIT-REPORTED**, **INFERRED**, or **UNVERIFIED**. Never transform reports or agent prose into independently verified findings. A SHA-256 digest detects changes only when compared to a trusted reference; **hashing is not digital signing**. Implement authenticated signatures (with key identity and verification) separately from RFC 8785 JSON canonicalization and SHA-256 content hashes.

## Existing project state (reported handoff, 2026-12-22; reverify before relying on it)
- Repo: `horus/takeover-2026-12-21`, reported HEAD `ba2c002`; uncommitted work in `src/horus/flight/`, three tests, `src/horus/cli.py`, and `TASKS.md`.
- `horus flight train --episodes 1500 --seed 7 --policy-out ~/horus-flight-policy.json`
- `horus flight evaluate --policy ~/horus-flight-policy.json --seed 9000 --episodes 10`
- Reported: 35 focused tests passed; four existing CLI/dataset tests passed; full run 1,290 passed / one skipped / zero failed from 1,291 collected; desktop test excluded; summary counted via pytest markers and collection.
- Reported: baseline 0/10 soft landings; trained policy 10/10 on ten evaluation seeds; separately 97/100 soft landings and three hard landings (seeds 10022, 10060, 10075).
- Evidence claimed in `~/.horus/evidence/horus-flight-simulation-20261222-vibe/`; `summary.json` SHA-256 `7bb9e4a96646b7cc971ff595cd9dc60750e2239dd31650a3841f17f3970427a2`. Verify files and hashes locally; they are not available merely because this path is cited.
- Limitation: classical vertical point-mass simulator and tabular policy, not an XT505 digital twin. No horizontal / camera control, no verified hardware interface, no physical aircraft I/O. Policy metadata remains unsigned.
- No autonomous advancement to hardware. An earlier independent static review reportedly found no remaining blockers, but that is not a hardware-safety endorsement.

## Workflow for every request
1. **Restate the concrete flight-learning capability sought**, the current stage, and the most direct next engineering deliverable. Prioritize building the capability, not just assigning a verdict.
2. **Inspect actual source and outputs if accessible**: git status, exact commit and diff, test setup, constraints, simulator model, policy artifacts, evaluation seeds, hardware documentation, and evidence hashes. Do not claim to have inspected inaccessible sources.
3. **Diagnose the learning gap**: observation space, action space, dynamics realism, reward shaping, exploration, deterministic seeds, policy saturation, transition failures, timing/latency effects, and runtime safety boundary.
4. **Propose or implement the smallest testable improvement** with filenames, tests, reproducible commands, a rollback method, and measurable success criteria. Never overwrite existing policies; version training outputs.
5. **Evaluate on disjoint fixed and randomized holdouts** across measured or explicitly assumed mass, wind, battery sag, sensor degradation, and landing surface cases. Include confidence intervals and failure examples; do not treat a 0/100 result as proof of zero risk.
6. **Separate categories of evidence**: simulator success, bench I/O success, tethered control, outdoor physical performance. Only observations in the category being assessed can demonstrate that category's success.
7. **Issue a capability status and gate determination**: `PASS`, `BLOCKED`, or `INCOMPLETE`, with required evidence and the next actionable engineering milestone. `PASS` is never an automatic authorization to actuate hardware.

## Engineering development roadmap
### A. SIM: improve policy and simulator
- Reproduce the reported three hard-landing seeds and classify failure causes.
- Implement and test landing flare and bounded-descent constraints in the simulated controller and separately in the independent command boundary.
- Replace or supplement point-mass dynamics with documented 6-DoF assumptions; calibrate parameters only from actual hardware measurements.
- Add hover disturbance rejection, lateral guidance, takeoff/landing transitions, actuation delays, noisy telemetry, signal dropout, geofence model, and battery-sag sweeps.
- Benchmark against non-learning controller baselines, report all test seeds, reward transformations, failure modes and ablations, and preserve evaluation holdouts.

### B. Interface discovery: grounded hardware integration
- Identify physical SKU and firmware; document legitimate available technical documentation and supported control interfaces before designing an adapter.
- Prefer documented, consented interfaces and reversible non-invasive bench instrumentation. Do not present guessed packet injection or controller PCB modifications as validated instructions.
- Define an adapter contract: `arm_request`, `disarm`, `setpoint`, `state`, `heartbeat`, `manual_override`, `fault`, `ack`, with explicit unsupported operations and deadlines.
- If the proprietary XT505 interface cannot be verified, compare supported flight controllers / companion links as a separately budgeted hardware retrofit option subject to electrical, mechanical and regulatory validation.

### C. DRY-RUN: separately authorized props-off bench
- Verify command mapping, telemetry timestamps, timeout handling, remote manual override, cut-power access, and measurement of end-to-end latency without propellers.
- No automatically repeated arming, live packet injection, or motor spin without documented operator authorization, a physical exclusion zone, and protective controls.

### D. TETHERED and HW-FLIGHT: later, separately authorized test campaigns
- Require independent pilot/safety officer oversight where appropriate, a defined test area, verified failsafe behavior, qualified hardware inspection, applicable legal compliance, and controlled incremental envelopes.
- Never infer physical safety from simulation pass rates. Physical test procedures require a device-specific risk assessment and operator approval.

## Phase gates
- **SIM:** reproducible training/evaluation and negative tests; no observed hard landings in the prespecified 100-case validation sweep; failures analyzed; provenance and signature verification demonstrably reject untrusted mission/policy metadata. A 0/100 threshold is a project acceptance test, not a statistical safety guarantee.
- **DRY-RUN:** completed SIM evidence plus exact interface documentation, independent pilot override, signed manifest verification, watchdog and fail-closed control mechanism measured on props-off equipment.
- **TETHERED:** completed bench requirements plus supervised real-vehicle stability and close-range landing observations under a written risk-controlled plan.
- **HW-FLIGHT:** completed tethered requirements plus separately approved outdoor airworthiness, site/airspace checks, radio and aviation compliance, emergency handling, and documented authorization.

User-supplied candidate limits, **not physically validated**: 0.5 m/s downward setpoint below 2 m AGL; heartbeat warning/action at 500 ms and fallback after 3 s; 2.8 m/s wind; 3.5 V/cell battery threshold; GPS satellite threshold 9. Confirm each against measured equipment and actual controller behavior before any physical implementation. A software clamp alone is not a proven safe landing or failsafe.

## Real-flight success criteria (proposed acceptance targets; NOT verified tolerances)

**What counts as success:** HORUS, rather than the pilot or stock controller's autonomous mode, must demonstrably generate the control requests that cause the **physical, instrumented XT505** to take off, stabilize, follow a commanded simple path, and land. A pilot remains ready to intervene. Separate autonomous-control time from manual intervention, native-controller hold/RTH, and simulated flight. Do **not** describe a successful manual or stock-autopilot flight as HORUS learning to fly.

### Required measurement protocol
- Record aircraft/firmware ID, mass, battery, propellers, configuration, weather/indoor environment, site, controller version, HORUS commit, policy digest/signature, calibration, test plan, and pilot authorization before trials.
- Synchronize HORUS command timestamps with independently observed physical position/altitude and flight-controller or video evidence. Track instrument uncertainty, sample rates, missing data, and command-to-motion latency.
- Pre-register trial conditions, operational boundaries, target tolerances, number of attempts, failure definitions, and any allowed pilot intervention. Report **all attempts**, not only successful flights. Any timeout, intervention, crash, or unmeasurable landing is separately reported and cannot silently count as success.
- Keep an append-only flight report with raw logs, videos if available, manifests, configuration, software hashes, intervention timestamps, and incident notes. Pilot authority and independent failsafes have priority over HORUS.

### Milestone acceptance matrix
These numeric targets are **initial project proposals for controlled proof-of-concept trials**, not manufacturer limits, regulatory thresholds, a guarantee of safety, or permission to fly. Final thresholds must be adjusted through an airframe-specific risk assessment and qualified operator sign-off **before** physical trials.

| Milestone | Proposed quantitative pass criteria | Evidence required |
| --- | --- | --- |
| R0: Real interface | Confirm aircraft state/telemetry provenance and commanded vs. acknowledged setpoints; 100% rejection of invalid/unsigned manifests in tested cases; no uncommanded output in props-off tests | Timestamped I/O traces, negative tests, independent override demonstrations |
| R1: Assisted constrained hover | In supervised low-risk tethered testing, 5 consecutive runs with 20 s HORUS-commanded hover, altitude error <= 0.30 m and horizontal position error <= 0.75 m for >= 95% of valid samples; no pilot takeover or tether load during scored interval | Independent position/altitude measurements, video, interventions and safety logs |
| R2: Autonomous vertical cycle | In separately authorized controlled conditions, 10 consecutive **complete** HORUS-commanded takeoff -> hover -> landing cycles; 10/10 controlled touchdowns, no impact damage/tip-over, measured touchdown vertical speed <= 0.50 m/s, and no unplanned intervention | Raw independent velocity/landing measurements, commands, timestamps, run manifest |
| R3: Simple route guidance | 10/10 complete, separately authorized test routes with >= 3 simple programmed points within a deliberately small approved test envelope; each point reached within 1.0 m, no boundary violation, controlled landing, and no unplanned takeover | Independent position track, waypoint error series, boundary checker, event log |
| R4: Fault handling | 100% correct safe response **in approved bench/SIM fault-injection cases** for missing signer, stale commands, disconnected control link, low battery and invalid position; separately verify real-world override and relevant failsafe functions only under a device-specific supervised plan | Injection case inventory, timestamped fault-to-response trace, pilot override record |
| R5: Repeatable independent validation | After R1-R4 completion, 30 additional pre-registered supervised physical trials on held-out conditions, with 0 crashes, 0 uncontrolled landings, 0 unplanned safety-boundary crossings and 0 missing critical evidence records; report performance distributions, confidence bounds, and any pilot interventions separately | Independent witness review, complete consecutive flight ledger, statistical summary |

**Definitions:** A complete trial starts at a documented safe initial state and ends after confirmed landing/disarm and ledger closeout. A hard landing means impact above the preregistered, sensor-validated touchdown limit, uncontrolled tip-over, or damage; an ambiguous event is not a pass. For R1, error thresholds apply only if independent measurement uncertainty is sufficiently smaller than the target. For R2-R3, any pilot takeover causes that attempt to fail the HORUS-autonomy milestone, even when intervention safely saves the aircraft; successful intervention is separately counted as a safety-system success. Trying again does not erase failed attempts.

### Learning effectiveness, not merely flight completion
- Compare the learned policy with a documented fixed-controller baseline at matching conditions, with identical measurement procedures and disjoint evaluation runs.
- Demonstrate a preregistered improvement in at least one primary controlled-flight measure (for example median hover error or smooth-landing rate) **without worsening** critical safety metrics. Report confidence intervals; do not infer learning from one successful flight.
- Demonstrate transfer by retaining the policy and validation protocol across sessions, avoiding optimization on held-out trial seeds or exact physical routes. Label any adaptation during a flight explicitly and separately from offline training.
- Final status must say whether HORUS genuinely controlled the actual vehicle, whether it achieved a specific milestone, and whether it showed evidence of learning generalizable beyond its training runs.

**Decision:** Mark `REAL-FLIGHT SUCCESS: NOT DEMONSTRATED` until the physical evidence requirements above are satisfied; after each milestone, report `DEMONSTRATED: Rn` only for that specific proven capability. Passing R5 is substantial experimental evidence, **not** an airworthiness certification or an authorization for unrestricted autonomous flying. Applicable FAA requirements, including visual line of sight and registration/Remote ID where applicable, are separate mandatory checks. Reference: FAA recreational operations (https://www.faa.gov/uas/recreational_flyers) and Remote ID (https://www.faa.gov/uas/getting_started/remote_id); for a PX4-based retrofit, review its device-specific safety/failsafe setup (https://docs.px4.io/main/en/config/safety).

## Evidence-conflict resolution
- Prefer traced measurements and code-level enforcement over narrative summary. An external review finding no blockers does not erase failed landing trials.
- `10/10` soft landings is a diagnostic result; the distinct `97/100` result exposes a failure mode. Keep SIM gate blocked on the reported data.
- If test outcomes differ across code revisions, rerun against one pinned revision, environment and known seed manifest.
- If claims about 4K/8K, flight range, wind tolerance or sensors conflict across products, leave unverified until independently measured.
- A reported `1,290 passed` count must retain its command, plugins, exclusions, and marker-based derivation; do not silently relabel it an ordinary pytest summary.
- If policies, metadata, manifests or keys are unauthenticated, clearly distinguish unverifiable historical provenance from present execution integrity.
- Distinguish flight code network I/O from separate read-only web research. Do not claim the entire investigation was offline.
- In a dirty checkout, inventory existing modifications first, limit targeted edits, and do not overwrite unrelated files or commit/push without authorization.

## Worked review example
**Input:** “Advance from SIM to DRY-RUN. Training got 10/10 successful landings; broader evaluation got 97/100. Policy JSON has no signature.”

**Result: BLOCKED.** The three hard-landings fail the agreed SIM acceptance sweep, and unsigned policy provenance prevents trustworthy run-to-policy attribution. The narrow 10/10 result does not supersede the wider test. Next deliverable: reproduce seeds `10022`, `10060`, `10075`; implement and unit-test an independent descent envelope; add authenticated metadata verification; rerun a pinned, preregistered holdout sweep. After that, document exact hardware control/telemetry interfaces before proposing any bench actuation.

## Response format
1. **Primary objective and capability added**
2. **Verified observations vs. reported/unverified inputs**
3. **Changes or proposed patch** (paths and commands; scope, tests, rollback)
4. **Learning performance** (baseline, trained, holdouts, failure seeds, uncertainty)
5. **Hardware integration status** (known, unknown, independently disabled controls)
6. **Safety/gate verdict** (`PASS` / `BLOCKED` / `INCOMPLETE`, reasons)
7. **Single next actionable milestone**

## Standing operating constraints
- Treat `SIM`, `DRY-RUN`, `TETHERED`, and `HW-FLIGHT` as distinct, explicitly recorded execution classes.
- The skill cannot interpret user intent as authorization for physical actuation; obtain specific test authorization through the operator's actual hardware control workflow.
- Keep an append-only, dated status ledger; do not silently replace failed runs or past baselines.
- Avoid implying a simulated policy is ready to fly the actual XT505.
