# Project HORUS (`quantum-osiris/horus`)

**Organization:** Agile Defense Systems LLC  
**Lead Architect:** Devin Phillip Davis  
**License:** Apache-2.0

HORUS is the evolutionary, independently reconstructed successor to OSIRIS: a local-first intelligence development, computational education (THOTH), persistent institutional memory, and autonomous engineering workforce platform delivered as a zero-dependency-core Python package (`horus`).

---

## Core Design Principles

1. **Zero-Dependency Core:** Core persistence (`SQLite 3` + `FTS5`), security guards (`SafePathGuard`, `ASTFirewall`), unified inference routing (`urllib.request`), and the local loopback HTTP API (`ThreadingHTTPServer` on `127.0.0.1`) run purely on Python `>=3.12` standard library modules.
2. **Explicit Capability Provenance:** Every inference call, grading result, competency award, and dataset row carries a `capability_class`:
   - `live_inference`: Actual local model inference (Ollama or LiteRT-LM).
   - `deterministic_verification`: Direct executable verification against held-out functional tests (labels the *grading*, never the *authorship* of the graded code).
   - `fixture_driven`: Deterministic CPU-only test fixture responses (`is_fixture=1`).
   - `unverified`: Unavailable or unattested probes/paths, including operator-supplied code (`--code-file`, `--submission-dir`, `--code-dir`) that has no model-authorship receipt.
3. **Anti-Mock-Credential Invariant:** Enforced both in Python domain logic and in SQLite `CHECK` constraints and `BEFORE INSERT` / `BEFORE UPDATE` triggers: credentials (`verified_credential` qualifications/degrees/competencies, and therefore `production_qualified` workforce hires) are issued **only** from passed exam attempts whose submissions are model-authored — `live_inference` backed by a non-fixture `ollama`/`litert_lm` inference receipt whose recorded output is the graded code. `fixture_driven` or `unverified` runs (including reference solutions and operator code, however well they grade) can **never** earn them; they can only be recorded as `non_credentialed_fixture` / `fixture_sandbox_only`.
4. **Zero GPU Contention / Fail-Closed Routing:** `--provider auto` never silently falls back to test fixtures. When Ollama `/api/ps` reports an active resident model in GPU VRAM, `OllamaInferenceProvider` fails closed unless `--allow-gpu-contend` (`HORUS_ALLOW_GPU_CONTEND=1`) is explicitly supplied.

---

## Installation

### Offline Isolated Editable Install (Node Beta / Air-Gapped)

```bash
python3 -m venv --system-site-packages .venv
.venv/bin/python -m pip install --no-build-isolation --no-deps -e .
```

### Standard Online / CI Install

```bash
python3 -m pip install -e ".[dev]"
```

---

## Quickstart

```bash
# Initialize HORUS_HOME (~/.horus by default) and SQLite WAL + FTS5 database
horus init

# Inspect environment, SQLite FTS5, security, and inference providers
horus doctor --json

# Run explicit fixture-driven inference (zero GPU contention, labeled fixture_driven)
horus infer --provider fixture --prompt "Explain deterministic grading" --json

# Start the loopback-only local HTTP API (default 127.0.0.1:8775)
horus serve
```

### Solve a Task and Prove It

```bash
# Keep your own test outside the repository. The model never sees it.
horus run --procedure --repo ~/code/app --accept-with ~/graders/test_accept.py "Fix clamp() in src/calc.py"
```

`VERIFIED_SUCCESS` appears only when the tests named with `--accept-with` pass in a separate process.
Without them the best outcome is `INDEPENDENT_VERIFICATION_PENDING`: the repository's own tests pass, and
nobody independent has checked the result.

### Section 15 End-to-End Demo

```bash
# CPU-only, offline: grades Exercism reference solutions labelled as TEST FIXTURES.
horus demo section15 --provider deterministic --verify-fixture-guard --json
```

The deterministic demo exercises the full THOTH + workforce + memory flow on the
non-credentialed path only: submissions are `fixture_driven`, the degree is
`non_credentialed_fixture`, the hire is `fixture_sandbox_only` (sandbox position, `run_lab_sandbox`
permission, `sandbox_assigned` project), experience is preserved and retrieved across a restart
but not recorded as professional experience, and the report states `"credentials_earned": false`.
The fixture guard also shows a production position rejecting the demo agent. Real
`verified_credential` / `production_qualified` outcomes require model-authored code:
`horus demo section15 --provider ollama` (uses the local GPU; not run in CI).

---

## Running Tests (CPU-Only, Offline)

```bash
.venv/bin/python -m pytest -q
```

---

## Documentation

- [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) — System architecture, SQLite schema invariants, security boundaries, and provider routing.
- [`docs/LITERT_COMPATIBILITY.md`](docs/LITERT_COMPATIBILITY.md) — Node Alpha (Android/ARM64) vs. Node Beta (WSL2/x86_64) LiteRT-LM compatibility investigation.
- [`docs/H6_H10_ROADMAP.md`](docs/H6_H10_ROADMAP.md) — H6–H10 preparation without premature harness lock-in or GPU campaign interference.
