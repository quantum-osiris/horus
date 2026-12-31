"""Fail-closed BlueQubit SDK runner for hidden MidQWest 2026 graded circuits (G1-G4).

Governing Invariant (OSIRIS v4.2.1):
- Defaults to DRY_RUN=True. No paid `bq.run(...)` job is EVER submitted unless the
  human operator explicitly passes `--i-approve-bluequbit-spend` AND `--execute`.
- Validates the 38-character Pauli string invariant for G4 (38 qubits, 36 scored IDs:
  `q = 0..35`, qubit 0 rightmost -> `'I' * (37 - q) + 'Z' + 'I' * q`).
- Supports free metadata probing (`bq.get_circuit_info`) and runtime estimation
  (`bq.estimate`) cleanly without leaking `BLUEQUBIT_API_TOKEN`.
- Writes competition-validated CSVs (`circuit_id,value`) + SHA-256 receipts.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import sys
import time
from pathlib import Path
from typing import Any


ROOT_DIR = Path(__file__).resolve().parent.parent
SUB_DIR = ROOT_DIR / "submissions"
ART_DIR = ROOT_DIR / "artifacts"

PROBLEM_SPECS: dict[str, dict[str, Any]] = {
    "G1": {
        "num_qubits": 30,
        "num_ids": 30,
        "points": 300,
        "default_device": "mps.gpu",
        "default_options": {"mps_bond_dimension": 128},
        "alt_exact_device": "gpu",
    },
    "G2": {
        "num_qubits": 36,
        "num_ids": 36,
        "points": 600,
        "default_device": "mps.gpu",
        "default_options": {"mps_bond_dimension": 128},
    },
    "G3": {
        "num_qubits": 36,
        "num_ids": 36,
        "points": 800,
        "default_device": "pauli-path",
        "default_options": {
            "pauli_path_truncation_threshold": 1e-4,
            "pauli_path_circuit_transpilation_level": 3,
        },
    },
    "G4": {
        "num_qubits": 38,
        "num_ids": 36,
        "points": 1000,
        "default_device": "pauli-path",
        "default_options": {
            "pauli_path_truncation_threshold": 1e-4,
            "pauli_path_circuit_transpilation_level": 3,
        },
    },
}


def pauli_z_label(num_qubits: int, qubit_index: int) -> str:
    """Build BlueQubit Pauli Z label (length `num_qubits`, qubit 0 RIGHTMOST)."""
    if not (0 <= qubit_index < num_qubits):
        raise ValueError(f"qubit_index={qubit_index} out of bounds for num_qubits={num_qubits}")
    label = "I" * (num_qubits - 1 - qubit_index) + "Z" + "I" * qubit_index
    assert len(label) == num_qubits
    assert label[num_qubits - 1 - qubit_index] == "Z"
    return label


def validate_submission_csv(csv_path: Path, problem: str, expected_num_ids: int) -> dict[str, Any]:
    """Validate competition CSV rules: exact IDs, finite floats, non-constant values."""
    expected_ids = [f"MQW_{problem}_{q}" for q in range(expected_num_ids)]
    rows: dict[str, float] = {}
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        reader = csv.reader(f)
        for idx, row in enumerate(reader):
            if not row:
                continue
            if idx == 0 and row[0].strip() == "circuit_id":
                continue
            if len(row) != 2:
                raise ValueError(f"Row {idx} has {len(row)} columns, expected 2")
            cid, val_s = row[0].strip(), row[1].strip()
            val = float(val_s)
            if not math.isfinite(val):
                raise ValueError(f"Non-finite value for {cid}: {val_s}")
            if cid in rows:
                raise ValueError(f"Duplicate circuit_id: {cid}")
            rows[cid] = val

    missing = [cid for cid in expected_ids if cid not in rows]
    extra = [cid for cid in rows if cid not in expected_ids]
    if missing or extra:
        raise ValueError(f"ID mismatch: missing={missing[:5]}, extra={extra[:5]}")

    vals = [rows[cid] for cid in expected_ids]
    all_equal = (max(vals) - min(vals)) < 1e-12
    if all_equal:
        raise ValueError("All-equal values would score 0 under Pearson correlation!")

    return {
        "valid": True,
        "problem": problem,
        "num_rows": len(vals),
        "min_val": min(vals),
        "max_val": max(vals),
        "csv_sha256": hashlib.sha256(csv_path.read_bytes()).hexdigest(),
    }


def build_execution_plan(
    problem: str,
    *,
    device: str | None = None,
    bond_dim: int | None = None,
    pauli_threshold: float | None = None,
    transpile_level: int | None = None,
) -> dict[str, Any]:
    """Construct the deterministic dry-run or live BlueQubit dispatch manifest."""
    spec = PROBLEM_SPECS[problem]
    dev = device or spec["default_device"]
    opts = dict(spec.get("default_options") or {})
    if dev.startswith("mps.") and bond_dim is not None:
        opts["mps_bond_dimension"] = bond_dim
    elif dev == "pauli-path":
        if pauli_threshold is not None:
            opts["pauli_path_truncation_threshold"] = pauli_threshold
        if transpile_level is not None:
            opts["pauli_path_circuit_transpilation_level"] = transpile_level
    elif dev in ("cpu", "gpu"):
        opts = {}

    n = spec["num_qubits"]
    num_ids = spec["num_ids"]
    jobs = [
        {
            "qubit": q,
            "circuit_id": f"MQW_{problem}_{q}",
            "pauli_sum": [(pauli_z_label(n, q), 1.0)],
        }
        for q in range(num_ids)
    ]
    return {
        "problem": problem,
        "num_qubits": n,
        "num_ids": num_ids,
        "points": spec["points"],
        "device": dev,
        "options": opts,
        "asynchronous_batch": dev == "pauli-path",
        "jobs": jobs,
    }


def load_bluequbit_token_presence() -> bool:
    """Check if BLUEQUBIT_API_TOKEN is set in env (never reads or prints secret values)."""
    return bool(os.environ.get("BLUEQUBIT_API_TOKEN"))


def run_graded(args: argparse.Namespace) -> int:
    problem = args.problem.upper()
    plan = build_execution_plan(
        problem,
        device=args.device,
        bond_dim=args.bond_dim,
        pauli_threshold=args.pauli_threshold,
        transpile_level=args.transpile_level,
    )

    if not args.execute or not args.i_approve_bluequbit_spend:
        out_manifest = ART_DIR / f"dryrun_plan_{problem}.json"
        out_manifest.parent.mkdir(parents=True, exist_ok=True)
        out_manifest.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        print(f"[DRY-RUN ONLY] Problem {problem} ({plan['num_qubits']}q, {plan['num_ids']} IDs)")
        print(f"  device={plan['device']} options={plan['options']}")
        print(f"  sample job[0]: {plan['jobs'][0]['circuit_id']} pauli_len={len(plan['jobs'][0]['pauli_sum'][0][0])}")
        print(f"  sample job[-1]: {plan['jobs'][-1]['circuit_id']} pauli_len={len(plan['jobs'][-1]['pauli_sum'][0][0])}")
        print(f"  token_env_present={load_bluequbit_token_presence()}")
        print(f"  manifest saved: {out_manifest}")
        print("  To execute paid BlueQubit jobs, re-run with BOTH --execute AND --i-approve-bluequbit-spend.")
        return 0

    # Live paid execution path (only entered with explicit operator approval flags!)
    import bluequbit

    bq = bluequbit.init()
    info = bq.get_circuit_info(f"MQW_{problem}_0")
    if info.num_qubits != plan["num_qubits"]:
        raise RuntimeError(
            f"Server reported num_qubits={info.num_qubits}, expected {plan['num_qubits']}"
        )

    t0 = time.perf_counter()
    results_rows: list[tuple[str, float]] = []
    job_records: list[dict[str, Any]] = []

    if plan["asynchronous_batch"]:
        # Async fan-out for pauli-path (1 observable per job)
        submitted = []
        for job_spec in plan["jobs"]:
            j = bq.run(
                job_spec["circuit_id"],
                device=plan["device"],
                pauli_sum=job_spec["pauli_sum"],
                options=plan["options"] or None,
                asynchronous=True,
                job_name=f"horus_{job_spec['circuit_id']}",
            )
            submitted.append((job_spec["circuit_id"], j.job_id))
        # Wait and collect
        final_jobs = bq.wait([jid for _, jid in submitted]) if hasattr(bq, "wait") else [bq.get(jid) for _, jid in submitted]
        for (cid, jid), fj in zip(submitted, final_jobs):
            val = float(fj.expectation_value)
            results_rows.append((cid, val))
            job_records.append({"circuit_id": cid, "job_id": jid, "expectation_z": val})
    else:
        for job_spec in plan["jobs"]:
            fj = bq.run(
                job_spec["circuit_id"],
                device=plan["device"],
                pauli_sum=job_spec["pauli_sum"],
                options=plan["options"] or None,
                asynchronous=False,
                job_name=f"horus_{job_spec['circuit_id']}",
            )
            val = float(fj.expectation_value)
            results_rows.append((job_spec["circuit_id"], val))
            job_records.append({"circuit_id": job_spec["circuit_id"], "job_id": fj.job_id, "expectation_z": val})

    SUB_DIR.mkdir(parents=True, exist_ok=True)
    csv_path = SUB_DIR / f"MQW_{problem}.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["circuit_id", "value"])
        for cid, val in results_rows:
            w.writerow([cid, f"{val:.15g}"])

    val_report = validate_submission_csv(csv_path, problem, plan["num_ids"])
    (ART_DIR / f"graded_{problem}_receipt.json").write_text(
        json.dumps(
            {
                "problem": problem,
                "device": plan["device"],
                "options": plan["options"],
                "wall_seconds": round(time.perf_counter() - t0, 2),
                "validation": val_report,
                "jobs": job_records,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"[COMPLETED] {problem}: {csv_path} sha256={val_report['csv_sha256'][:16]}...")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="OSIRIS-governed BlueQubit Graded OTOC Runner.")
    parser.add_argument("--problem", choices=["G1", "G2", "G3", "G4"], required=True)
    parser.add_argument("--device", default=None)
    parser.add_argument("--bond-dim", type=int, default=None)
    parser.add_argument("--pauli-threshold", type=float, default=None)
    parser.add_argument("--transpile-level", type=int, default=None)
    parser.add_argument("--dry-run", action="store_true", default=True)
    parser.add_argument("--execute", action="store_true", default=False)
    parser.add_argument("--i-approve-bluequbit-spend", action="store_true", default=False)
    args = parser.parse_args()
    return run_graded(args)


if __name__ == "__main__":
    raise SystemExit(main())
