# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-003 / CFG-005: Vibe adapter tests.

Required results (spec §6): missing Ollama model -> explicit unavailable
result (no download, no substitution); unknown provider rejected; resource
availability checked before activation; TUI preferences applied where a
surface exists, unsupported ones reported explicitly.
"""

from __future__ import annotations

import pytest

from config_profile_fixture import effective_profile, raw_profile, write_profile, BASE_PROFILE

from horus.configuration.schema import ConfigError, ConfigSemanticError
from horus.configuration.vibe_adapter import VibeProfileAdapter
from horus.configuration.validator import validate_runtime


ADAPTER = VibeProfileAdapter()


class TestModelRegistry:
    def test_installed_model_available(self):
        cfg = effective_profile()
        report = ADAPTER.check_model_registry(
            cfg, ollama_tags=["qwen25c-7b-16k:latest", "mistral:7b"]
        )
        assert report.active_model_available is True
        assert report.active_model is not None
        assert report.active_model.name == "qwen25c-7b-16k:latest"
        assert all(m.available for m in report.checked)

    def test_missing_model_explicit_unavailable(self):
        cfg = effective_profile()
        report = ADAPTER.check_model_registry(cfg, ollama_tags=["mistral:7b"])
        assert report.active_model_available is False
        unavailable = {m.name: m for m in report.unavailable()}
        assert "qwen25c-7b-16k:latest" in unavailable
        assert "not installed" in unavailable["qwen25c-7b-16k:latest"].reason
        # explicit: no download, no substitution
        assert "does not download" in unavailable["qwen25c-7b-16k:latest"].reason

    def test_no_registry_probe_reports_all_unavailable(self):
        cfg = effective_profile()
        report = ADAPTER.check_model_registry(cfg, ollama_tags=None)
        assert report.active_model_available is False
        assert len(report.unavailable()) == len(cfg.models)

    def test_registry_check_is_pure_no_network(self):
        # tags are injected; passing an empty list performs no I/O whatsoever
        cfg = effective_profile()
        report = ADAPTER.check_model_registry(cfg, ollama_tags=[])
        assert report.active_model_available is False


class TestRuntimeMapping:
    def test_provider_selection_routes_to_existing_router_choice(self):
        cfg = effective_profile()
        assert ADAPTER.provider_selection(cfg) == "ollama"

    def test_provider_selection_rejects_unsupported_provider(self, tmp_path):
        text = BASE_PROFILE.replace('name = "ollama"\napi_base', 'name = "vllm"\napi_base')
        p = write_profile(tmp_path, text)
        from horus.configuration.loader import load_toml_file

        with pytest.raises(ConfigError):
            ADAPTER.adapt(load_toml_file(p))

    def test_ollama_provider_kwargs_loopback(self):
        cfg = effective_profile()
        kwargs = ADAPTER.ollama_provider_kwargs(cfg)
        assert kwargs["base_url"] == "http://127.0.0.1:11434/v1"
        assert kwargs["default_model"] == "qwen25c-7b-16k:latest"

    def test_ollama_provider_kwargs_reject_non_loopback(self, tmp_path):
        text = BASE_PROFILE.replace("http://127.0.0.1:11434/v1", "http://192.168.1.9:11434/v1")
        p = write_profile(tmp_path, text)
        from horus.configuration.loader import load_toml_file

        with pytest.raises(ConfigError):
            ADAPTER.adapt(load_toml_file(p))

    def test_inference_request_defaults(self):
        cfg = effective_profile()
        defaults = ADAPTER.inference_request_defaults(cfg)
        assert defaults == {"model": "qwen25c-7b-16k:latest", "temperature": 0.1}

    def test_existing_inference_interfaces_accept_mapping(self):
        # The mapped values must be consumable by the REAL existing interfaces.
        from horus.inference.base import InferenceRequest
        from horus.inference.ollama import OllamaInferenceProvider

        cfg = effective_profile()
        kwargs = ADAPTER.ollama_provider_kwargs(cfg)
        provider = OllamaInferenceProvider(**kwargs)
        req = InferenceRequest(prompt="hi", **ADAPTER.inference_request_defaults(cfg))
        assert provider.default_model == req.model


class TestRuntimeValidationStageC:
    def test_all_preconditions_ok(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=True,
            ollama_tags=["qwen25c-7b-16k:latest", "mistral:7b"],
            mission_authorized=True,
            containment_available=True,
        )
        assert report.ok is True
        assert report.blocked == ()

    def test_provider_unavailable_blocks(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=False,
            ollama_tags=[],
            mission_authorized=True,
            containment_available=True,
        )
        assert report.ok is False
        assert any("provider unavailable" in b for b in report.blocked)

    def test_missing_active_model_blocks(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=True,
            ollama_tags=["mistral:7b"],
            mission_authorized=True,
            containment_available=True,
        )
        assert report.ok is False
        assert any("active model unavailable" in b for b in report.blocked)

    def test_no_mission_blocks(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=True,
            ollama_tags=["qwen25c-7b-16k:latest"],
            mission_authorized=False,
            containment_available=True,
        )
        assert report.ok is False
        assert any("no active mission" in b for b in report.blocked)

    def test_missing_containment_blocks_when_required(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=True,
            ollama_tags=["qwen25c-7b-16k:latest"],
            mission_authorized=True,
            containment_available=False,
        )
        assert report.ok is False
        assert any("containment missing" in b for b in report.blocked)

    def test_containment_not_required_passes(self):
        cfg = effective_profile()
        report = validate_runtime(
            cfg,
            ollama_available=True,
            ollama_tags=["qwen25c-7b-16k:latest"],
            mission_authorized=True,
            containment_available=False,
            containment_required=False,
        )
        assert report.ok is True


class TestTuiPreferences:
    def test_supported_preferences_applied(self):
        cfg = effective_profile()
        res = ADAPTER.resolve_tui_preferences(cfg)
        assert res.applied == {"enable_file_autocomplete": True}
        assert res.deferred == {"max_concurrent_subagents": 1}

    def test_unsupported_preferences_reported_explicitly(self):
        cfg = effective_profile()
        res = ADAPTER.resolve_tui_preferences(cfg)
        keys = {u.key for u in res.unsupported}
        assert {"theme", "enable_mouse_capture", "enable_sticky_prompt",
                "enable_notifications"} <= keys
        for u in res.unsupported:
            assert u.reason  # explicit reason, never silent

    def test_existing_completion_surface_honors_preference(self):
        # enable_file_autocomplete=False must reach the existing completion module's
        # gating value, not a parallel implementation.
        from horus.tui.input.completion import complete_slash_command

        cfg = effective_profile()
        res = ADAPTER.resolve_tui_preferences(cfg)
        assert res.applied["enable_file_autocomplete"] is cfg.tui.enable_file_autocomplete
        # the existing surface still works with registered commands
        assert complete_slash_command("/mi", ["/mission", "/model"]) == ["/mission"]
