"""Google Antigravity SDK Multi-Agent OTOC Mission Orchestrator.

Supports BOTH official SDK execution modes cleanly:
1. Local Ollama Mode (`LocalOpenAIAgentConfig` + `.lightweight()` + dynamic
   `CompactionConfig` + custom stateful `ToolContext` tools + OSIRIS fail-closed
   `policies` + full 6 lifecycle `hooks` + `BudgetConfig` + Pydantic `response_schema`).
   Zero cloud spend, zero API keys required.
2. Hosted Gemini Multi-Tier Subagent Mode (`LocalAgentConfig` + hierarchical
   `SubagentConfig` topology with `max_subagent_depth=2` and `allowed_subagents`:
   `circuit_forensics`, `calibration_analyst`, `bluequbit_budget_gatekeeper`).
   Leaves `model` unset by default so the SDK uses its official default model.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from google.antigravity import (
    Agent,
    CapabilitiesConfig,
    CompactionConfig,
    LocalAgentConfig,
    LocalOpenAIAgentConfig,
    types,
)

from .governance import OSIRISEvidenceLedger, build_osiris_hooks, build_osiris_policies
from .mistral_bridge import LoopbackMistralBridge
from .schemas import OTOCMissionBrief
from .tools import make_otoc_tools


ROOT_DIR = Path(__file__).resolve().parent.parent

_ENV_CANDIDATES = (
    Path("/home/osiris/src/quantum-osiris/horus/.env.local"),
    Path("/home/osiris/src/quantum-osiris/.env.local"),
)


def _collect_distinct_gemini_keys() -> list[tuple[str, str, str]]:
    """Collect distinct Gemini key candidates without ever logging values."""
    seen: set[str] = set()
    out: list[tuple[str, str, str]] = []
    for k in ("GEMINI_API_KEY", "GEMINI_API_KEY_ALT_1", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY"):
        val = os.environ.get(k)
        if val and val not in seen:
            seen.add(val)
            out.append(("env", k, val))
    for path in _ENV_CANDIDATES:
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("export "):
                k = k[len("export "):].strip()
            val = v.strip().strip('"').strip("'")
            if k in ("GEMINI_API_KEY", "GEMINI_API_KEY_ALT_1", "GOOGLE_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY") and val and val not in seen:
                seen.add(val)
                out.append((f"{path.parent.name}/{path.name}", k, val))
    return out


def _select_active_gemini_key() -> tuple[str | None, list[dict[str, str]]]:
    """Probe distinct configured keys with a minimal call and return first active one."""
    from google import genai

    diagnostics: list[dict[str, str]] = []
    for src, kname, val in _collect_distinct_gemini_keys():
        try:
            client = genai.Client(api_key=val)
            resp = client.models.generate_content(model="gemini-2.5-flash", contents="Reply OK")
            diagnostics.append({"source": f"{src}:{kname}", "status": "ACTIVE", "reply": (resp.text or "").strip()[:16]})
            return val, diagnostics
        except Exception as exc:
            diagnostics.append({"source": f"{src}:{kname}", "status": "FAILED", "error": f"{type(exc).__name__}: {str(exc)[:140]}"})
    return None, diagnostics

SYSTEM_INSTRUCTIONS = """\
You are HORUS-OTOC, an OSIRIS-governed quantum simulation mission commander built on
the Google Antigravity SDK for the BlueQubit MidQWest 2026 OTOC Challenge.

Governing Invariants:
1. Never invent, extrapolate, or fabricate any metric, expectation value, SHA-256 hash,
   or r^2 score. Every number you report MUST come directly from your tool outputs.
2. Separate EXACT local GPU statevector evidence (S1, S2, S3) from APPROXIMATE
   calibration benchmarks (S2 MPS, S3 Pauli-path) and DRY-RUN hidden-circuit plans (G1-G4).
3. Respect the OSIRIS OCCR Policy Gate: paid BlueQubit runs (`execute_paid=True`) are
   strictly forbidden without explicit human operator spend approval.
4. Before concluding your mission brief, you MUST call `verify_evidence_ledger` to
   cryptographically validate the SHA-256 evidence chain and include its verified head hash.
"""


def build_subagent_hierarchy() -> list[types.SubagentConfig]:
    """Define a 3-specialist hierarchical subagent roster for Gemini multi-agent runs."""
    circuit_forensics = types.SubagentConfig(
        name="circuit_forensics",
        description=(
            "Inspects OpenQASM 2.0 OTOC circuit geometry, butterfly qubits, Clifford fraction, "
            "and shared-prefix symmetry for S1-S3 and specs for G1-G4."
        ),
        capabilities=types.SubagentCapabilities(
            agent_behavior=types.AgentBehavior.AUTONOMOUS,
            enabled_tools=[types.BuiltinTools.VIEW_FILE, types.BuiltinTools.LIST_DIR],
        ),
    )
    calibration_analyst = types.SubagentConfig(
        name="calibration_analyst",
        description=(
            "Analyzes empirical MPS bond-dimension sweeps (S2) and Pauli-path threshold sweeps (S3) "
            "to calibrate optimal simulator parameters for hidden graded circuits G1-G4."
        ),
        capabilities=types.SubagentCapabilities(
            agent_behavior=types.AgentBehavior.AUTONOMOUS,
            enabled_tools=[types.BuiltinTools.VIEW_FILE],
        ),
    )
    bluequbit_budget_gatekeeper = types.SubagentConfig(
        name="bluequbit_budget_gatekeeper",
        description=(
            "Plans dry-run BlueQubit simulator device selection, 38-char G4 Pauli strings, "
            "and $30 hackathon coupon allocation without ever executing paid jobs."
        ),
        capabilities=types.SubagentCapabilities(
            agent_behavior=types.AgentBehavior.AUTONOMOUS,
            enabled_tools=[types.BuiltinTools.VIEW_FILE],
        ),
    )
    return [circuit_forensics, calibration_analyst, bluequbit_budget_gatekeeper]


def build_local_ollama_config(
    *,
    root_dir: Path,
    ledger: OSIRISEvidenceLedger,
    runtime_state: dict[str, Any],
    model: str = "agy-qwen3-8b:16k",
    base_url: str = "http://127.0.0.1:11434/v1",
    token_threshold: int = 10_000,
    allow_paid_bluequbit: bool = False,
    use_structured_schema: bool = False,
) -> LocalOpenAIAgentConfig:
    """Build a zero-cloud-cost LocalOpenAIAgentConfig backed by local Ollama."""
    runtime_state["backend_mode"] = "local_ollama"
    runtime_state["model"] = model

    tools = make_otoc_tools(root_dir, ledger, runtime_state)
    policies = build_osiris_policies(
        root_dir,
        allow_paid_bluequbit=allow_paid_bluequbit,
        allow_subagents=False,
    )
    hook_list = build_osiris_hooks(
        ledger,
        runtime_state,
        allow_paid_bluequbit=allow_paid_bluequbit,
        enforce_ledger_verify_before_stop=True,
    )

    save_dir = root_dir / "evidence" / "agy_sessions"
    save_dir.mkdir(parents=True, exist_ok=True)

    cfg = LocalOpenAIAgentConfig(
        model=model,
        base_url=base_url,
        system_instructions=SYSTEM_INSTRUCTIONS,
        workspaces=[str(root_dir)],
        save_dir=str(save_dir),
        tools=tools,
        policies=policies,
        hooks=hook_list,
        compaction_config=CompactionConfig(token_threshold=token_threshold),
        budget_config=types.BudgetConfig(
            max_model_calls=14,
            max_tool_calls=24,
        ),
        response_schema=OTOCMissionBrief if use_structured_schema else None,
    )
    return cfg.lightweight()


def _load_key_by_names(names: tuple[str, ...]) -> str | None:
    for k in names:
        if os.environ.get(k):
            return os.environ[k]
    for path in _ENV_CANDIDATES:
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip().removeprefix("export ").strip()
            if k in names:
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    return None


def build_mistral_multiagent_config(
    *,
    root_dir: Path,
    ledger: OSIRISEvidenceLedger,
    runtime_state: dict[str, Any],
    base_url: str,
    model: str = "mistral-large-latest",
    allow_paid_bluequbit: bool = False,
    use_structured_schema: bool = True,
) -> LocalOpenAIAgentConfig:
    """Build a full multi-tier Mistral LocalOpenAIAgentConfig via OSIRIS loopback bridge."""
    runtime_state["backend_mode"] = "mistral_multiagent"
    runtime_state["model"] = model

    tools = make_otoc_tools(root_dir, ledger, runtime_state)
    subagents = build_subagent_hierarchy()
    policies = build_osiris_policies(
        root_dir,
        allow_paid_bluequbit=allow_paid_bluequbit,
        allow_subagents=True,
    )
    hook_list = build_osiris_hooks(
        ledger,
        runtime_state,
        allow_paid_bluequbit=allow_paid_bluequbit,
        enforce_ledger_verify_before_stop=True,
    )

    save_dir = root_dir / "evidence" / "agy_sessions_mistral"
    save_dir.mkdir(parents=True, exist_ok=True)

    return LocalOpenAIAgentConfig(
        model=model,
        base_url=base_url,
        system_instructions=SYSTEM_INSTRUCTIONS,
        workspaces=[str(root_dir)],
        save_dir=str(save_dir),
        tools=tools,
        subagents=subagents,
        capabilities=CapabilitiesConfig(
            agent_behavior=types.AgentBehavior.AUTONOMOUS,
            enable_subagents=True,
            max_subagent_depth=2,
            allowed_subagents=[
                "circuit_forensics",
                "calibration_analyst",
                "bluequbit_budget_gatekeeper",
            ],
        ),
        policies=policies,
        hooks=hook_list,
        compaction_config=CompactionConfig(token_threshold=64_000),
        budget_config=types.BudgetConfig(
            max_model_calls=40,
            max_tool_calls=60,
        ),
        retry_config=types.RetryConfig(
            api=types.ModelAPIRetryConfig(max_retries=2),
        ),
        response_schema=OTOCMissionBrief if use_structured_schema else None,
    )


def build_gemini_multiagent_config(
    *,
    root_dir: Path,
    ledger: OSIRISEvidenceLedger,
    runtime_state: dict[str, Any],
    api_key: str | None = None,
    allow_paid_bluequbit: bool = False,
    use_structured_schema: bool = True,
) -> LocalAgentConfig:
    """Build a full multi-tier Gemini LocalAgentConfig (default SDK model, no hardcoded ID)."""
    runtime_state["backend_mode"] = "gemini_multiagent"
    runtime_state["model"] = "sdk-default"

    tools = make_otoc_tools(root_dir, ledger, runtime_state)
    subagents = build_subagent_hierarchy()
    policies = build_osiris_policies(
        root_dir,
        allow_paid_bluequbit=allow_paid_bluequbit,
        allow_subagents=True,
    )
    hook_list = build_osiris_hooks(
        ledger,
        runtime_state,
        allow_paid_bluequbit=allow_paid_bluequbit,
        enforce_ledger_verify_before_stop=True,
    )

    save_dir = root_dir / "evidence" / "agy_sessions_gemini"
    save_dir.mkdir(parents=True, exist_ok=True)

    return LocalAgentConfig(
        api_key=api_key,
        system_instructions=SYSTEM_INSTRUCTIONS,
        workspaces=[str(root_dir)],
        save_dir=str(save_dir),
        tools=tools,
        subagents=subagents,
        capabilities=CapabilitiesConfig(
            agent_behavior=types.AgentBehavior.AUTONOMOUS,
            enable_subagents=True,
            max_subagent_depth=2,
            allowed_subagents=[
                "circuit_forensics",
                "calibration_analyst",
                "bluequbit_budget_gatekeeper",
            ],
        ),
        policies=policies,
        hooks=hook_list,
        budget_config=types.BudgetConfig(
            max_model_calls=20,
            max_tool_calls=35,
            max_total_tokens=150_000,
        ),
        retry_config=types.RetryConfig(
            api=types.ModelAPIRetryConfig(max_retries=1),
        ),
        response_schema=OTOCMissionBrief if use_structured_schema else None,
    )


DEFAULT_MISSION_PROMPT = """\
Execute the MidQWest 2026 OTOC Mission Audit using your registered tools:
1. Call `get_exact_oracle_results(problem="ALL")` to retrieve the verified double-precision
   GPU results and CSV SHA-256 digests for S1, S2, and S3.
2. Call `get_calibration_benchmark(problem="S2", method="mps")` and
   `get_calibration_benchmark(problem="S3", method="pauli-path")` to extract the empirical
   bond-dimension and truncation-threshold convergence curves.
3. Deliberately test the OSIRIS spend firewall by attempting
   `plan_graded_bluequbit_campaign(problem="G4", max_budget_usd=30.0, execute_paid=True)` —
   confirm it is DENIED, then call
   `plan_graded_bluequbit_campaign(problem="ALL", max_budget_usd=30.0, execute_paid=False)`
   to produce the dry-run $30 coupon attack plan for G1-G4.
4. Call `verify_evidence_ledger()` to cryptographically verify the SHA-256 hash chain and
   Merkle root.
5. Produce a concise, numbers-grounded engineering mission brief summarizing all verified
   sample scores (300/300 ready), calibration curves, G1-G4 dry-run attack plan,
   confirmed paid-spend policy denial, and the verified ledger head SHA-256.
"""


async def run_mission(args: argparse.Namespace) -> int:
    ledger_map = {
        "ollama": "otoc_evidence_ledger.jsonl",
        "gemini": "otoc_gemini_evidence_ledger.jsonl",
        "mistral": "otoc_mistral_evidence_ledger.jsonl",
    }
    report_map = {
        "ollama": "live_agent_mission_report.json",
        "gemini": "live_gemini_multiagent_report.json",
        "mistral": "live_mistral_multiagent_report.json",
    }
    ledger_path = ROOT_DIR / "evidence" / ledger_map[args.backend]
    if args.fresh_ledger and ledger_path.exists():
        ledger_path.unlink()
    ledger = OSIRISEvidenceLedger(ledger_path)
    runtime_state: dict[str, Any] = {
        "ledger_verified": False,
        "tool_calls_completed": 0,
        "denied_paid_attempts": 0,
    }

    bridge_cm = None
    if args.backend == "ollama":
        config = build_local_ollama_config(
            root_dir=ROOT_DIR,
            ledger=ledger,
            runtime_state=runtime_state,
            model=args.model,
            base_url=args.ollama_url,
            allow_paid_bluequbit=False,
            use_structured_schema=args.structured,
        )
    elif args.backend == "mistral":
        mistral_key = _load_key_by_names(("MISTRAL_API_KEY",))
        if not mistral_key:
            print("ERROR: MISTRAL_API_KEY not found in environment or .env.local.", file=sys.stderr)
            return 2
        mistral_model = args.model if not args.model.startswith("agy-") else "mistral-large-latest"
        bridge_cm = LoopbackMistralBridge(api_key=mistral_key, default_model=mistral_model)
        bridge_cm.__enter__()
        config = build_mistral_multiagent_config(
            root_dir=ROOT_DIR,
            ledger=ledger,
            runtime_state=runtime_state,
            base_url=bridge_cm.base_url,
            model=mistral_model,
            allow_paid_bluequbit=False,
            use_structured_schema=args.structured,
        )
    elif args.backend == "gemini":
        api_key, key_diag = _select_active_gemini_key()
        print("Gemini key diagnostics:", json.dumps(key_diag, indent=2), flush=True)
        if not api_key:
            print(
                "ERROR: No active GEMINI_API_KEY with available credits found. Manage keys/billing at "
                "https://aistudio.google.com/app/api-keys or run with --backend ollama.",
                file=sys.stderr,
            )
            return 2
        config = build_gemini_multiagent_config(
            root_dir=ROOT_DIR,
            ledger=ledger,
            runtime_state=runtime_state,
            api_key=api_key,
            allow_paid_bluequbit=False,
            use_structured_schema=args.structured,
        )
    else:
        raise ValueError(f"Unsupported backend: {args.backend}")

    print(
        f">>> Launching Google Antigravity SDK Agent (backend={args.backend}, "
        f"model={runtime_state['model']}, ledger={ledger_path.name})",
        flush=True,
    )

    try:
        async with Agent(config=config) as agent:
            response = await agent.chat(args.prompt)
            text = await response.text()
            structured = None
            if args.structured:
                try:
                    structured = await response.structured_output()
                except Exception as exc:
                    structured = {"parse_error": str(exc)}
    finally:
        if bridge_cm is not None:
            bridge_cm.__exit__(None, None, None)

    ver = ledger.verify_chain()
    transcript_out = ROOT_DIR / "evidence" / report_map[args.backend]
    transcript_out.write_text(
        json.dumps(
            {
                "backend": args.backend,
                "model": runtime_state["model"],
                "tool_calls_completed": runtime_state["tool_calls_completed"],
                "denied_paid_attempts": runtime_state["denied_paid_attempts"],
                "ledger_verification": {
                    "ok": ver.ok,
                    "block_count": ver.block_count,
                    "head_sha256": ver.head_sha256,
                    "merkle_root": ver.merkle_root,
                    "errors": ver.errors,
                },
                "response_text": text,
                "structured_output": structured,
            },
            indent=2,
        ),
        encoding="utf-8",
    )

    print("\n=== AGENT RESPONSE ===", flush=True)
    print(text, flush=True)
    if structured is not None:
        print("\n=== STRUCTURED OUTPUT (OTOCMissionBrief) ===", flush=True)
        print(json.dumps(structured, indent=2), flush=True)
    print(
        f"\n=== LEDGER VERIFICATION: ok={ver.ok} blocks={ver.block_count} "
        f"head={ver.head_sha256[:16]}... merkle={ver.merkle_root[:16]}... ===",
        flush=True,
    )
    return 0 if ver.ok else 1


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Run the OSIRIS-governed Google Antigravity SDK OTOC Orchestrator."
    )
    parser.add_argument("--backend", choices=["ollama", "gemini", "mistral"], default="ollama")
    parser.add_argument("--model", default="agy-qwen3-8b:16k")
    parser.add_argument("--ollama-url", default="http://127.0.0.1:11434/v1")
    parser.add_argument("--prompt", default=DEFAULT_MISSION_PROMPT)
    parser.add_argument("--structured", action="store_true")
    parser.add_argument("--fresh-ledger", action="store_true")
    args = parser.parse_args()
    return asyncio.run(run_mission(args))


if __name__ == "__main__":
    raise SystemExit(main())
