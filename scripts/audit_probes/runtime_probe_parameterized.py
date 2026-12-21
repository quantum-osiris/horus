# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Parameterized runtime probe against installed HORUS CLI & SessionService conflict gates."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from unittest.mock import patch


class MockOllamaHandler(BaseHTTPRequestHandler):
    def log_message(self, *args: Any) -> None:
        pass

    def do_GET(self) -> None:
        model = {"name": "fixture:latest", "digest": "d" * 64}
        by_path = {
            "/api/version": {"version": "0.40.21-mock"},
            "/api/tags": {"models": [model]},
            "/api/ps": {"models": [{**model, **self.server.data}]},  # type: ignore[attr-defined]
        }
        self.server.calls.append(self.path)  # type: ignore[attr-defined]
        if self.path not in by_path:
            self.send_error(404)
            return
        body = json.dumps(by_path[self.path]).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_runtime_probe(
    folder: Path,
    horus_root: Path,
    *,
    expected_head: str | None = None,
    allow_dirty: bool = False,
    cli_path: Path | None = None,
) -> dict[str, Any]:
    prev_home = os.environ.get("HORUS_HOME")
    os.environ["HORUS_HOME"] = str(folder / "state")
    try:
        src_dir = str(horus_root / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        import horus
        from horus.sessions import SessionError, SessionService

        actual_root = Path(horus.__file__).resolve().parents[2]
        if actual_root != horus_root.resolve():
            raise ValueError(f"horus imported from {actual_root}, expected {horus_root.resolve()}")
        head = subprocess.check_output(
            ["git", "-C", str(horus_root), "rev-parse", "HEAD"], text=True
        ).strip()
        if expected_head is not None and head != expected_head:
            raise ValueError(f"HEAD mismatch: {head} != {expected_head}")
        dirty = subprocess.check_output(
            ["git", "-C", str(horus_root), "status", "--porcelain"], text=True
        ).splitlines()
        if not allow_dirty and dirty:
            raise ValueError(f"dirty tree: {len(dirty)} entries")

        repo = folder / "repo"
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        service = SessionService([repo], db_path=folder / "db.sqlite")
        sid = service.create_session({"model": "fixture:latest"})["session_id"]
        req = {"text": "observe bundle", "kind": "chat", "request_id": "same"}
        result: dict[str, Any] = {
            "revision": head,
            "dirty_count": len(dirty),
            "class": "LOCAL_MOCK",
            "worker_spawn_mocked": True,
        }
        with (
            patch("horus.sessions.subprocess.Popen") as popen,
            patch("horus.sessions.threading.Thread"),
        ):
            result["initial"] = service.submit(sid, req)
            result["retransmit"] = service.submit(sid, req)
            for label, body in [
                ("changed_text", dict(req, text="different payload")),
                ("changed_kind", dict(req, kind="task")),
            ]:
                try:
                    service.submit(sid, body)
                except SessionError as e:
                    assert (e.status, e.code) == (409, "REQUEST_CONFLICT")
                    result[label] = {"status": e.status, "code": e.code}
                else:
                    raise ValueError(label + " incorrectly accepted")
            result["spawn_calls"] = popen.call_count

        if cli_path is not None:
            cli = cli_path
        else:
            which_cli = shutil.which("horus")
            cli = Path(which_cli) if which_cli else Path(sys.executable).with_name("horus")
        result["cli"] = str(cli)
        result["telemetry"] = {}

        with ThreadingHTTPServer(("127.0.0.1", 0), MockOllamaHandler) as server:
            server.data = {}  # type: ignore[attr-defined]
            server.calls = []  # type: ignore[attr-defined]
            threading.Thread(target=server.serve_forever, daemon=True).start()
            host = "http://127.0.0.1:" + str(server.server_port)
            try:
                for name, fixture in [
                    ("present", {"size_vram": 2**20}),
                    ("missing", {}),
                    ("zero", {"size_vram": 0}),
                    ("null", {"size_vram": None}),
                ]:
                    server.data = fixture  # type: ignore[attr-defined]
                    server.calls = []  # type: ignore[attr-defined]
                    p = subprocess.run(
                        [
                            str(cli),
                            "run",
                            "--host",
                            host,
                            "--model",
                            "fixture:latest",
                            "--repo",
                            str(repo),
                            "/model",
                        ],
                        cwd=folder,
                        capture_output=True,
                        check=False,
                        text=True,
                        timeout=30,
                        env={
                            **os.environ,
                            "HOME": str(folder),
                            "HORUS_HOME": str(folder / "state"),
                            "HORUS_OLLAMA_HOST": host,
                        },
                    )
                    report = p.stdout + p.stderr
                    result["telemetry"][name] = {
                        "exit": p.returncode,
                        "calls": list(server.calls),  # type: ignore[attr-defined]
                        "rendered": re.findall("vram=[^ ]+", report),
                        "output": report[-1300:],
                    }
            finally:
                server.shutdown()

        assert result["spawn_calls"] == 1 and result["initial"]["duplicate"] is False
        assert result["retransmit"] == {**result["initial"], "duplicate": True}
        for key, token in {
            "present": "1.0MiB",
            "zero": "0.0MiB",
            "missing": "Unknown",
            "null": "Unknown",
        }.items():
            info = result["telemetry"][key]
            assert info["exit"] == 0, f"{key} exited {info['exit']}: {info['output']}"
            assert info["rendered"] == ["vram=" + token], f"{key} rendered {info['rendered']}"
            assert info["calls"] == ["/api/tags", "/api/ps"], f"{key} calls {info['calls']}"
        return result
    finally:
        if prev_home is None:
            os.environ.pop("HORUS_HOME", None)
        else:
            os.environ["HORUS_HOME"] = prev_home


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Parameterized HORUS runtime and CLI telemetry probe.")
    parser.add_argument("--horus-root", type=Path, required=True)
    parser.add_argument("--expected-head", default=None)
    parser.add_argument("--allow-dirty-worktree", action="store_true")
    parser.add_argument("--cli-path", type=Path, default=None)
    parser.add_argument("--out-json", type=Path, default=None)
    args = parser.parse_args(argv)

    with tempfile.TemporaryDirectory() as d:
        report = run_runtime_probe(
            Path(d),
            args.horus_root.resolve(),
            expected_head=args.expected_head,
            allow_dirty=args.allow_dirty_worktree,
            cli_path=args.cli_path,
        )
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out_json is not None:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(text + "\n", encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
