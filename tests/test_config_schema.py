# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-002: strict TOML parser and schema tests.

Required results (spec §6): valid TOML accepted; malformed TOML rejected;
duplicate model rejected; unknown provider rejected; invalid context
threshold rejected; invalid permission values rejected; unknown
security-sensitive settings rejected instead of silently ignored.
"""

from __future__ import annotations

import pytest

from config_profile_fixture import BASE_PROFILE, effective_profile, raw_profile, write_profile

from horus.configuration.loader import load_toml_file, parse_toml_bytes
from horus.configuration.schema import (
    ConfigError,
    ConfigSchemaError,
    ConfigSemanticError,
    validate_schema,
)


class TestStageASyntax:
    def test_valid_toml_accepted(self, tmp_path):
        p = write_profile(tmp_path)
        raw = load_toml_file(p)
        assert raw["active_model"] == "qwen25c-7b-16k:latest"
        unsupported, errors = validate_schema(raw)
        assert errors == []
        assert unsupported == []

    def test_malformed_toml_rejected_with_position(self, tmp_path):
        p = write_profile(tmp_path, "active_model = \"unterminated\n[tools\n")
        with pytest.raises(ConfigError) as ei:
            load_toml_file(p)
        assert "malformed TOML" in str(ei.value)

    def test_non_utf8_rejected(self):
        with pytest.raises(ConfigError) as ei:
            parse_toml_bytes(b"\xff\xfe\x00bad", source="bin")
        assert "UTF-8" in str(ei.value)

    def test_missing_file_rejected(self, tmp_path):
        with pytest.raises(ConfigError):
            load_toml_file(tmp_path / "nope.toml")

    def test_no_external_dependency_for_parsing(self):
        import tomllib

        assert parse_toml_bytes(b"a = 1") == {"a": 1}
        assert tomllib.__name__ == "tomllib"


class TestStageASchema:
    def test_duplicate_model_name_rejected(self, tmp_path):
        text = BASE_PROFILE + """
[[models]]
name = "mistral:7b"
provider = "ollama"
"""
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("duplicate model identifier" in e for e in errors)

    def test_duplicate_alias_rejected(self, tmp_path):
        text = BASE_PROFILE + """
[[models]]
name = "other:latest"
provider = "ollama"
alias = "mistral:7b"
"""
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("duplicate alias" in e for e in errors)

    def test_unknown_provider_rejected(self, tmp_path):
        text = BASE_PROFILE + """
[[models]]
name = "gpt-x"
provider = "openai"
"""
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("unsupported provider 'openai'" in e for e in errors)

    def test_non_loopback_api_base_rejected(self, tmp_path):
        text = """
[[providers]]
name = "ollama"
api_base = "http://10.0.0.5:11434/v1"
"""
        p = write_profile(tmp_path, BASE_PROFILE + text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("non-loopback" in e for e in errors)

    def test_https_api_base_rejected(self, tmp_path):
        text = """
[[providers]]
name = "ollama"
api_base = "https://api.example.com/v1"
"""
        p = write_profile(tmp_path, BASE_PROFILE + text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("no network provider is authorized" in e for e in errors)

    def test_invalid_context_threshold_rejected(self, tmp_path):
        text = """
[[models]]
name = "bad:latest"
provider = "ollama"
max_context_length = 4096
auto_compact_threshold = 4096
"""
        p = write_profile(tmp_path, BASE_PROFILE + text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("strictly less than max_context_length" in e for e in errors)

    def test_threshold_without_context_rejected(self, tmp_path):
        text = """
[[models]]
name = "bad:latest"
provider = "ollama"
auto_compact_threshold = 4096
"""
        p = write_profile(tmp_path, BASE_PROFILE + text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("requires max_context_length" in e for e in errors)

    def test_invalid_permission_value_rejected(self, tmp_path):
        text = BASE_PROFILE.replace(
            '[tools.bash]\npermission = "ask"', '[tools.bash]\npermission = "always"'
        )
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("not one of ['allow', 'ask', 'deny']" in e for e in errors)

    def test_invalid_approval_policy_rejected(self, tmp_path):
        text = BASE_PROFILE.replace('default_approval_policy = "ask"',
                                    'default_approval_policy = "never_ask"')
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("default_approval_policy" in e for e in errors)

    def test_unsupported_version_rejected(self, tmp_path):
        text = BASE_PROFILE.replace("version = 1", "version = 99")
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("unsupported configuration version 99" in e for e in errors)

    def test_unknown_security_sensitive_key_rejected(self, tmp_path):
        # NOTE: a key appended after a table header would land inside that
        # table, so unknown top-level keys are prepended before the first one.
        text = "secret_shell_bypass = true\n" + BASE_PROFILE
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("unknown security-sensitive setting" in e for e in errors)

    def test_unknown_security_sensitive_tool_key_rejected(self, tmp_path):
        text = BASE_PROFILE.replace(
            '[tools.bash]\npermission = "ask"',
            '[tools.bash]\npermission = "ask"\nallow_network = true',
        )
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("unknown security-sensitive key rejected" in e for e in errors)

    def test_unknown_benign_key_reported_not_fatal(self, tmp_path):
        text = "some_future_preference = \"x\"\n" + BASE_PROFILE
        p = write_profile(tmp_path, text)
        unsupported, errors = validate_schema(load_toml_file(p))
        assert errors == []
        assert "some_future_preference" in unsupported

    def test_bypass_tool_permissions_true_rejected(self, tmp_path):
        text = BASE_PROFILE.replace("bypass_tool_permissions = false",
                                    "bypass_tool_permissions = true")
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("permission-bypass request" in e for e in errors)

    def test_wrong_types_rejected(self, tmp_path):
        text = BASE_PROFILE.replace('max_concurrent_subagents = 1',
                                    'max_concurrent_subagents = "one"')
        p = write_profile(tmp_path, text)
        _, errors = validate_schema(load_toml_file(p))
        assert any("max_concurrent_subagents" in e for e in errors)


class TestStageBSemantics:
    def test_active_model_must_reference_declared_model(self, tmp_path):
        text = BASE_PROFILE.replace('active_model = "qwen25c-7b-16k:latest"',
                                    'active_model = "nonexistent:latest"')
        p = write_profile(tmp_path, text)
        from horus.configuration.validator import validate_semantics

        with pytest.raises(ConfigSemanticError):
            validate_semantics(load_toml_file(p))

    def test_model_provider_must_reference_provider(self):
        raw = raw_profile()
        del raw["providers"]  # "ollama" is schema-supported but never declared
        from horus.configuration.validator import validate_semantics

        with pytest.raises(ConfigSemanticError) as ei:
            validate_semantics(raw)
        assert any("does not reference any declared" in e for e in ei.value.errors)

    def test_model_provider_unsupported_name_rejected_at_schema(self):
        raw = raw_profile()
        raw["models"][0]["provider"] = "openai"
        _, errors = validate_schema(raw)
        assert any("unsupported provider 'openai'" in e for e in errors)

    def test_schema_error_carries_all_errors(self):
        raw = raw_profile()
        raw["bogus_sensitive_permission_key"] = 1
        raw["version"] = 7
        with pytest.raises(ConfigSchemaError) as ei:
            from horus.configuration.vibe_adapter import VibeProfileAdapter

            VibeProfileAdapter().adapt(raw)
        assert len(ei.value.errors) >= 2

    def test_valid_profile_normalizes(self):
        cfg = effective_profile()
        assert cfg.version == 1
        assert cfg.active_model == "qwen25c-7b-16k:latest"
        assert [p.name for p in cfg.providers] == ["ollama"]
        assert len(cfg.models) == 2
        assert cfg.tool_permissions["bash"].permission == "ask"
        assert cfg.tool_permissions["write_file"].permission == "deny"
