# SPDX-License-Identifier: Apache-2.0
"""CFG-003. Verify local model guards before prompts leave the caller."""

import pytest

from horus.engine.ollama_chat import (
    OllamaChat,
    OllamaChatError,
    clear_adaptive_num_gpu_cache,
)
from horus.inference.base import InferenceRequest, ProviderUnavailableError
from horus.inference.ollama import OllamaInferenceProvider


def test_explicit_generate_model_still_needs_a_nonempty_inventory(mock_ollama_factory):
    with mock_ollama_factory(tags=[]) as server:
        provider = OllamaInferenceProvider(base_url=server.base_url, default_model="declared")
        with pytest.raises(ProviderUnavailableError, match="not installed"):
            provider.infer(InferenceRequest(prompt="never sent"))
        assert ("POST", "/api/generate") not in server.requests_seen


def test_invalid_residency_response_cannot_look_like_an_empty_gpu(monkeypatch):
    provider = OllamaInferenceProvider()
    monkeypatch.setattr(provider, "_request_json", lambda *a, **kw: {"models": [{}]})
    with pytest.raises(ProviderUnavailableError, match="/api/ps"):
        provider.probe_ps()


@pytest.mark.parametrize(("tags", "resident", "message"), [
    ([], [], "inventory unavailable or empty"),
    (["other"], [], "not installed"),
    (["local:latest"], ["other:latest"], "GPU contention"),
    (["local:latest"], ["local", "other"], "GPU contention"),
])
def test_guarded_chat_checks_inventory_and_residency(mock_ollama_factory, tags, resident, message):
    with mock_ollama_factory(tags=tags, resident=resident) as server:
        client = OllamaChat(server.base_url, guard_dispatch=True)
        with pytest.raises(OllamaChatError, match=message):
            client.chat("local", [{"role": "user", "content": "never sent"}], on_token=pytest.fail)
        assert ("POST", "/api/chat") not in server.requests_seen
        assert ("POST", "/api/pull") not in server.requests_seen


def test_guarded_chat_rechecks_inventory_each_turn(mock_ollama_factory):
    with mock_ollama_factory(tags=["local:latest"], resident=["local"]) as server:
        client = OllamaChat(server.base_url + "/v1", guard_dispatch=True)
        assert client.chat("local", [])["model"] == "local:latest"
        server.tags = []
        with pytest.raises(OllamaChatError, match="inventory unavailable or empty"):
            client.chat("local", [])
        assert server.requests_seen.count(("POST", "/api/chat")) == 1
        assert server.requests_seen.count(("GET", "/api/tags")) == 2


def test_guarded_chat_honours_operator_gpu_override_only(mock_ollama_factory, monkeypatch):
    monkeypatch.setenv("HORUS_ALLOW_GPU_CONTEND", "1")
    with mock_ollama_factory(tags=["local"], resident=["other"]) as server:
        client = OllamaChat(server.base_url, guard_dispatch=True)
        assert client.chat("local", [])["done"]
        strict = OllamaChat(server.base_url, guard_dispatch=True, allow_gpu_contend=False)
        with pytest.raises(OllamaChatError, match="GPU contention"):
            strict.chat("local", [])
        with pytest.raises(OllamaChatError, match="not installed"):
            client.chat("missing", [])
        assert server.requests_seen.count(("POST", "/api/chat")) == 1


def test_guarded_chat_rejects_invalid_residency_and_oversize_context(monkeypatch):
    client = OllamaChat(guard_dispatch=True)
    replies = {
        "/api/tags": {"models": [{"name": "local"}]},
        "/api/version": {"version": "1.0.0"},
        "/api/ps": {"models": [{"name": "local"}, {}]},
        "/api/show": {"model_info": {"qwen.context_length": 4096}},
    }

    def probe(method, path, **kwargs):
        assert path in replies, "no chat request may leave the guarded client"
        return replies[path], {}

    monkeypatch.setattr(client, "_request_with_headers", probe)
    with pytest.raises(OllamaChatError, match="context limit 4096"):
        client.chat("local", [], num_ctx=8192)
    with pytest.raises(OllamaChatError, match="residency"):
        client.chat("local", [], num_ctx=4096)


def test_guarded_chat_observes_disqualified_device_profile(monkeypatch):
    from horus.engine.profiles import PROFILES

    monkeypatch.setitem(PROFILES, "local", {"measured": {"status": "ENVIRONMENT_FAILURE"}})
    client = OllamaChat(guard_dispatch=True)
    monkeypatch.setattr(client, "probe_tags_detailed", lambda: ({"local": {}}, {}))
    monkeypatch.setattr(client, "probe_version", lambda: (None, {}))
    with pytest.raises(OllamaChatError, match="device resource budget"):
        client.chat("local", [])


@pytest.mark.parametrize("remote", [
    {"name": "large:cloud"}, {"name": "alias", "remote_model": "vendor/model"},
    {"name": "alias", "remote_host": "https://example.invalid"},
])
def test_cloud_entries_are_excluded_on_both_native_routes(remote, monkeypatch):
    provider = OllamaInferenceProvider()
    chat = OllamaChat(guard_dispatch=True)

    def probe(method, path, **kwargs):
        assert method == "GET", "remote entries must be rejected before dispatch"
        return {"models": [remote] if path == "/api/tags" else []}, {}

    monkeypatch.setattr(provider, "_request_json_with_headers", probe)
    monkeypatch.setattr(chat, "_request_with_headers", probe)
    assert not provider.probe_tags()
    with pytest.raises(ProviderUnavailableError):
        provider.infer(InferenceRequest(prompt="never sent", model=remote["name"]))
    with pytest.raises(OllamaChatError):
        chat.chat(remote["name"], [])


def test_show_can_identify_remote_alias_missing_from_tag_metadata(monkeypatch):
    provider = OllamaInferenceProvider()
    chat = OllamaChat(guard_dispatch=True)

    def probe(method, path, **kwargs):
        if path == "/api/show":
            return {"remote_model": "large:20b"}, {}
        assert method == "GET", "no prompt may go to a remote alias"
        return {"models": [{"name": "alias"}] if path == "/api/tags" else []}, {}

    monkeypatch.setattr(provider, "_request_json_with_headers", probe)
    monkeypatch.setattr(chat, "_request_with_headers", probe)
    with pytest.raises(ProviderUnavailableError, match="remote"):
        provider.infer(InferenceRequest(prompt="never sent", model="alias"))
    with pytest.raises(OllamaChatError, match="remote"):
        chat.chat("alias", [])


def test_chat_and_warm_preload_step_down_num_gpu_on_cuda_oom(monkeypatch):
    clear_adaptive_num_gpu_cache()
    try:
        client = OllamaChat(cold_load_retry_delay_s=0.0)
        seen_num_gpu: list[int | None] = []

        def fake_request(method, path, payload=None, **kwargs):
            if path == "/api/tags":
                return {"models": [{"name": "agy-bonsai-2-27b:4k"}]}, {}
            if path == "/api/version":
                return {"version": "0.17.0"}, {}
            assert path == "/api/chat"
            opts = (payload or {}).get("options") or {}
            num_gpu = opts.get("num_gpu")
            seen_num_gpu.append(num_gpu)
            if num_gpu is None or num_gpu > 48:
                raise OllamaChatError(
                    'Ollama HTTP 500 on /api/chat: Internal Server Error: {"error":"llama-server '
                    "startup failed after projector CPU offload retry: cudaMalloc failed: out of "
                    'memory\\nerror loading model: unable to allocate CUDA0 buffer"}'
                )
            return {
                "model": "agy-bonsai-2-27b:4k",
                "message": {"role": "assistant", "content": "ok"},
                "done": True,
            }, {}

        monkeypatch.setattr(client, "_request_with_headers", fake_request)
        reply = client.chat("agy-bonsai-2-27b:4k", [{"role": "user", "content": "explain policy=single"}])
        assert reply["content"] == "ok"
        assert seen_num_gpu == [None, 56, 48]

        # Subsequent turn reuses cached num_gpu=48 immediately without hitting OOM again.
        reply2 = client.chat("agy-bonsai-2-27b:4k", [{"role": "user", "content": "follow-up"}])
        assert reply2["content"] == "ok"
        assert seen_num_gpu == [None, 56, 48, 48]

        # Reset cache and verify warm_preload also steps down num_gpu on CUDA OOM.
        clear_adaptive_num_gpu_cache()
        seen_num_gpu.clear()
        assert client.warm_preload("agy-bonsai-2-27b:4k", num_ctx=4096) is True
        assert seen_num_gpu == [None, 56, 48]
    finally:
        clear_adaptive_num_gpu_cache()
