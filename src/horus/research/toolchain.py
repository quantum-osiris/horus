# SPDX-License-Identifier: Apache-2.0
"""Find the DNA-Lang toolchain and run its CLI on a private copy of a circuit.

HORUS does not install DNA-Lang or qiskit-aer. It looks for a Python environment that can already
import ``dnalang`` (the ``research.dnalang_env`` setting, else ``~/.venvs/osiris``, else HORUS's own),
and runs ``python -m dnalang.cli`` inside the OS sandbox with the network off. Where that environment has
no qiskit-aer (Termux, a plain install), ``local_sim`` simulates the compiled circuit instead, the same way.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from horus.research import local_sim
from horus.sandbox_os import run_in_os_sandbox

_PROBE = (
    "import json, sys, dnalang\n"
    "aer = qiskit_version = None\n"
    "try:\n"
    "    import qiskit, qiskit_aer\n"
    "    qiskit_version = qiskit.__version__\n"
    "    aer = qiskit_aer.__version__\n"
    "except Exception:\n"
    "    pass\n"
    "print(json.dumps({'dnalang': getattr(dnalang, '__version__', '?'), 'file': dnalang.__file__,"
    " 'prefix': sys.prefix, 'base_prefix': sys.base_prefix, 'python': sys.version.split()[0], 'aer': aer, 'qiskit': qiskit_version}))\n"
)


@dataclass(frozen=True)
class Toolchain:
    available: bool
    reason: str = ""
    python: str = ""
    dnalang_version: str = ""
    dnalang_source: str = ""
    dnalang_revision: str = ""
    python_version: str = ""
    simulator: str = ""  # "qiskit-aer <version>", or local_sim.LABEL when that environment has no Aer
    prefix: str = ""
    base_prefix: str = ""
    qiskit_version: str = ""

    @property
    def uses_builtin_simulator(self) -> bool:
        return self.simulator == local_sim.LABEL

    @property
    def examples(self) -> Path | None:
        """The example circuits that ship with the DNA-Lang checkout, when it has them."""
        for root in (Path(self.dnalang_source), Path(self.dnalang_source).parent):
            if self.dnalang_source and (root / "examples").is_dir():
                return root / "examples"
        return None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _env(home: Path) -> dict[str, str]:
    return {"PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(home), "LANG": "C.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}


def _candidates(configured_env: str) -> list[str]:
    if configured_env:
        return [str(Path(configured_env) / "bin" / "python")]
    return [os.path.expanduser("~/.venvs/osiris/bin/python"), sys.executable]


_CACHE: dict[str, Toolchain] = {}


def _git_revision(path: Path) -> str:
    try:
        out = subprocess.run(["git", "-C", str(path), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=10, check=False)
        dirty = subprocess.run(["git", "-C", str(path), "status", "--porcelain", "--untracked-files=no"],
                               capture_output=True, text=True, timeout=10, check=False)
    except (OSError, subprocess.SubprocessError):
        return ""
    rev = out.stdout.strip() if out.returncode == 0 else ""
    return f"{rev}+dirty" if rev and dirty.stdout.strip() else rev


def discover(configured_env: str | None = None, *, timeout_s: float = 60.0, refresh: bool = False) -> Toolchain:
    """The first environment that imports dnalang, or why none could. A found toolchain is kept for
    the life of the process; `refresh` probes again."""
    if configured_env is None:
        from horus.configuration.settings import load_settings

        configured_env = str(load_settings().get("research.dnalang_env") or "")
    if not refresh and configured_env in _CACHE:
        return _CACHE[configured_env]
    tc = _probe_all(configured_env, timeout_s)
    if tc.available:
        _CACHE[configured_env] = tc
    return tc


def _probe_all(configured: str, timeout_s: float) -> Toolchain:
    tried: list[str] = []
    for py in _candidates(configured):
        # Keep the venv symlink, but remove unmounted parent components before bwrap.
        py = os.path.abspath(py)
        if not (os.path.isfile(py) and os.access(py, os.X_OK)):
            tried.append(f"{py}: not found")
            continue
        try:
            proc = subprocess.run([py, "-I", "-c", _PROBE], capture_output=True, text=True, timeout=timeout_s,
                                  cwd=tempfile.gettempdir(), env=_env(Path(tempfile.gettempdir())), check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            tried.append(f"{py}: {exc}")
            continue
        if proc.returncode != 0:
            last = (proc.stderr.strip().splitlines() or ["no output"])[-1]
            tried.append(f"{py}: {last[:160]}")
            continue
        try:
            info = json.loads(proc.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            tried.append(f"{py}: unreadable probe output")
            continue
        source = Path(info["file"]).resolve().parent.parent
        return Toolchain(
            True, "", py, str(info.get("dnalang") or "?"), str(source), _git_revision(source),
            str(info.get("python") or ""), f"qiskit-aer {info['aer']}" if info.get("aer") else local_sim.LABEL,
            str(info.get("prefix") or ""), str(info.get("base_prefix") or ""), str(info.get("qiskit") or ""),
        )
    return Toolchain(False, "; ".join(tried) or "no interpreter to try")


def run_dnalang(tc: Toolchain, command: str, circuit: Path, options: list[str] | None = None,
                *, timeout_s: int = 300) -> tuple[int, str, str, str]:
    """`dnalang <command> <circuit> [options]` on a copy of the circuit; returns (rc, stdout, stderr, sandbox)."""
    if not tc.available:
        raise RuntimeError(f"DNA-Lang is not available: {tc.reason}")
    with tempfile.TemporaryDirectory(prefix="horus_research_") as tmp:
        work = Path(tmp)
        local = work / circuit.name
        shutil.copyfile(circuit, local)
        argv = [tc.python, "-I", "-m", "dnalang.cli", command, local.name, *(options or [])]
        binds = [Path(p) for p in (tc.prefix, tc.base_prefix, tc.dnalang_source) if p]
        rc, out, err, meta = run_in_os_sandbox(argv, work, timeout_s=timeout_s, env=_env(work),
                                               allow_network=False, extra_ro_binds=binds)
        return rc, out or "", err or "", str(meta.get("sandbox_mode") or "unknown")


def builtin_simulator_sha256() -> str:
    """The exact built-in simulator source, so a changed simulator never passes for the same one."""
    return hashlib.sha256(Path(local_sim.__file__).read_bytes()).hexdigest()


def run_builtin_simulator(tc: Toolchain, ops: list[list[Any]], num_bits: int, shots: int, seed: int,
                          *, timeout_s: int = 300) -> tuple[int, str, str, str]:
    """Simulate checked operations with ``local_sim``, in the same interpreter and sandbox as the compiler."""
    local_sim.plan(ops, num_bits, shots)  # refuse a circuit that is too large before starting anything
    with tempfile.TemporaryDirectory(prefix="horus_research_") as tmp:
        work = Path(tmp)
        shutil.copyfile(local_sim.__file__, work / "local_sim.py")
        request = {"ops": ops, "num_bits": num_bits, "shots": shots, "seed": seed}
        (work / "request.json").write_text(json.dumps(request), encoding="utf-8")
        binds = [Path(p) for p in (tc.prefix, tc.base_prefix) if p]
        rc, out, err, meta = run_in_os_sandbox([tc.python, "-I", "local_sim.py", "request.json"], work,
                                               timeout_s=timeout_s, env=_env(work), allow_network=False,
                                               extra_ro_binds=binds)
        if meta.get("timed_out"):
            err = f"stopped after {timeout_s} seconds; try fewer qubits, gates or shots"
        return rc, out or "", err or "", str(meta.get("sandbox_mode") or "unknown")
