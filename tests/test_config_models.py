# SPDX-License-Identifier: Apache-2.0
"""HORUS-CFG-002/003/006: configuration model, digest and session-identity tests.

Required results (spec §6): configuration rollback -> previous configuration
restored; interrupted session -> recoverable; existing session records
remain readable; configuration changes never silently expand permissions.
"""

from __future__ import annotations

import copy

import pytest

from config_profile_fixture import effective_profile, raw_profile

from horus.configuration.activation import (
    ActivationError,
    activate_config,
    backup_active_config,
    restore_backup,
)
from horus.configuration.models import CONFIG_SCHEMA_VERSION
from horus.configuration.policy import configuration_change_expands_permissions
from horus.configuration.session import (
    IDENTITY_FIELDS,
    attach_to_session_record,
    config_digest,
    configuration_identity,
    read_session_identity,
    verify_session_config_consistency,
)


class TestNormalizedModels:
    def test_normalized_dict_is_deterministic(self):
        a = effective_profile().normalized_dict()
        b = effective_profile().normalized_dict()
        assert a == b

    def test_model_lookup_by_name_and_alias(self):
        cfg = effective_profile()
        assert cfg.model_by_name("mistral:7b") is not None
        assert cfg.active_model_def().name == "qwen25c-7b-16k:latest"

    def test_requested_context_limit(self):
        cfg = effective_profile()
        active = cfg.active_model_def()
        assert active.requested_context_limit() == 16384
        assert active.auto_compact_threshold == 12288
        assert active.auto_compact_threshold < active.max_context_length


class TestConfigDigest:
    def test_digest_stable_across_reparse(self):
        d1 = config_digest(effective_profile())
        d2 = config_digest(effective_profile())
        assert d1 == d2

    def test_digest_changes_when_model_changes(self):
        cfg = effective_profile()
        raw = raw_profile()
        raw["active_model"] = "mistral:7b"
        from horus.configuration.vibe_adapter import VibeProfileAdapter

        other = VibeProfileAdapter().adapt(raw)
        assert config_digest(cfg) != config_digest(other)

    def test_digest_is_jcs_sha256(self):
        import hashlib

        from horus.engine.bridge_receipts import jcs_dumps

        cfg = effective_profile()
        expected = hashlib.sha256(jcs_dumps(cfg.normalized_dict())).hexdigest()
        assert config_digest(cfg) == expected


class TestSessionIdentity:
    def test_identity_whitelist_fields(self):
        ident = configuration_identity(
            effective_profile(), mission_id="m-1", source_revision="79db857"
        )
        assert set(ident) == set(IDENTITY_FIELDS)
        assert ident["config_version"] == CONFIG_SCHEMA_VERSION
        assert ident["active_model"] == "qwen25c-7b-16k:latest"
        assert ident["provider"] == "ollama"
        assert ident["mission_id"] == "m-1"
        assert ident["source_revision"] == "79db857"

    def test_identity_persists_no_credentials_or_contents(self):
        ident = configuration_identity(effective_profile())
        dumped = repr(ident)
        for forbidden in ("api_base", ".env", "sensitive", "allowlist", "key ="):
            assert forbidden not in dumped

    def test_attach_and_read_preserves_existing_records(self):
        legacy = {"session_id": "s-1", "model": "old", "repo_branch": "main"}
        ident = configuration_identity(effective_profile())
        record = attach_to_session_record(legacy, ident)
        # existing fields remain readable
        assert record["session_id"] == "s-1"
        assert record["model"] == "old"
        assert read_session_identity(record) == {
            k: ident[k] for k in IDENTITY_FIELDS
        }
        # older records without identity remain readable
        assert read_session_identity(legacy) is None

    def test_resume_with_same_config_is_consistent(self):
        ident = configuration_identity(effective_profile())
        again = configuration_identity(effective_profile())
        consistent, expanded = verify_session_config_consistency(ident, again)
        assert consistent is True
        assert expanded is False

    def test_config_change_is_reported_not_silent(self):
        raw = raw_profile()
        raw["active_model"] = "mistral:7b"
        from horus.configuration.vibe_adapter import VibeProfileAdapter

        other = VibeProfileAdapter().adapt(raw)
        prev = configuration_identity(effective_profile())
        curr = configuration_identity(other)
        consistent, expanded = verify_session_config_consistency(prev, curr)
        assert consistent is False
        assert expanded is True


class TestPermissionExpansionGate:
    def test_deny_to_ask_expands(self):
        old = effective_profile()
        raw = raw_profile()
        raw["tools"]["write_file"]["permission"] = "ask"  # was "deny"
        from horus.configuration.vibe_adapter import VibeProfileAdapter

        new = VibeProfileAdapter().adapt(raw)
        expansions = configuration_change_expands_permissions(old, new)
        assert any("tools.write_file.permission: deny -> ask" in e for e in expansions)

    def test_identical_config_expands_nothing(self):
        old = effective_profile()
        new = effective_profile()
        assert configuration_change_expands_permissions(old, new) == []

    def test_allowlist_growth_expands(self):
        old = effective_profile()
        raw = raw_profile()
        raw["tools"]["bash"]["allowlist"] = list(
            raw["tools"]["bash"]["allowlist"]
        ) + ["rm -rf"]
        from horus.configuration.vibe_adapter import VibeProfileAdapter

        new = VibeProfileAdapter().adapt(raw)
        expansions = configuration_change_expands_permissions(old, new)
        assert any("allowlist" in e and "rm -rf" in e for e in expansions)

    def test_sensitive_pattern_removal_expands(self):
        old = effective_profile()
        raw = raw_profile()
        raw["tools"]["bash"]["sensitive_patterns"] = ["sudo"]
        from horus.configuration.vibe_adapter import VibeProfileAdapter

        new = VibeProfileAdapter().adapt(raw)
        expansions = configuration_change_expands_permissions(old, new)
        assert any("sensitive_patterns" in e for e in expansions)


class TestActivationRollback:
    def test_rollback_restores_previous_config(self, tmp_path):
        active = tmp_path / "active.json"
        active.write_text('{"version": 1, "active_model": "old"}\n', encoding="utf-8")

        backup = backup_active_config(active)
        assert backup.path.is_file()

        result = activate_config({"version": 1, "active_model": "new"}, active, backup=backup)
        assert result["digest"] != backup.digest
        assert "old" not in active.read_text(encoding="utf-8")

        restored = restore_backup(backup, active)
        assert restored["digest"] == backup.digest
        assert active.read_text(encoding="utf-8") == '{"version": 1, "active_model": "old"}\n'

    def test_activation_refuses_when_active_changed_since_backup(self, tmp_path):
        active = tmp_path / "active.json"
        active.write_text('{"a": 1}\n', encoding="utf-8")
        backup = backup_active_config(active)
        active.write_text('{"a": 2}\n', encoding="utf-8")  # concurrent change
        with pytest.raises(ActivationError):
            activate_config({"a": 3}, active, backup=backup)

    def test_activation_is_atomic_no_tmp_left_behind(self, tmp_path):
        active = tmp_path / "active.json"
        activate_config({"version": 1}, active)
        assert active.is_file()
        assert not (tmp_path / "active.json.tmp").exists()

    def test_restore_refuses_altered_backup(self, tmp_path):
        active = tmp_path / "active.json"
        active.write_text('{"a": 1}\n', encoding="utf-8")
        backup = backup_active_config(active)
        backup.path.write_text('{"a": "tampered"}\n', encoding="utf-8")
        with pytest.raises(ActivationError):
            restore_backup(backup, active)
