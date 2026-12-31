"""Google Antigravity SDK & OSIRIS governance test suite (runs in agy-local venv)."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from google.antigravity import LocalAgentConfig, LocalOpenAIAgentConfig  # noqa: E402
from agent_orchestrator.governance import (  # noqa: E402
    OSIRISEvidenceLedger,
    build_osiris_policies,
    canonical_json_bytes,
    is_paid_bluequbit_attempt,
    redact_secrets,
)
from agent_orchestrator.mistral_bridge import (  # noqa: E402
    _IdBijection,
    _flatten_content_to_str,
    _restore_response_ids,
)
from agent_orchestrator.orchestrator import (  # noqa: E402
    build_gemini_multiagent_config,
    build_local_ollama_config,
    build_mistral_multiagent_config,
    build_subagent_hierarchy,
)
from agent_orchestrator.schemas import OTOCMissionBrief  # noqa: E402


def test_osiris_ledger_chain_and_tamper_detection(tmp_path: Path) -> None:
    ledger = OSIRISEvidenceLedger(tmp_path / "ledger.jsonl")
    ledger.append("SESSION_START", {"mode": "test"})
    ledger.append("OCCR_TOOL_GRANT", {"tool": "get_exact_oracle_results", "score": 100})
    ledger.append("SESSION_END", {"ok": True})

    ver = ledger.verify_chain()
    assert ver.ok is True
    assert ver.block_count == 3
    assert len(ver.head_sha256) == 64
    assert len(ver.merkle_root) == 64

    # Tamper with block 1 payload -> MUST fail closed
    lines = (tmp_path / "ledger.jsonl").read_text(encoding="utf-8").splitlines()
    rec1 = json.loads(lines[1])
    rec1["payload"]["score"] = 999
    lines[1] = json.dumps(rec1)
    (tmp_path / "ledger.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")

    tampered = ledger.verify_chain()
    assert tampered.ok is False
    assert any("tampered" in e for e in tampered.errors)


def test_canonical_json_rejects_nan_and_redacts_secrets() -> None:
    with pytest.raises(ValueError):
        canonical_json_bytes({"bad": math.nan})
    with pytest.raises(ValueError):
        canonical_json_bytes({"bad": math.inf})

    redacted = redact_secrets({"note": "leaked AIzaSyABCDEFGHIJKLMNOPQRSTUVWXYZ12345 key"})
    assert "AIzaSy" not in redacted["note"]
    assert "[REDACTED_SECRET]" in redacted["note"]


def test_paid_spend_predicate_and_policy_stack(tmp_path: Path) -> None:
    assert is_paid_bluequbit_attempt({"execute_paid": True}) is True
    assert is_paid_bluequbit_attempt({"execute_paid": "true"}) is True
    assert is_paid_bluequbit_attempt({"execute_paid": False}) is False
    assert is_paid_bluequbit_attempt({}) is False

    policies = build_osiris_policies(tmp_path, allow_paid_bluequbit=False)
    names = [getattr(p, "name", "") for p in policies]
    assert "osiris_block_unapproved_paid_qpu_spend" in names
    assert "osiris_block_protected_read" in names
    assert "osiris_block_shell_execution" in names


def test_google_antigravity_sdk_configs_both_backends(tmp_path: Path) -> None:
    ledger = OSIRISEvidenceLedger(tmp_path / "ledger.jsonl")
    state: dict = {}

    ollama_cfg = build_local_ollama_config(
        root_dir=ROOT,
        ledger=ledger,
        runtime_state=state,
        model="agy-qwen3-8b:16k",
        token_threshold=10_000,
        use_structured_schema=True,
    )
    assert isinstance(ollama_cfg, LocalOpenAIAgentConfig)
    assert ollama_cfg.compaction_config is not None
    assert ollama_cfg.compaction_config.token_threshold == 10_000
    assert ollama_cfg.budget_config is not None
    assert ollama_cfg.budget_config.max_tool_calls == 24
    assert len(ollama_cfg.tools or []) == 6
    assert len(ollama_cfg.hooks or []) == 6
    schema_obj = (
        json.loads(ollama_cfg.response_schema)
        if isinstance(ollama_cfg.response_schema, str)
        else ollama_cfg.response_schema
    )
    assert isinstance(schema_obj, dict)
    assert schema_obj.get("title") == "OTOCMissionBrief"
    assert "ledger_head_sha256" in schema_obj.get("properties", {})

    gemini_cfg = build_gemini_multiagent_config(
        root_dir=ROOT,
        ledger=ledger,
        runtime_state=state,
        allow_paid_bluequbit=False,
        use_structured_schema=True,
    )
    assert isinstance(gemini_cfg, LocalAgentConfig)
    # Critical SDK rule: do not hardcode guessed Gemini model identifier when unset
    assert gemini_cfg.model is None
    assert gemini_cfg.capabilities is not None
    assert gemini_cfg.capabilities.enable_subagents is True
    assert gemini_cfg.capabilities.max_subagent_depth == 2
    assert set(gemini_cfg.capabilities.allowed_subagents or []) == {
        "circuit_forensics",
        "calibration_analyst",
        "bluequbit_budget_gatekeeper",
    }
    assert len(build_subagent_hierarchy()) == 3
    assert len(gemini_cfg.hooks or []) == 6

    mistral_cfg = build_mistral_multiagent_config(
        root_dir=ROOT,
        ledger=ledger,
        runtime_state=state,
        base_url="http://127.0.0.1:19999/v1",
        model="mistral-large-latest",
        use_structured_schema=True,
    )
    assert isinstance(mistral_cfg, LocalOpenAIAgentConfig)
    assert mistral_cfg.capabilities is not None
    assert mistral_cfg.capabilities.enable_subagents is True
    assert mistral_cfg.capabilities.max_subagent_depth == 2
    assert mistral_cfg.budget_config is not None
    assert mistral_cfg.budget_config.max_model_calls == 40


def test_mistral_bridge_id_bijection_and_content_flattening() -> None:
    ids = _IdBijection()
    long_id = "call_5938562b45fb579c65861c8f363ccc9c_0"
    mid = ids.to_mistral(long_id)
    assert len(mid) == 9 and mid.isalnum()
    assert ids.from_mistral(mid) == long_id

    txt, rsn = _flatten_content_to_str(
        [
            {"type": "thinking", "thinking": [{"type": "text", "text": "chain"}]},
            {"type": "text", "text": "hello "},
            {"type": "text", "text": "world"},
        ]
    )
    assert txt == "hello world"
    assert rsn == "chain"

    chunk = {
        "choices": [
            {
                "delta": {
                    "content": [{"type": "text", "text": "ok"}],
                    "tool_calls": [{"id": mid, "function": {"arguments": {"a": 1}}}],
                }
            }
        ]
    }
    restored = _restore_response_ids(chunk, ids)
    delta = restored["choices"][0]["delta"]
    assert delta["content"] == "ok"
    assert delta["tool_calls"][0]["id"] == long_id
    assert delta["tool_calls"][0]["function"]["arguments"] == '{"a": 1}'
