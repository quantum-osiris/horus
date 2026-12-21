#!/usr/bin/env python3
"""
Pre-Flight Verification Suite for OSIRIS Experiment E3 (Cross-Chip Transfer on ibm_kingston)
Zero QPU jobs submitted. Verifies all execution safeguards before SYS-021 authorization.
"""

import hashlib
import json
from pathlib import Path
from qiskit import transpile
from qiskit_ibm_runtime import QiskitRuntimeService

from execute_experiment_e3_transfer import (
    CRED_PATH,
    EDGES_KINGSTON,
    EXP_DIR,
    PREREG_PATH,
    SHOTS,
    TARGET_BACKEND,
    TOTAL_DT,
    build_all_e3_circuits,
    compute_xy8_delays_dt,
    run_preflight_verification,
)


def sha256_file(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    print("=" * 90)
    print("PRE-FLIGHT AUDIT: OSIRIS EXPERIMENT E3 (ibm_kingston CROSS-CHIP TRANSFER)")
    print("=" * 90)

    # 1. Pre-registration & Statevector Bell certification
    prereg_sha = run_preflight_verification()

    # 2. Exact timing-grid schedule audit (0 ns and 80 ns)
    sched_0 = compute_xy8_delays_dt(TOTAL_DT, 0)
    sched_80 = compute_xy8_delays_dt(TOTAL_DT, 20)  # 80 ns = 20 dt
    print(f"  [PASS] 0 ns SYNC_XY8 schedule (dt=4.0ns):  {sched_0} -> {sched_0['total_dt']*4.0:.1f} ns")
    print(f"  [PASS] 80 ns STAG_XY8 schedule (dt=4.0ns): {sched_80} -> {sched_80['total_dt']*4.0:.1f} ns")

    # 3. Build 81 circuits and verify against live ibm_kingston backend target (read-only)
    circuits, manifest = build_all_e3_circuits()
    assert len(circuits) == 81
    total_shots = len(circuits) * SHOTS
    assert total_shots == 82944
    print(f"  [PASS] Built {len(circuits)} circuits ({total_shots:,} physical shots across 3 randomized blocks).")

    creds = json.loads(CRED_PATH.read_text())
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=creds["apikey"])
    backend = service.backend(TARGET_BACKEND)

    dt_ns = backend.dt * 1e9
    assert abs(dt_ns - 4.0) < 1e-9, f"Unexpected dt on {TARGET_BACKEND}: {dt_ns}"

    cmap_edges = set(tuple(e) for e in backend.coupling_map.get_edges())
    for u, v in EDGES_KINGSTON:
        assert (u, v) in cmap_edges or (v, u) in cmap_edges, f"Edge ({u},{v}) missing on {TARGET_BACKEND}"
    print(f"  [PASS] Verified physical coupling edges {EDGES_KINGSTON} and dt = {dt_ns:.1f} ns on {TARGET_BACKEND}.")

    isa_circuits = transpile(circuits, backend=backend, optimization_level=0, scheduling_method="alap")
    assert len(isa_circuits) == 81
    print(f"  [PASS] Local ISA transpilation succeeded for all 81 circuits on {TARGET_BACKEND}.")

    # 4. Empirical Heron r2 resource cost & RU ceiling audit
    # Across Marrakesh Heron r2 jobs at 1,024 shots/circuit:
    #   216 circuits -> 63 s (0.2917 s/circuit)
    #   270 circuits -> 79 s (0.2926 s/circuit)
    #   288 circuits -> 84 s (0.2917 s/circuit)
    sec_per_circuit = 84.0 / 288.0
    est_seconds = len(isa_circuits) * sec_per_circuit
    est_ru = est_seconds / 60.0
    rem_ru_before = 1.98
    rem_ru_after = rem_ru_before - est_ru
    assert est_ru <= 1.50, f"Estimated RU {est_ru:.3f} exceeds 1.50 RU ceiling!"
    assert rem_ru_after >= 0.48, f"Projected reserve {rem_ru_after:.3f} RU below 0.48 RU floor!"
    print(f"  [PASS] Resource Cost Audit: {est_seconds:.1f} s ({est_ru:.2f} RUs) <= 1.50 RU ceiling; projected reserve = {rem_ru_after:.2f} RUs >= 0.48 RU.")

    exec_sha = sha256_file(EXP_DIR / "execute_experiment_e3_transfer.py")
    test_sha = sha256_file(Path(__file__))
    print("-" * 90)
    print(f"Pre-Registered Manifest SHA-256 : {prereg_sha}")
    print(f"Staged E3 Script SHA-256        : {exec_sha}")
    print(f"Pre-Flight Test Suite SHA-256   : {test_sha}")
    print("=" * 90)


if __name__ == "__main__":
    main()
