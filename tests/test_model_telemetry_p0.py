# SPDX-License-Identifier: Apache-2.0
"""Exercise the /model command on the real OllamaChat adapter without a provider."""
import subprocess

import pytest

from horus.engine.ollama_chat import OllamaChatError
from horus.tui.commands.registry import execute_slash_command
from horus.tui.rendering.theme import detect_render_profile
from horus.tui.runtime import HorusRuntimeController


@pytest.fixture()
def controller(tmp_path):
    repo = tmp_path / "repo"
    subprocess.run(["git", "init", "-q", repo], check=True)
    ctrl = HorusRuntimeController(
        repo=str(repo), mode="headless", model="fixture:latest", db_path=str(tmp_path / "s.db")
    )
    try:
        yield ctrl
    finally:
        ctrl.close()


@pytest.mark.parametrize("fields, expected", [
    ({"size_vram": 2**20}, 1.0), ({"size_vram": 0}, 0.0),
    ({}, None), ({"size_vram": None}, None), ({"size_vram": -1}, None),
    ({"size_vram": True}, None), ({"size_vram": "n/a"}, None),
    ({"size_vram": 0.5}, None), ({"size_vram": 10**400}, None),
])
def test_model_reports_live_bytes_only(controller, monkeypatch, fields, expected):
    calls = []

    def request(method, path, *, timeout_s):
        calls.append((method, path))
        if path == "/api/tags":
            return {"models": [{"name": controller.model}]}, {}
        assert path == "/api/ps" and timeout_s <= 5
        return {"models": [None, "bad", {}, {"model": controller.model, **fields}]}, {}

    assert callable(getattr(controller.client, "probe_ps", None)), "missing live model probe"
    monkeypatch.setattr(controller.client, "_request_with_headers", request)
    for name in ("/model", "/models"):
        answer = execute_slash_command(name, controller, detect_render_profile(force_plain=True))
        row = answer.data["models"][0]
        assert answer.ok and row["resident"] is True and row["vram_mib"] == expected
        token = "Unknown" if expected is None else f"{expected:.1f}MiB"
        assert f"vram={token} " in answer.text
    assert calls == [("GET", "/api/tags"), ("GET", "/api/ps"), ("GET", "/api/ps")]


@pytest.mark.parametrize("bad", [None, {"models": 7}, {"models": [False, {}]}])
def test_unavailable_or_invalid_ps_is_unknown(controller, monkeypatch, bad):
    def request(method, path, *, timeout_s):
        if path == "/api/tags":
            return {"models": [{"name": controller.model}]}, {}
        if bad is None:
            raise OllamaChatError("offline")
        return bad, {}

    assert callable(getattr(controller.client, "probe_ps", None))
    monkeypatch.setattr(controller.client, "_request_with_headers", request)
    result = execute_slash_command("/model", controller, detect_render_profile(force_plain=True))
    assert result.ok and "vram=Unknown " in result.text and "[cold]" not in result.text


@pytest.mark.parametrize("payload", [b"\xff", b"[" * 1100, b'{"size_vram":' + b"9" * 5000 + b"}", None],
                         ids=["invalid-utf8", "excess-depth", "huge-integer", "short-read"])
def test_bad_wire_response_does_not_break_model_listing(controller, monkeypatch, payload):
    from http.client import IncompleteRead
    from unittest.mock import MagicMock

    def open_response(request, *, timeout):
        response = MagicMock()
        read = response.__enter__.return_value.read
        if request.selector == "/api/tags":
            read.return_value = b'{"models":[{"name":"fixture:latest"}]}'
        elif payload is None:
            read.side_effect = IncompleteRead(b"{", 15)
        else:
            read.return_value = payload
        return response

    monkeypatch.setattr(controller.client._opener, "open", open_response)
    answer = execute_slash_command("/model", controller, detect_render_profile(force_plain=True))
    assert answer.ok and "vram=Unknown [Unknown]" in answer.text
