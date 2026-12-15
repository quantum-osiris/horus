# Project HORUS — System Architecture (`H0–H5`)

**Repository:** `QUANTUM-OSIRIS/horus`  
**License:** Apache-2.0 (`Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis`)  
**Runtime Baseline:** Python `>=3.12` (stdlib core), SQLite `WAL` + `FTS5`

---

## 1. Architectural Goals & Clean-Room Design

HORUS is an independent, clean-room, local-first engineering, computational education (THOTH), workforce synthesis, and institutional memory platform. It selectively adopts proven architectural patterns from the OSIRIS ecosystem and open-source frameworks while eliminating redundant custom registries, hash-chain admin scaffolding, and dual-licensed dependencies from the core package.

### Key Architectural Layers

1. **Configuration & Pre-Work Hook (`src/horus/config.py`)**
   - Resolves `HORUS_HOME` from environment (`$HORUS_HOME` -> `~/.horus`), ensuring zero hard-coded user paths.
   - Hosts the `PreWorkRetriever` protocol and `register_pre_work_retriever` hook so inference, THOTH labs, and workforce assignments automatically retrieve institutional memory before work begins.
   - Ships an M1 SQL/FTS5 fallback with safe token quoting (`[A-Za-z0-9_]+` -> `"tok" OR ...`) and staleness demotion (`0.35x`).

2. **Cohesive SQLite Persistence (`src/horus/db.py`)**
   - Every connection enables `PRAGMA foreign_keys = ON;` and `PRAGMA busy_timeout = 5000;`; initialization enables `PRAGMA journal_mode = WAL;`.
   - Houses unified schemas for:
     - **Inference Provenance:** `inference_receipts`
     - **THOTH Education:** `thoth_knowledge` -> `thoth_skills` -> `thoth_courses` -> `thoth_lessons` -> `thoth_laboratories` -> `thoth_lab_runs` -> `thoth_examinations` -> `thoth_exam_attempts` -> `thoth_qualifications` -> `thoth_degrees` -> `thoth_professional_experience`
     - **Computational Workforce:** `workforce_agents`, `workforce_assessments`, `workforce_competencies`, `workforce_positions`, `workforce_hires`, `workforce_execution_permissions`, `workforce_assignments`, `workforce_evaluations`
     - **Institutional Memory & Experience:** `memory_entries`, `memory_fts` (FTS5 + sync triggers), `memory_history`, `experience_records`

3. **Security Boundaries (`src/horus/security.py`)**
   - **`SafePathGuard`:** Clean-room workspace confinement with hop-by-hop symlink escape detection and strict denial of secret patterns (`.env*`, `apikey*.json`, `*.pem`, `*.key`, `*.age`, `id_*`, `*_history`, `.netrc`).
   - **`ASTFirewall`:** Static Python AST scanner supporting `mode="strict_sandbox"` to reject dangerous builtins (`exec`, `eval`, `compile`, `__import__`, `open`, `getattr`, `setattr`, `delattr`), dangerous modules (`os`, `posix`, `nt`, `subprocess`, `pty`, `importlib`, `pathlib`, `shutil`, `socket`, `ctypes`, `builtins`), `sys` attribute access/mutation, `import *`, and alias bypasses before execution.

4. **Unified Inference Interface (`src/horus/inference/`)**
   - **`OllamaInferenceProvider` (`ollama.py`):** Stdlib `urllib.request` client configured with `ProxyHandler({})`, `_NoRedirectHandler` (refusing HTTP 30x redirects), strict loopback host validation (`127.0.0.1`, `localhost`, `::1`), zero `/api/pull` calls, and a **Single-Slot GPU Contention Guard** inspecting `/api/ps` before inference.
   - **`LiteRTLMProvider` (`litert.py`):** Node Alpha (`Android / ARM64`) capability probe targeting `litert_lm` and `.litertlm`/`.task` model bundles, reporting `available=False`, `capability_class="unverified"` cleanly when absent.
   - **`FixtureInferenceProvider` (`fixture.py`):** Deterministic CPU-only test fixture strictly emitting `capability_class="fixture_driven"`, `is_fixture=True`.
   - **`InferenceRouter` (`router.py`):** Fail-closed `--provider auto` precedence (`litert_lm` if configured+available -> `ollama` if available+uncontended -> fail closed, never silently falling back to `fixture`), optional pre-work memory retrieval (`with_memory=True`), and automatic persistence to `inference_receipts`.

5. **Loopback HTTP API (`src/horus/server.py`)**
   - Stdlib `ThreadingHTTPServer` bound strictly to loopback (`127.0.0.1`, default port `8775`, avoiding OSIRIS `ide_api.py` on `8765` and `osiris-edge-bridge` on `8080`).
   - Reads SQLite directly via `db.py` and delegates inference/search to `InferenceRouter` and `retrieve_pre_work_context`.

---

## 2. Capability Classification & Anti-Mock-Credential Invariant

Every inference receipt, lab run, exam attempt, qualification, degree, workforce assessment, and competency carries an explicit `capability_class`:

| `capability_class` | Meaning | Can Issue Verified Credentials? |
| :--- | :--- | :--- |
| `live_inference` | Real local model execution (`ollama`, `litert_lm`) | Yes — only for exam submissions bound to a non-fixture `ollama`/`litert_lm` receipt whose recorded output is the graded code, graded by independent held-out deterministic tests |
| `deterministic_verification` | Direct executable verification against held-out functional tests (labels grading receipts, not authorship) | **Never** on its own — grading is deterministic, but credentials depend on who *authored* the graded code |
| `fixture_driven` | Deterministic CPU test fixture (`is_fixture=1`), including reference solutions flagged with `--fixture-submission` | **Never** (`non_credentialed_fixture` / `fixture_sandbox_only` only) |
| `unverified` | Unavailable or unattested runtime/probe, or operator-supplied code with no authorship receipt | **Never** (`non_credentialed_fixture` / `fixture_sandbox_only` only) |

### Defense-in-Depth Enforcement

- **Receipt Provenance Invariant:** `inference_receipts` enforces `CHECK` constraints guaranteeing `provider='fixture'` always has `capability_class='fixture_driven'` and `is_fixture=1`.
- **Anti-Laundering Triggers:** `BEFORE INSERT` and `BEFORE UPDATE` triggers on `thoth_lab_runs`, `thoth_exam_attempts`, and `workforce_assessments` block referencing a fixture receipt while marking the attempt/run non-fixture.
- **Credential & Hire Blocking Triggers:** `BEFORE INSERT` and `BEFORE UPDATE` triggers on `thoth_qualifications`, `thoth_degrees`, `workforce_competencies`, `workforce_hires`, and `workforce_execution_permissions` block fixture or unverified runs from earning `verified_credential`, `production_qualified`, `propose_patch`, or `execute_assignment` — including `UPDATE` escalation attempts.
- **Model-Authorship Gates:** additional separately named triggers (installed on existing databases by re-running `init_db`) require a `verified_credential` qualification/degree/competency to carry `capability_class='live_inference'` and reference a `live_inference` exam attempt, and require every `live_inference` exam attempt to reference a non-fixture `live_inference` receipt from `ollama`/`litert_lm`. A deterministic grading receipt can therefore never be laundered into authorship.
- **Sandbox-Only Assignments:** a `fixture_sandbox_only` hire may receive only `--sandbox-only` assignments (status `sandbox_assigned`, requires `run_lab_sandbox`), and their evaluations must be `fixture_driven`/`unverified`, so they never produce `thoth_professional_experience`.
- **Permission Separation:** Creating a `workforce_hires` row grants zero execution permissions; permissions must be explicitly granted via `workforce_execution_permissions`.
