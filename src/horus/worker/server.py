"""HORUS :8790 worker: the osiris-cli mobile worker protocol plus coding-agent dispatch.

Listens on 127.0.0.1 (USB ``adb reverse``) and, optionally, on this host's Tailscale
address (the Fold reaches it over WireGuard, including on cellular). Never 0.0.0.0.

Auth:
- Any request that does not come from 127.0.0.1 must carry ``Authorization: Bearer
  $HORUS_WORKER_TOKEN``, on every route including /health.
- Agent and backlog routes require the bearer token from loopback too.
- The legacy POST routes still require the pinned Ed25519 client signature.
"""
from __future__ import annotations

import argparse
import errno
import hmac
import ipaddress
import json
import os
import threading
import time
import urllib.parse
from http.server import ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from horus.worker import backlog, dispatch, legacy

TAILNET = ipaddress.ip_network("100.64.0.0/10")
PRIVILEGED_COMMANDS = ("/agent", "/agents", "/task", "/tasks", "/approve", "/discard", "/backlog")
_request_ctx = threading.local()
WORKER_VERSION = "horus-worker/1.0"


def load_token(env_file: Optional[Path] = None) -> str:
    tok = os.environ.get("HORUS_WORKER_TOKEN", "").strip()
    if tok:
        return tok
    path = env_file or Path.home() / ".env.local"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("HORUS_WORKER_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return ""


def check_bind_host(host: str) -> str:
    h = host.strip()
    if h in legacy.LOOPBACK_HOSTS:
        return h
    try:
        ip = ipaddress.ip_address(h)
    except ValueError:
        raise ValueError(f"refusing bind host '{h}'")
    if ip in TAILNET:
        return h
    raise ValueError(f"refusing non-loopback, non-tailnet bind host '{h}'")


def _is_loopback(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr).is_loopback
    except ValueError:
        return False


def chat_command(text: str, d: dispatch.Dispatcher, default_repo: str) -> Optional[Dict[str, Any]]:
    """Keyboard commands sent through /v1/cli/execute. None means 'not ours'."""
    parts = text.strip().split()
    if not parts:
        return None
    cmd = parts[0].lower()

    def ok(out: str, model: str = "horus-dispatch") -> Dict[str, Any]:
        return {"ok": True, "output_text": out, "dropped_claims": [], "model_used": model}

    def err(code: str, out: str) -> Dict[str, Any]:
        return {"ok": False, "error": code, "output_text": out, "dropped_claims": [], "model_used": "horus-dispatch"}

    try:
        if cmd == "/agents":
            inv = dispatch.agent_inventory()
            return ok("Agents: " + ", ".join(f"{k}={'ready' if v else 'missing'}" for k, v in inv.items()))
        if cmd == "/agent":
            # /agent <name> [repo=<repo>] <prompt...>
            if len(parts) < 3:
                return err("USAGE", "Usage: /agent <claude|vibe|codex|opencode|ollama> [repo=<name>] <task>")
            agent, rest = parts[1], parts[2:]
            repo = default_repo
            if rest and rest[0].startswith("repo="):
                repo, rest = rest[0][5:], rest[1:]
            t = d.submit(agent, repo, " ".join(rest), source="keyboard")
            return ok(f"Queued {t.task_id}: {agent} on {Path(t.repo).name} in an isolated worktree.\n"
                      f"Send /task {t.task_id} for the receipt.")
        if cmd in ("/task", "/tasks"):
            if len(parts) == 1:
                rows = d.list()
                return ok("\n".join(f"{r['task_id']} [{r['state']}] {r['agent']} {r['repo']}" for r in rows) or "No tasks.")
            t = d.get(parts[1])
            return ok(dispatch.receipt_text(t))
        if cmd == "/approve" and len(parts) == 2:
            t = d.approve(parts[1])
            return ok(f"Pushed {t.branch}" + (f"; PR {t.pr_url}" if t.pr_url else "") + ". Not merged, not deployed.")
        if cmd == "/discard" and len(parts) == 2:
            t = d.discard(parts[1])
            return ok(f"Discarded {t.task_id}; worktree removed.")
        if cmd == "/backlog":
            if len(parts) == 1 or parts[1] == "list":
                items = backlog.list_items()
                return ok("\n".join(f"{i['n']}. {i['name']} ({i['id']})" for i in items[:60]) or "Backlog empty.")
            if parts[1] in ("run", "dispatch") and len(parts) >= 4:
                path = backlog.resolve_item(parts[2])
                repo = parts[4] if len(parts) > 4 else default_repo
                t = d.submit(parts[3], repo, backlog.item_prompt(path), source=f"backlog:{path.name}")
                return ok(f"Queued {t.task_id} for backlog item {path.name} ({parts[3]}).")
            return err("USAGE", "Usage: /backlog [list] | /backlog run <n|id> <agent> [repo]")
    except dispatch.DispatchError as exc:
        return err(str(exc), f"Refused: {exc}")
    except KeyError as exc:
        return err("BACKLOG_ITEM_NOT_FOUND", f"No backlog item {exc}")
    return None


def build_handler(*, token: str, dispatcher: dispatch.Dispatcher, default_repo: str, **legacy_kwargs: Any):
    identity = legacy_kwargs.get("worker_identity")
    Base = legacy.build_worker_handler(**legacy_kwargs)
    real_execute = legacy.execute_governed_cli_command

    class HorusWorkerHandler(Base):  # type: ignore[misc, valid-type]
        server_version = WORKER_VERSION

        def _bearer_ok(self) -> bool:
            if not token:
                return False
            got = self.headers.get("Authorization", "")
            return got.startswith("Bearer ") and hmac.compare_digest(got[7:].strip(), token)

        def _gate(self, needs_token: bool) -> bool:
            remote = self.client_address[0]
            if not _is_loopback(remote) or needs_token:
                if not self._bearer_ok():
                    self._send_json(401, {"ok": False, "error": "BEARER_TOKEN_REQUIRED"})
                    return False
            return True

        def _body(self) -> Optional[Dict[str, Any]]:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length <= 0 or length > 65536:
                self._send_json(413, {"ok": False, "error": "PAYLOAD_BOUNDS_EXCEEDED"})
                return None
            try:
                return json.loads(self.rfile.read(length).decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                self._send_json(400, {"ok": False, "error": "INVALID_JSON"})
                return None

        def do_GET(self) -> None:
            path = urllib.parse.urlsplit(self.path).path
            new_route = path.startswith(("/v1/agent", "/v1/backlog", "/v1/runtime"))
            if not self._gate(needs_token=new_route):
                return
            if path == "/v1/runtime/identity":
                from horus.self_state.snapshot import build_unified_runtime_identity

                self._send_json(200, {"ok": True, "runtime_identity": build_unified_runtime_identity()})
                return
            if path == "/v1/agent/tasks":
                self._send_json(200, {"ok": True, "tasks": dispatcher.list(), "agents": dispatch.agent_inventory()})
                return
            if path.startswith("/v1/agent/tasks/"):
                tid = path.rsplit("/", 1)[-1]
                try:
                    t = dispatcher.get(tid)
                except dispatch.DispatchError as exc:
                    self._send_json(404, {"ok": False, "error": str(exc)})
                    return
                self._send_json(200, {"ok": True, "task": t.public(), "diff": dispatcher.diff(tid),
                                      "receipt_text": dispatch.receipt_text(t)})
                return
            if path == "/v1/backlog":
                self._send_json(200, {"ok": True, "items": backlog.list_items()})
                return
            super().do_GET()

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            if path.startswith(("/v1/agent", "/v1/backlog")):
                if not self._gate(needs_token=True):
                    return
                req = self._body()
                if req is None:
                    return
                try:
                    if path == "/v1/agent/dispatch":
                        t = dispatcher.submit(str(req.get("agent", "")), str(req.get("repo") or default_repo),
                                              str(req.get("prompt", "")), model=req.get("model"),
                                              source=str(req.get("source") or "api"))
                    elif path == "/v1/agent/approve":
                        t = dispatcher.approve(str(req.get("task_id", "")))
                    elif path == "/v1/agent/discard":
                        t = dispatcher.discard(str(req.get("task_id", "")))
                    elif path == "/v1/backlog/dispatch":
                        item = backlog.resolve_item(str(req.get("item", "")))
                        t = dispatcher.submit(str(req.get("agent", "")), str(req.get("repo") or default_repo),
                                              backlog.item_prompt(item), source=f"backlog:{item.name}")
                    else:
                        self._send_json(404, {"error": "NOT_FOUND"})
                        return
                except dispatch.DispatchError as exc:
                    self._send_json(422, {"ok": False, "error": str(exc)})
                    return
                except KeyError:
                    self._send_json(404, {"ok": False, "error": "BACKLOG_ITEM_NOT_FOUND"})
                    return
                self._send_json(202 if path.endswith("dispatch") else 200, {"ok": True, "task": t.public()})
                return
            if not self._gate(needs_token=False):
                return
            _request_ctx.bearer_ok = self._bearer_ok()
            try:
                super().do_POST()
            finally:
                _request_ctx.bearer_ok = False

    # Route keyboard /agent, /task, /approve, /backlog commands (signed /v1/cli/execute) to the dispatcher.
    def execute_with_dispatch(command: str, **kw: Any) -> Dict[str, Any]:
        first = (command.strip().split() or [""])[0].lower()
        if first in PRIVILEGED_COMMANDS and not getattr(_request_ctx, "bearer_ok", False):
            return {"ok": False, "error": "BEARER_TOKEN_REQUIRED", "dropped_claims": [], "model_used": "horus-dispatch",
                    "output_text": "Refused: agent commands need the HORUS worker token."}
        handled = chat_command(command, dispatcher, default_repo)
        return handled if handled is not None else real_execute(command, **kw)

    legacy.execute_governed_cli_command = execute_with_dispatch  # module-level hook used by Base
    return HorusWorkerHandler


def serve(
    hosts: List[str],
    port: int,
    *,
    default_repo: str = "horus",
    tailnet_retry_s: float = 5.0,
    stop_event: Optional[threading.Event] = None,
) -> List[ThreadingHTTPServer]:
    token = load_token()
    ident = legacy.WorkerEd25519Identity.load_or_create()
    d = dispatch.Dispatcher(signer=lambda body: ident.sign_domain_jcs("HORUS-AGENT-RECEIPT-V1", body))
    handler = build_handler(token=token, dispatcher=d, default_repo=default_repo, worker_identity=ident)
    servers: List[ThreadingHTTPServer] = []
    servers_lock = threading.Lock()
    deferred: List[str] = []

    def _bind_one(bound_host: str) -> ThreadingHTTPServer:
        srv = ThreadingHTTPServer((bound_host, port), handler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        with servers_lock:
            servers.append(srv)
        return srv

    for h in hosts:
        checked = check_bind_host(h)
        try:
            _bind_one(checked)
        except OSError as exc:
            if not _is_loopback(checked) and exc.errno == errno.EADDRNOTAVAIL and tailnet_retry_s > 0:
                deferred.append(checked)
                print(
                    f"[horus-worker] tailnet address {checked}:{port} not yet assigned; retrying every {tailnet_retry_s:.1f}s",
                    flush=True,
                )

                def _retry_tailnet(target_host: str) -> None:
                    while stop_event is None or not stop_event.is_set():
                        if stop_event is not None:
                            if stop_event.wait(tailnet_retry_s):
                                return
                        else:
                            time.sleep(tailnet_retry_s)
                        try:
                            _bind_one(target_host)
                            print(f"[horus-worker] bound deferred tailnet {target_host}:{port}", flush=True)
                            return
                        except OSError as retry_exc:
                            if retry_exc.errno != errno.EADDRNOTAVAIL:
                                print(
                                    f"[horus-worker] stopped retrying {target_host}:{port}: {retry_exc}",
                                    flush=True,
                                )
                                return

                threading.Thread(target=_retry_tailnet, args=(checked,), daemon=True).start()
            else:
                for s in servers:
                    s.shutdown()
                raise

    bound_desc = ", ".join(f"{s.server_address[0]}:{s.server_address[1]}" for s in servers) or "(pending)"
    if deferred:
        bound_desc += f" (deferred tailnet: {', '.join(deferred)})"
    print(f"[horus-worker] {WORKER_VERSION} on {bound_desc} "
          f"(token {'set' if token else 'MISSING: non-loopback requests refused'}, "
          f"fp={ident.fingerprint_sha256[:16]})", flush=True)
    return servers


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(description="HORUS :8790 worker")
    p.add_argument("--host", action="append", help="bind host (repeatable): 127.0.0.1 or a 100.64/10 Tailscale IP")
    p.add_argument("--port", type=int, default=legacy.DEFAULT_PORT)
    p.add_argument("--default-repo", default="horus")
    a = p.parse_args(argv)
    servers = serve(a.host or ["127.0.0.1"], a.port, default_repo=a.default_repo)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        for s in servers:
            s.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
