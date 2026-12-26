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
