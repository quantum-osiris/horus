"""BlueQubit live probe: records exact 403 status on closed MQW competition IDs,
inspects account job history (`bq.search()`), and verifies live BlueQubit cloud
execution parity on the open 4-qubit `MQW_S1_0.qasm` circuit against our local
RTX 5070 Ti complex128 oracle.

Never prints or logs any API token value.
"""

from __future__ import annotations

import json
import os
import zipfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
ENV_CANDIDATES = (
    Path("/home/osiris/src/quantum-osiris/horus/.env.local"),
    Path("/home/osiris/src/quantum-osiris/.env.local"),
    Path("/home/osiris/.osiris/secrets/bluequbit.env"),
)


def load_env_key_silently(key_name: str) -> str | None:
    if os.environ.get(key_name):
        return os.environ[key_name]
    for path in ENV_CANDIDATES:
        if not path.exists():
            continue
        for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            if k.startswith("export "):
                k = k[len("export "):].strip()
            if k == key_name:
                val = v.strip().strip('"').strip("'")
                if val:
                    return val
    return None


def main() -> int:
    import bluequbit
    from qiskit import QuantumCircuit

    tok = load_env_key_silently("BLUEQUBIT_API_TOKEN")
    if not tok:
        print("ERROR: BLUEQUBIT_API_TOKEN unavailable.")
        return 2

    bq = bluequbit.init(tok)
    report: dict = {
        "authenticated": True,
        "competition_id_probes": {},
        "existing_jobs": [],
        "live_s1_cloud_parity": {},
    }

    # 1. Record exact BlueQubit server status for G1..G4 & S1 IDs
    for cid in ("MQW_S1_0", "MQW_G1_0", "MQW_G2_0", "MQW_G3_0", "MQW_G4_0"):
        try:
            info = bq.get_circuit_info(cid)
            report["competition_id_probes"][cid] = {"ok": True, "num_qubits": info.num_qubits}
        except Exception as exc:
            report["competition_id_probes"][cid] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            print(f"Probe {cid}: {type(exc).__name__}: {exc}")

    # 2. Check existing account job history (free, read-only)
    try:
        jobs = bq.search()
        print(f"\nAccount job history count: {len(jobs)}")
        for j in jobs[:20]:
            rec = {
                "job_id": getattr(j, "job_id", None),
                "job_name": getattr(j, "job_name", None),
                "run_status": getattr(j, "run_status", None),
                "device": getattr(j, "device", None),
                "num_qubits": getattr(j, "num_qubits", None),
                "cost": getattr(j, "cost", None),
                "run_time_ms": getattr(j, "run_time_ms", None),
            }
            report["existing_jobs"].append(rec)
            print(" ", rec)
    except Exception as exc:
        report["existing_jobs_error"] = f"{type(exc).__name__}: {exc}"
        print(f"bq.search() error: {type(exc).__name__}: {exc}")

    # 3. Live cloud parity test on open 4-qubit MQW_S1_0.qasm (free small job!)
    exact_s1 = json.loads((ROOT / "artifacts" / "exact_S1.json").read_text(encoding="utf-8"))
    exact_z0 = exact_s1["values"][0]["expectation_z"]

    with zipfile.ZipFile(ROOT.parent / "mqw-otoc-problem-1-sample-qasms.zip") as zf:
        qasm_s1_0 = zf.read("MQW_S1_0.qasm").decode("utf-8")
    qc = QuantumCircuit.from_qasm_str(qasm_s1_0)

    # First check estimate
    est = bq.estimate(qc, device="cpu")
    est_info = {
        "estimated_runtime_ms": getattr(est, "estimated_runtime_ms", None),
        "estimated_cost": getattr(est, "estimated_cost", None),
        "warning_message": getattr(est, "warning_message", None),
    }
    print("\nEstimate MQW_S1_0 (4q, cpu):", est_info)
    report["live_s1_cloud_parity"]["estimate_cpu"] = est_info

    # Run 4-qubit exact cpu & exact pauli-path (<=13 qubits -> exact, free!)
    pauli_z0 = [("IIIZ", 1.0)]
    for dev, opts in (("cpu", None), ("pauli-path", None)):
        try:
            res = bq.run(
                qc,
                device=dev,
                pauli_sum=pauli_z0,
                options=opts,
                job_name=f"horus_mqw_s1_0_parity_{dev}",
            )
            bq_z = float(res.expectation_value)
            diff = abs(bq_z - exact_z0)
            entry = {
                "job_id": getattr(res, "job_id", None),
                "run_status": getattr(res, "run_status", None),
                "device": dev,
                "cost": getattr(res, "cost", None),
                "run_time_ms": getattr(res, "run_time_ms", None),
                "bluequbit_z": bq_z,
                "local_gpu_exact_z": exact_z0,
                "abs_diff": diff,
                "parity_passed": diff < 1e-6,
            }
            report["live_s1_cloud_parity"][dev] = entry
            print(f"Live BlueQubit ({dev}) parity on MQW_S1_0: {entry}")
        except Exception as exc:
            report["live_s1_cloud_parity"][dev] = {"error": f"{type(exc).__name__}: {exc}"}
            print(f"Live BlueQubit ({dev}) error: {type(exc).__name__}: {exc}")

    out_path = ROOT / "artifacts" / "bluequbit_probe_report.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(f"\nSaved BlueQubit live probe & parity report: {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
