# SPDX-License-Identifier: Apache-2.0
"""Preserved, comparable experiments for local circuit simulation (directive section 23).

Every run writes one manifest to ``$HORUS_HOME/experiments/<id>.json``, successful or not, with the
research question, hypothesis, controls, seed, shots, toolchain versions, circuit provenance and
results. Results are always labelled local simulation: nothing here is a hardware measurement.
"""

from __future__ import annotations

import errno
import hashlib
import json
import os
import platform
import re
import secrets
import subprocess
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from horus import __version__
from horus.config import get_horus_home
from horus.research import evidence
from horus.research.toolchain import (
    Toolchain, builtin_simulator_sha256, discover, run_builtin_simulator, run_dnalang,
)

SCHEMA = "horus.experiment.v1"
MAX_SHOTS = 1_000_000
_ID = re.compile(r"^exp_\d{14}_[0-9a-f]{6}$")
LIMITATIONS = (
    "Local simulation on an ideal (noiseless) simulator: not a measurement on quantum hardware.",
    "Counts are sampled with the recorded seed; another seed gives different counts.",
)
BUILTIN_LIMITATION = (
    "HORUS's built-in exact simulator: delays and barriers do nothing, and the same seed gives other "
    "counts under qiskit-aer."
)
# What Android (EACCES) and filesystems without hard links answer to link(2).
_NO_HARD_LINKS = {errno.EACCES, errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.ENOSYS}


class ExperimentError(ValueError):
    pass


def experiments_dir() -> Path:
    return get_horus_home() / "experiments"


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _new_id() -> str:
    return f"exp_{datetime.now(UTC):%Y%m%d%H%M%S}_{secrets.token_hex(3)}"


def _save(manifest: dict[str, Any]) -> Path:
    folder = experiments_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{manifest['experiment_id']}.json"
    manifest["receipt_sha256"] = evidence.receipt(manifest)
    fd, tmp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(manifest, stream, indent=1, sort_keys=True, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        _publish(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return path


def _publish(tmp: str, path: Path) -> None:
    """Make a complete file visible atomically, never replace an existing ID."""
    if hasattr(os, "link"):  # Termux builds Python without it
        try:
            os.link(tmp, path)
            return
        except FileExistsError as exc:
            raise ExperimentError("experiment ID collision, original preserved") from exc
        except OSError as exc:
            if exc.errno not in _NO_HARD_LINKS:
                raise
    # rename() is atomic but would replace an existing record, so hold the ID exclusively while checking.
    claim = path.with_suffix(".claim")
    try:
        os.close(os.open(claim, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
    except FileExistsError as exc:
        raise ExperimentError("experiment ID collision, original preserved") from exc
    try:
        if os.path.lexists(path):
            raise ExperimentError("experiment ID collision, original preserved")
        os.rename(tmp, path)
    finally:
        claim.unlink(missing_ok=True)


def _read_record(exp_id: str) -> dict[str, Any]:
    if not isinstance(exp_id, str) or not _ID.fullmatch(exp_id):
        raise ExperimentError(f"not an experiment id: {exp_id!r}")
    path = experiments_dir() / f"{exp_id}.json"
    if not path.is_file():
        raise ExperimentError(f"no experiment {exp_id}")
    m = evidence.decode(path.read_text(encoding="utf-8"))
    if m["experiment_id"] != exp_id or m["schema"] != SCHEMA:
        raise ValueError("wrong ID or schema")
    if any(not isinstance(m.get(k), dict) for k in ("artifacts", "dataset_provenance", "versions",
                                                     "execution_environment", "independent_variables")):
        raise ValueError("missing experiment metadata")
    if "receipt_sha256" not in m and "execution_identity_sha256" not in m:
        # Preserve historical bytes. Expose neither results nor a positive replay
        # assertion as current evidence without a complete, validated identity.
        m.update(status="legacy_unverified", replay_status="LEGACY_UNVERIFIED",
                 reproduced=False, results=None, error="historical record lacks replay evidence")
        return m
    if evidence.receipt(m) != m["receipt_sha256"]:
        raise ValueError("stored receipt digest mismatch")
    if m["status"] == "failed":
        if (m["results"] is not None or not m["error"]
                or m["reproduced"] is not (False if m["reproduces"] else None)
                or m.get("replay_status") != ("FAILED" if m["reproduces"] else None)):
            raise ValueError("inconsistent failed record")
        return m
    if m["status"] != "completed" or m["error"] is not None:
        raise ValueError("invalid completion state")
    evidence.validate_record(m)
    results = m["results"]
    if (results["probabilities"] != _probabilities(results["counts"])
            or any(type(p) is not float for p in results["probabilities"].values())):
        raise ValueError("stored probability mismatch")
    if m["reproduces"] is None and (m["reproduced"] is not None or "replay_status" in m):
        raise ValueError("unexpected replay claim")
    return m


def load_experiment(exp_id: str) -> dict[str, Any]:
    """Verify the entire replay chain, including parents changed since last access."""
    try:
        child = record = _read_record(exp_id)
        seen = {exp_id}
        while child["status"] == "completed" and child["reproduces"] is not None:
            parent_id = child["reproduces"]
            if parent_id in seen:
                raise ValueError("cyclic replay ancestry")
            seen.add(parent_id)
            parent = _read_record(parent_id)
            expected = evidence.replay_status(child, parent)
            if (child["parent_receipt_sha256"] != parent.get("receipt_sha256")
                    or child["parent_identity_sha256"] != parent.get("execution_identity_sha256")
                    or child["replay_status"] != expected
                    or child["reproduced"] is not (expected == "REPRODUCED")):
                raise ValueError("inconsistent replay or parent evidence")
            child = parent
        return record
    except (OSError, KeyError, TypeError, AttributeError, ValueError, RecursionError) as exc:
        raise ExperimentError(f"invalid experiment {exp_id}: {exc}") from exc


def list_experiments() -> list[dict[str, Any]]:
    rows = []
    for path in sorted(experiments_dir().glob("exp_*.json"), reverse=True):
        try:
            m = load_experiment(path.stem)
        except ExperimentError:
            rows.append({"experiment_id": path.stem, "status": "invalid", "circuit": "",
                         "shots": None, "seed": None, "top_outcome": "", "created_at": None,
                         "reproduces": None, "replay_status": "INVALID_EVIDENCE"})
            continue
        counts = m["results"]["counts"] if m["status"] == "completed" else {}
        top = max(counts.items(), key=lambda kv: kv[1])[0] if counts else ""
        rows.append({"experiment_id": m.get("experiment_id"), "status": m.get("status"),
                     "circuit": Path(str((m.get("dataset_provenance") or {}).get("circuit") or "")).name,
                     "shots": m.get("shots"), "seed": m.get("seed"), "top_outcome": top,
                     "created_at": m.get("created_at"), "reproduces": m.get("reproduces"),
                     "replay_status": m.get("replay_status")})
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
    if type(shots) is not int or not 1 <= shots <= MAX_SHOTS:
        raise ExperimentError(f"shots must be between 1 and {MAX_SHOTS}")
    if reproduces is not None and (not isinstance(reproduces, str) or not _ID.fullmatch(reproduces)):
        raise ExperimentError("invalid parent experiment ID")
    tc = toolchain or discover()
    if not tc.available:
        raise ExperimentError(f"DNA-Lang is not available: {tc.reason}")
    if seed is not None and (type(seed) is not int or not 0 <= seed < 2**53):
        raise ExperimentError("seed must be a nonnegative safe integer")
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
        "randomization": {"seed": seed, "applies_to": "simulator sampling (" + (
            tc.simulator if tc.uses_builtin_simulator else "dnalang run --seed") + ")"},
        "shots": int(shots),
        "seed": seed,
        "execution_environment": {
            "kind": "local_simulation", "hardware": False, "simulator": tc.simulator or "none",
            "python": tc.python_version, "platform": platform.platform(), "sandbox": "",
        },
        "versions": {"dnalang": tc.dnalang_version, "dnalang_source": tc.dnalang_source,
                     "dnalang_revision": tc.dnalang_revision, "horus": __version__,
                     "qiskit": tc.qiskit_version},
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
    if tc.uses_builtin_simulator:
        manifest["execution_environment"]["simulator_sha256"] = builtin_simulator_sha256()
        manifest["limitations"].append(BUILTIN_LIMITATION)
    if reproduces:
        manifest["reproduced"] = False
        manifest["replay_status"] = "FAILED"
    try:
        with tempfile.TemporaryDirectory(prefix="horus_source_") as tmp:
            # The original file may be edited while the independent subprocesses run.
            snapshot = Path(tmp) / path.name
            snapshot.write_bytes(source)
            _execute(manifest, tc, snapshot)
        if reproduces:
            _compare_replay(manifest, reproduces)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as exc:
        manifest["error"] = str(exc) or type(exc).__name__
        manifest["status"] = "failed"
        manifest["results"] = None
    manifest["path"] = str(_save(manifest))
    return manifest


def _execute(m: dict, tc: Toolchain, circuit: Path) -> None:
    prov, env = m["dataset_provenance"], m["execution_environment"]
    pin = evidence.compiler_pin(tc.dnalang_source)
    prov["compiler_pin"] = pin
    rc, qasm, err, env["sandbox"] = run_dnalang(tc, "qasm", circuit)
    if rc != 0:
        raise ExperimentError(f"compile failed (exit {rc}): {err.strip()[-800:]}")
    m["artifacts"]["openqasm3"] = qasm
    prov["openqasm3_sha256"] = _sha256(qasm.encode())
    if not tc.simulator:
        raise ExperimentError("no local simulator in the DNA-Lang environment")
    rc, ir, _, env["ir_sandbox"] = run_dnalang(tc, "ir", circuit)
    if rc != 0:
        raise ExperimentError(f"IR inspection failed (exit {rc})")
    profile = evidence.circuit_profile(qasm, evidence.decode(ir).get("circuit"))
    prov["circuit_profile"] = profile
    if tc.uses_builtin_simulator:
        # These operations hash to the compiler's own IR digest, checked in circuit_profile.
        _, width, ops = evidence.read_operations(qasm)
        rc, reply, err, env["run_sandbox"] = run_builtin_simulator(tc, ops, width, m["shots"], m["seed"])
    else:
        opts = ["--shots", str(m["shots"]), "--seed", str(m["seed"])]
        rc, reply, _, env["run_sandbox"] = run_dnalang(tc, "run", circuit, opts)
        err = ""
    m["artifacts"]["counts_output_sha256"] = _sha256(reply.encode())
    if rc != 0:
        raise ExperimentError(f"simulation failed (exit {rc})" + (f": {err.strip()[-400:]}" if err.strip() else ""))
    if pin != evidence.compiler_pin(tc.dnalang_source) or _sha256(circuit.read_bytes()) != prov["circuit_sha256"]:
        raise ExperimentError("compiler or circuit changed during execution")
    counts = evidence.decode(reply)
    evidence.validate_counts(counts, profile["num_bits"], m["shots"])
    m["execution_identity_sha256"] = evidence.identity(m)
    m["results"] = {"counts": counts, "probabilities": _probabilities(counts),
                    "counts_sha256": evidence.digest(counts), "total_shots": sum(counts.values())}
    m["status"] = "completed"


def _compare_replay(m: dict, parent_id: str) -> None:
    parent = load_experiment(parent_id)
    m["parent_identity_sha256"] = parent.get("execution_identity_sha256")
    m["parent_receipt_sha256"] = parent.get("receipt_sha256")
    m["replay_status"] = evidence.replay_status(m, parent)
    m["reproduced"] = m["replay_status"] == "REPRODUCED"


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
    if m.get("replay_status"):
        lines.append(f"| Replay | {m['replay_status']} · parent {m.get('reproduces') or 'unknown'} |")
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
    if "legacy_unverified" in (ma["status"], mb["status"]):
        raise ExperimentError("LEGACY_UNVERIFIED records cannot support a verified comparison")
    pa = (ma.get("results") or {}).get("probabilities")
    pb = (mb.get("results") or {}).get("probabilities")
    if ma["status"] != "completed" or mb["status"] != "completed" or pa is None or pb is None:
        raise ExperimentError("both experiments need results to compare")
    keys = sorted(set(pa) | set(pb))
    tvd = round(0.5 * sum(abs(pa.get(k, 0.0) - pb.get(k, 0.0)) for k in keys), 6)
    outcome = evidence.replay_status(mb, ma)
    if outcome == "REPRODUCED" and mb.get("reproduces") != a:
        outcome = "MATCHING_IDENTITY_AND_COUNTS"
    return {"a": a, "b": b, "total_variation_distance": tvd,
            "comparison": outcome,
            "same_simulator": ma["execution_environment"]["simulator"] == mb["execution_environment"]["simulator"],
            "same_circuit": ma["dataset_provenance"]["circuit_sha256"] == mb["dataset_provenance"]["circuit_sha256"],
            "shots": [ma["shots"], mb["shots"]], "seeds": [ma["seed"], mb["seed"]],
            "outcomes": {k: [pa.get(k, 0.0), pb.get(k, 0.0)] for k in keys}}
