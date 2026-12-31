"""Run local MPS (S2) and symplectic Pauli-path (S3) calibration benchmarks against exact truth."""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from engine.mps_simulator import run_mps_bond_sweep  # noqa: E402
from engine.pauli_path import run_pauli_path_sweep  # noqa: E402

ZIP_DIR = ROOT.parent
ART_DIR = ROOT / "artifacts"


def main() -> int:
    exact_s2 = json.loads((ART_DIR / "exact_S2.json").read_text(encoding="utf-8"))
    exact_s3 = json.loads((ART_DIR / "exact_S3.json").read_text(encoding="utf-8"))
    s2_vals = [r["expectation_z"] for r in exact_s2["values"]]
    s3_vals = [r["expectation_z"] for r in exact_s3["values"]]

    print(">>> [1/2] Running S2 (16q 1D Haar chain) MPS bond-dimension sweep...", flush=True)
    mps_results = run_mps_bond_sweep(
        ZIP_DIR / "mqw-otoc-problem-2-sample-qasms.zip",
        s2_vals,
        bond_dims=(4, 8, 16, 32, 64, 128),
    )
    for row in mps_results:
        print(
            f"  MPS chi={row['bond_dim']:3d} | r={row['pearson_r']:+.5f} | "
            f"r^2={row['r_squared']:.5f} | score={row['official_score_100']:3d}/100 | "
            f"RMSE={row['rmse']:.5f} | S_max={row['max_entropy_bits']:.2f}b | {row['wall_seconds']:.2f}s",
            flush=True,
        )
    (ART_DIR / "calibration_S2_mps.json").write_text(
        json.dumps(mps_results, indent=2), encoding="utf-8"
    )

    print("\n>>> [2/2] Running S3 (25q 5x5 Clifford+Rz) symplectic Pauli-path sweep...", flush=True)
    pp_results = run_pauli_path_sweep(
        ZIP_DIR / "mqw-otoc-problem-3-sample-qasms.zip",
        s3_vals,
        thresholds=(0.1, 0.05, 0.02, 0.01, 0.005, 0.002),
        max_terms=100_000,
    )
    for row in pp_results:
        print(
            f"  Pauli-path thr={row['threshold']:7.4f} | r={row['pearson_r']:+.5f} | "
            f"r^2={row['r_squared']:.5f} | score={row['official_score_100']:3d}/100 | "
            f"RMSE={row['rmse']:.5f} | peak_paulis={row['max_peak_paulis']:6d} | {row['wall_seconds']:.2f}s",
            flush=True,
        )
    (ART_DIR / "calibration_S3_pauli_path.json").write_text(
        json.dumps(pp_results, indent=2), encoding="utf-8"
    )

    print("\n=== CALIBRATION LABS COMPLETE ===", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
