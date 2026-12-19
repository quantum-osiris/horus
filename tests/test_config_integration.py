# SPDX-License-Identifier: Apache-2.0
"""HORUS-CONFIG-001 integration tests: full pipeline, CLI preview, mission flow.

Covers the deployment Phase 1 contract (read-only validation makes no
runtime changes) and the end-to-end governed path: profile -> validated
configuration -> configuration restrictions -> active mission -> governed
tool execution decision. Fully offline.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from config_profile_fixture import BASE_PROFILE, write_profile

from horus.configuration import preview, validate_runtime, validate_semantics, validate_syntax
from horus.configuration.__main__ import main as cli_main
from horus.configuration.policy import ConfigurationPolicy
from horus.configuration.session import (
    attach_to_session_record,
    configuration_identity,
    verify_session_config_consistency,
)
from horus.missions.authorization import MissionStore, sign_manifest
from horus.missions.capabilities import ActionRequest

KEY = b"k" * 32


def _manifest(**over) -> dict:
    now = datetime.now(timezone.utc)
    m = {
        "schema": "horus.mission-manifest.v1",
        "mission_id": str(uuid.uuid4()),
        "operator_id": "horus:operator:devin",
        "objective": "adapter integration mission",
        "deliverables": [{"id": "D1", "description": "adapter",
                          "verification": "independent",
                          "acceptance_criteria": ["receipt"]}],
        "scope": {
            "repositories": [{"repo": "demo/repo", "branches": ["main"],
                              "actions": ["read", "edit", "test"]}],
            "devices": [{"node": "node-beta", "actions": ["local_inference", "build"]}],
            "explicitly_denied": ["force_push"],
        },
        "limits": {"max_spend_usd": 0, "max_runtime_s": 3600, "max_parallel_jobs": 1},
        "rollback_policy": {"strategy": "authorized_compensating_actions",
                            "restore_points": [], "allowed_actions": ["revert_commit"]},
        "created_at": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "expires_at": (now + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nonce": uuid.uuid4().hex + uuid.uuid4().hex[:16],
    }
    m.update(over)
    return m


class TestFullPipeline:
    def test_valid_profile_through_all_stages(self, tmp_path):
        p = write_profile(tmp_path)
        raw = validate_syntax(p)          # Stage A
        cfg = validate_semantics(raw)     # Stage B
        report = validate_runtime(        # Stage C (injected probes)
            cfg,
            ollama_available=True,
            ollama_tags=["qwen25c-7b-16k:latest", "mistral:7b"],
            mission_authorized=True,
            containment_available=True,
        )
        assert report.ok

    def test_stage_a_pass_does_not_activate(self, tmp_path):
        # A profile that passes syntax validation must not become active:
        # nothing is written anywhere by validation.
        p = write_profile(tmp_path)
        before = sorted(x.name for x in tmp_path.iterdir())
        result = preview(p)
        assert result.valid is True
        after = sorted(x.name for x in tmp_path.iterdir())
        assert before == after

    def test_invalid_profile_rejected_end_to_end(self, tmp_path):
        text = BASE_PROFILE.replace("bypass_tool_permissions = false",
                                    "bypass_tool_permissions = true")
        p = write_profile(tmp_path, text)
        result = preview(p)
        assert result.valid is False
        assert any("permission-bypass" in e for e in result.stage_b_errors)


class TestCliPreview:
    def test_cli_valid_profile_exit_zero(self, tmp_path, capsys):
        p = write_profile(tmp_path)
        assert cli_main([str(p)]) == 0
        out = capsys.readouterr().out
        assert "PROFILE VALID" in out
        assert "unsupported settings" in out

    def test_cli_json_output(self, tmp_path, capsys):
        p = write_profile(tmp_path)
        assert cli_main([str(p), "--json"]) == 0
        payload = json.loads(capsys.readouterr().out)
        assert payload["valid"] is True
        assert payload["normalized"]["active_model"] == "qwen25c-7b-16k:latest"
        assert "theme" in payload["unsupported"]

    def test_cli_invalid_profile_exit_one(self, tmp_path, capsys):
        p = write_profile(tmp_path, "this is not toml at all [[[\n")
        assert cli_main([str(p)]) == 1
        assert "PROFILE REJECTED" in capsys.readouterr().out

    def test_cli_makes_no_runtime_changes(self, tmp_path):
        p = write_profile(tmp_path)
        cli_main([str(p)])
        # no backup, no active file, no scratch next to the profile
        assert [x.name for x in tmp_path.iterdir()] == ["profile.toml"]


class TestGovernedExecutionEndToEnd:
    def _store_with_mission(self, tmp_path: Path) -> tuple[MissionStore, str]:
        store = MissionStore(tmp_path / "missions.db")
        m = sign_manifest(_manifest(), KEY)
        store.activate(m["mission_id"], m, KEY)
        return store, m["mission_id"]

    def test_governed_allow_path(self, tmp_path):
        store, mid = self._store_with_mission(tmp_path)
        try:
            p = write_profile(tmp_path, name="other.toml")
            cfg = validate_semantics(validate_syntax(p))
            policy = ConfigurationPolicy(cfg)
            req = ActionRequest(
                mission_id=mid, action_id=str(uuid.uuid4()),
                idempotency_key=str(uuid.uuid4()),
                op="edit", repo="demo/repo", branch="main",
            )
            res = policy.authorize(store, req, tool="edit", containment=True)
            assert res.allowed is True and res.code == "ALLOW"
        finally:
            store.close()

    def test_governed_deny_path_config_restriction(self, tmp_path):
        store, mid = self._store_with_mission(tmp_path)
        try:
            p = write_profile(tmp_path, name="other.toml")
            cfg = validate_semantics(validate_syntax(p))
            policy = ConfigurationPolicy(cfg)
            req = ActionRequest(
                mission_id=mid, action_id=str(uuid.uuid4()),
                idempotency_key=str(uuid.uuid4()),
                op="edit", repo="demo/repo", branch="main",
            )
            res = policy.authorize(store, req, tool="write_file")  # deny in profile
            assert res.allowed is False and res.code == "CONFIG_RESTRICTED"
        finally:
            store.close()

    def test_governed_deny_path_out_of_scope(self, tmp_path):
        store, mid = self._store_with_mission(tmp_path)
        try:
            p = write_profile(tmp_path, name="other.toml")
            cfg = validate_semantics(validate_syntax(p))
            policy = ConfigurationPolicy(cfg)
            req = ActionRequest(
                mission_id=mid, action_id=str(uuid.uuid4()),
                idempotency_key=str(uuid.uuid4()),
                op="edit", repo="other/repo", branch="main",  # not in mission scope
            )
            res = policy.authorize(store, req, tool="edit", containment=True)
            assert res.allowed is False
            assert res.code == "CAPABILITY_DENIED"
        finally:
            store.close()


class TestSessionConfigurationPersistence:
    def test_session_record_roundtrip(self, tmp_path):
        p = write_profile(tmp_path, name="other.toml")
        cfg = validate_semantics(validate_syntax(p))
        ident = configuration_identity(cfg, mission_id="m-42",
                                       source_revision="79db857300ce57a8")
        session = {"session_id": "s-7", "model": "qwen25c-7b-16k:latest"}
        record = attach_to_session_record(session, ident)

        # resume: same configuration -> consistent, not expanded
        consistent, expanded = verify_session_config_consistency(
            ident, configuration_identity(cfg, mission_id="m-42",
                                          source_revision="79db857300ce57a8")
        )
        assert consistent and not expanded

        # the record survives a JSON round trip (session persistence)
        restored = json.loads(json.dumps(record))
        assert restored["session_id"] == "s-7"
        assert restored["configuration"]["config_digest"] == ident["config_digest"]

    def test_config_change_does_not_silently_expand(self, tmp_path):
        p = write_profile(tmp_path, name="a.toml")
        cfg_old = validate_semantics(validate_syntax(p))
        old_ident = configuration_identity(cfg_old)

        text = BASE_PROFILE.replace('active_model = "qwen25c-7b-16k:latest"',
                                    'active_model = "mistral:7b"')
        p2 = write_profile(tmp_path, text, name="b.toml")
        cfg_new = validate_semantics(validate_syntax(p2))
        new_ident = configuration_identity(cfg_new)

        consistent, expanded = verify_session_config_consistency(old_ident, new_ident)
        assert consistent is False and expanded is True  # reported, never silent
