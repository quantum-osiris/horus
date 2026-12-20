# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Run HORUS as a service: `horus up`, `horus down`, `horus status`, `horus service ...`.

One command starts the HORUS service (the loopback API that the web IDE, the phone and the
keyboard use) and, when `ide.path` is set, the Quantum Agent Lab web IDE; waits until both
answer; and stops both cleanly. Under systemd (Node Beta's WSL) they run as user units that
restart on failure and outlive the terminal that started them. Without systemd (Termux on Node
Alpha) HORUS supervises them itself with pid files under $HORUS_HOME/run.

Nothing here does engineering or grants authority: the units run the same `horus serve` that
the console uses, bound to loopback, with the token in $HORUS_HOME/serve.token.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from horus import link
from horus.config import get_horus_home

HORUS_UNIT = "horus"
IDE_UNIT = "horus-ide"
LINK_UNIT = "horus-link"
STOP_TIMEOUT_S = 20
HEALTH_TIMEOUT_S = 60.0
_SYSTEMD_UNIT_DIR = Path("~/.config/systemd/user").expanduser()


class ServiceError(RuntimeError):
    """Something the operator has to act on, with a message that says what."""


@dataclass(frozen=True)
class Unit:
    name: str
    description: str
    argv: tuple[str, ...]
    cwd: str
    env: dict[str, str]
    port: int
    health_path: str


@dataclass(frozen=True)
class ServicePlan:
    """What `horus up` runs, derived from settings (`service.*`, `ide.*`) and flags."""

    python: str
    horus_home: Path
    port: int
    repos: tuple[str, ...]
    ide_path: str = ""
    ide_port: int = 3000
    ide_mode: str = "dev"
    phone: bool = False  # also run the phone link
    usb: bool = True
    usb_ports: tuple[int, ...] = ()
    link_port: int = link.LINK_PORT
    path_env: str = field(default_factory=lambda: os.environ.get("PATH", "/usr/bin:/bin"))

    @classmethod
    def from_settings(
        cls,
        settings: Any,
        *,
        repos: list[str] | None = None,
        ide_path: str | None = None,
        no_ide: bool = False,
        phone: bool | None = None,
    ) -> ServicePlan:
        chosen = [str(Path(r).expanduser().resolve()) for r in (repos or [])] or list(settings.get("service.repos"))
        if not chosen:
            raise ServiceError(
                "No repository for the service. Name one: `horus up --repo <path>` (it is remembered), "
                "or set it: `horus config set service.repos <path>`."
            )
        for repo in chosen:
            if not Path(repo).is_dir():
                raise ServiceError(f"Not a directory: {repo}")
        ide = "" if no_ide else str(Path(ide_path).expanduser().resolve()) if ide_path else str(settings.get("ide.path"))
        if ide and not (Path(ide) / "package.json").is_file():
            raise ServiceError(f"{ide} is not the web IDE checkout (no package.json). Fix `ide.path` or pass --no-ide.")
        return cls(
            python=sys.executable,
            horus_home=get_horus_home(),
            port=int(settings.get("service.port")),
            repos=tuple(dict.fromkeys(chosen)),
            ide_path=ide,
            ide_port=int(settings.get("ide.port")),
            ide_mode=str(settings.get("ide.mode")),
            phone=bool(settings.get("link.enabled")) if phone is None else phone,
            usb=bool(settings.get("link.usb")),
            usb_ports=_usb_ports(str(settings.get("link.usb_ports"))),
        )

    def horus_unit(self) -> Unit:
        argv = [self.python, "-m", "horus", "serve", "--port", str(self.port)]
        for repo in self.repos:
            argv += ["--repo", repo]
        return Unit(
            name=HORUS_UNIT,
            description="HORUS service (loopback API for the web IDE, phone and keyboard)",
            argv=tuple(argv),
            cwd=self.repos[0],
            env={"HORUS_HOME": str(self.horus_home), "PYTHONUNBUFFERED": "1"},
            port=self.port,
            health_path="/healthz",
        )

    def ide_unit(self) -> Unit | None:
        if not self.ide_path:
            return None
        next_bin = str(Path(self.ide_path) / "node_modules" / ".bin" / "next")
        node = shutil.which("node", path=self.path_env)
        path_dirs = [str(Path(node).parent)] if node else []
        path_dirs += [d for d in self.path_env.split(os.pathsep) if d and d not in path_dirs]
        return Unit(
            name=IDE_UNIT,
            description="Quantum Agent Lab web IDE (a client of the HORUS service)",
            argv=(next_bin, self.ide_mode, "-H", "127.0.0.1", "-p", str(self.ide_port)),
            cwd=self.ide_path,
            env={
                "HORUS_HOME": str(self.horus_home),
                "HORUS_LOCAL_URL": f"http://127.0.0.1:{self.port}",
                "NEXT_TELEMETRY_DISABLED": "1",
                "PATH": os.pathsep.join(path_dirs),
            },
            port=self.ide_port,
            health_path="/api/horus/sessions",
        )

    def link_unit(self) -> Unit | None:
        if not self.phone:
            return None
        argv = [self.python, "-m", "horus", "link", "--port", str(self.link_port)]
        for repo in self.repos:
            argv += ["--repo", repo]
        if self.usb:
            argv.append("--usb")
        for port in self.usb_ports if self.usb else ():
            argv += ["--usb-port", str(port)]
        return Unit(
            name=LINK_UNIT,
            description="HORUS phone link (your paired phone, over TLS and the USB cable)",
            argv=tuple(argv),
            cwd=self.repos[0],
            env={"HORUS_HOME": str(self.horus_home), "PYTHONUNBUFFERED": "1"},
            port=self.link_port,
            health_path="",
        )

    def units(self) -> list[Unit]:
        return [u for u in (self.horus_unit(), self.link_unit(), self.ide_unit()) if u is not None]


def _usb_ports(text: str) -> tuple[int, ...]:
    words = text.replace(",", " ").split()
    if not all(w.isdigit() and 1024 <= int(w) <= 65535 for w in words):
        raise ServiceError(f"link.usb_ports must be port numbers (1024-65535), such as 8790; got {text!r}")
    return tuple(int(w) for w in words)


# -- health


def _get_json(url: str, *, token: str | None = None, timeout: float = 3.0) -> tuple[int, dict[str, Any]]:
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"} if token else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 - loopback URLs only
            body = resp.read(2_000_000)
            status = resp.status
    except urllib.error.HTTPError as exc:
        body, status = exc.read(2_000_000), exc.code
    except (urllib.error.URLError, OSError, TimeoutError):
        return 0, {}
    try:
        data = json.loads(body.decode("utf-8", errors="replace") or "{}")
    except json.JSONDecodeError:
        data = {}
    return status, data if isinstance(data, dict) else {"value": data}


def read_token(home: Path | None = None) -> str | None:
    path = (home or get_horus_home()) / "serve.token"
    try:
        token = path.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return token or None


def check_horus(port: int, home: Path | None = None, *, timeout: float = 3.0) -> dict[str, Any]:
    """Does the HORUS service answer, and can a client holding the token list sessions?"""
    status, data = _get_json(f"http://127.0.0.1:{port}/healthz", timeout=timeout)
    if status != 200 or data.get("status") != "ok":
        return {"healthy": False, "reason": "not answering" if status == 0 else f"healthz returned {status}"}
    report: dict[str, Any] = {
        "healthy": True,
        "version": data.get("version"),
        "ollama": (data.get("providers") or {}).get("ollama", {}),
    }
    token = read_token(home)
    s_status, sessions = _get_json(f"http://127.0.0.1:{port}/api/sessions", token=token, timeout=timeout)
    if s_status == 200:
        rows = sessions.get("sessions") or []
        report["sessions"] = {
            "repos": sessions.get("repos") or [],
            "count": len(rows),
            "running": [r.get("session_id") for r in rows if r.get("running")],
        }
    else:
        report["sessions"] = {"error": sessions.get("code") or f"HTTP {s_status}"}
    return report


def check_ide(port: int, *, timeout: float = 10.0) -> dict[str, Any]:
    """Does the web IDE answer, and does its HORUS link reach the service (proxied session list)?"""
    status, data = _get_json(f"http://127.0.0.1:{port}/api/horus/sessions", timeout=timeout)
    if status == 0:
        return {"healthy": False, "reason": "not answering"}
    if status == 200 and "sessions" in data:
        return {"healthy": True, "linked": True, "sessions": len(data.get("sessions") or [])}
    reason = data.get("reason") or data.get("code") or data.get("error") or f"HTTP {status}"
    return {"healthy": True, "linked": False, "reason": str(reason)}


def check_link(port: int) -> dict[str, Any]:
    """Is this PC's phone link the thing answering, and how many phones are paired?"""
    if not link.serving(port):
        return {"healthy": False, "reason": "not answering"}
    return {"healthy": True, "devices": len(link.devices())}


def wait_healthy(plan: ServicePlan, *, timeout_s: float = HEALTH_TIMEOUT_S) -> dict[str, Any]:
    """Poll until every unit answers (and the IDE reaches HORUS) or the time runs out."""
    deadline = time.monotonic() + timeout_s
    while True:
        report = {"horus": check_horus(plan.port, plan.horus_home)}
        if plan.phone:
            report["link"] = check_link(plan.link_port)
        if plan.ide_path:
            report["ide"] = check_ide(plan.ide_port)
        done = (report["horus"]["healthy"] and (not plan.phone or report["link"]["healthy"])
                and (not plan.ide_path or report["ide"].get("linked")))
        if done or time.monotonic() >= deadline:
            report["ok"] = bool(done)
            return report
        time.sleep(0.5)


# -- processes listening on a port (to find what an earlier terminal left running)


def _socket_inodes(port: int) -> set[str]:
    inodes: set[str] = set()
    for table in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            lines = Path(table).read_text().splitlines()[1:]
        except OSError:
            continue
        for line in lines:
            parts = line.split()
            if len(parts) > 9 and parts[3] == "0A" and int(parts[1].rsplit(":", 1)[1], 16) == port:
                inodes.add(parts[9])
    return inodes


def listening_pids(port: int) -> list[int]:
    """Pids of this account's processes listening on `port` (Linux /proc; empty elsewhere)."""
    inodes = _socket_inodes(port)
    if not inodes:
        return []
    found: list[int] = []
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            for fd in (proc / "fd").iterdir():
                target = os.readlink(fd)
                if target.startswith("socket:[") and target[8:-1] in inodes:
                    found.append(int(proc.name))
                    break
        except OSError:
            continue
    return sorted(found)


def _cmdline(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ").decode(errors="replace").strip()
    except OSError:
        return ""


def _cwd(pid: int) -> str:
    try:
        return os.readlink(f"/proc/{pid}/cwd")
    except OSError:
        return ""


def _start_time(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19]
    except (OSError, IndexError):
        return ""


def _in_unit_cgroup(pid: int, name: str) -> bool:
    try:
        return f"/{name}.service" in Path(f"/proc/{pid}/cgroup").read_text()
    except OSError:
        return False


def _owned_by_unit(pid: int, unit: Unit) -> bool:
    """Is `pid` an earlier copy of this unit (an ad-hoc `horus serve` or this IDE's next server)?"""
    if unit.name == HORUS_UNIT:
        cmd = _cmdline(pid)
        return "horus" in cmd and " serve" in f" {cmd}"
    if unit.name == LINK_UNIT:
        cmd = _cmdline(pid)
        return "horus" in cmd and " link " in f" {cmd} "
    return _cwd(pid) == unit.cwd and ("next" in _cmdline(pid))


def _stop_pid_group(pid: int, timeout_s: float = STOP_TIMEOUT_S) -> None:
    try:
        pgid = os.getpgid(pid)
    except ProcessLookupError:
        return
    target = (lambda sig: os.killpg(pgid, sig)) if pgid != os.getpgid(0) else (lambda sig: os.kill(pid, sig))
    for sig, wait in ((signal.SIGTERM, timeout_s), (signal.SIGKILL, 5.0)):
        try:
            target(sig)
        except ProcessLookupError:
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            if not Path(f"/proc/{pid}").exists():
                return
            time.sleep(0.2)


# -- backends


def _systemd_quote(arg: str) -> str:
    escaped = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{escaped}"'


def render_unit_file(unit: Unit) -> str:
    env_lines = [f"Environment={_systemd_quote(f'{k}={v}')}" for k, v in sorted(unit.env.items())]
    return "\n".join(
        [
            "# Written by `horus up`. Change settings with `horus config`, then run `horus up` again.",
            "[Unit]",
            f"Description={unit.description}",
            "",
            "[Service]",
            "Type=simple",
            f"WorkingDirectory={unit.cwd.replace('%', '%%')}",  # a raw path: systemd refuses quotes here
            *env_lines,
            "ExecStart=" + " ".join(_systemd_quote(a) for a in unit.argv),
            "Restart=on-failure",
            "RestartSec=2",
            # SIGTERM to the main process only: it stops its own workers cleanly and records the
            # interruption; systemd then removes anything left after the timeout.
            "KillMode=mixed",
            f"TimeoutStopSec={STOP_TIMEOUT_S}",
            "",
            "[Install]",
            "WantedBy=default.target",
            "",
        ]
    )


class SystemdBackend:
    kind = "systemd"

    def __init__(self, unit_dir: Path | None = None) -> None:
        self.unit_dir = unit_dir or _SYSTEMD_UNIT_DIR

    @staticmethod
    def available() -> bool:
        if not shutil.which("systemctl"):
            return False
        try:
            res = subprocess.run(
                ["systemctl", "--user", "is-system-running"], capture_output=True, text=True, timeout=5, check=False
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return res.stdout.strip() in ("running", "degraded", "starting")

    def _ctl(self, *args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
        res = subprocess.run(["systemctl", "--user", *args], capture_output=True, text=True, timeout=60, check=False)
        if check and res.returncode != 0:
            raise ServiceError(f"systemctl --user {' '.join(args)} failed: {(res.stderr or res.stdout).strip()}")
        return res

    def install(self, unit: Unit) -> bool:
        path = self.unit_dir / f"{unit.name}.service"
        text = render_unit_file(unit)
        if path.is_file() and path.read_text(encoding="utf-8") == text:
            return False
        self.unit_dir.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)
        self._ctl("daemon-reload")
        return True

    def start(self, unit: Unit, *, changed: bool) -> None:
        self._ctl("restart" if changed and self.is_active(unit.name) else "start", f"{unit.name}.service")

    def enable(self, name: str, on: bool = True) -> None:
        self._ctl("enable" if on else "disable", f"{name}.service")

    def stop(self, name: str) -> None:
        if self.installed(name):
            self._ctl("stop", f"{name}.service")

    def restart(self, name: str) -> None:
        self._ctl("restart", f"{name}.service")

    def installed(self, name: str) -> bool:
        return (self.unit_dir / f"{name}.service").is_file()

    def is_active(self, name: str) -> bool:
        return self._ctl("is-active", f"{name}.service", check=False).stdout.strip() == "active"

    def main_pid(self, name: str) -> int | None:
        out = self._ctl("show", "-p", "MainPID", "--value", f"{name}.service", check=False).stdout.strip()
        return int(out) if out.isdigit() and int(out) > 0 else None

    def enabled(self, name: str) -> bool:
        return self._ctl("is-enabled", f"{name}.service", check=False).stdout.strip() == "enabled"

    def logs(self, name: str, lines: int = 60) -> str:
        res = subprocess.run(
            ["journalctl", "--user", "-u", f"{name}.service", "-n", str(lines), "--no-pager", "-o", "short-iso"],
            capture_output=True, text=True, timeout=20, check=False,
        )
        return res.stdout or res.stderr

    def uninstall(self, name: str) -> None:
        if not self.installed(name):
            return
        self._ctl("disable", "--now", f"{name}.service", check=False)
        (self.unit_dir / f"{name}.service").unlink(missing_ok=True)
        self._ctl("daemon-reload", check=False)


class ProcessBackend:
    """Pid-file supervision where systemd is not available (e.g. Termux). No automatic restart."""

    kind = "process"

    def __init__(self, home: Path | None = None) -> None:
        self.home = home or get_horus_home()
        self.run_dir = self.home / "run"
        self.log_dir = self.home / "logs"

    def _pidfile(self, name: str) -> Path:
        return self.run_dir / f"{name}.json"

    def _record(self, name: str) -> dict[str, Any] | None:
        try:
            data = json.loads(self._pidfile(name).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return None
        pid = int(data.get("pid") or 0)
        if pid <= 0 or not Path(f"/proc/{pid}").exists() or _start_time(pid) != data.get("start_time"):
            return None  # gone, or the pid now belongs to another process
        return data

    def install(self, unit: Unit) -> bool:
        return False

    def start(self, unit: Unit, *, changed: bool) -> None:
        current = self._record(unit.name)
        if current and current.get("argv") == list(unit.argv):
            return
        if current:
            self.stop(unit.name)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        log = (self.log_dir / f"{unit.name}.log").open("ab")
        env = {**os.environ, **unit.env}
        proc = subprocess.Popen(  # noqa: S603 - argv built by ServicePlan
            list(unit.argv), cwd=unit.cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        log.close()
        record = {"pid": proc.pid, "start_time": _start_time(proc.pid), "argv": list(unit.argv)}
        self._pidfile(unit.name).write_text(json.dumps(record), encoding="utf-8")

    def enable(self, name: str, on: bool = True) -> None:
        return None

    def stop(self, name: str) -> None:
        record = self._record(name)
        if record:
            _stop_pid_group(int(record["pid"]))
        self._pidfile(name).unlink(missing_ok=True)

    def restart(self, name: str) -> None:
        raise ServiceError("Run `horus up` again to restart (no systemd here).")

    def installed(self, name: str) -> bool:
        return self._pidfile(name).is_file()

    def is_active(self, name: str) -> bool:
        return self._record(name) is not None

    def main_pid(self, name: str) -> int | None:
        record = self._record(name)
        return int(record["pid"]) if record else None

    def enabled(self, name: str) -> bool:
        return False

    def logs(self, name: str, lines: int = 60) -> str:
        path = self.log_dir / f"{name}.log"
        try:
            return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
        except OSError:
            return ""

    def uninstall(self, name: str) -> None:
        self.stop(name)


def choose_backend() -> SystemdBackend | ProcessBackend:
    return SystemdBackend() if SystemdBackend.available() else ProcessBackend()


# -- lifecycle


def _clear_port(unit: Unit, backend: SystemdBackend | ProcessBackend, *, replace: bool) -> list[int]:
    """Make sure nothing but this unit holds its port. Returns the pids that were stopped."""
    managed = backend.main_pid(unit.name) if backend.is_active(unit.name) else None

    def is_managed(pid: int) -> bool:
        if managed is None:
            return False
        if pid == managed or _in_unit_cgroup(pid, unit.name):
            return True
        try:
            return os.getpgid(pid) == os.getpgid(managed)
        except ProcessLookupError:
            return False

    others = [p for p in listening_pids(unit.port) if not is_managed(p)]
    if not others:
        return []
    ours = [p for p in others if _owned_by_unit(p, unit)]
    foreign = [p for p in others if p not in ours]
    if foreign:
        desc = "; ".join(f"pid {p}: {_cmdline(p)[:80]}" for p in foreign)
        raise ServiceError(f"Port {unit.port} is used by another program ({desc}). Free it or change the port setting.")
    if not replace:
        desc = "; ".join(f"pid {p}: {_cmdline(p)[:80]}" for p in ours)
        raise ServiceError(
            f"An earlier {unit.name} that `horus up` did not start is on port {unit.port} ({desc}). "
            "Run `horus up --replace` to stop it and run the managed service instead."
        )
    for pid in ours:
        _stop_pid_group(pid)
    return ours


def up(
    plan: ServicePlan,
    *,
    backend: SystemdBackend | ProcessBackend | None = None,
    replace: bool = False,
    enable: bool = True,
    timeout_s: float = HEALTH_TIMEOUT_S,
) -> dict[str, Any]:
    backend = backend or choose_backend()
    replaced: dict[str, list[int]] = {}
    for unit in plan.units():
        stopped = _clear_port(unit, backend, replace=replace)
        if stopped:
            replaced[unit.name] = stopped
        changed = backend.install(unit)
        if enable:
            backend.enable(unit.name, True)
        backend.start(unit, changed=changed)
    if not plan.phone and backend.installed(LINK_UNIT):
        backend.enable(LINK_UNIT, False)  # it serves a phone: off means off at the next login too
        backend.stop(LINK_UNIT)
    if not plan.ide_path and backend.installed(IDE_UNIT):
        backend.stop(IDE_UNIT)  # the operator turned the web IDE off
    report = wait_healthy(plan, timeout_s=timeout_s)
    report["backend"] = backend.kind
    report["replaced"] = replaced
    return report


def down(*, backend: SystemdBackend | ProcessBackend | None = None, disable: bool = False) -> list[str]:
    """Stop the IDE first (it is a client), then HORUS. Returns the units stopped."""
    backend = backend or choose_backend()
    stopped = []
    for name in (IDE_UNIT, LINK_UNIT, HORUS_UNIT):
        if backend.installed(name):
            if disable:
                backend.enable(name, False)
            was_active = backend.is_active(name)
            backend.stop(name)
            if was_active:
                stopped.append(name)
    return stopped


def status(settings: Any, *, backend: SystemdBackend | ProcessBackend | None = None) -> dict[str, Any]:
    backend = backend or choose_backend()
    port, ide_port = int(settings.get("service.port")), int(settings.get("ide.port"))
    out: dict[str, Any] = {"backend": backend.kind}
    for name, unit_port, checker in (
        (HORUS_UNIT, port, lambda: check_horus(port)),
        (IDE_UNIT, ide_port, lambda: check_ide(ide_port)),
        (LINK_UNIT, link.LINK_PORT, lambda: check_link(link.LINK_PORT)),
    ):
        if name == LINK_UNIT and not (settings.get("link.enabled") or backend.installed(name)):
            continue
        managed = backend.is_active(name)
        listeners = listening_pids(unit_port)
        entry: dict[str, Any] = {
            "port": unit_port,
            "managed": managed,
            "installed": backend.installed(name),
            "enabled": backend.enabled(name),
            "pid": backend.main_pid(name),
            "unmanaged_pids": [] if managed else listeners,
        }
        entry.update(checker() if (managed or listeners) else {"healthy": False, "reason": "not running"})
        out[name] = entry
    return out


# -- command line


def _plan_from_args(args: argparse.Namespace, settings: Any) -> ServicePlan:
    return ServicePlan.from_settings(
        settings,
        repos=list(getattr(args, "repo", None) or []),
        ide_path=getattr(args, "ide", None),
        no_ide=bool(getattr(args, "no_ide", False)),
        phone=getattr(args, "phone", None),
    )


def _remember(args: argparse.Namespace, plan: ServicePlan) -> None:
    """Store what the operator named on the command line so the next `horus up` needs no flags."""
    from horus.configuration.settings import update_settings

    changes: dict[str, Any] = {}
    if getattr(args, "repo", None):
        changes["service.repos"] = list(plan.repos)
    if getattr(args, "ide", None):
        changes["ide.path"] = plan.ide_path
    if getattr(args, "no_ide", False):
        changes["ide.path"] = ""
    if getattr(args, "phone", None) is not None:
        changes["link.enabled"] = plan.phone
    if changes:
        update_settings(changes)


def _dot(ok: bool | None) -> str:
    return "●" if ok else ("○" if ok is None else "✖")


def _print_status(report: dict[str, Any]) -> None:
    h = report.get(HORUS_UNIT) or report.get("horus") or {}
    ide = report.get(IDE_UNIT) or report.get("ide")
    phone = report.get(LINK_UNIT) or report.get("link")
    line = f"HORUS service  {_dot(h.get('healthy'))} "
    line += f"{'running' if h.get('healthy') else h.get('reason', 'down')}  http://127.0.0.1:{h.get('port', '')}"
    if h.get("pid"):
        line += f"  pid {h['pid']}"
    if h.get("managed") is False and h.get("unmanaged_pids"):
        line += f"  (not managed: pid {', '.join(map(str, h['unmanaged_pids']))}; `horus up --replace` takes over)"
    print(line)
    sessions = h.get("sessions") or {}
    if "count" in sessions:
        running = sessions.get("running") or []
        print(f"  sessions     {sessions['count']} in {len(sessions.get('repos') or [])} repo(s); "
              f"{'working: ' + ', '.join(running) if running else 'none working'}")
    elif sessions.get("error"):
        print(f"  sessions     unavailable ({sessions['error']})")
    ollama = h.get("ollama") or {}
    if ollama:
        loaded = ", ".join(ollama.get("resident_models") or []) or "none loaded"
        installed = f"{len(ollama.get('models') or [])} models installed"
        if ollama.get("available"):
            print(f"  ollama       reachable; {installed}; {loaded}")
        elif (ollama.get("metadata") or {}).get("reachable"):
            # Answering, but the provider declined for another reason (e.g. a model already holds the GPU).
            print(f"  ollama       reachable; {installed}; loaded: {loaded} (busy: {ollama.get('reason') or 'unavailable'})")
        else:
            print(f"  ollama       NOT reachable: {ollama.get('reason') or 'no answer'}")
    if phone is not None:
        if phone.get("healthy"):
            print(f"Phone link     ● running  port {phone.get('port', link.LINK_PORT)}  "
                  f"({phone.get('devices', 0)} paired device(s))")
        else:
            print(f"Phone link     {_dot(False)} {phone.get('reason', 'down')}")
    if ide is not None:
        if ide.get("healthy"):
            linked = "linked to HORUS" if ide.get("linked") else f"NOT linked: {ide.get('reason')}"
            print(f"Web IDE        {_dot(ide.get('linked'))} running  http://127.0.0.1:{ide.get('port', '')}  {linked}")
        else:
            print(f"Web IDE        {_dot(None if ide.get('reason') == 'not running' else False)} {ide.get('reason', 'down')}")


def _cmd_up(args: argparse.Namespace) -> int:
    from horus.configuration.settings import load_settings

    settings = load_settings()
    try:
        plan = _plan_from_args(args, settings)
        report = up(plan, replace=bool(args.replace), enable=not args.no_enable, timeout_s=float(args.wait))
    except ServiceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    _remember(args, plan)
    if args.json:
        print(json.dumps(report, indent=2, default=str))
        return 0 if report["ok"] else 1
    for name, pids in report["replaced"].items():
        print(f"Stopped the earlier {name} (pid {', '.join(map(str, pids))}) and started the managed one.")
    full = {HORUS_UNIT: {**report["horus"], "port": plan.port, "managed": True}}
    if plan.phone:
        full[LINK_UNIT] = {**report["link"], "port": plan.link_port}
    if plan.ide_path:
        full[IDE_UNIT] = {**report["ide"], "port": plan.ide_port}
    _print_status(full)
    where = "starts when you log in" if not args.no_enable and report["backend"] == "systemd" else "runs until `horus down`"
    print(f"{'Ready' if report['ok'] else 'Started, but not healthy yet'} ({report['backend']}; {where}). Stop with `horus down`.")
    if not report["ok"]:
        print("Logs: horus service logs" + (" --ide" if plan.ide_path else ""), file=sys.stderr)
    return 0 if report["ok"] else 1


def _cmd_down(args: argparse.Namespace) -> int:
    try:
        stopped = down(disable=bool(args.disable))
    except ServiceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    print(f"Stopped: {', '.join(stopped)}." if stopped else "Nothing was running under `horus up`.")
    if args.disable:
        print("They will not start at login any more (`horus up` turns that back on).")
    return 0


def _cmd_status(args: argparse.Namespace) -> int:
    from horus.configuration.settings import load_settings

    report = status(load_settings())
    if args.json:
        print(json.dumps(report, indent=2, default=str))
    else:
        _print_status(report)
    return 0 if report[HORUS_UNIT].get("healthy") else 3


def _cmd_service(args: argparse.Namespace) -> int:
    backend = choose_backend()
    name = IDE_UNIT if getattr(args, "ide", False) else LINK_UNIT if getattr(args, "link", False) else HORUS_UNIT
    try:
        if args.service_cmd == "logs":
            sys.stdout.write(backend.logs(name, int(args.lines)) + "\n")
        elif args.service_cmd == "restart":
            backend.restart(name)
            print(f"Restarted {name}.")
        elif args.service_cmd == "uninstall":
            for unit_name in (IDE_UNIT, LINK_UNIT, HORUS_UNIT):
                backend.uninstall(unit_name)
            print("Removed the HORUS units. Your sessions and settings are untouched.")
        elif args.service_cmd == "unit":
            from horus.configuration.settings import load_settings

            plan = _plan_from_args(args, load_settings())
            unit = {IDE_UNIT: plan.ide_unit, LINK_UNIT: plan.link_unit, HORUS_UNIT: plan.horus_unit}[name]()
            if unit is None:
                print("That service is off (ide.path is empty, or link.enabled is false).", file=sys.stderr)
                return 2
            sys.stdout.write(render_unit_file(unit))
    except ServiceError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2
    return 0


def register_cli(subparsers: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    p = subparsers.add_parser("up", help="Start the HORUS service (and the web IDE) and wait until they answer")
    p.add_argument("--repo", action="append", default=[], help="Repository sessions may use (repeatable; remembered)")
    p.add_argument("--ide", default=None, help="Quantum Agent Lab checkout to start (remembered as ide.path)")
    p.add_argument("--no-ide", action="store_true", help="Do not run the web IDE (remembered)")
    p.add_argument("--phone", action=argparse.BooleanOptionalAction, default=None,
                   help="Serve your paired phone too (remembered as link.enabled)")
    p.add_argument("--replace", action="store_true", help="Stop an earlier, unmanaged copy holding the port")
    p.add_argument("--no-enable", action="store_true", help="Do not start automatically at login")
    p.add_argument("--wait", default=str(HEALTH_TIMEOUT_S), help="Seconds to wait for health (default 60)")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_up)

    p = subparsers.add_parser("down", help="Stop the web IDE and the HORUS service cleanly")
    p.add_argument("--disable", action="store_true", help="Also stop them starting at login")
    p.set_defaults(func=_cmd_down)

    p = subparsers.add_parser("status", help="Is HORUS (and the web IDE) running and healthy?")
    p.add_argument("--json", action="store_true")
    p.set_defaults(func=_cmd_status)

    p = subparsers.add_parser("service", help="Service details: logs, restart, unit, uninstall")
    sub = p.add_subparsers(dest="service_cmd", required=True)
    s = sub.add_parser("logs", help="Recent service log lines")
    s.add_argument("--ide", action="store_true", help="The web IDE's log instead")
    s.add_argument("--link", action="store_true", help="The phone link's log instead")
    s.add_argument("-n", "--lines", default="60")
    s.set_defaults(func=_cmd_service)
    s = sub.add_parser("restart", help="Restart the service (sessions resume afterwards)")
    s.add_argument("--ide", action="store_true")
    s.add_argument("--link", action="store_true")
    s.set_defaults(func=_cmd_service)
    s = sub.add_parser("unit", help="Print the systemd unit `horus up` would install")
    s.add_argument("--ide", action="store_true")
    s.add_argument("--link", action="store_true")
    s.add_argument("--repo", action="append", default=[])
    s.set_defaults(func=_cmd_service, no_ide=False)
    s = sub.add_parser("uninstall", help="Stop and remove the units (keeps sessions and settings)")
    s.set_defaults(func=_cmd_service)
