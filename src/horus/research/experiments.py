# SPDX-License-Identifier: Apache-2.0
"""Preserved, comparable experiments for local circuit simulation (directive section 23).

Every run writes one manifest to ``$HORUS_HOME/experiments/<id>.json``, successful or not, with the
research question, hypothesis, controls, seed, shots, toolchain versions, circuit provenance and
results. Results are always labelled local simulation: nothing here is a hardware measurement.
"""

from __future__ import annotations

import hashlib
import json
import platform
import re
import secrets
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from horus import __version__
from horus.config import get_horus_home
from horus.research.toolchain import Toolchain, discover, run_dnalang

SCHEMA = "horus.experiment.v1"
MAX_SHOTS = 1_000_000
_ID = re.compile(r"^exp_\d{14}_[0-9a-f]{6}$")
LIMITATIONS = (
    "Local simulation on an ideal (noiseless) simulator: not a measurement on quantum hardware.",
    "Counts are sampled with the recorded seed; another seed gives different counts.",
)


class ExperimentError(ValueError):
    pass


def experiments_dir() -> Path:
    return get_horus_home() / "experiments"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _new_id() -> str:
    return f"exp_{datetime.now(timezone.utc):%Y%m%d%H%M%S}_{secrets.token_hex(3)}"


def _save(manifest: dict[str, Any]) -> Path:
    folder = experiments_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{manifest['experiment_id']}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(path)
    return path


def load_experiment(exp_id: str) -> dict[str, Any]:
    if not _ID.match(exp_id or ""):
        raise ExperimentError(f"not an experiment id: {exp_id!r}")
    path = experiments_dir() / f"{exp_id}.json"
    if not path.is_file():
        raise ExperimentError(f"no experiment {exp_id}")
    return json.loads(path.read_text(encoding="utf-8"))


def list_experiments() -> list[dict[str, Any]]:
    rows = []
    for path in sorted(experiments_dir().glob("exp_*.json"), reverse=True):
        try:
            m = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        counts = (m.get("results") or {}).get("counts") or {}
        top = max(counts.items(), key=lambda kv: kv[1])[0] if counts else ""
        rows.append({"experiment_id": m.get("experiment_id"), "status": m.get("status"),
                     "circuit": Path(str((m.get("dataset_provenance") or {}).get("circuit") or "")).name,
                     "shots": m.get("shots"), "seed": m.get("seed"), "top_outcome": top,
                     "created_at": m.get("created_at"), "reproduces": m.get("reproduces")})
    return rows


def _probabilities(counts: dict[str, int]) -> dict[str, float]:
    total = sum(counts.values()) or 1
    return {k: round(v / total, 6) for k, v in sorted(counts.items())}


def _snapshot_run(tc: Toolchain, command: str, name: str, source: bytes,
                  options: list[str] | None = None) -> tuple[int, str, str, str]:
    """Feed both adapter calls the same bytes, even if the working file changes."""
    with tempfile.TemporaryDirectory(prefix="horus_input_") as folder:
        path = Path(folder) / name
        path.write_bytes(source)
        return run_dnalang(tc, command, path, options)


def _distinct_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate histogram key")
    return obj


def _register_width(qasm: str) -> int:
    # Only the single classical register emitted by dnalang.qc_ir.Circuit.to_qasm3.
    # Deliberately do not infer the expected width from the adapter's own counts.
    declarations = [line.strip() for line in qasm.splitlines() if re.match(r"\s*bit\b", line)]
    match = re.fullmatch(r"bit\[([1-9][0-9]*)\] c;", declarations[0]) if len(declarations) == 1 else None
    if not match:
        raise ValueError("expected one DNA-Lang bit[N] c register with N > 0")
    return int(match.group(1))


def _checked_counts(value: Any, width: int, shots: int) -> dict[str, int]:
    if not isinstance(value, dict) or not value:
        raise ValueError("expected a nonempty count object")
    for bits, count in value.items():
        if not isinstance(bits, str) or len(bits) != width or not set(bits) <= {"0", "1"}:
            raise ValueError("invalid outcome or classical register width")
        if type(count) is not int or count < 0:
            raise ValueError("expected nonnegative integer counts")
    if sum(value.values()) != shots:
        raise ValueError("count total does not match requested shots")
    return value


def _matches_run(old: dict[str, Any], new: dict[str, Any], width: int) -> bool:
    """Exact replay under the recorded parameters, not an independent replication."""
    if old["status"] != "completed" or new["status"] != "completed":
        return False
    if any(type(old[k]) is not int or old[k] != new[k] for k in ("seed", "shots")):
        return False
    if any(old[k] != new[k] for k in ("schema", "execution_mode")):
        return False
    for section, fields in (
        ("versions", ("dnalang", "dnalang_revision", "horus")),
        ("execution_environment", ("kind", "simulator", "python", "platform", "sandbox")),
        ("dataset_provenance", ("circuit_sha256", "openqasm3_sha256")),
    ):
        if any(old[section][k] != new[section][k] for k in fields):
            return False
    if old["execution_environment"]["hardware"] is not False:
        return False
    if _sha256(old["artifacts"]["openqasm3"].encode("utf-8")) != new["dataset_provenance"]["openqasm3_sha256"]:
        return False
    prior = _checked_counts(old["results"]["counts"], width, new["shots"])
    return prior == new["results"]["counts"]


def simulate(
    circuit: str | Path,
    *,
    shots: int = 1024,
    seed: int | None = None,
    question: str = "",
    hypothesis: str = "",
    baseline: str = "",
    acceptance_criteria: str = "",
    disconfirming_outcomes: str = "",
    toolchain: Toolchain | None = None,
    reproduces: str | None = None,
) -> dict[str, Any]:
    """Compile and simulate a DNA-Lang circuit locally; the manifest is saved whatever the outcome."""
    path = Path(circuit).expanduser().resolve()
    if path.suffix != ".dna" or not path.is_file():
        raise ExperimentError(f"a DNA-Lang circuit file (.dna) is needed: {circuit}")
    if type(shots) is not int or not 1 <= shots <= MAX_SHOTS:
        raise ExperimentError(f"shots must be between 1 and {MAX_SHOTS}")
    tc = toolchain or discover()
    if not tc.available:
        raise ExperimentError(f"DNA-Lang is not available: {tc.reason}")
    if seed is not None and type(seed) is not int:
        raise ExperimentError("seed must be an integer")
    seed = seed if seed is not None else secrets.randbelow(2**31)
    source = path.read_bytes()
    manifest: dict[str, Any] = {
        "schema": SCHEMA,
        "experiment_id": _new_id(),
        "created_at": _now(),
        "status": "failed",
        "execution_mode": "CLASSICAL_SIMULATION",  # never PHYSICAL_QPU: no hardware path exists here
        "research_question": question,
        "hypothesis": hypothesis,
        "baseline": baseline or None,
        "independent_variables": {"circuit": str(path), "shots": int(shots), "seed": seed},
        "dependent_variables": ["measurement outcome counts", "outcome probabilities"],
        "controls": ["circuit fixed by SHA-256", "fixed simulator seed", "ideal simulator, no noise model"],
        "experimental_unit": "one simulated execution of the circuit, repeated `shots` times",
        "randomization": {"seed": seed, "applies_to": "simulator sampling (dnalang run --seed)"},
        "shots": int(shots),
        "seed": seed,
        "execution_environment": {
            "kind": "local_simulation", "hardware": False, "simulator": tc.simulator or "none",
            "python": tc.python_version, "platform": platform.platform(), "sandbox": "",
        },
        "versions": {"dnalang": tc.dnalang_version, "dnalang_source": tc.dnalang_source,
                     "dnalang_revision": tc.dnalang_revision, "horus": __version__},
        "dataset_provenance": {"circuit": str(path), "circuit_sha256": _sha256(source)},
        "acceptance_criteria": acceptance_criteria or None,
        "disconfirming_outcomes": disconfirming_outcomes or None,
        "results": None,
        "limitations": list(LIMITATIONS),
        "artifacts": {},
        "error": None,
        "reproduces": reproduces,
        "reproduced": None,
    }
    rc, qasm, err, sandbox = _snapshot_run(tc, "qasm", path.name, source)
    manifest["execution_environment"]["sandbox"] = sandbox
    if rc != 0:
        manifest["error"] = f"compile failed (exit {rc}): {err.strip()[-800:]}"
        manifest["path"] = str(_save(manifest))
        return manifest
    manifest["artifacts"]["openqasm3"] = qasm
    manifest["dataset_provenance"]["openqasm3_sha256"] = _sha256(qasm.encode("utf-8"))
    if not tc.simulator:
        manifest["error"] = "no local simulator in the DNA-Lang environment (qiskit-aer is not installed there)"
        manifest["path"] = str(_save(manifest))
        return manifest
    try:
        width = _register_width(qasm)
    except ValueError as exc:
        manifest["error"] = f"unsupported simulation output contract: {exc}"
        manifest["path"] = str(_save(manifest))
        return manifest
    rc, out, err, run_sandbox = _snapshot_run(
        tc, "run", path.name, source, ["--shots", str(shots), "--seed", str(seed)]
    )
    manifest["execution_environment"]["sandbox"] = run_sandbox
    if rc != 0:
        manifest["error"] = f"simulation failed (exit {rc}): {err.strip()[-800:]}"
    else:
        try:
            counts = _checked_counts(json.loads(out, object_pairs_hook=_distinct_keys), width, shots)
        except (ValueError, RecursionError) as exc:
            manifest["error"] = f"invalid simulation counts: {exc}"
        else:
            manifest["status"] = "completed"
            manifest["results"] = {"counts": counts, "probabilities": _probabilities(counts),
                                   "total_shots": sum(counts.values())}
    if reproduces:
        try:
            manifest["reproduced"] = _matches_run(load_experiment(reproduces), manifest, width)
        except (ValueError, KeyError, TypeError, AttributeError, OSError, RecursionError):
            manifest["reproduced"] = False
    manifest["path"] = str(_save(manifest))
    return manifest


def rerun(exp_id: str, *, toolchain: Toolchain | None = None) -> dict[str, Any]:
    """Run an experiment again with the same circuit, shots and seed, and record whether it reproduced."""
    before = load_experiment(exp_id)
    return simulate(
        before["independent_variables"]["circuit"], shots=before["shots"], seed=before["seed"],
        question=before.get("research_question") or "", hypothesis=before.get("hypothesis") or "",
        baseline=before.get("baseline") or "", acceptance_criteria=before.get("acceptance_criteria") or "",
        disconfirming_outcomes=before.get("disconfirming_outcomes") or "", toolchain=toolchain, reproduces=exp_id,
    )


def export_markdown(exp_id: str) -> Path:
    """A human-readable copy of the manifest next to the JSON one."""
    m = load_experiment(exp_id)
    env, ver, prov = m["execution_environment"], m["versions"], m["dataset_provenance"]
    lines = [
        f"# Experiment {m['experiment_id']}", "",
        f"Status: **{m['status']}** · {m['execution_mode']} (local simulator, not quantum hardware) · {m['created_at']}", "",
        "| Field | Value |", "|---|---|",
        f"| Research question | {m.get('research_question') or 'not stated'} |",
        f"| Hypothesis | {m.get('hypothesis') or 'not stated'} |",
        f"| Baseline | {m.get('baseline') or 'none'} |",
        f"| Acceptance criteria | {m.get('acceptance_criteria') or 'not stated'} |",
        f"| Disconfirming outcomes | {m.get('disconfirming_outcomes') or 'not stated'} |",
        f"| Circuit | `{prov['circuit']}` (sha256 `{prov['circuit_sha256'][:16]}…`) |",
        f"| Shots / seed | {m['shots']} / {m['seed']} |",
        f"| Simulator | {env['simulator']} · sandbox {env['sandbox'] or 'unknown'} · Python {env['python']} |",
        f"| DNA-Lang | {ver['dnalang']} at `{ver['dnalang_source']}` ({ver['dnalang_revision'] or 'no git revision'}) |",
        f"| Controls | {'; '.join(m['controls'])} |",
    ]
    if m.get("reproduces"):
        lines.append(f"| Reproduces | {m['reproduces']}: {'yes' if m.get('reproduced') else 'NO'} |")
    lines += ["", "## Results", ""]
    res = m.get("results")
    if res:
        lines += ["| Outcome | Count | Probability |", "|---|---|---|"]
        lines += [f"| `{k}` | {res['counts'][k]} | {p:.4f} |" for k, p in res["probabilities"].items()]
    else:
        lines.append(f"No results: {m.get('error') or 'unknown error'}")
    lines += ["", "## Limitations", "", *[f"- {x}" for x in m["limitations"]], ""]
    if m["artifacts"].get("openqasm3"):
        lines += ["## OpenQASM 3", "", "```", m["artifacts"]["openqasm3"].rstrip(), "```", ""]
    path = experiments_dir() / f"{exp_id}.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def compare(a: str, b: str) -> dict[str, Any]:
    """Total variation distance between two experiments' outcome distributions (0 identical, 1 disjoint)."""
    ma, mb = load_experiment(a), load_experiment(b)
    pa = (ma.get("results") or {}).get("probabilities")
    pb = (mb.get("results") or {}).get("probabilities")
    if pa is None or pb is None:
        raise ExperimentError("both experiments need results to compare")
    keys = sorted(set(pa) | set(pb))
    tvd = round(0.5 * sum(abs(pa.get(k, 0.0) - pb.get(k, 0.0)) for k in keys), 6)
    return {"a": a, "b": b, "total_variation_distance": tvd,
            "same_circuit": ma["dataset_provenance"]["circuit_sha256"] == mb["dataset_provenance"]["circuit_sha256"],
            "shots": [ma["shots"], mb["shots"]], "seeds": [ma["seed"], mb["seed"]],
            "outcomes": {k: [pa.get(k, 0.0), pb.get(k, 0.0)] for k in keys}}
