# SPDX-License-Identifier: Apache-2.0
"""CFG-002/003. Parse profiles and verify injected Ollama inventories offline."""

import pytest

from config_profile_fixture import BASE_PROFILE, raw_profile, write_profile
from horus.configuration import (
    ConfigError, VibeProfileAdapter, preview, validate_runtime, validate_semantics, validate_syntax,
)


@pytest.mark.parametrize("extra", [
    "[[providers]]\nname='ollama'\napi_base='http://localhost:11435'",
    "[[models]]\nname='other'\nalias='qwen25c-7b-16k'\nprovider='ollama'",
    "[[models]]\nname='qwen25c-7b-16k'\nprovider='ollama'",
    "[[models]]\nname='other'\nprovider='ollama'\ntemperature=nan",
    "[[models]]\nname='other'\nprovider='ollama'\ninput_price=inf",
    "[[models]]\nname='other'\nprovider='ollama'\nmax_context_length=9007199254740992",
    "[future]\npreferences=[{allow_network=true}]",
    "[tools.bash.options]\nbypass_tool_permissions=true",
    "[tools.write_files]\npermission='deny'",
])
def test_ambiguous_or_unsafe_profile_has_no_preview(tmp_path, extra):
    report = preview(write_profile(tmp_path, BASE_PROFILE + "\n" + extra))
    assert not report.valid
    assert report.normalized is None and report.stage_b_errors


def test_alias_cannot_shadow_a_later_model_name(tmp_path):
    text = BASE_PROFILE.replace('alias = "qwen25c-7b-16k:latest"', 'alias = "mistral:7b"')
    text = text.replace('alias = "mistral:7b"\ntemperature', 'alias = "second"\ntemperature')
    assert not preview(write_profile(tmp_path, text)).valid


def test_stage_a_rejects_policy_in_an_unknown_model_table(tmp_path):
    path = write_profile(tmp_path, BASE_PROFILE.replace(
        'display_name =', 'extras.permission = "allow"\ndisplay_name =',
    ))
    with pytest.raises(ConfigError) as exc:
        validate_syntax(path)
    assert any("models[0].extras" in error for error in exc.value.errors)


@pytest.mark.parametrize("url", [
    "http://user:test-canary@127.0.0.1:11434/v1",
    "http://localhost:11434/v1?key=test-canary",
    "http://localhost:11434/v1#test-canary",
    "http://localhost:11434/arbitrary-path",
    "http://localhost:badport",
    "http://localhost:65536",
    "http://localhost:0",
    "http://[::1]suffix:11434",
    "https://localhost:11434/v1?key=test-canary",
])
def test_endpoint_errors_do_not_echo_credentials(tmp_path, url):
    report = preview(write_profile(tmp_path, BASE_PROFILE.replace("http://127.0.0.1:11434/v1", url)))
    assert not report.valid
    assert "api_base" in str(report.stage_b_errors)
    assert "test-canary" not in str(report)


def test_registry_resolves_actual_installed_tag_for_alias():
    raw = raw_profile()
    raw["active_model"] = raw["models"][0]["alias"] = "daily"
    raw["models"][0]["name"] = "qwen25c-7b-16k"
    config = validate_semantics(raw)
    adapter = VibeProfileAdapter()
    registry = adapter.check_model_registry(config, ollama_tags=["qwen25c-7b-16k:latest"])
    assert registry.active_model_available
    assert registry.checked[0].resolved_tag == "qwen25c-7b-16k:latest"
    assert not adapter.check_model_registry(config, ollama_tags=["daily"]).active_model_available


def test_runtime_reports_missing_model_by_installed_identity():
    raw = raw_profile()
    raw["active_model"] = raw["models"][0]["alias"] = "daily"
    report = validate_runtime(
        validate_semantics(raw), ollama_available=True, ollama_tags=["daily"],
        mission_authorized=True, containment_available=True,
    )
    assert not report.ok
    assert raw["models"][0]["name"] in " ".join(report.blocked)


def test_runtime_blocks_requests_outside_horus_context_budget():
    raw = raw_profile()
    raw["models"][0]["max_context_length"] = 1_000_000
    report = validate_runtime(
        validate_semantics(raw), ollama_available=True, ollama_tags=[raw["active_model"]],
        mission_authorized=True, containment_available=True,
    )
    assert not report.ok
    assert "context" in " ".join(report.blocked)


@pytest.mark.parametrize(("budget", "accepted"), [(16384, True), (8192, False), (0, False), (True, False)])
def test_runtime_honours_measured_device_limit(budget, accepted):
    raw = raw_profile()
    report = validate_runtime(
        validate_semantics(raw), ollama_available=True, ollama_tags=[raw["active_model"]],
        mission_authorized=True, containment_available=True, device_context_limit=budget,
    )
    assert report.ok is accepted
    if not accepted:
        assert "device context limit" in " ".join(report.blocked)


@pytest.mark.parametrize("url", ["http://localhost", "http://[::1]:11434/v1/", "http://127.0.0.1:8080"])
def test_supported_loopback_endpoints_round_trip(tmp_path, url):
    report = preview(write_profile(tmp_path, BASE_PROFILE.replace("http://127.0.0.1:11434/v1", url)))
    assert report.valid
    assert report.normalized["providers"][0]["api_base"] == url


@pytest.mark.parametrize("replacement", ['api_style = "cloud"', 'backend = "other"'])
def test_unsupported_provider_traits_are_rejected(tmp_path, replacement):
    key = replacement.split()[0]
    line = next(line for line in BASE_PROFILE.splitlines() if line.startswith(key))
    report = preview(write_profile(tmp_path, BASE_PROFILE.replace(line, replacement)))
    assert not report.valid
    assert key in str(report.stage_b_errors)


def test_excessively_nested_toml_is_a_configuration_error(tmp_path):
    nested = "[" * 2000 + "]" * 2000
    result = preview(write_profile(tmp_path, f"models = {nested}"))
    assert not result.valid
    assert result.stage_a_error or result.stage_b_errors


def test_default_deny_survives_snapshot_for_omitted_tools_and_permissions(tmp_path):
    from horus.configuration.enforcement import load_profile, restrictions_from_snapshot

    text = BASE_PROFILE.replace('default_approval_policy = "ask"', 'default_approval_policy = "deny"')
    text = text.replace('[tools.bash]\npermission = "ask"', '[tools.bash]')
    current = load_profile(write_profile(tmp_path, text))
    assert not current.error
    assert current.snapshot["bash"]["permission"] == "deny"
    assert current.snapshot["edit"]["permission"] == "deny"
    for restrictions in (current, restrictions_from_snapshot(current.snapshot, "session")):
        assert restrictions.refusal(tool="bash", command="pwd")
        assert restrictions.refusal(tool="edit", path="app.py")
        assert not restrictions.refusal(tool="read_file", path="app.py")


def test_local_inventory_excludes_ollama_cloud_tags():
    raw = raw_profile()
    raw["active_model"] = raw["models"][0]["name"] = "large:20b-cloud"
    report = VibeProfileAdapter().check_model_registry(
        validate_semantics(raw), ollama_tags=["large:20b-cloud"],
    )
    assert not report.active_model_available
