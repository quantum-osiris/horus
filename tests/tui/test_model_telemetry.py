from __future__ import annotations

from types import MethodType, SimpleNamespace
from typing import Any

import pytest

from horus.engine.ollama_chat import OllamaChat, OllamaChatError
from horus.tui import runtime
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile


def _controller(client: OllamaChat, monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    monkeypatch.setattr(
        runtime,
        "get_profile",
        lambda _name: {
            "context": {"num_ctx": 16384},
            "measured": {"vram_used_mib": 999.0},
            "native_tool_call_ok": True,
            "profile_key": "",
        },
    )
    monkeypatch.setattr(
        runtime,
        "inspect_pairing_qualifications",
        lambda *_args, **_kwargs: {"competencies": {}},
    )
    controller = SimpleNamespace(
        client=client,
        chat_fn=None,
        model="demo:latest",
        provider="ollama",
        engine_id="native_horus",
        conn=None,
        state=SimpleNamespace(prompt_tokens_used=3, completion_tokens_used=2),
    )
    controller.inspect_models_telemetry = MethodType(
        runtime.HorusRuntimeController.inspect_models_telemetry,
        controller,
    )
    return controller


def _profile() -> Any:
    return detect_render_profile(force_plain=True, columns=100, rows=30)


def _assert_probe_interface(client: OllamaChat) -> None:
    assert callable(getattr(client, "probe_ps", None)), (
        "bare /model requires OllamaChat.probe_ps"
    )


def test_bare_model_command_reports_resident_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")
    _assert_probe_interface(client)
    calls: list[tuple[str, str]] = []

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        calls.append((method, path))
        if path == "/api/tags":
            return {
                "models": [
                    {"name": "demo:latest", "digest": "sha256:demo"},
                    {"name": "other:latest", "digest": "sha256:other"},
                    {"name": "cpu:latest", "digest": "sha256:cpu"},
                    {"name": "null:latest", "digest": "sha256:null"},
                ]
            }, {}
        if path == "/api/ps":
            return {
                "models": [
                    {"name": "demo:latest", "size_vram": 268435456},
                    {"model": "other:latest", "size_vram": 134217728},
                    {"name": "cpu:latest", "size_vram": 0},
                    {"name": "null:latest", "size_vram": None},
                ]
            }, {}
        raise AssertionError(f"unexpected request: {method} {path}")

    monkeypatch.setattr(client, "_request_with_headers", fake_request)
    controller = _controller(client, monkeypatch)

    result = execute_slash_command("/model", controller, _profile())

    assert result.ok is True
    assert result.data["ollama_reachable"] is True
    models = {entry["name"]: entry for entry in result.data["models"]}
    assert models["demo:latest"]["resident"] is True
    assert models["demo:latest"]["vram_mib"] == 256.0
    assert models["demo:latest"]["context_used_tokens"] == 5
    assert models["other:latest"]["resident"] is True
    assert models["other:latest"]["vram_mib"] == 128.0
    assert models["other:latest"]["context_used_tokens"] == 0
    assert models["cpu:latest"]["vram_mib"] == 0.0
    assert models["null:latest"]["vram_mib"] is None
    assert result.text.count("RESIDENT") == 4
    assert result.text.count("vram=0.0MiB") == 1
    assert result.text.count("vram=Unknown") == 1
    assert "UnknownMiB" not in result.text
    assert ("GET", "/api/ps") in calls


def test_bare_model_command_reports_offline_without_crashing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")
    _assert_probe_interface(client)
    calls: list[str] = []

    def offline_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        calls.append(path)
        raise OllamaChatError("mock offline")

    monkeypatch.setattr(client, "_request_with_headers", offline_request)
    controller = _controller(client, monkeypatch)

    result = execute_slash_command("/model", controller, _profile())

    assert result.ok is True
    assert result.data["ollama_reachable"] is False
    assert len(result.data["models"]) == 1
    assert result.data["models"][0]["name"] == "demo:latest"
    assert result.data["models"][0]["resident"] is False
    assert result.data["models"][0]["vram_mib"] is None
    assert "cold" in result.text
    assert "vram=Unknown" in result.text
    assert "999" not in result.text
    assert len(calls) == 3
    assert set(calls) == {"/api/tags", "/api/ps", "/api/version"}


def test_bare_model_command_uses_real_loopback_transport(
    mock_ollama_factory: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with mock_ollama_factory(
        tags=["demo:latest"],
        resident=["demo:latest"],
    ) as server:
        client = OllamaChat(base_url=server.base_url)
        _assert_probe_interface(client)
        controller = _controller(client, monkeypatch)

        result = execute_slash_command("/model", controller, _profile())

        assert result.ok is True
        assert result.data["ollama_reachable"] is True
        assert result.data["models"][0]["resident"] is True
        assert result.data["models"][0]["vram_mib"] is None
        assert "vram=Unknown" in result.text
        assert "999" not in result.text
        assert ("GET", "/api/ps") in server.requests_seen


def test_bare_model_command_distinguishes_unknown_from_zero(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")
    _assert_probe_interface(client)

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        if path == "/api/tags":
            return {
                "models": [
                    {"name": "missing:latest"},
                    {"name": "null:latest"},
                    {"name": "zero:latest"},
                    {"name": "positive:latest"},
                ]
            }, {}
        if path == "/api/ps":
            return {
                "models": [
                    {"name": "missing:latest"},
                    {"name": "null:latest", "size_vram": None},
                    {"name": "zero:latest", "size_vram": 0},
                    {"name": "positive:latest", "size_vram": 1572864},
                ]
            }, {}
        raise AssertionError(f"unexpected request: {method} {path}")

    monkeypatch.setattr(client, "_request_with_headers", fake_request)
    controller = _controller(client, monkeypatch)

    result = execute_slash_command("/model", controller, _profile())

    assert result.ok is True
    models = {entry["name"]: entry for entry in result.data["models"]}
    assert models["missing:latest"]["vram_mib"] is None
    assert models["null:latest"]["vram_mib"] is None
    assert models["zero:latest"]["vram_mib"] == 0.0
    assert models["positive:latest"]["vram_mib"] == 1.5
    assert all(entry["resident"] is True for entry in models.values())
    assert result.text.count("vram=Unknown") == 2
    assert "vram=0.0MiB" in result.text
    assert "vram=1.5MiB" in result.text
    assert "UnknownMiB" not in result.text


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(-1, id="negative"),
        pytest.param(True, id="boolean-true"),
        pytest.param(False, id="boolean-false"),
        pytest.param("1572864", id="string"),
        pytest.param(float("nan"), id="nan"),
        pytest.param(float("inf"), id="positive-infinity"),
        pytest.param(float("-inf"), id="negative-infinity"),
        pytest.param({}, id="object"),
        pytest.param([1], id="array"),
        pytest.param(10**400, id="overflow"),
    ],
)
def test_invalid_vram_is_unknown_without_losing_residency(
    value: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        if path == "/api/tags":
            return {"models": [{"name": "demo:latest"}]}, {}
        if path == "/api/ps":
            return {"models": [{"name": "demo:latest", "size_vram": value}]}, {}
        raise AssertionError(f"unexpected request: {method} {path}")

    monkeypatch.setattr(client, "_request_with_headers", fake_request)
    controller = _controller(client, monkeypatch)

    result = execute_slash_command("/model", controller, _profile())

    assert result.ok is True
    entry = result.data["models"][0]
    assert entry["resident"] is True
    assert entry["vram_mib"] is None
    assert "vram=Unknown" in result.text
    assert "UnknownMiB" not in result.text
    assert "999" not in result.text


def test_empty_resident_list_does_not_use_profile_history(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **_kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        if path == "/api/tags":
            return {"models": [{"name": "demo:latest"}]}, {}
        if path == "/api/ps":
            return {"models": []}, {}
        raise AssertionError(f"unexpected request: {method} {path}")

    monkeypatch.setattr(client, "_request_with_headers", fake_request)
    controller = _controller(client, monkeypatch)

    result = execute_slash_command("/model", controller, _profile())

    assert result.ok is True
    assert result.data["ollama_reachable"] is True
    entry = result.data["models"][0]
    assert entry["resident"] is False
    assert entry["vram_mib"] is None
    assert "cold" in result.text
    assert "vram=Unknown" in result.text
    assert "999" not in result.text


@pytest.mark.parametrize(
    ("response_payload", "expected"),
    [
        pytest.param({"models": {}}, [], id="object-instead-of-list"),
        pytest.param({"models": "invalid"}, [], id="string-instead-of-list"),
        pytest.param(
            {
                "models": [
                    None,
                    {"size_vram": 1},
                    {"name": ""},
                    {"model": ""},
                    {"name": "valid:latest", "size_vram": "bad"},
                ]
            },
            [{"name": "valid:latest", "size_vram": "bad"}],
            id="invalid-entries-filtered",
        ),
    ],
)
def test_probe_ps_rejects_invalid_response_shapes(
    response_payload: dict[str, Any],
    expected: list[dict[str, Any]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client = OllamaChat(base_url="http://127.0.0.1:9")
    calls: list[dict[str, Any]] = []

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> tuple[dict[str, Any], dict[str, str]]:
        calls.append(kwargs)
        return response_payload, {}

    monkeypatch.setattr(client, "_request_with_headers", fake_request)

    assert client.probe_ps() == expected
    assert calls
    assert all(call.get("max_response_bytes") == 64 * 1024 for call in calls)


def test_probe_ps_bounds_real_http_response(mock_ollama_factory: Any) -> None:
    resident = [f"model-{index:04d}-" + ("x" * 100) for index in range(1000)]
    with mock_ollama_factory(tags=[], resident=resident) as server:
        client = OllamaChat(base_url=server.base_url)

        assert client.probe_ps() == []
        assert ("GET", "/api/ps") in server.requests_seen


def test_probe_ps_handles_invalid_json_transport() -> None:
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = b'{"models": ['
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        client = OllamaChat(base_url=f"http://127.0.0.1:{server.server_address[1]}")
        assert client.probe_ps() == []
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
    assert not thread.is_alive()


def test_inference_provider_probe_ps_remains_names_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from horus.inference.ollama import OllamaInferenceProvider

    provider = OllamaInferenceProvider(base_url="http://127.0.0.1:9", timeout_s=1.0)

    def fake_request(
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        assert (method, path) == ("GET", "/api/ps")
        return {
            "models": [
                {"name": "alpha:latest", "size_vram": 1},
                {"model": "model-only:latest", "size_vram": 2},
                {"name": "gamma:latest", "size_vram": 3},
            ]
        }

    monkeypatch.setattr(provider, "_request_json", fake_request)

    result = provider.probe_ps()

    assert result == ["alpha:latest", "gamma:latest"]
    assert all(type(name) is str for name in result)
