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
    if not 1 <= int(shots) <= MAX_SHOTS:
        raise ExperimentError(f"shots must be between 1 and {MAX_SHOTS}")
    tc = toolchain or discover()
    if not tc.available:
        raise ExperimentError(f"DNA-Lang is not available: {tc.reason}")
    seed = int(seed) if seed is not None else secrets.randbelow(2**31)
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
    rc, qasm, err, sandbox = run_dnalang(tc, "qasm", path)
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
    rc, out, err, _ = run_dnalang(tc, "run", path, ["--shots", str(int(shots)), "--seed", str(seed)])
    try:
        counts = {str(k): int(v) for k, v in json.loads(out).items()} if rc == 0 else None
    except (ValueError, AttributeError):
        counts = None
    if counts is None:
        manifest["error"] = f"simulation failed (exit {rc}): {(err or out).strip()[-800:]}"
    else:
        manifest["status"] = "completed"
        manifest["results"] = {"counts": counts, "probabilities": _probabilities(counts),
                               "total_shots": sum(counts.values())}
    if reproduces:
        try:
            before = load_experiment(reproduces)
            same_input = before["dataset_provenance"]["circuit_sha256"] == manifest["dataset_provenance"]["circuit_sha256"]
            manifest["reproduced"] = bool(counts is not None and same_input
                                          and (before.get("results") or {}).get("counts") == counts)
        except (ExperimentError, KeyError):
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
