# SPDX-License-Identifier: Apache-2.0
"""Console commands of the research workbench: /quantum, /circuit, /simulate, /experiments.

Each returns (ok, code, text, data) so the console registry can wrap it in its own result type.
"""

from __future__ import annotations

import shlex
import subprocess
import sys
from pathlib import Path
from typing import Any

from horus.research import experiments as ex
from horus.research.local_sim import MAX_QUBITS
from horus.research.toolchain import _CACHE, Toolchain, discover, run_dnalang

Result = tuple[bool, str, str, dict[str, Any]]
_BAR = 28


def _unavailable(tc: Toolchain) -> Result:
    return (False, "UNAVAILABLE",
            (f"DNA-Lang is UNAVAILABLE: {tc.reason}\n"
            "Install it next to HORUS (this is all a phone in Termux needs):\n"
            "  git clone https://github.com/quantum-osiris/dnalang-core ~/dnalang-core\n"
            f"  {shlex.quote(sys.executable)} -m pip install -e ~/dnalang-core\n"
            "Or point HORUS at an environment that has it: /settings research.dnalang_env /path/to/venv"),
            {"toolchain": tc.to_dict()})


def resolve_circuit(raw: str, repo: str | Path, tc: Toolchain) -> Path:
    """A .dna path (absolute, or relative to the repository), or the name of a DNA-Lang example."""
    name = raw.strip()
    if not name:
        raise ex.ExperimentError("name a circuit: a .dna file in this repository, or an example such as bell")
    given = Path(name).expanduser()
    places = [given] if given.is_absolute() else [Path(repo) / name]
    if tc.examples is not None and not given.is_absolute():
        places.append(tc.examples / name)
    for place in places:
        for cand in (place, place.with_name(place.name + ".dna")):
            if cand.suffix == ".dna" and cand.is_file():
                return cand.resolve()
    where = f"{repo}" + (f" or {tc.examples}" if tc.examples else "")
    raise ex.ExperimentError(f"no DNA-Lang circuit {name!r} in {where}")


def circuit_choices(repo: str | Path) -> list[str]:
    """Completion choices without starting Python: repository .dna files and known example names."""
    out: list[str] = []
    try:
        proc = subprocess.run(["git", "-C", str(repo), "ls-files", "--", "*.dna"],
                              capture_output=True, text=True, timeout=3, check=False)
        out += [line for line in proc.stdout.splitlines() if line][:40]
    except (OSError, subprocess.SubprocessError):
        pass
    for tc in _CACHE.values():
        if tc.examples is not None:
            out += sorted(p.stem for p in tc.examples.glob("*.dna"))
    return list(dict.fromkeys(out))


def quantum(arg: str) -> Result:
    tc = discover(refresh=arg.strip().lower() == "refresh")
    if not tc.available:
        return _unavailable(tc)
    saved = len(list(ex.experiments_dir().glob("exp_*.json"))) if ex.experiments_dir().is_dir() else 0
    examples = sorted(p.stem for p in tc.examples.glob("*.dna")) if tc.examples else []
    lines = [
        f"DNA-Lang {tc.dnalang_version} at {tc.dnalang_source}" + (f" ({tc.dnalang_revision})" if tc.dnalang_revision else ""),
        f"Python {tc.python} ({tc.python_version})",
        f"Simulator: {tc.simulator or 'NONE'} (local, ideal, no noise model)"
        + (f" · built into HORUS, used because qiskit-aer is not installed there; up to {MAX_QUBITS} entangled qubits"
           if tc.uses_builtin_simulator else ""),
        "Hardware execution: not enabled. Circuits run on the local simulator only.",
    ]
    if examples:
        lines.append(f"Examples: {', '.join(examples)}   (try /simulate {examples[0]})")
    lines.append(f"Experiments saved: {saved} in {ex.experiments_dir()}   (/experiments lists them)")
    return True, "OK", "\n".join(lines), {"toolchain": tc.to_dict(), "examples": examples, "experiments": saved}


def circuit(arg: str, repo: str | Path) -> Result:
    tc = discover()
    if not tc.available:
        return _unavailable(tc)
    try:
        path = resolve_circuit(arg, repo, tc)
    except ex.ExperimentError as exc:
        return False, "INVALID_ARGS", str(exc), {}
    rc, out, err, sandbox = run_dnalang(tc, "qasm", path)
    if rc != 0:
        return False, "ERROR", f"{path.name} did not compile (exit {rc}):\n{(err or out).strip()[-1200:]}", {"path": str(path)}
    head = f"{path} → OpenQASM 3 (dnalang {tc.dnalang_version}, sandbox {sandbox})"
    return True, "OK", f"{head}\n{out.rstrip()}", {"path": str(path), "openqasm3": out}


def _parse_simulate(arg: str) -> tuple[str, dict[str, Any]]:
    try:
        words = shlex.split(arg)
    except ValueError as exc:
        raise ex.ExperimentError(f"could not read the arguments: {exc}") from None
    if not words:
        raise ex.ExperimentError("usage: /simulate <circuit> [shots] [seed] [question=\"…\"] [hypothesis=\"…\"] [expect=\"…\"]")
    target, numbers, opts = words[0], [], {}
    keys = {"shots": "shots", "seed": "seed", "question": "question", "hypothesis": "hypothesis",
            "baseline": "baseline", "expect": "acceptance_criteria", "disconfirm": "disconfirming_outcomes"}
    for word in words[1:]:
        key, sep, value = word.partition("=")
        if sep and key.lower() in keys:
            opts[keys[key.lower()]] = value
        elif word.isdigit():
            numbers.append(int(word))
        else:
            raise ex.ExperimentError(f"unexpected argument {word!r}")
    if numbers:
        opts.setdefault("shots", numbers[0])
    if len(numbers) > 1:
        opts.setdefault("seed", numbers[1])
    for key in ("shots", "seed"):
        if key in opts:
            try:
                opts[key] = int(opts[key])
            except (TypeError, ValueError):
                raise ex.ExperimentError(f"{key} must be a whole number") from None
    return target, opts


def render_counts(manifest: dict[str, Any]) -> list[str]:
    res = manifest.get("results") or {}
    counts, probs = res.get("counts") or {}, res.get("probabilities") or {}
    if not counts:
        return []
    top = max(counts.values())
    width = max(len(k) for k in counts)
    return [f"  {k:<{width}}  {'█' * max(1, round(_BAR * v / top)):<{_BAR}}  {v:>7}  {probs.get(k, 0):.3f}"
            for k, v in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))]


def simulate(arg: str, repo: str | Path) -> Result:
    tc = discover()
    if not tc.available:
        return _unavailable(tc)
    try:
        target, opts = _parse_simulate(arg)
        path = resolve_circuit(target, repo, tc)
        m = ex.simulate(path, toolchain=tc, **opts)
    except ex.ExperimentError as exc:
        return False, "INVALID_ARGS", str(exc), {}
    env = m["execution_environment"]
    head = (f"LOCAL SIMULATION · {env['simulator']} (ideal, no noise) · sandbox {env['sandbox']} · not a hardware run\n"
            f"{path.name} · {m['shots']} shots · seed {m['seed']} · dnalang {m['versions']['dnalang']}"
            + (f" ({m['versions']['dnalang_revision']})" if m["versions"]["dnalang_revision"] else ""))
    tail = (f"Experiment {m['experiment_id']} saved: {m['path']}\n"
            f"/experiments {m['experiment_id']} shows it · /experiments rerun {m['experiment_id']} checks it reproduces")
    if m["status"] != "completed":
        return False, "ERROR", f"{head}\nFAILED: {m['error']}\n{tail}", {"experiment": m}
    return True, "OK", "\n".join([head, *render_counts(m), tail]), {"experiment": m}


def _show(m: dict[str, Any]) -> str:
    env, ver, prov = m["execution_environment"], m["versions"], m["dataset_provenance"]
    lines = [
        f"{m['experiment_id']} · {m['status'].upper()} · {m['execution_mode']} · {m['created_at']}",
        f"  question: {m.get('research_question') or 'not stated'}",
        f"  hypothesis: {m.get('hypothesis') or 'not stated'}",
        f"  circuit: {prov['circuit']} (sha256 {prov['circuit_sha256'][:12]}…)",
        f"  shots {m['shots']} · seed {m['seed']} · {env['simulator']} · sandbox {env['sandbox']}",
        f"  dnalang {ver['dnalang']} ({ver['dnalang_revision'] or 'no git revision'}) · horus {ver['horus']}",
    ]
    if m.get("replay_status"):
        lines.append(f"  replay {m['replay_status']} · parent {m.get('reproduces') or 'unknown'}")
    lines += render_counts(m) or [f"  no results: {m.get('error')}"]
    lines.append(f"  limitations: {' '.join(m['limitations'])}")
    lines.append(f"  manifest: {m.get('path') or ex.experiments_dir() / (m['experiment_id'] + '.json')}")
    return "\n".join(lines)


def experiments(arg: str) -> Result:
    words = arg.split()
    try:
        if not words:
            rows = ex.list_experiments()
            if not rows:
                return True, "OK", "No experiments yet. /simulate <circuit> runs one and saves it.", {"rows": []}
            lines = [f"{'id':<28} {'status':<10} {'circuit':<22} {'shots':>7} {'seed':>11}  top  replay"]
            lines += [f"{r['experiment_id']:<28} {r['status']:<10} {r['circuit'][:22]:<22} {r['shots']!s:>7} {r['seed']!s:>11}  {r['top_outcome']}  {r['replay_status'] or '-'}"
                      for r in rows[:30]]
            lines.append("/experiments <id> · rerun <id> · compare <id> <id> · export <id>")
            return True, "OK", "\n".join(lines), {"rows": rows}
        verb = words[0].lower()
        if verb == "rerun" and len(words) == 2:
            m = ex.rerun(words[1])
            verdict = m["replay_status"]
            return bool(m.get("reproduced")), "OK" if m.get("reproduced") else "NOT_REPRODUCED", f"{verdict}\n{_show(m)}", {"experiment": m}
        if verb == "compare" and len(words) == 3:
            c = ex.compare(words[1], words[2])
            lines = [f"{c['comparison']} · total variation distance {c['total_variation_distance']:.4f} (0 identical · 1 disjoint)"
                     + ("" if c["same_circuit"] else " · DIFFERENT circuits")
                     + ("" if c["same_simulator"] else " · DIFFERENT simulators"),
                     f"shots {c['shots'][0]} vs {c['shots'][1]} · seeds {c['seeds'][0]} vs {c['seeds'][1]}"]
            lines += [f"  {k}  {a:.3f}  {b:.3f}" for k, (a, b) in c["outcomes"].items()]
            return True, "OK", "\n".join(lines), c
        if verb == "export" and len(words) == 2:
            md = ex.export_markdown(words[1])
            return True, "OK", f"human-readable: {md}\nmachine-readable: {md.with_suffix('.json')}", {"markdown": str(md)}
        if len(words) == 1:
            m = ex.load_experiment(words[0])
            return True, "OK", _show(m), {"experiment": m}
    except ex.ExperimentError as exc:
        return False, "INVALID_ARGS", str(exc), {}
    return False, "INVALID_ARGS", "usage: /experiments [<id> | rerun <id> | compare <id> <id> | export <id>]", {}
