"""HORUS :8790 worker: bind policy, bearer gate, legacy /health, worktree dispatch and receipts."""
from __future__ import annotations

import json
import subprocess
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

pytest.importorskip("cryptography")

from horus.worker import backlog, dispatch, legacy, server  # noqa: E402

TOKEN = "test-token-not-a-secret"


def _git(repo: Path, *a: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


@pytest.fixture()
def repo(tmp_path, monkeypatch):
    root = tmp_path / "ws"
    r = root / "demo"
    r.mkdir(parents=True)
    _git(r, "init", "-q", "-b", "main")
    (r / "a.txt").write_text("one\n")
    (r / "tests").mkdir()
    (r / "tests" / "__init__.py").write_text("")
    _git(r, "add", ".")
    _git(r, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "init")
    (r / "dirty.txt").write_text("operator edit in progress\n")  # must never be touched
    monkeypatch.setenv("HORUS_WORKSPACE_ROOT", str(root))
    monkeypatch.setenv("HORUS_HOME", str(tmp_path / "home"))
    return r


def fake_runner(argv, cwd, timeout):
    if "pytest" in argv:  # verification command
        return subprocess.CompletedProcess(argv, 0, "ok", "")
    Path(cwd, "a.txt").write_text("two\n")
    Path(cwd, "new.py").write_text("x = 1\n")
    return subprocess.CompletedProcess(argv, 0, "edited", "")


def test_bind_policy_refuses_wildcard_and_lan():
    assert server.check_bind_host("127.0.0.1") == "127.0.0.1"
    assert server.check_bind_host("100.116.225.71") == "100.116.225.71"
    for bad in ("0.0.0.0", "::", "192.168.1.10", "10.120.62.107"):
        with pytest.raises(ValueError):
            server.check_bind_host(bad)


def test_dispatch_runs_in_isolated_worktree_and_writes_receipt(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=fake_runner)
    t = d.submit("claude", "demo", "change a.txt", wait=True)
    assert t.state == "done", t.error
    assert t.branch == f"agent/{t.task_id}"
    assert Path(t.worktree).parent == dispatch.horus_home() / "worktrees"
    # The operator's checkout is untouched.
    assert (repo / "a.txt").read_text() == "one\n"
    assert (repo / "dirty.txt").exists()
    assert _git(repo, "rev-parse", "--abbrev-ref", "HEAD").strip() == "main"
    r = t.receipt
    assert r["changed_files"] == ["a.txt", "new.py"]
    assert r["verify"]["exit_code"] == 0 and "pytest" in r["verify"]["cmd"]
    assert r["pushed"] is False
    body = {k: r[k] for k in r if k not in ("agent_output_tail", "verify_tail", "worker_signature_ed25519_b64")}
    assert dispatch.receipt_sha256(body) == t.receipt_jcs_sha256
    assert "+two" in d.diff(t.task_id)
    assert "/approve" in dispatch.receipt_text(t)
    d.discard(t.task_id)
    assert not Path(t.worktree).exists()


def test_dispatch_refuses_repo_outside_workspace(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=fake_runner)
    with pytest.raises(dispatch.DispatchError, match="REPO_OUTSIDE_WORKSPACE"):
        d.submit("claude", str(tmp_path), "x")
    with pytest.raises(dispatch.DispatchError, match="UNKNOWN_AGENT"):
        d.submit("rm", "demo", "x")


def test_approve_requires_done_task(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=lambda a, c, t: subprocess.CompletedProcess(a, 0, "", ""))
    t = d.submit("claude", "demo", "noop", wait=True)
    with pytest.raises(dispatch.DispatchError, match="NOTHING_TO_PUSH"):
        d.approve(t.task_id)


def test_keyboard_commands_route_to_dispatcher(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=fake_runner)
    out = server.chat_command("/agent claude repo=demo fix the thing", d, "demo")
    assert out["ok"] and "Queued t-" in out["output_text"]
    assert server.chat_command("hello there", d, "demo") is None
    assert server.chat_command("/agent", d, "demo")["error"] == "USAGE"


def test_backlog_lists_and_dedupes(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir(), b.mkdir()
    (a / "item.md").write_text("do x")
    (b / "item.md").write_text("do x")
    (b / "other.txt").write_text("do y")
    (b / "blob.zip").write_bytes(b"PK")
    monkeypatch.setenv("HORUS_BACKLOG_DIRS", f"{a}:{b}")
    items = backlog.list_items()
    assert [i["name"] for i in items] == ["item.md", "other.txt"]
    assert "do y" in backlog.item_prompt(backlog.resolve_item("2"))


@pytest.fixture()
def live(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    monkeypatch.setattr(legacy, "probe_local_ollama", lambda **kw: {"online": True, "models": ["m"]})
    original = legacy.execute_governed_cli_command
    d = dispatch.Dispatcher(runner=fake_runner)
    ident = legacy.WorkerEd25519Identity(legacy.Ed25519PrivateKey.generate())
    h = server.build_handler(token=TOKEN, dispatcher=d, default_repo="demo", worker_identity=ident,
                             trusted_client_keys={})
    srv = ThreadingHTTPServer(("127.0.0.1", 0), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    legacy.execute_governed_cli_command = original


def _req(url, data=None, token=None):
    req = urllib.request.Request(url, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_legacy_health_is_backward_compatible(live):
    code, body = _req(live + "/health")
    assert code == 200
    assert body["status"] == "ONLINE" and body["schema"] == "osiris.cli-worker.v1"
    assert body["models"] == ["m"] and body["signing_domain"] == legacy.HEALTH_SIGNING_DOMAIN


def test_agent_routes_need_bearer_even_on_loopback(live):
    assert _req(live + "/v1/agent/tasks")[0] == 401
    assert _req(live + "/v1/agent/tasks", token="wrong")[0] == 401
    code, body = _req(live + "/v1/agent/tasks", token=TOKEN)
    assert code == 200 and "agents" in body
    code, body = _req(live + "/v1/agent/dispatch", {"agent": "claude", "prompt": "x"}, token=TOKEN)
    assert code == 202 and body["task"]["task_id"].startswith("t-")


def test_legacy_post_still_requires_ed25519_signature(live):
    code, body = _req(live + "/v1/cli/execute", {"command": "/status"}, token=TOKEN)
    assert code == 401 and body["error"] == "CLIENT_AUTH_REQUIRED"


def test_non_loopback_peer_needs_bearer(monkeypatch):
    assert server._is_loopback("127.0.0.1")
    assert not server._is_loopback("100.88.179.24")


# ---- RFC 8785 canonicalization (receipts must never use a sorted-json fallback) ----
JCS_VECTOR = {"\ue000": 1, "\U00010000": 2}
JCS_HEX = "7b22f0908080223a322c22ee8080223a317d"
JCS_SHA = "9d4cdc71dda603c42f9b21d88d0c2ffc31a76cd1bd461d7359406cf169845f1e"


def test_receipt_canonicalization_matches_rfc8785_utf16_key_order():
    import hashlib

    assert legacy.jcs_canonical_bytes(JCS_VECTOR).hex() == JCS_HEX
    assert dispatch.receipt_sha256(JCS_VECTOR) == JCS_SHA
    assert hashlib.sha256(bytes.fromhex(JCS_HEX)).hexdigest() == JCS_SHA


def test_missing_rfc8785_fails_closed_before_dispatch(repo, monkeypatch):
    monkeypatch.setattr(legacy, "_rfc8785", None)
    with pytest.raises(legacy.CanonicalizationUnavailable):
        legacy.jcs_canonical_bytes({"a": 1})
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=fake_runner)
    with pytest.raises(dispatch.DispatchError, match="RFC8785_UNAVAILABLE"):
        d.submit("claude", "demo", "x")
    assert not (dispatch.horus_home() / "worktrees").exists()


# ---- legacy contracts + token gate, with a pinned client and a simulated tailnet peer ----
import base64 as _b64  # noqa: E402


@pytest.fixture()
def contract(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    monkeypatch.setattr(legacy, "probe_local_ollama", lambda **kw: {"online": True, "models": ["m1", "m2"]})
    monkeypatch.setattr(legacy, "select_default_worker_model", lambda **kw: "m1")
    calls = []

    def fake_ollama(prompt, *a, **kw):
        calls.append(prompt)
        return True, "fake reply", "m1"

    monkeypatch.setattr(legacy, "call_local_ollama", fake_ollama)
    original = legacy.execute_governed_cli_command
    client = legacy.Ed25519PrivateKey.generate()
    from cryptography.hazmat.primitives import serialization as _ser
    pub = _b64.b64encode(client.public_key().public_bytes(_ser.Encoding.Raw, _ser.PublicFormat.Raw)).decode()
    ident = legacy.WorkerEd25519Identity(legacy.Ed25519PrivateKey.generate())
    d = dispatch.Dispatcher(runner=fake_runner)
    servers = {}
    for name, peer in (("usb", None), ("tailnet", "100.88.179.24")):
        h = server.build_handler(token=TOKEN, dispatcher=d, default_repo="demo", worker_identity=ident,
                                 trusted_client_keys={"phone": pub}, ollama_caller=fake_ollama)
        if peer:
            class Peer(h):  # the socket is loopback in tests; present a Tailscale peer address
                def setup(self):
                    super().setup()
                    self.client_address = (peer, 40000)
            h = Peer
        srv = ThreadingHTTPServer(("127.0.0.1", 0), h)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers[name] = (srv, f"http://127.0.0.1:{srv.server_address[1]}")
    yield {"usb": servers["usb"][1], "tailnet": servers["tailnet"][1], "client": client, "ident": ident, "calls": calls}
    for srv, _ in servers.values():
        srv.shutdown()
    legacy.execute_governed_cli_command = original


def _signed(base, path, body, client, token=None):
    raw = json.dumps(body).encode()
    h = legacy.sign_client_request_headers(client, key_id="phone", method="POST", route_path=path, raw_body=raw)
    h["Content-Type"] = "application/json"
    if token:
        h["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, data=raw, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


@pytest.mark.parametrize("command,model", [("/status", "deterministic-status"), ("/ask hello", "m1"),
                                           ("plain chat text", "m1")])
def test_legacy_signed_execute_contract_over_usb(contract, command, model):
    code, body = _signed(contract["usb"], "/v1/cli/execute", {"command": command}, contract["client"])
    assert code == 200, body
    for key in ("ok", "execution_id", "task_id", "output_text", "receipt_jcs_sha256", "receipt_body",
                "worker_signature_ed25519_b64", "signing_domain", "worker_pubkey_ed25519_b64"):
        assert key in body
    assert body["model_used"] == model
    assert body["receipt_jcs_sha256"] == legacy.compute_jcs_receipt_sha256(body["receipt_body"])
    assert legacy.verify_worker_domain_jcs_signature(body["worker_pubkey_ed25519_b64"], legacy.RECEIPT_SIGNING_DOMAIN,
                                                     body["receipt_body"], body["worker_signature_ed25519_b64"])


def test_legacy_enhance_contract_over_usb(contract):
    code, body = _signed(contract["usb"], "/v1/enhance", {"draft": "make this clearer", "preset": "concise"},
                         contract["client"])
    assert code == 200 and body["ok"] and body["output_text"]


def test_health_models_over_usb_without_token(contract):
    code, body = _req(contract["usb"] + "/health")
    assert code == 200 and body["models"] == ["m1", "m2"]
    assert legacy.verify_worker_domain_jcs_signature(
        body["worker_pubkey_ed25519_b64"], legacy.HEALTH_SIGNING_DOMAIN,
        {k: v for k, v in body.items() if k not in ("signing_domain", "worker_signature_ed25519_b64")},
        body["worker_signature_ed25519_b64"])


@pytest.mark.parametrize("token", [None, "", "wrong-token"])
def test_tailnet_rejects_missing_or_invalid_token_on_every_route(contract, token):
    t = contract["tailnet"]
    assert _req(t + "/health", token=token)[0] == 401
    assert _req(t + "/healthz", token=token)[0] == 401
    assert _req(t + "/v1/agent/tasks", token=token)[0] == 401
    assert _req(t + "/v1/backlog", token=token)[0] == 401
    assert _req(t + "/v1/agent/dispatch", {"agent": "claude", "prompt": "x"}, token=token)[0] == 401
    # A valid Ed25519 signature alone is not enough off-loopback.
    assert _signed(t, "/v1/cli/execute", {"command": "/status"}, contract["client"], token=token)[0] == 401
    assert _signed(t, "/v1/enhance", {"draft": "x"}, contract["client"], token=token)[0] == 401
    assert contract["calls"] == []


def test_tailnet_with_token_serves_health_and_signed_execute(contract):
    t = contract["tailnet"]
    assert _req(t + "/health", token=TOKEN)[0] == 200
    code, body = _signed(t, "/v1/cli/execute", {"command": "/status"}, contract["client"], token=TOKEN)
    assert code == 200 and body["ok"]
    # Token without the pinned signature is still refused on the legacy route.
    assert _req(t + "/v1/cli/execute", {"command": "/status"}, token=TOKEN)[0] == 401


@pytest.mark.parametrize("token", [None, "wrong-token"])
def test_privileged_routes_over_usb_need_token(contract, token):
    u = contract["usb"]
    for path, body in (("/v1/agent/tasks", None), ("/v1/backlog", None), ("/v1/agent/dispatch", {"agent": "claude", "prompt": "x"}),
                       ("/v1/agent/approve", {"task_id": "t-000000000000"}), ("/v1/agent/discard", {"task_id": "t-000000000000"}),
                       ("/v1/backlog/dispatch", {"item": "1", "agent": "claude"})):
        assert _req(u + path, body, token=token)[0] == 401, path


def test_keyboard_agent_commands_over_usb_need_token(contract):
    u = contract["usb"]
    code, body = _signed(u, "/v1/cli/execute", {"command": "/agent claude fix it"}, contract["client"])
    assert body["error"] == "BEARER_TOKEN_REQUIRED" and not body["ok"]
    code, body = _signed(u, "/v1/cli/execute", {"command": "/agents"}, contract["client"], token=TOKEN)
    assert code == 200 and "claude=" in body["output_text"]


def test_approve_pushes_branch_and_opens_pr_with_mocks_only(repo, monkeypatch):
    monkeypatch.setattr(dispatch, "_engine_bin", lambda n: "/bin/true")
    d = dispatch.Dispatcher(runner=fake_runner)
    t = d.submit("claude", "demo", "change a.txt", wait=True)
    calls = []
    real_git = dispatch._git

    def fake_git(repo_path, *args, **kw):
        if args and args[0] == "push":
            calls.append(("git",) + args)
            return subprocess.CompletedProcess(args, 0, "", "")
        return real_git(repo_path, *args, **kw)

    def fake_run(argv, **kw):
        calls.append(tuple(argv[:3]))
        return subprocess.CompletedProcess(argv, 0, "https://example.invalid/pr/1\n", "")

    monkeypatch.setattr(dispatch, "_git", fake_git)
    monkeypatch.setattr(dispatch.shutil, "which", lambda n: "/usr/bin/gh")
    monkeypatch.setattr(dispatch.subprocess, "run", fake_run)
    out = d.approve(t.task_id)
    assert ("git", "push", "-u", "origin", t.branch) in calls
    assert ("gh", "pr", "create") in calls
    assert not any("merge" in c for call in calls for c in call)
    assert out.state == "approved" and out.pr_url == "https://example.invalid/pr/1"
    with pytest.raises(dispatch.DispatchError, match="NOT_APPROVABLE"):
        d.approve(t.task_id)  # one approval only
