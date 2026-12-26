# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""A plain Termux install: horus starts without optional packages, and brings up Ollama itself.

Reported on Node Alpha (Termux, Python 3.14): `horus --help` died with
`ModuleNotFoundError: No module named 'cryptography'` raised while an optional subsystem was
being loaded, and nothing started `ollama serve`, so every prompt came back UNAVAILABLE.
"""

from __future__ import annotations

import argparse
import os
import signal
import socket
import sys
import textwrap
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from horus import cli
from horus.inference import ollama_autostart as oa


def _block_package(monkeypatch: pytest.MonkeyPatch, name: str) -> None:
    """Make `import name` (and its submodules) fail as if the package were not installed."""
    for key in [k for k in sys.modules if k == name or k.startswith(name + ".")]:
        monkeypatch.setitem(sys.modules, key, None)
    monkeypatch.setitem(sys.modules, name, None)


def _optional_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, name: str, body: str) -> None:
    (tmp_path / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.delitem(sys.modules, name, raising=False)
    monkeypatch.setattr(cli, "_OPTIONAL_CLI_MODULES", (*cli._OPTIONAL_CLI_MODULES, name))


# -- 1. startup without cryptography -------------------------------------------------------


def test_help_survives_an_optional_subsystem_whose_package_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _optional_module(monkeypatch, tmp_path, "fake_signed_worker_cli", """
        from cryptography.exceptions import InvalidSignature  # the line that crashed on Termux

        def register_cli(subparsers):
            subparsers.add_parser("signed-worker", help="needs cryptography")
    """)
    _block_package(monkeypatch, "cryptography")
    try:
        parser = cli.build_parser()
    except ModuleNotFoundError as exc:
        pytest.fail(f"horus --help crashed on a missing optional package: {exc}")

    commands = parser._subparsers._group_actions[0].choices  # type: ignore[union-attr]
    assert "signed-worker" not in commands, "a subsystem that cannot verify must not be offered"
    assert "mission" in commands and "doctor" in commands, "the rest of the CLI must still load"
    assert "fake_signed_worker_cli (needs cryptography)" in (parser.epilog or "")

    with pytest.raises(SystemExit) as stop:
        cli.main(["signed-worker"])
    assert stop.value.code == 2
    assert "fake_signed_worker_cli (needs cryptography)" in capsys.readouterr().err


def test_horus_own_import_errors_still_raise(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    _optional_module(monkeypatch, tmp_path, "fake_broken_cli", """
        import horus.this_module_does_not_exist_anywhere
    """)
    with pytest.raises(ModuleNotFoundError, match="horus.this_module_does_not_exist_anywhere"):
        cli.build_parser()


def test_real_cli_loads_and_mission_signatures_fail_closed_without_cryptography(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _block_package(monkeypatch, "cryptography")
    _block_package(monkeypatch, "rfc8785")
    parser = cli.build_parser()
    assert "mission" in parser._subparsers._group_actions[0].choices  # type: ignore[union-attr]

    from horus.missions.authorization import AuthorizationError, canonical_manifest_digest, verify_signature

    manifest = {"mission": "m-1", "scope": ["read"]}
    digest = canonical_manifest_digest(manifest)
    signed = dict(manifest)
    signed["signature"] = {"alg": "Ed25519", "signer": "alpha", "pub": "00" * 32, "digest": digest, "sig": "00" * 64}
    with pytest.raises(AuthorizationError, match="mission"):
        verify_signature(signed, b"k", trusted_ed25519_pubs={"alpha": "00" * 32})


# -- 2. starting Ollama ---------------------------------------------------------------------


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _fake_ollama(tmp_path: Path, *, fail: bool = False) -> tuple[Path, Path]:
    """An `ollama` executable that serves /api/version on OLLAMA_HOST and records each start."""
    record = tmp_path / "starts.log"
    exe = tmp_path / "bin" / "ollama"
    exe.parent.mkdir(parents=True, exist_ok=True)
    exe.write_text(textwrap.dedent(f"""\
        #!{sys.executable}
        import json, os, sys
        from http.server import BaseHTTPRequestHandler, HTTPServer
        with open({str(record)!r}, "a") as f:
            f.write(json.dumps({{"argv": sys.argv[1:], "host": os.environ.get("OLLAMA_HOST")}}) + "\\n")
        if {fail!r}:
            print("Error: listen tcp: bind: address already in use")
            sys.exit(1)
        host, port = os.environ["OLLAMA_HOST"].rsplit(":", 1)
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                body = json.dumps({{"version": "0.0.0-fake"}}).encode()
                self.send_response(200 if self.path == "/api/version" else 404)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
        HTTPServer((host.strip("[]"), int(port)), H).serve_forever()
    """), encoding="utf-8")
    exe.chmod(0o755)
    return exe, record


def _starts(record: Path) -> int:
    return len(record.read_text().splitlines()) if record.exists() else 0


def _stop(pid: int | None) -> None:
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass


@pytest.mark.skipif(os.name != "posix", reason="detached start is POSIX-only")
def test_starts_ollama_serve_once_when_nothing_answers(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, isolated_horus_env: Path
) -> None:
    exe, record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: None)
    url = f"http://127.0.0.1:{_free_port()}"

    first = oa.ensure_local_ollama(url, wait_s=15)
    try:
        assert first.status == "started", first.message
        assert first.answering and first.pid
        assert _starts(record) == 1
        assert '"host": "127.0.0.1:' in record.read_text(), "must bind exactly the configured loopback address"
        assert Path(first.log_path or "").parent == isolated_horus_env / "logs"

        again = oa.ensure_local_ollama(url, wait_s=15)
        assert again.status == "already_running" and again.message == ""
        assert _starts(record) == 1, "a second server must never be started"
    finally:
        _stop(first.pid)


def test_never_starts_for_a_remote_address(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe, record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    assert oa.ensure_local_ollama("http://192.0.2.10:11434").status == "not_loopback"
    assert _starts(record) == 0


def test_never_starts_when_something_else_holds_the_port(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe, record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))

    class NotOllama(BaseHTTPRequestHandler):
        def log_message(self, *a: object) -> None:
            return

        def do_GET(self) -> None:
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), NotOllama)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        result = oa.ensure_local_ollama(f"http://127.0.0.1:{server.server_address[1]}")
    finally:
        server.shutdown()
        server.server_close()
    assert result.status == "port_busy"
    assert _starts(record) == 0


def test_never_starts_a_second_ollama_serve(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe, record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: 4242)
    result = oa.ensure_local_ollama(f"http://127.0.0.1:{_free_port()}")
    assert result.status == "other_server" and "4242" in result.message
    assert _starts(record) == 0


@pytest.mark.skipif(os.name != "posix", reason="detached start is POSIX-only")
def test_reports_an_ollama_serve_that_exits(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe, _record = _fake_ollama(tmp_path, fail=True)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: None)
    result = oa.ensure_local_ollama(f"http://127.0.0.1:{_free_port()}", wait_s=10)
    assert result.status == "failed"
    assert "exited with code 1" in result.message and "address already in use" in result.message


def test_says_so_when_ollama_is_not_installed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: None)
    result = oa.ensure_local_ollama(f"http://127.0.0.1:{_free_port()}")
    assert result.status == "not_installed" and "isn't installed" in result.message


# -- 3. where horus starts it ----------------------------------------------------------------


class _Calls:
    def __init__(self) -> None:
        self.seen: list[tuple[str | None, float]] = []

    def __call__(self, base_url: str | None = None, *, wait_s: float = 20.0) -> oa.AutostartResult:
        self.seen.append((base_url, wait_s))
        return oa.AutostartResult("already_running", base_url or "")


def test_console_run_and_serve_start_ollama_and_the_setting_turns_it_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _Calls()
    monkeypatch.setattr(oa, "ensure_local_ollama", calls)

    import horus.tui as tui

    monkeypatch.setattr(tui, "launch_horus_tui", lambda **_kw: None)
    assert cli.main(["tui", "--host", "http://127.0.0.1:11555"]) == 0
    assert calls.seen[-1] == ("http://127.0.0.1:11555", 20.0)

    import horus.tui.runtime as runtime

    class Stop(Exception):
        pass

    def _no_controller(**_kw: object) -> None:
        raise Stop

    monkeypatch.setattr(runtime, "HorusRuntimeController", _no_controller)
    with pytest.raises(Stop):
        cli.main(["run", "hello"])
    assert calls.seen[-1] == ("http://127.0.0.1:9", 20.0)  # conftest's HORUS_OLLAMA_HOST

    monkeypatch.setattr(cli, "run_server", lambda **_kw: None)
    assert cli._cmd_serve(argparse.Namespace(host="127.0.0.1", port=0, db=None, allow_gpu_contend=None, repo=[])) == 0
    assert calls.seen[-1] == ("http://127.0.0.1:9", 0)

    count = len(calls.seen)
    assert cli.main(["tui", "--provider", "litert"]) == 0
    assert len(calls.seen) == count, "only the Ollama provider starts Ollama"

    from horus.configuration.settings import update_settings

    update_settings({"models.start_ollama": False})
    assert cli.main(["tui"]) == 0
    assert len(calls.seen) == count, "models.start_ollama = false turns it off"


def test_started_server_outlives_horus_in_its_own_session(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    if os.name != "posix":
        pytest.skip("POSIX sessions only")
    exe, _record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: None)
    result = oa.ensure_local_ollama(f"http://127.0.0.1:{_free_port()}", wait_s=15)
    try:
        assert result.status == "started" and result.pid
        assert os.getsid(result.pid) == result.pid != os.getsid(0), "must not die with the terminal"
    finally:
        _stop(result.pid)
        time.sleep(0.1)


@pytest.mark.skipif(os.name != "posix", reason="detached start is POSIX-only")
def test_serve_does_not_wait_but_the_server_still_comes_up(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    exe, record = _fake_ollama(tmp_path)
    monkeypatch.setattr(oa, "_which_ollama", lambda: str(exe))
    monkeypatch.setattr(oa, "_find_active_ollama_serve_pid", lambda: None)
    url = f"http://127.0.0.1:{_free_port()}"
    result = oa.ensure_local_ollama(url, wait_s=0)
    try:
        assert result.status == "launched" and not result.answering
        deadline = time.monotonic() + 15
        while not oa._answers_as_ollama(url) and time.monotonic() < deadline:
            time.sleep(0.1)
        assert oa._answers_as_ollama(url)
        assert _starts(record) == 1
    finally:
        _stop(result.pid)
