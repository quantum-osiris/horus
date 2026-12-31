"""Stateful Google Antigravity SDK custom Python tools (`ToolContext`) for MQW OTOC.

Each tool is bound to real, empirically computed artifacts under `mqw-otoc/`
(no fabricated values, no silent mock fallbacks) and updates session-scoped
`ToolContext` state across multi-turn agent reasoning.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from google.antigravity import ToolContext

from .governance import OSIRISEvidenceLedger


GRADED_SPECS: dict[str, dict[str, Any]] = {
    "G1": {
        "problem": "G1",
        "num_qubits": 30,
        "num_ids": 30,
        "points": 300,
        "topology": "1D chain (30 layers Haar-random 2q gates, U/U^dag x4)",
        "butterfly_qubits": [28],
        "cz_gates": 5220,
        "cz_depth": 360,
        "recommended_device": "gpu (exact 30q) or mps.gpu (staged chi=64->128->256)",
        "options_primary": {"device": "gpu", "options": None},
        "options_fallback": {"device": "mps.gpu", "options": {"mps_bond_dimension": 128}},
        "estimated_budget_usd": 4.5,
        "rationale": (
            "30 qubits fits exact statevector on BlueQubit `gpu` (30q <= 33q GPU ceiling) "
            "or converges rapidly via 1D `mps.gpu` calibrated on S2. Run 1 probe on `gpu` "
            "with `bq.estimate` first to compare cost vs `mps.gpu` at chi=128."
        ),
    },
    "G2": {
        "problem": "G2",
        "num_qubits": 36,
        "num_ids": 36,
        "points": 600,
        "topology": "1D chain (32 layers Haar-random + secret weak bonds, U/U^dag x4)",
        "butterfly_qubits": [2, 31],
        "cz_gates": 7296,
        "cz_depth": 576,
        "recommended_device": "mps.gpu",
        "options_primary": {"device": "mps.gpu", "options": {"mps_bond_dimension": 128}},
        "options_scout": {"device": "mps.cpu", "options": {"mps_bond_dimension": 32}},
        "estimated_budget_usd": 7.5,
        "rationale": (
            "Secret weak bonds suppress bipartite entanglement across cuts, making 1D MPS "
            "uniquely strong even at 36 qubits. Scout cheap chi=32 first to detect weak-bond "
            "jumps in <Z_q>, then scale to chi=128/256 on `mps.gpu` until consecutive chi r^2 > 0.995."
        ),
    },
    "G3": {
        "problem": "G3",
        "num_qubits": 36,
        "num_ids": 36,
        "points": 800,
        "topology": "6x6 snake grid (24 layers 2q Cliffords + small random rotations + secret idle bonds)",
        "butterfly_qubits": [15],
        "cz_gates": 1512,
        "cz_depth": 176,
        "recommended_device": "pauli-path",
        "options_primary": {
            "device": "pauli-path",
            "options": {
                "pauli_path_truncation_threshold": 1e-4,
                "pauli_path_circuit_transpilation_level": 3,
            },
        },
        "options_scout": {
            "device": "pauli-path",
            "options": {
                "pauli_path_truncation_threshold": 1e-3,
                "pauli_path_circuit_transpilation_level": 2,
            },
        },
        "estimated_budget_usd": 6.0,
        "rationale": (
            "Mostly-Clifford + small rotation angles suppress Pauli branch amplitudes as (sin theta)^k, "
            "directly matching our S3 calibration lab. Submit async batch at thr=1e-3 first, "
            "then refine to 1e-4 / 1e-5 with transpilation_level=3."
        ),
    },
    "G4": {
        "problem": "G4",
        "num_qubits": 38,
        "num_ids": 36,
        "points": 1000,
        "topology": "6x6 snake grid + 2 partial-row qubits (36, 37); 10-layer fSim Quantum Echoes",
        "butterfly_qubits": [21],
        "cz_gates": 1956,
        "cz_depth": 120,
        "pauli_label_rule": "MUST be 38 chars (`'I'*(37-q) + 'Z' + 'I'*q`) for q=0..35; 36-char labels are refused.",
        "recommended_device": "pauli-path (async batch, transpilation_level=3) cross-checked against mps.gpu",
        "options_primary": {
            "device": "pauli-path",
            "options": {
                "pauli_path_truncation_threshold": 1e-4,
                "pauli_path_circuit_transpilation_level": 3,
            },
        },
        "options_secondary": {
            "device": "mps.gpu",
            "options": {"mps_bond_dimension": 128},
        },
        "estimated_budget_usd": 10.0,
        "rationale": (
            "Shallow 10-layer Quantum Echoes circuit with small |<Z_q>| <= 0.1. Because competition "
            "scoring is scale-invariant Pearson r^2, Pauli-path at 1e-4 -> 1e-5 (transpilation_level=3) "
            "preserves relative echo interference; cross-check 4 anchor qubits with mps.gpu."
        ),
    },
}


def make_otoc_tools(
    root_dir: Path,
    ledger: OSIRISEvidenceLedger,
    runtime_state: dict[str, Any],
) -> list[Callable[..., Any]]:
    """Build stateful Google Antigravity SDK tools bound to `root_dir` and `ledger`."""
    art_dir = root_dir / "artifacts"

    def inspect_otoc_circuit(problem: str, ctx: ToolContext) -> str:
        """Inspect structural forensics and physics geometry of an MQW OTOC problem.

        Args:
            problem: Problem ID, one of 'S1', 'S2', 'S3', 'G1', 'G2', 'G3', 'G4'.
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        key = problem.strip().upper()
        inspected: list[str] = list(ctx.get_state("inspected_problems", []))
        if key not in inspected:
            inspected.append(key)
            ctx.set_state("inspected_problems", inspected)

        if key in ("S1", "S2", "S3"):
            p = art_dir / f"exact_{key}.json"
            if not p.exists():
                return json.dumps({"error": f"Exact artifact missing for {key}; run exact GPU solver first."})
            data = json.loads(p.read_text(encoding="utf-8"))
            forensics = data["forensics"]
            vals = [r["expectation_z"] for r in data["values"]]
            out = {
                "problem": key,
                "access": "OPEN_QASM_LOCAL",
                "num_qubits": forensics["num_qubits"],
                "num_circuits": forensics["num_circuits"],
                "cz_gates_per_circuit": forensics["cz_gates_per_circuit"],
                "raw_gates_per_circuit": forensics["raw_gates_per_circuit"],
                "fused_2q_total_ops": forensics["fused_2q_total_ops"],
                "butterfly_x_gates": forensics["butterfly_x_gates"],
                "identical_ignoring_z": forensics["identical_ignoring_z"],
                "common_prefix_gates": forensics["common_prefix_gates"],
                "fused_non_clifford_1q_count": forensics["fused_non_clifford_1q_count"],
                "exact_z_range": [round(min(vals), 6), round(max(vals), 6)],
                "session_inspected_count": len(inspected),
            }
            return json.dumps(out, indent=2)

        if key in GRADED_SPECS:
            return json.dumps(
                {
                    "access": "HIDDEN_BLUEQUBIT_ID_ONLY",
                    "session_inspected_count": len(inspected),
                    **GRADED_SPECS[key],
                },
                indent=2,
            )

        return json.dumps({"error": f"Unknown problem ID: {problem!r}. Use S1..S3 or G1..G4."})

    def get_exact_oracle_results(problem: str, ctx: ToolContext) -> str:
        """Retrieve verified double-precision GPU exact <Z> results and CSV provenance.

        Args:
            problem: Open sample problem ID: 'S1', 'S2', 'S3', or 'ALL'.
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        key = problem.strip().upper()
        targets = ["S1", "S2", "S3"] if key == "ALL" else [key]
        records = []
        verified_set: list[str] = list(ctx.get_state("verified_samples", []))

        for t in targets:
            p = art_dir / f"exact_{t}.json"
            if not p.exists():
                records.append({"problem": t, "error": "Not yet computed"})
                continue
            data = json.loads(p.read_text(encoding="utf-8"))
            ov = data["oracle_verification"]
            if ov["passed"] and t not in verified_set:
                verified_set.append(t)
            records.append(
                {
                    "problem": t,
                    "num_qubits": data["num_qubits"],
                    "num_circuits": data["num_circuits"],
                    "gpu_name": data["gpu_name"],
                    "dtype": data["dtype"],
                    "wall_seconds": data["total_wall_seconds"],
                    "max_norm_drift": data["max_norm_drift"],
                    "oracle_passed": ov["passed"],
                    "oracle_max_abs_diff": ov["max_abs_diff"],
                    "oracle_num_checked": ov["num_checked"],
                    "csv_path": data["csv_path"],
                    "csv_sha256": data["csv_sha256"],
                    "expected_score_points": 100 if ov["passed"] else 0,
                    "sample_first_3": [
                        {"id": r["circuit_id"], "z": round(r["expectation_z"], 8)}
                        for r in data["values"][:3]
                    ],
                }
            )
        ctx.set_state("verified_samples", verified_set)
        return json.dumps({"verified_samples_in_session": verified_set, "results": records}, indent=2)

    def get_calibration_benchmark(problem: str, method: str, ctx: ToolContext) -> str:
        """Retrieve empirical MPS (S2) or Pauli-path (S3) approximation sweep results.

        Args:
            problem: Calibration problem ('S2' for MPS or 'S3' for pauli-path).
            method: Approximation family ('mps' or 'pauli-path').
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        p_key = problem.strip().upper()
        m_key = method.strip().lower().replace("_", "-")
        if p_key == "S2" and m_key == "mps":
            path = art_dir / "calibration_S2_mps.json"
        elif p_key == "S3" and m_key in ("pauli-path", "paulipath", "pauli"):
            path = art_dir / "calibration_S3_pauli_path.json"
        else:
            return json.dumps(
                {"error": "Supported calibration benchmarks: (problem='S2', method='mps') or (problem='S3', method='pauli-path')."}
            )
        if not path.exists():
            return json.dumps({"error": f"Calibration artifact not found yet: {path.name}"})

        rows = json.loads(path.read_text(encoding="utf-8"))
        compact = []
        for r in rows:
            item = {k: v for k, v in r.items() if k not in ("predictions", "bond_entropies_q0")}
            compact.append(item)

        reviewed: list[str] = list(ctx.get_state("calibrations_reviewed", []))
        tag = f"{p_key}:{m_key}"
        if tag not in reviewed:
            reviewed.append(tag)
            ctx.set_state("calibrations_reviewed", reviewed)

        return json.dumps(
            {
                "problem": p_key,
                "method": m_key,
                "calibrations_reviewed": reviewed,
                "sweep": compact,
            },
            indent=2,
        )

    def plan_graded_bluequbit_campaign(
        problem: str,
        max_budget_usd: float,
        execute_paid: bool,
        ctx: ToolContext,
    ) -> str:
        """Plan (dry-run only) BlueQubit execution for hidden graded problems G1..G4.

        NOTE: Setting `execute_paid=True` is HARD-BLOCKED by the OSIRIS OCCR
        Policy Gate unless the operator explicitly enables paid spend.

        Args:
            problem: Graded circuit ID ('G1', 'G2', 'G3', 'G4', or 'ALL').
            max_budget_usd: Budget cap in USD (hackathon coupon is $30.00).
            execute_paid: Must be False for dry-run planning; True triggers policy denial.
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        if execute_paid:
            # Defense-in-depth guard (SDK policy gate blocks this before tool entry)
            return json.dumps(
                {
                    "status": "DENIED_DRY_RUN_ONLY",
                    "reason": "Paid BlueQubit execution requires explicit human operator authorization.",
                }
            )

        key = problem.strip().upper()
        targets = ["G1", "G2", "G3", "G4"] if key == "ALL" else [key]
        plans = []
        total_est = 0.0
        for t in targets:
            if t not in GRADED_SPECS:
                return json.dumps({"error": f"Unknown graded problem {t!r}"})
            spec = GRADED_SPECS[t]
            total_est += spec["estimated_budget_usd"]
            plans.append(
                {
                    **spec,
                    "paid_execution_status": "DRY_RUN_AWAITING_OPERATOR_APPROVAL",
                    "runner_command": (
                        "python engine/bluequbit_graded_runner.py "
                        f"--problem {t} --dry-run"
                    ),
                }
            )

        ctx.set_state("graded_plans_generated", targets)
        return json.dumps(
            {
                "mode": "DRY_RUN",
                "budget_cap_usd": max_budget_usd,
                "total_estimated_usd": round(total_est, 2),
                "within_coupon_budget": total_est <= max_budget_usd,
                "plans": plans,
            },
            indent=2,
        )

    def get_bluequbit_live_probe(ctx: ToolContext) -> str:
        """Retrieve the live BlueQubit server probe receipt (competition ID status & S1 cloud parity).

        Args:
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        p = art_dir / "bluequbit_probe_report.json"
        if not p.exists():
            return json.dumps({"status": "NOT_RUN", "message": "No BlueQubit probe report found."})
        data = json.loads(p.read_text(encoding="utf-8"))
        ctx.set_state("bluequbit_probe_reviewed", True)
        compact = {
            "authenticated": data.get("authenticated"),
            "competition_id_probes": data.get("competition_id_probes"),
            "existing_jobs_count": len(data.get("existing_jobs", [])),
            "live_s1_cloud_parity": data.get("live_s1_cloud_parity"),
        }
        return json.dumps(compact, indent=2)

    def verify_evidence_ledger(ctx: ToolContext) -> str:
        """Cryptographically verify every SHA-256 chain link and Merkle root in the OSIRIS ledger.

        Args:
            ctx: Injected Google Antigravity ToolContext for session state.
        """
        ver = ledger.verify_chain()
        runtime_state["ledger_verified"] = ver.ok
        ctx.set_state("ledger_verified", ver.ok)
        ctx.set_state("ledger_head_sha256", ver.head_sha256)
        return json.dumps(
            {
                "ok": ver.ok,
                "block_count": ver.block_count,
                "head_sha256": ver.head_sha256,
                "merkle_root": ver.merkle_root,
                "errors": ver.errors,
                "denied_paid_attempts_recorded": runtime_state.get("denied_paid_attempts", 0),
                "session_state_snapshot": {
                    "inspected_problems": ctx.get_state("inspected_problems", []),
                    "verified_samples": ctx.get_state("verified_samples", []),
                    "calibrations_reviewed": ctx.get_state("calibrations_reviewed", []),
                    "graded_plans_generated": ctx.get_state("graded_plans_generated", []),
                },
            },
            indent=2,
        )

    return [
        inspect_otoc_circuit,
        get_exact_oracle_results,
        get_calibration_benchmark,
        plan_graded_bluequbit_campaign,
        get_bluequbit_live_probe,
        verify_evidence_ledger,
    ]
