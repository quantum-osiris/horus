# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Real Chromium DevTools Protocol (CDP) transports: stdlib RFC-6455 & WSL2->Windows PowerShell."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import tempfile
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any


class CDPTransportError(RuntimeError):
    """Raised when launching or speaking CDP to a real browser fails."""


def wsl_to_windows_path(path: str | Path) -> str:
    """Convert a WSL Linux path to a Windows path via `wslpath -w`."""
    resolved = str(Path(path).expanduser().resolve())
    proc = subprocess.run(
        ["wslpath", "-w", resolved],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if proc.returncode == 0 and proc.stdout.strip():
        return proc.stdout.strip()
    return resolved


def _is_native_binary_runnable(exe_path: str) -> tuple[bool, str | None]:
    try:
        proc = subprocess.run(
            [exe_path, "--version"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return False, str(exc)
    if proc.returncode == 0:
        out = (proc.stdout or proc.stderr or "").strip()
        return True, (out.splitlines()[0] if out else "ok")
    err = (proc.stderr or proc.stdout or "").strip()
    return False, err or f"exit={proc.returncode}"


def discover_runnable_browser() -> dict[str, Any]:
    """Discover a real runnable local browser runtime (Linux native first, then Windows host)."""
    probe_notes: list[dict[str, Any]] = []

    linux_candidates: list[tuple[str, str]] = []
    pw_cache = Path.home() / ".cache" / "ms-playwright"
    if pw_cache.is_dir():
        for exe in sorted(pw_cache.glob("chromium-*/chrome-linux*/chrome")):
            if exe.is_file():
                linux_candidates.append(("playwright_chromium", str(exe)))
    for exe_name in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(exe_name)
        if found:
            linux_candidates.append((exe_name, found))

    for kind, exe_path in linux_candidates:
        ok, note = _is_native_binary_runnable(exe_path)
        probe_notes.append({"kind": kind, "path": exe_path, "runnable": ok, "note": note})
        if ok:
            return {
                "available": True,
                "mode": "linux_native_cdp",
                "kind": kind,
                "executable": exe_path,
                "version": note,
                "candidates": probe_notes,
            }

    win_ps = shutil.which("powershell.exe")
    win_candidates = (
        ("windows_chrome", "/mnt/c/Program Files/Google/Chrome/Application/chrome.exe"),
        ("windows_edge", "/mnt/c/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"),
    )
    if win_ps:
        for kind, wpath in win_candidates:
            if Path(wpath).is_file():
                probe_notes.append(
                    {"kind": kind, "path": wpath, "runnable": True, "note": "windows_powershell_cdp"}
                )
                return {
                    "available": True,
                    "mode": "windows_powershell_cdp",
                    "kind": kind,
                    "executable": wpath,
                    "version": kind,
                    "candidates": probe_notes,
                }

    return {
        "available": False,
        "mode": "unavailable",
        "kind": None,
        "executable": None,
        "version": None,
        "candidates": probe_notes,
    }


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class DirectWebSocketCDP:
    """Minimal stdlib RFC 6455 loopback WebSocket CDP transport for Linux-native Chrome."""

    def __init__(self, executable: str, *, headless: bool = True, profile_dir: Path | None = None, timeout_s: float = 20.0):
        self.executable = executable
        self.headless = headless
        self.timeout_s = float(timeout_s)
        self._own_profile = profile_dir is None
        self.profile_dir = Path(profile_dir) if profile_dir else Path(tempfile.mkdtemp(prefix="horus_cdp_prof_"))
        self.port = _find_free_port()
        self._proc: subprocess.Popen[str] | None = None
        self._sock: socket.socket | None = None
        self._buf = bytearray()
        self._cmd_id = 0
        self.events: list[dict[str, Any]] = []

    def start(self) -> dict[str, Any]:
        args = [
            self.executable,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-gpu",
            "--disable-dev-shm-usage",
            "--remote-allow-origins=*",
        ]
        if self.headless:
            args.extend(["--headless=new", "--no-sandbox"])
        args.append("about:blank")
        # Chrome's messages go to a file (a pipe could fill and stall it), so a failed launch can say why.
        with tempfile.TemporaryFile() as chrome_log:
            self._proc = subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=chrome_log)
            ws_url = self._wait_for_page_target()
            if not ws_url:
                exit_code = self._proc.poll()
                chrome_log.seek(0)
                said = chrome_log.read()[-1500:].decode("utf-8", "replace").strip()
                self.close()
                why = (f"Chrome exited with code {exit_code}" if exit_code is not None
                       else f"no page target after {self.timeout_s:.0f} s")
                raise CDPTransportError(
                    f"Timed out waiting for Linux Chrome CDP target WebSocket: {why}"
                    + (f". Chrome said: {said}" if said else "")
                )

        self._connect_ws(ws_url)
        return {"ok": True, "mode": "linux_native_cdp", "port": self.port, "ws_url": ws_url}

    def _wait_for_page_target(self) -> str | None:
        """The page's WebSocket URL, or None on timeout or once Chrome has exited."""
        deadline = time.monotonic() + self.timeout_s
        ws_url: str | None = None
        while time.monotonic() < deadline and self._proc.poll() is None:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=1.5) as resp:
                    targets = json.loads(resp.read().decode("utf-8"))
                    for t in targets:
                        if isinstance(t, dict) and t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                            ws_url = str(t["webSocketDebuggerUrl"])
                            break
                    if ws_url:
                        break
            except Exception:
                time.sleep(0.15)
        return ws_url

    def _connect_ws(self, ws_url: str) -> None:
        parsed = urllib.parse.urlsplit(ws_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or self.port
        path = parsed.path or "/"
        if parsed.query:
            path += f"?{parsed.query}"
        sock = socket.create_connection((host, port), timeout=self.timeout_s)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {host}:{port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        sock.sendall(req.encode("ascii"))
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(4096)
            if not chunk:
                raise CDPTransportError("WebSocket handshake closed unexpectedly")
            raw += chunk
        hdr, rest = raw.split(b"\r\n\r\n", 1)
        if b"101 " not in hdr:
            raise CDPTransportError(f"WebSocket handshake rejected: {hdr.decode('latin1', errors='replace')}")
        expected_accept = base64.b64encode(
            hashlib.sha1((key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest()
        ).decode("ascii")
        if expected_accept.encode("ascii") not in hdr:
            raise CDPTransportError("Invalid Sec-WebSocket-Accept from CDP endpoint")
        self._sock = sock
        self._buf.extend(rest)

    def _send_ws_text(self, text: str) -> None:
        assert self._sock is not None
        payload = text.encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header.extend(struct.pack("!H", n))
        else:
            header.append(0x80 | 127)
            header.extend(struct.pack("!Q", n))
        header.extend(mask)
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
        self._sock.sendall(bytes(header) + masked)

    def _read_exact(self, n: int) -> bytes:
        assert self._sock is not None
        while len(self._buf) < n:
            chunk = self._sock.recv(65536)
            if not chunk:
                raise CDPTransportError("CDP WebSocket disconnected")
            self._buf.extend(chunk)
        out = bytes(self._buf[:n])
        del self._buf[:n]
        return out

    def _recv_ws_message(self) -> str:
        fragments: list[bytes] = []
        while True:
            b1, b2 = self._read_exact(2)
            fin = bool(b1 & 0x80)
            opcode = b1 & 0x0F
            masked = bool(b2 & 0x80)
            length = b2 & 0x7F
            if length == 126:
                length = struct.unpack("!H", self._read_exact(2))[0]
            elif length == 127:
                length = struct.unpack("!Q", self._read_exact(8))[0]
            mask_key = self._read_exact(4) if masked else b""
            data = self._read_exact(length)
            if masked:
                data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
            if opcode == 0x8:
                raise CDPTransportError("CDP WebSocket closed by browser")
            if opcode == 0x9:
                continue
            if opcode in (0x1, 0x0):
                fragments.append(data)
            if fin and opcode in (0x1, 0x0):
                return b"".join(fragments).decode("utf-8", errors="replace")

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        if self._sock is None:
            raise CDPTransportError("CDP transport is not connected")
        self._cmd_id += 1
        cid = self._cmd_id
        self._send_ws_text(json.dumps({"id": cid, "method": method, "params": params or {}}))
        while True:
            msg = json.loads(self._recv_ws_message())
            if msg.get("id") == cid:
                if "error" in msg and msg["error"]:
                    raise CDPTransportError(f"CDP {method} failed: {msg['error']}")
                return dict(msg.get("result") or {})
            if "method" in msg:
                self.events.append(msg)

    def drain_events(self) -> list[dict[str, Any]]:
        out = list(self.events)
        self.events.clear()
        return out

    def list_tabs(self) -> list[dict[str, Any]]:
        with urllib.request.urlopen(f"http://127.0.0.1:{self.port}/json/list", timeout=3.0) as resp:
            return [t for t in json.loads(resp.read().decode("utf-8")) if isinstance(t, dict)]

    def new_tab(self, url: str = "about:blank") -> dict[str, Any]:
        return self.call("Target.createTarget", {"url": url})

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=4)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._own_profile and self.profile_dir.exists():
            shutil.rmtree(self.profile_dir, ignore_errors=True)


_PS_CDP_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
[Console]::InputEncoding = [System.Text.Encoding]::UTF8
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

$EXPECTED_TOKEN = '__TOKEN__'
$CHROME_EXE = '__EXE__'
$PROFILE_DIR = '__PROFILE__'
$HEADLESS = __HEADLESS__

$listener = [System.Net.Sockets.TcpListener]::new([System.Net.IPAddress]::Loopback, 0)
$listener.Start()
$port = ([System.Net.IPEndPoint]$listener.LocalEndpoint).Port
$listener.Stop()

New-Item -ItemType Directory -Force -Path $PROFILE_DIR | Out-Null
$argList = @(
    "--remote-debugging-port=$port",
    "--user-data-dir=$PROFILE_DIR",
    "--no-first-run",
    "--no-default-browser-check",
    "--disable-gpu"
)
if ($HEADLESS) { $argList += "--headless=new" }
$argList += "about:blank"

$proc = Start-Process -FilePath $CHROME_EXE -ArgumentList $argList -PassThru
$wsUrl = $null
$deadline = (Get-Date).AddSeconds(20)
while ((Get-Date) -lt $deadline) {
    Start-Sleep -Milliseconds 150
    try {
        $listRaw = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/json/list" -TimeoutSec 2).Content
        $targets = $listRaw | ConvertFrom-Json
        foreach ($t in $targets) {
            if ($t.type -eq 'page' -and $t.webSocketDebuggerUrl) {
                $wsUrl = [string]$t.webSocketDebuggerUrl
                break
            }
        }
        if ($wsUrl) { break }
    } catch {}
}

if (-not $wsUrl) {
    try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch {}
    Write-Output (@{ok=$false; error='Timed out waiting for Windows browser CDP WebSocket'} | ConvertTo-Json -Compress)
    exit 1
}

$ws = [System.Net.WebSockets.ClientWebSocket]::new()
[void]($ws.ConnectAsync([Uri]$wsUrl, [System.Threading.CancellationToken]::None).GetAwaiter().GetResult())
$cmdId = 0
$events = New-Object System.Collections.ArrayList

function Send-CdpText([string]$jsonText) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($jsonText)
    $seg = [System.ArraySegment[byte]]::new($bytes, 0, $bytes.Length)
    [void]($ws.SendAsync($seg, [System.Net.WebSockets.WebSocketMessageType]::Text, $true, [System.Threading.CancellationToken]::None).GetAwaiter().GetResult())
}

function Recv-CdpText([int]$timeoutMs = 15000) {
    $ms = New-Object System.IO.MemoryStream
    $buf = New-Object byte[] 65536
    $cts = [System.Threading.CancellationTokenSource]::new($timeoutMs)
    try {
        while ($true) {
            $seg = [System.ArraySegment[byte]]::new($buf, 0, $buf.Length)
            $res = $ws.ReceiveAsync($seg, $cts.Token).GetAwaiter().GetResult()
            if ($res.MessageType -eq [System.Net.WebSockets.WebSocketMessageType]::Close) {
                throw "WebSocket closed"
            }
            if ($res.Count -gt 0) { $ms.Write($buf, 0, $res.Count) }
            if ($res.EndOfMessage) { break }
        }
        return [System.Text.Encoding]::UTF8.GetString($ms.ToArray())
    } finally {
        $cts.Dispose()
        $ms.Dispose()
    }
}

Write-Output (@{ok=$true; ready=$true; pid=$proc.Id; port=$port; ws_url=$wsUrl} | ConvertTo-Json -Compress)

while ($true) {
    $line = [Console]::In.ReadLine()
    if ($null -eq $line) { break }
    if (-not $line.Trim()) { continue }
    try {
        $req = $line | ConvertFrom-Json
        if ($req.token -ne $EXPECTED_TOKEN) {
            Write-Output (@{ok=$false; error='unauthorized_session_token'} | ConvertTo-Json -Compress)
            continue
        }
        if ($req.op -eq 'cdp') {
            $cmdId += 1
            $payloadObj = [ordered]@{id=$cmdId; method=[string]$req.method}
            if ($null -ne $req.params) { $payloadObj.params = $req.params } else { $payloadObj.params = @{} }
            Send-CdpText ($payloadObj | ConvertTo-Json -Compress -Depth 20)
            while ($true) {
                $rawMsg = Recv-CdpText 20000
                $parsed = $rawMsg | ConvertFrom-Json
                if ($parsed.PSObject.Properties['id'] -and [int]$parsed.id -eq $cmdId) {
                    $evOut = @($events.ToArray())
                    $events.Clear()
                    if ($parsed.PSObject.Properties['error'] -and $parsed.error) {
                        Write-Output (@{ok=$false; error=[string]$parsed.error.message; events=$evOut} | ConvertTo-Json -Compress -Depth 20)
                    } else {
                        Write-Output (@{ok=$true; result=$parsed.result; events=$evOut} | ConvertTo-Json -Compress -Depth 20)
                    }
                    break
                } else {
                    [void]$events.Add($parsed)
                }
            }
        } elseif ($req.op -eq 'drain_events') {
            $evOut = @($events.ToArray())
            $events.Clear()
            Write-Output (@{ok=$true; events=$evOut} | ConvertTo-Json -Compress -Depth 20)
        } elseif ($req.op -eq 'list_tabs') {
            $listRaw = (Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$port/json/list" -TimeoutSec 3).Content
            $tabs = $listRaw | ConvertFrom-Json
            Write-Output (@{ok=$true; tabs=@($tabs)} | ConvertTo-Json -Compress -Depth 10)
        } elseif ($req.op -eq 'close') {
            Write-Output (@{ok=$true; closed=$true} | ConvertTo-Json -Compress)
            break
        } else {
            Write-Output (@{ok=$false; error="unknown_op:$($req.op)"} | ConvertTo-Json -Compress)
        }
    } catch {
        Write-Output (@{ok=$false; error=[string]$_.Exception.Message} | ConvertTo-Json -Compress)
    }
}

try {
    if ($ws.State -eq [System.Net.WebSockets.WebSocketState]::Open) {
        [void]($ws.CloseAsync([System.Net.WebSockets.WebSocketCloseStatus]::NormalClosure, 'done', [System.Threading.CancellationToken]::None).GetAwaiter().GetResult())
    }
} catch {}
try { Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue } catch {}
"""


def _ps_encoded_command(script: str) -> str:
    return base64.b64encode(script.encode("utf-16le")).decode("ascii")


class WindowsPowerShellCDP:
    """Authenticated stdin/stdout pipe CDP bridge running real Windows Chrome/Edge."""

    def __init__(
        self,
        executable: str,
        *,
        headless: bool = True,
        profile_dir: Path | None = None,
        timeout_s: float = 25.0,
    ) -> None:
        self.executable = executable
        self.headless = headless
        self.timeout_s = float(timeout_s)
        self._token = secrets.token_hex(32)
        self._own_profile = profile_dir is None
        self._profile_win = (
            wsl_to_windows_path(profile_dir)
            if profile_dir is not None
            else f"C:\\Users\\Public\\horus_cdp_prof_{secrets.token_hex(6)}"
        )
        self._exe_win = wsl_to_windows_path(executable) if executable.startswith("/") else executable
        self._proc: subprocess.Popen[str] | None = None
        self.events: list[dict[str, Any]] = []
        self.browser_pid: int | None = None
        self.port: int | None = None

    def start(self) -> dict[str, Any]:
        script = (
            _PS_CDP_SCRIPT.replace("__TOKEN__", self._token)
            .replace("__EXE__", self._exe_win.replace("'", "''"))
            .replace("__PROFILE__", self._profile_win.replace("'", "''"))
            .replace("__HEADLESS__", "$true" if self.headless else "$false")
        )
        encoded = _ps_encoded_command(script)
        self._proc = subprocess.Popen(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert self._proc.stdout is not None
        line = self._proc.stdout.readline()
        if not line:
            stderr = self._proc.stderr.read() if self._proc.stderr else ""
            self.close()
            raise CDPTransportError(f"Windows CDP bridge exited during startup: {stderr.strip()}")
        try:
            boot = json.loads(line)
        except json.JSONDecodeError as exc:
            self.close()
            raise CDPTransportError(f"Invalid startup JSON from Windows CDP bridge: {line!r}") from exc
        if not boot.get("ok"):
            self.close()
            raise CDPTransportError(str(boot.get("error") or "Windows CDP launch failed"))
        self.browser_pid = int(boot["pid"])
        self.port = int(boot["port"])
        return {
            "ok": True,
            "mode": "windows_powershell_cdp",
            "pid": self.browser_pid,
            "port": self.port,
            "ws_url": boot.get("ws_url"),
        }

    def _rpc(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self._proc is None or self._proc.stdin is None or self._proc.stdout is None:
            raise CDPTransportError("Windows CDP bridge is closed")
        req = dict(payload)
        req["token"] = self._token
        self._proc.stdin.write(json.dumps(req, ensure_ascii=False) + "\n")
        self._proc.stdin.flush()
        raw = self._proc.stdout.readline()
        if not raw:
            raise CDPTransportError("Windows CDP bridge closed stdout unexpectedly")
        resp = json.loads(raw)
        if isinstance(resp.get("events"), list):
            for ev in resp["events"]:
                if isinstance(ev, dict):
                    self.events.append(ev)
        if not resp.get("ok"):
            raise CDPTransportError(str(resp.get("error") or "CDP RPC failed"))
        return resp

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self._rpc({"op": "cdp", "method": method, "params": params or {}})
        res = resp.get("result")
        return res if isinstance(res, dict) else {}

    def drain_events(self) -> list[dict[str, Any]]:
        try:
            self._rpc({"op": "drain_events"})
        except CDPTransportError:
            pass
        out = list(self.events)
        self.events.clear()
        return out

    def list_tabs(self) -> list[dict[str, Any]]:
        resp = self._rpc({"op": "list_tabs"})
        tabs = resp.get("tabs")
        return tabs if isinstance(tabs, list) else []

    def new_tab(self, url: str = "about:blank") -> dict[str, Any]:
        return self.call("Target.createTarget", {"url": url})

    def close(self) -> None:
        if self._proc is not None:
            try:
                if self._proc.stdin and self._proc.poll() is None:
                    self._proc.stdin.write(
                        json.dumps({"op": "close", "token": self._token}) + "\n"
                    )
                    self._proc.stdin.flush()
                    self._proc.wait(timeout=5)
            except Exception:
                try:
                    self._proc.terminate()
                except Exception:
                    pass
            self._proc = None
        if self.browser_pid is not None:
            subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    f"Stop-Process -Id {self.browser_pid} -Force -ErrorAction SilentlyContinue",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.browser_pid = None
        if self._own_profile:
            subprocess.run(
                [
                    "powershell.exe",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    f"Remove-Item -Recurse -Force '{self._profile_win}' -ErrorAction SilentlyContinue",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
