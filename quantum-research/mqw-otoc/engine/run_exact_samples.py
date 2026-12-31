"""Run exact complex128 CUDA solves + independent oracle verifications for S1, S2, S3."""

from __future__ import annotations

import dataclasses
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.gpu_statevector import solve_problem_exact_gpu  # noqa: E402


ZIP_DIR = ROOT.parent
SUB_DIR = ROOT / "submissions"
ART_DIR = ROOT / "artifacts"


def main() -> int:
    ART_DIR.mkdir(parents=True, exist_ok=True)
    SUB_DIR.mkdir(parents=True, exist_ok=True)

    specs = [
        ("S1", ZIP_DIR / "mqw-otoc-problem-1-sample-qasms.zip", True, (0, 3)),
        ("S2", ZIP_DIR / "mqw-otoc-problem-2-sample-qasms.zip", True, (0, 8, 15)),
        ("S3", ZIP_DIR / "mqw-otoc-problem-3-sample-qasms.zip", False, (0, 11, 24)),
    ]

    summary = {}
    for label, zpath, verify_qiskit, verify_unopt in specs:
        print(f"\n>>> Solving {label} from {zpath.name} ...", flush=True)
        res = solve_problem_exact_gpu(
            label,
            zpath,
            SUB_DIR / f"MQW_{label}.csv",
            device_str="cuda",
            verify_qiskit_all=verify_qiskit,
            verify_unopt_qubits=verify_unopt,
        )
        out_json = ART_DIR / f"exact_{label}.json"
        out_json.write_text(json.dumps(dataclasses.asdict(res), indent=2), encoding="utf-8")
        summary[label] = {
            "num_qubits": res.num_qubits,
            "num_circuits": res.num_circuits,
            "device": res.device,
            "gpu_name": res.gpu_name,
            "wall_seconds": res.total_wall_seconds,
            "max_norm_drift": res.max_norm_drift,
            "oracle_passed": res.oracle_verification["passed"],
            "oracle_max_abs_diff": res.oracle_verification["max_abs_diff"],
            "oracle_num_checked": res.oracle_verification["num_checked"],
            "csv_path": res.csv_path,
            "csv_sha256": res.csv_sha256,
            "min_z": min(r["expectation_z"] for r in res.values),
            "max_z": max(r["expectation_z"] for r in res.values),
            "mean_abs_z": sum(abs(r["expectation_z"]) for r in res.values) / len(res.values),
        }
        print(
            f"  [DONE] {label}: {res.num_circuits} circuits ({res.num_qubits}q) "
            f"in {res.total_wall_seconds:.2f}s on {res.gpu_name} | "
            f"max_norm_drift={res.max_norm_drift:.2e} | "
            f"oracle_passed={res.oracle_verification['passed']} "
            f"(max_err={res.oracle_verification['max_abs_diff']:.2e}, n={res.oracle_verification['num_checked']})",
            flush=True,
        )
        for r in res.values:
            print(f"    {r['circuit_id']:10s}  <Z> = {r['expectation_z']:+.12f}  ({r['wall_seconds']:.3f}s)", flush=True)

    (ART_DIR / "exact_summary.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print("\n=== ALL EXACT SAMPLES COMPLETE ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
