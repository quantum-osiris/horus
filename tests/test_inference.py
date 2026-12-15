# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Tests for unified inference providers, GPU contention guard, and fail-closed routing."""

from __future__ import annotations

import json
import sys
import types
from pathlib import Path

import pytest

from horus.db import connect, init_db
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.fixture import FixtureInferenceProvider
from horus.inference.litert import LiteRTLMProvider
from horus.inference.ollama import OllamaInferenceProvider, build_ollama_attestation
from horus.inference.router import InferenceRouter


def test_fixture_provider_provenance() -> None:
    prov = FixtureInferenceProvider(responses={"two-fer": "def two_fer(): return 'ok'"})
    health = prov.health()
    assert health.available is True
    assert health.capability_class == "fixture_driven"

    resp = prov.infer(InferenceRequest(prompt="Implement two-fer"))
    assert resp.provider == "fixture"
    assert resp.capability_class == "fixture_driven"
    assert resp.is_fixture is True
    assert "two_fer" in resp.text


def test_litert_provider_absent_and_present(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Absent by default on host.
    provider = LiteRTLMProvider()
    h = provider.health()
    assert h.available is False
    assert h.capability_class == "unverified"
    assert "not present" in h.reason
    with pytest.raises(ProviderUnavailableError):
        provider.infer(InferenceRequest(prompt="hello"))

    # Simulated native litert_lm module + local bundle file.
    bundle = tmp_path / "gemma3-1b-it-int4.litertlm"
    bundle.write_bytes(b"mock-bundle")

    fake_mod = types.ModuleType("litert_lm")

    class FakeEngine:
        def __init__(self, path: str, backend: str = "CPU") -> None:
            self.path = path
            self.backend = backend

        def generate(self, prompt: str, max_tokens: int = 512) -> str:
            return f"litert({self.backend}): {prompt}"

    fake_mod.Engine = FakeEngine  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "litert_lm", fake_mod)
    monkeypatch.setattr("importlib.util.find_spec", lambda name: object() if name == "litert_lm" else None)

    litert_ready = LiteRTLMProvider(model_path=bundle, backend="GPU")
    h2 = litert_ready.health()
    assert h2.available is True
    assert h2.capability_class == "live_inference"
    assert h2.models == [bundle.name]

    resp = litert_ready.infer(InferenceRequest(prompt="ping"))
    assert resp.provider == "litert_lm"
    assert resp.capability_class == "live_inference"
    assert resp.is_fixture is False
    assert resp.text == "litert(GPU): ping"


def test_ollama_loopback_and_redirect_refusal(mock_ollama_factory) -> None:
    with pytest.raises(ProviderUnavailableError):
        OllamaInferenceProvider(base_url="http://example.com:11434")

    with mock_ollama_factory(redirect_to="http://example.com/hijack") as srv:
        client = OllamaInferenceProvider(base_url=srv.base_url)
        health = client.health()
        assert health.available is False
        assert health.capability_class == "unverified"
        assert "redirect" in health.reason.lower()
        with pytest.raises(ProviderUnavailableError, match="redirect"):
            client.infer(InferenceRequest(prompt="hello"))


def test_ollama_gpu_contention_guard_and_receipt_persistence(
    tmp_path: Path, mock_ollama_factory
) -> None:
    db_path = init_db(tmp_path / "infer.db")
    conn = connect(db_path)
    try:
        # 1. Active resident campaign model in /api/ps -> must fail closed!
        with mock_ollama_factory(
            tags=["qwen3-8b-16k:latest", "gemma3:1b"],
            resident=["qwen3-8b-16k:latest"],
        ) as srv:
            guarded = OllamaInferenceProvider(base_url=srv.base_url, allow_gpu_contend=False)
            h = guarded.health()
            assert h.available is False
            assert h.resident_models == ["qwen3-8b-16k:latest"]
            assert "contention" in h.reason.lower()

            with pytest.raises(ProviderUnavailableError, match="qwen3-8b-16k:latest"):
                guarded.infer(InferenceRequest(prompt="test"))

            router = InferenceRouter(conn, ollama_provider=guarded)
            # --provider auto must fail closed and NEVER silently fall back to fixture!
            with pytest.raises(ProviderUnavailableError, match="--provider fixture"):
                router.infer(InferenceRequest(prompt="test"), provider="auto")

            # MockOllamaServer sends X-Horus-Mock-Server -> classified fixture_driven, NEVER live_inference.
            allowed = OllamaInferenceProvider(base_url=srv.base_url, allow_gpu_contend=True)
            router_allowed = InferenceRouter(conn, ollama_provider=allowed, allow_gpu_contend=True)
            resp = router_allowed.infer(InferenceRequest(prompt="Write two_fer", model="gemma3:1b"), provider="auto")
            assert resp.provider == "ollama"
            assert resp.capability_class == "fixture_driven"
            assert resp.is_fixture is True
            assert resp.metadata["runtime_attestation"]["mock_header_detected"] is True
            assert resp.metadata["runtime_attestation"]["attested"] is False
            assert resp.receipt_id.startswith("rcpt_")
            assert all("/api/pull" not in path for _, path in srv.requests_seen)

        # 2. Silent endpoint impersonator (no mock header, non-11434 loopback port) -> unverified!
        with mock_ollama_factory(tags=["gemma3:1b"], resident=[], send_mock_header=False) as srv_imp:
            imp_provider = OllamaInferenceProvider(base_url=srv_imp.base_url)
            imp_health = imp_provider.health()
            assert imp_health.available is True
            assert imp_health.capability_class == "unverified"
            assert imp_health.metadata["attestation_tier"] == "unattested_endpoint"

            imp_router = InferenceRouter(conn, ollama_provider=imp_provider)
            imp_resp = imp_router.infer(InferenceRequest(prompt="Write two_fer"), provider="auto")
            assert imp_resp.capability_class == "unverified"
            assert imp_resp.is_fixture is False
            assert imp_resp.metadata["runtime_attestation"]["attested"] is False
            assert any(
                "non_default_ollama_port" in r
                for r in imp_resp.metadata["runtime_attestation"]["failure_reasons"]
            )

        # 3. Uncontended /api/ps + with_memory=True injects memory and persists receipt metadata.
        conn.execute(
            """
            INSERT INTO memory_entries
            (id, category, title, content, source_ref, tags_json, confidence, status, created_at, updated_at)
            VALUES
            ('mem_1','repository_architecture','Two-Fer Spec','Return One for name, one for me.','docs','["python"]',1.0,'active','2026-12-14T00:00:00Z','2026-12-14T00:00:00Z')
            """
        )
        conn.commit()
        with mock_ollama_factory(tags=["gemma3:1b"], resident=[]) as srv2:
            ollama_ok = OllamaInferenceProvider(base_url=srv2.base_url)
            router_ok = InferenceRouter(conn, ollama_provider=ollama_ok)
            resp2 = router_ok.infer(
                InferenceRequest(prompt="Two-Fer Spec"),
                provider="auto",
                with_memory=True,
            )
            assert resp2.metadata.get("memory_hit_ids") == ["mem_1"]
            row = conn.execute(
                "SELECT * FROM inference_receipts WHERE receipt_id = ?",
                (resp2.receipt_id,),
            ).fetchone()
            assert row is not None
            assert row["capability_class"] == "fixture_driven"
            assert row["is_fixture"] == 1
            assert "[PRE-WORK MEMORY]" in json.loads(row["request_json"])["system_prompt"]

        # 4. Positive attestation helper check (11434 port, valid version, 64-hex digest, done=True, duration>0).
        pos_att = build_ollama_attestation(
            base_url="http://127.0.0.1:11434",
            headers={"content-type": "application/json"},
            ollama_version="0.40.21",
            requested_model="qwen3-8b-16k",
            tag_info={"digest": "f" * 64},
            generate_resp={"model": "qwen3-8b-16k:latest", "done": True, "total_duration": 50_000_000},
        )
        assert pos_att["attested"] is True
        assert pos_att["attestation_tier"] == "attested_local_runtime"
        assert pos_att["failure_reasons"] == []
    finally:
        conn.close()
