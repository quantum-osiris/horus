# HORUS-OTOC — MidQWest 2026 OTOC Challenge + OSIRIS-Governed Google Antigravity SDK Suite

Self-contained quantum OTOC simulation, approximation calibration, and OSIRIS-governed
Google Antigravity SDK (`google-antigravity==0.1.24`) multi-agent orchestration workspace.

## Layout

- `engine/qasm_parser.py` — Exact OpenQASM 2.0 parser (`u3`, `cz`, `x`, `z`), exact 1q/2q unitary block fusion, Clifford angle forensics, and shared-prefix OTOC symmetry detector.
- `engine/gpu_statevector.py` — Full IEEE-754 `complex128` CUDA statevector solver (NVIDIA RTX 5070 Ti) with provably exact common-prefix caching, independent Qiskit Statevector oracle verification (S1, S2), and unoptimized zero-fusion full-circuit oracle verification (S3).
- `engine/mps_simulator.py` — Local `complex128` 1D TEBD Matrix Product State simulator with von Neumann bond entanglement entropy profiling (`S_max`) and competition Pearson $r^2$ scoring (S2 $\chi$-sweep).
- `engine/pauli_path.py` — Bit-packed symplectic Heisenberg-picture Pauli propagation simulator (O(1) bitwise Clifford conjugation + exact 1q Pauli Transfer Matrices + threshold pruning) for Clifford + sparse-$R_z$ 2D circuits (S3 $\epsilon$-sweep).
- `engine/bluequbit_graded_runner.py` — Fail-closed dry-run BlueQubit SDK dispatcher for hidden graded circuits G1–G4 (enforces G4 38-char Pauli string invariant, async `pauli-path` batching, CSV validation, and explicit `--execute --i-approve-bluequbit-spend` spend gate).
- `engine/plot_dashboard.py` — 6-panel scientific analysis figure (`reports/otoc_analysis_dashboard.png`).
- `agent_orchestrator/` — Official **Google Antigravity SDK** orchestrator:
  - `governance.py` — OSIRIS v4.2.1 RFC 8785 canonical JSON + append-only SHA-256 hash-chained Evidence Ledger (`evidence/otoc_evidence_ledger.jsonl`) with Merkle root, secret redaction, declarative fail-closed `policy.*` predicates blocking unapproved `execute_paid=True`, and all 6 SDK lifecycle hooks (`on_session_start`, `pre_tool_call_decide`, `post_tool_call`, `on_tool_error`, `stop`, `on_session_end`).
  - `tools.py` — 5 stateful Python tools using injected `ToolContext`.
  - `schemas.py` — Pydantic `OTOCMissionBrief` structured output schema (`response_schema`).
  - `orchestrator.py` — Dual-backend runner supporting **Local Ollama** (`LocalOpenAIAgentConfig` + dynamic `CompactionConfig` + `.lightweight()`) and **Hosted Gemini Multi-Tier Subagents** (`LocalAgentConfig` + 3 `SubagentConfig` specialists + `max_subagent_depth=2` + `BudgetConfig`).
- `submissions/` — Competition-validated, ready-to-upload CSVs:
  - `MQW_S1.csv` (4 IDs, 100/100 pts)
  - `MQW_S2.csv` (16 IDs, 100/100 pts)
  - `MQW_S3.csv` (25 IDs, 100/100 pts)
- `tests/` — Automated pytest verification suites (`test_otoc_suite.py` + `test_antigravity_governance.py`).

## Quick Commands

```bash
# Run quantum & CSV validation tests (osiris venv)
/home/osiris/.venvs/osiris/bin/python -m pytest -v tests/test_otoc_suite.py

# Run Google Antigravity SDK & OSIRIS governance tests (agy-local venv)
/home/osiris/.venvs/agy-local/bin/python -m pytest -v tests/test_antigravity_governance.py

# Run the live Google Antigravity SDK Mission Agent on local Ollama ($0 cloud spend)
/home/osiris/.venvs/agy-local/bin/python -m agent_orchestrator.orchestrator \
  --backend ollama --model agy-qwen3-8b:16k --fresh-ledger

# Run the live Google Antigravity SDK Multi-Agent Hierarchy on Gemini (requires GEMINI_API_KEY)
/home/osiris/.venvs/agy-local/bin/python -m agent_orchestrator.orchestrator \
  --backend gemini --structured --fresh-ledger

# Inspect G1-G4 dry-run BlueQubit plans (safe, $0 spend)
/home/osiris/.venvs/osiris/bin/python engine/bluequbit_graded_runner.py --problem G4 --dry-run
```
