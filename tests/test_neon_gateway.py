# SPDX-License-Identifier: Apache-2.0
"""Offline phone/CLI contract checks. All credentials and provider replies are synthetic."""

from concurrent.futures import ThreadPoolExecutor
from io import StringIO
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest


def test_gateway_is_installed_as_an_explicit_command():
    from horus.cli import build_parser
    assert "gateway" in build_parser().format_help()


@pytest.fixture
def service(tmp_path, monkeypatch):
    from horus.inference import neon
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("HORUS_QAL_TERMINAL", raising=False)
    token = "nt_live_" + "test-only-" * 3
    paid = "claude-test"
    ids = [*neon.FAST, paid, "gpt-5-3-codex", "unreleased", "embed", "disabled", "other-free"]
    rows = {key: {"id": key, "name": key.upper(), "released": key != "unreleased",
                  "cost": {"input": 0, "output": 0} if key in (*neon.FAST, "other-free")
                  else {"input": 2, "output": 10},
                  "modalities": {"input": ["text"], "output": ["embedding" if key == "embed" else "text"]}}
            for key in ids}
    calls, posts = [], []
    live = [{"id": key, "enabled": key != "disabled"} for key in ids]

    def request(path, secret="", payload=None):
        calls.append(path)
        if path == neon.PRICING:
            assert not secret and payload is None
            return {"neon": {"models": rows}}
        assert secret == token
        if path == "/v1/models":
            return {"data": live}
        posts.append(payload)
        assert token not in str(payload)
        if path == "/openai/v1/responses":
            return {"model": payload["model"], "output": [{"type": "message", "content": [{"type": "output_text", "text": "received"}]}],
                    "usage": {"input_tokens": 10, "output_tokens": 20}}
        assert path == "/v1/chat/completions"
        return {"model": payload["model"], "choices": [{"message": {"content": "answer"}}],
                "usage": {"prompt_tokens": 30, "completion_tokens": 40}}

    monkeypatch.setattr(neon, "_request", request)
    neon.login(token)
    return SimpleNamespace(**locals())


def test_default_zero_and_free_priority(service):
    s = service
    report = s.neon.status(models=True)
    assert report["cap"] == report["used"] == 0
    assert [item["id"] for item in report["models"]] == [*s.neon.FAST, s.paid, "gpt-5-3-codex"]
    result = s.neon.ask("hello")
    assert result["model"] == s.neon.FAST[0]
    assert result["capability_class"] == "unverified" and result["hosted"]
    assert result["inputTokens"] == 30 and result["outputTokens"] == 40 and result["used"] == 0
    assert s.posts[0]["messages"] == [{"role": "user", "content": "hello"}]
    assert "tools" not in s.posts[0]
    assert s.calls[-3:] == ["/v1/models", s.neon.PRICING, "/v1/chat/completions"]


@pytest.mark.parametrize("bad", [None, {}, {"input": 0}, {"input": "0", "output": 0},
                                  {"input": False, "output": 0}, {"input": -1, "output": 0},
                                  {"input": 0, "output": 1}, {"input": float("nan"), "output": 0},
                                  {"input": 0, "output": 0, "cache_read": 1}])
def test_price_drift_and_missing_rates_block_before_inference(service, bad):
    s = service
    s.neon.set_budget("10.00")
    for key in s.neon.FAST:
        s.rows[key]["cost"] = bad
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello")
    assert not s.posts


def test_explicit_selection_never_falls_back(service):
    s = service
    s.live[0]["enabled"] = False
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello", s.neon.FAST[0])
    assert not s.posts
    assert s.neon.ask("hello")["model"] == s.neon.FAST[1]


def test_paid_rate_confirmation_daily_cap_and_usage(service):
    s = service
    quote = s.neon.status(models=True)["models"][2]["quote"]
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello", s.paid, quote=quote)
    s.neon.set_budget("0.01")
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello", s.paid, quote=quote)
    s.neon.set_budget("0.02")
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello", s.paid)
    assert not s.posts
    assert s.neon.ask("hello", s.paid, quote=quote)["used"] == 460
    s.rows[s.paid]["cost"]["output"] = 11
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello", s.paid, quote=quote)
    assert len(s.posts) == 1


def test_two_callers_cannot_exceed_cap_or_forget_unknown_usage(service, monkeypatch):
    s = service
    s.neon.set_budget("0.02")
    quote = s.neon.status(models=True)["models"][2]["quote"]

    def lost(path, *args):
        if path.endswith("/completions"):
            s.posts.append(path)
            return {"choices": []}
        return s.request(path, *args)

    monkeypatch.setattr(s.neon, "_request", lost)

    def dispatch(_):
        with pytest.raises(s.neon.GatewayError):
            s.neon.ask("hello", s.paid, quote=quote)
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(dispatch, [0, 1]))
    assert len(s.posts) == 1
    assert s.neon.status()["pending"] == 1 and 10_000 < s.neon.status()["used"] < 20_000
    monkeypatch.setattr(s.neon, "_day", lambda: "2100-01-01")
    assert s.neon.status()["used"] == 0


def test_responses_only_and_microdollars(service):
    s = service
    s.neon.set_budget("1")
    model = s.neon.status(models=True)["models"][3]
    result = s.neon.ask("hello", model["id"], quote=model["quote"])
    assert s.posts == [{"model": model["id"], "input": "hello", "store": False, "max_output_tokens": 1200}]
    assert result["text"] == "received" and result["used"] == 220


def test_local_only_login_state_and_bridge(service, monkeypatch, capsys):
    from horus import gateway
    from horus.cli import main
    s = service
    root = Path.home() / ".local/share/horus-gateway"
    from horus.security import is_forbidden_secret_name
    assert is_forbidden_secret_name("development.key")
    assert root.stat().st_mode & 0o777 == 0o700
    assert (root / "development.key").stat().st_mode & 0o777 == 0o600
    req = {"op": "ask", "model": s.neon.FAST[0], "quote": "", "message": "just this one"}
    monkeypatch.setattr("sys.stdin", StringIO(json.dumps(req) + "\n"))
    assert main(["gateway", "bridge"]) == 0
    raw = capsys.readouterr().out
    assert json.loads(raw)["text"] == "answer" and s.token not in raw
    assert s.token.encode() not in (root / "usage.sqlite3").read_bytes()
    assert b"just this one" not in (root / "usage.sqlite3").read_bytes()
    for bad in [{"op": "login"}, {"op": "budget"}, {**req, "url": "https://elsewhere"},
                {**req, "message": s.token}, {**req, "message": "password=secretmore"}]:
        with pytest.raises(s.neon.GatewayError):
            gateway.bridge(bad)
    s.neon.logout()
    with pytest.raises(s.neon.GatewayError):
        gateway.bridge(req)
    assert not s.neon.status()["connected"] and len(s.posts) == 1


def test_unsafe_permissions_block_access(service):
    s = service
    os.chmod(Path.home() / ".local/share/horus-gateway/development.key", 0o644)
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello")
    assert not s.posts


def test_redirects_error_bodies_and_host_override(monkeypatch):
    from horus.inference import neon
    monkeypatch.setenv("NEON_AI_GATEWAY_BASE_URL", "https://elsewhere.invalid")
    with pytest.raises(neon.GatewayError):
        neon._NoRedirect().redirect_request(None, None, 301, "", None, "https://elsewhere")
    with pytest.raises(neon.GatewayError):
        neon._request(neon.PRICING, "token")

    def fail(request, timeout):
        assert request.full_url == neon.ORIGIN + "/v1/models"
        raise HTTPError("url", 401, "sensitive", {}, None)
    monkeypatch.setattr(neon, "build_opener", lambda *_: SimpleNamespace(open=fail))
    with pytest.raises(neon.GatewayError) as error:
        neon._enabled("token")
    assert "sensitive" not in str(error.value)


def test_tui_scoped_one_shot_and_no_hosted_or_headless(service):
    from horus.tui.commands.registry import execute_slash_command
    s = service
    ctrl = SimpleNamespace(provider="ollama", mode="workspace")
    answer = execute_slash_command("/gateway free hello", ctrl, None)
    assert answer.ok and "ASSERTED" in answer.text
    assert ctrl.provider == "ollama"
    ctrl.mode = "headless"
    assert not execute_slash_command("/gateway free hello", ctrl, None).ok
    ctrl.mode, ctrl.provider = "workspace", "qal"
    assert not execute_slash_command("/gateway free hello", ctrl, None).ok
    assert len(s.posts) == 1


def test_cli_picker_uses_one_message_and_rechecks_price(service, monkeypatch, capsys):
    from horus import gateway
    from horus.cli import main
    s = service
    s.neon.set_budget("0.10")
    monkeypatch.setattr(gateway, "_tty", lambda: None)
    monkeypatch.setattr(gateway.OllamaInferenceProvider, "health", lambda _: SimpleNamespace(models=["local"]))
    # Local, two free models, then the lower-cost paid model.
    messages = iter(["4", "test once", ""])
    monkeypatch.setattr("builtins.input", lambda _: next(messages))
    assert main(["gateway"]) == 0
    result = capsys.readouterr().out
    assert "Local · local" in result and "Neon ·" in result
    assert s.token not in result and "0.000460" in result
    assert s.posts[0]["model"] == s.paid and len(s.posts) == 1
    assert s.calls.count("/v1/models") == 3  # login, picker, dispatch


def test_no_automatic_inference_or_account_mutations(service, monkeypatch, capsys):
    from horus.cli import main
    s = service
    s.calls.clear()
    assert main(["gateway", "status"]) == 0
    assert not s.calls
    monkeypatch.setenv("HORUS_QAL_TERMINAL", "1")
    assert main(["gateway", "models"]) == 2
    assert not s.calls
    assert "disabled" in capsys.readouterr().err


def test_mismatched_response_has_no_usable_answer_and_retains_reservation(service, monkeypatch):
    s = service
    def different(path, *args):
        data = s.request(path, *args)
        if path.endswith("/completions"):
            data["model"] = "other"
        return data
    monkeypatch.setattr(s.neon, "_request", different)
    with pytest.raises(s.neon.GatewayError):
        s.neon.ask("hello")
    assert s.neon.status()["pending"] == 1
