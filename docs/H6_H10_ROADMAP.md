# Project HORUS — H6–H10 Readiness Roadmap

**Status:** Preparation Plan (H0–H5 Active Campaign Baseline)  
**Constraint:** Do **not** prematurely lock into a single external agent harness and do **not** run heavy GPU inference/training that interferes with the active OSIRIS harness qualification campaign (`qwen3-8b-16k:latest` single-slot residency on Node Beta).

---

## Design Principles for H6–H10 Preparation

1. **Harness-Agnostic Interfaces:** Core HORUS subsystems (`InferenceProvider`, `PreWorkRetriever`, `thoth` compiler/grader, `workforce` lifecycle/permissions, `datasets` exporter) communicate through small, typed Python protocols and SQLite tables rather than binding to a specific agent orchestration framework.
2. **Contention-Safe Scheduling:** All inference routes through `InferenceRouter` with `/api/ps` single-slot VRAM detection. Heavy model runs remain gated behind explicit operator opt-in (`--allow-gpu-contend`) until the OSIRIS qualification campaign concludes.
3. **Provenance Continuity:** Every future milestone inherits the non-negotiable `capability_class` invariant (`live_inference`, `deterministic_verification`, `fixture_driven`, `unverified`) and SQLite trigger protections against credential laundering.

---

## Milestone Horizon (H6–H10)

### H6 — Multi-Harness Evaluation & Unbiased Harness Selection
- **Objective:** Benchmark candidate agent harnesses (e.g., Inspect AI tasks, Harbor tasks, custom minimal ReAct loops) against THOTH held-out laboratories and real codebase repair tasks once GPU capacity is uncontended.
- **Readiness in H0–H5:**
  - `InferenceProvider` + `inference_receipts` already record latency, model, and prompt/response SHA-256 digests.
  - Harbor-compatible task bundles and Inspect-style `Score` outputs allow any harness to be plugged into `thoth/grader.py` without schema changes.
- **Exit Criteria:** Side-by-side pass@1, token cost, and sandbox safety scorecards across >=2 candidate harnesses before choosing a primary harness.

### H7 — Node Alpha (Android / ARM64) Qualification & LiteRT-LM Integration
- **Objective:** Qualify on-device inference on Node Alpha (`SM-F971U1` / Snapdragon 8 Elite) via `LiteRT-LM` (`.litertlm`/`.task` bundles) and/or loopback edge bridge synchronization.
- **Readiness in H0–H5:**
  - `LiteRTLMProvider` contract (`CPU`, `GPU`, `NPU` backends) and `docs/LITERT_COMPATIBILITY.md` establish exact runtime probes without false availability claims.
- **Exit Criteria:** Measured tokens/sec, memory footprint, and deterministic held-out task pass rates recorded on Node Alpha hardware.

### H8 — Continual Parameter Adaptation (LoRA / SFT / RLVR) from Verified Experience
- **Objective:** Close the loop from `experience_records` and `sft_rl` JSONL exports (`horus dataset export --mode sft_rl`) to local parameter adaptation (only after GPU campaign clearance).
- **Readiness in H0–H5:**
  - `datasets/exporter.py` strictly filters out `fixture_driven` and `unverified` trajectories by default so mock outputs never poison training corpora.
  - Contextual memory retrieval (`PreWorkRetriever`) is cleanly separated from parameter adaptation.
- **Exit Criteria:** Reproducible CPU/GPU training recipe with held-out regression gates proving no capability regression before promoting adapted weights.

### H9 — Quantum Agent Lab (`quantum-ide`) & Multi-Node Synchronization
- **Objective:** Connect `horus serve` (`127.0.0.1:8775`) to Quantum Agent Lab UI panels and synchronize institutional memory/experience snapshots between Node Beta and Node Alpha.
- **Readiness in H0–H5:**
  - `horus serve` already exposes loopback JSON endpoints (`/healthz`, `/api/thoth/courses`, `/api/workforce/agents`, `/api/memory/search`, `/api/infer`).
- **Exit Criteria:** End-to-end local UI inspection of THOTH credentials, workforce hiring gates, and memory search without network exposure.

### H10 — Autonomous Engineering Campaign & Scientific Validation
- **Objective:** Enable qualified (`production_qualified`) workforce agents holding explicit `propose_patch` / `execute_assignment` permissions to propose verified patches under `SafePathGuard` + `ASTFirewall` + held-out regression gates.
- **Readiness in H0–H5:**
  - Separation of `workforce_hires` from `workforce_execution_permissions` is already enforced in SQLite and `workforce/permissions.py`.
- **Exit Criteria:** Controlled multi-step engineering tasks with human-reviewable diffs, zero secret-path leakage, and full experience capture.
