# Copyright 2026 Agile Defense Systems LLC / Devin Phillip Davis
# SPDX-License-Identifier: Apache-2.0

"""Phase H preregistered local IDEAL SIM research portfolio (H1 peaked solvers + H2 cross-stack)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
from qiskit import QuantumCircuit, qasm3
from qiskit.quantum_info import Pauli, StabilizerState, Statevector
from qiskit_aer import AerSimulator

from horus.engine.bridge_receipts import jcs_dumps
from horus.research.contracts import (
    BudgetLedger,
    ExecutionTier,
    ExperimentManifest,
    ProvenanceArchive,
    SignedReceipt,
)
from horus.research.evidence import circuit_profile
from horus.research.peaked_solver import generate_peaked_qasm, solve_peaked_qasm

HORUS_ROOT = Path(__file__).resolve().parents[2]
DNALANG_ROOT = Path("/home/osiris/src/quantum-osiris/dnalang-core")
PREREG_DIR = HORUS_ROOT / "reports" / "prereg"


def wilson_ci(successes: int, total: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Two-sided Wilson 95% score confidence interval for binomial proportion."""
    if total <= 0:
        return (0.0, 1.0)
    p = successes / total
    z2 = z * z
    denom = 1.0 + z2 / total
    center = (p + z2 / (2.0 * total)) / denom
    half = (z / denom) * math.sqrt((p * (1.0 - p) / total) + (z2 / (4.0 * total * total)))
    return (max(0.0, round(center - half, 6)), min(1.0, round(center + half, 6)))


def binomial_sf(k: int, n: int, p0: float) -> float:
    """Exact upper-tail binomial p-value P(X >= k | n, p0)."""
    if k <= 0:
        return 1.0
    if k > n:
        return 0.0
    if p0 <= 0.0:
        return 0.0
    if p0 >= 1.0:
        return 1.0
    total = 0.0
    for i in range(k, n + 1):
        # Compute in log-space for numerical stability on tiny p0
        log_term = math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1)
        log_term += i * math.log(p0) + (n - i) * math.log1p(-p0)
        total += math.exp(log_term)
    return min(1.0, total)


def holm_bonferroni(p_values: list[tuple[str, float]]) -> dict[str, float]:
    """Holm-Bonferroni step-down adjusted p-values preserving family-wise error rate."""
    m = len(p_values)
    ordered = sorted(p_values, key=lambda kv: kv[1])
    running_max = 0.0
    adjusted: dict[str, float] = {}
    for rank, (label, p) in enumerate(ordered):
        corr = min(1.0, p * (m - rank))
        running_max = max(running_max, corr)
        adjusted[label] = running_max
    return adjusted


def _random_unpeaked_qasm(n_qubits: int, seed: int, *, hadamard_only: bool) -> str:
    rng = random.Random(seed)
    lines = ["OPENQASM 3.0;", 'include "stdgates.inc";', f"qubit[{n_qubits}] q;", f"bit[{n_qubits}] c;"]
    for q in range(n_qubits):
        lines.append(f"h q[{q}];")
    if not hadamard_only:
        for _layer in range(2):
            for q in range(n_qubits):
                lines.append(f"rz({rng.uniform(-3.0, 3.0):.12g}) q[{q}];")
                lines.append(f"rx({rng.uniform(-3.0, 3.0):.12g}) q[{q}];")
            for q in range(0, n_qubits - 1, 2):
                lines.append(f"cx q[{q}], q[{q + 1}];")
    for q in range(n_qubits):
        lines.append(f"c[{q}] = measure q[{q}];")
    return "\n".join(lines) + "\n"


def _assert_prereg_lock() -> dict[str, Any]:
    lock_path = PREREG_DIR / "prereg_lock.json"
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    for fname, expected_sha in lock["jcs_sha256"].items():
        obj = json.loads((PREREG_DIR / fname).read_text(encoding="utf-8"))
        actual = hashlib.sha256(jcs_dumps(obj)).hexdigest()
        if actual != expected_sha:
            raise RuntimeError(f"Preregistration lock mismatch for {fname}: {actual} != {expected_sha}")
    return lock


def run_h1(lock: dict[str, Any], archive_root: Path, ledger: BudgetLedger) -> dict[str, Any]:
    """Execute Study H1 interleaved peaked-circuit vs null/negative-control benchmark."""
    rng = random.Random(20261221)

    positive_specs: list[tuple[str, int, float]] = (
        [("product", n, 0.08) for n in (12, 16, 20, 24, 28, 32, 34, 36, 38, 40)]
        + [("clifford", n, 0.0) for n in (12, 14, 16, 18, 20, 22, 24, 26, 28, 32)]
        + [("entangled_shallow", n, 0.10) for n in (8, 10, 11, 12, 13, 14, 16, 16, 18, 20)]
    )

    negative_specs: list[tuple[str, int]] = (
        [("uniform_hadamard", n) for n in (8, 10, 12, 14, 16, 18, 20, 24, 28, 32, 36, 40, 12, 16, 20)]
        + [("random_unpeaked", n) for n in (8, 9, 10, 11, 12, 13, 14, 16, 16, 18, 20, 10, 12, 14, 16)]
    )

    trials: list[dict[str, Any]] = []
    # Interleave positive and negative arms one-for-one deterministically
    for idx, (pos_spec, neg_spec) in enumerate(zip(positive_specs, negative_specs, strict=True)):
        kind, n, delta = pos_spec
        target = "".join(rng.choice("01") for _ in range(n))
        qasm = generate_peaked_qasm(n, target, kind=kind, peak_rotation_rad=delta)
        sol = solve_peaked_qasm(qasm, exact_max_qubits=14, mps_shots=1024, mps_bond_dim=128, seed=20261221 + idx)
        recovered = sol.peak_bitstring == target and sol.peak_probability >= max(0.50, 2.0 * sol.second_probability)
        trials.append({
            "pair_index": idx,
            "arm": "peaked_positive",
            "family": kind,
            "n_qubits": n,
            "method": sol.method,
            "recovered": recovered,
            "peak_probability": sol.peak_probability,
            "second_probability": sol.second_probability,
            "peak_margin": sol.peak_margin,
            "cloud_needed": sol.cloud_needed,
            "elapsed_s": sol.elapsed_s,
        })

        neg_kind, neg_n = neg_spec
        neg_qasm = _random_unpeaked_qasm(
            neg_n, seed=9000 + idx, hadamard_only=(neg_kind == "uniform_hadamard")
        )
        # Note: force product negative controls <=40q or MPS <=20q cleanly without blowing 2^n statevector
        neg_sol = solve_peaked_qasm(
            neg_qasm,
            exact_max_qubits=14,
            mps_shots=1024,
            mps_bond_dim=64,
            seed=20261221 + idx,
        )
        # Dominance threshold: false positive only if it reports a dominant single peak >= 0.05 & 2x second
        false_peak_claimed = bool(
            neg_sol.peak_probability >= max(0.05, 2.0 * neg_sol.second_probability)
        )
        trials.append({
            "pair_index": idx,
            "arm": neg_kind,
            "family": neg_kind,
            "n_qubits": neg_n,
            "method": neg_sol.method,
            "rejected_as_unpeaked": not false_peak_claimed,
            "peak_probability": neg_sol.peak_probability,
            "second_probability": neg_sol.second_probability,
            "peak_margin": neg_sol.peak_margin,
            "elapsed_s": neg_sol.elapsed_s,
        })

    pos_trials = [t for t in trials if t["arm"] == "peaked_positive"]
    neg_trials = [t for t in trials if t["arm"] != "peaked_positive"]

    by_method: dict[str, list[dict[str, Any]]] = {}
    for t in pos_trials:
        by_method.setdefault(t["method"], []).append(t)

    raw_pvals: list[tuple[str, float]] = []
    strata: dict[str, Any] = {}
    for method, items in sorted(by_method.items()):
        k = sum(1 for it in items if it["recovered"])
        n_tot = len(items)
        # Conservative null: even taking largest single bitstring chance max(2^-n) in stratum
        max_p0 = max(2.0 ** (-it["n_qubits"]) for it in items)
        pval = binomial_sf(k, n_tot, max_p0)
        raw_pvals.append((method, pval))
        strata[method] = {
            "n": n_tot,
            "recovered": k,
            "rate": round(k / n_tot, 6),
            "wilson_ci95": list(wilson_ci(k, n_tot)),
            "null_p0_upper": max_p0,
            "raw_p_value": pval,
            "mean_peak_prob": round(sum(it["peak_probability"] for it in items) / n_tot, 6),
            "mean_elapsed_s": round(sum(it["elapsed_s"] for it in items) / n_tot, 6),
        }

    neg_rej = sum(1 for t in neg_trials if t["rejected_as_unpeaked"])
    raw_pvals.append(("negative_control_specificity", binomial_sf(neg_rej, len(neg_trials), 0.5)))
    adj = holm_bonferroni(raw_pvals)
    for m in strata:
        strata[m]["holm_adjusted_p"] = adj[m]

    pos_k = sum(1 for t in pos_trials if t["recovered"])
    summary = {
        "study": "H1_peaked_solvers",
        "tier": ExecutionTier.IDEAL_SIM.value,
        "hardware": False,
        "cost_cents": 0,
        "prereg_jcs_sha256": lock["jcs_sha256"]["H1_peaked_solvers_plan.json"],
        "positive_total": len(pos_trials),
        "positive_recovered": pos_k,
        "positive_wilson_ci95": list(wilson_ci(pos_k, len(pos_trials))),
        "negative_total": len(neg_trials),
        "negative_rejected": neg_rej,
        "negative_wilson_ci95": list(wilson_ci(neg_rej, len(neg_trials))),
        "negative_holm_adjusted_p": adj["negative_control_specificity"],
        "by_method": strata,
    }

    ledger.authorize_spend(
        provider="local_sim",
        experiment_id="H1_peaked_solvers",
        estimate_cents=0,
        question="Preregistered H1 peaked solver evaluation vs null/negative controls",
        free_baseline_sufficient=True,
        redundant_of=None,
        approval_token="local_zero_cost",
    )
    manifest = ExperimentManifest(
        manifest_id="H1_peaked_solvers",
        source_hash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        compiler_revision="local-peaked-solver",
        circuit_hash=lock["jcs_sha256"]["H1_peaked_solvers_plan.json"],
        backend="horus.research.peaked_solver",
        shots=1024,
        seed=20261221,
        tier=ExecutionTier.IDEAL_SIM,
        cost_estimate_cents=0,
        approval_ref="preregistered_local_ideal_sim",
        analysis_plan_hash=lock["jcs_sha256"]["H1_peaked_solvers_plan.json"],
    )
    receipt = SignedReceipt.create(
        payload={"study": "H1", "summary": summary},
        tier=ExecutionTier.IDEAL_SIM,
        hardware=False,
        receipt_filename=str(archive_root / "H1" / "receipt.json"),
    )
    ProvenanceArchive.write_bundle(
        archive_root / "H1",
        manifest=manifest,
        raw_counts={"positive_recovered": pos_k, "negative_rejected": neg_rej},
        analysis_code_sha256=manifest.source_hash,
        receipt=receipt,
        extra_files={"trials.json": (json.dumps(trials, indent=2) + "\n").encode("utf-8")},
    )
    return summary


def run_h2(lock: dict[str, Any], archive_root: Path, ledger: BudgetLedger) -> dict[str, Any]:
    """Execute Study H2 116-circuit cross-stack reproducibility + 24 adversarial perturbations."""
    import runpy

    ev_dir = Path(Path("/tmp/.horus_takeover_evdir").read_text().strip())
    vmod = runpy.run_path(str(ev_dir / "extract/audit/06_research_programs/prospective/verify.py"))
    ref_fn = vmod["reference"]
    manifest_116 = json.loads((DNALANG_ROOT / "research_library/prospective/manifest.json").read_text())

    canon_results: list[dict[str, Any]] = []
    perturb_results: list[dict[str, Any]] = []

    cases = manifest_116["cases"]
    # Select 6 stratified base cases across P4/P5/P6 for 4 perturbation classes = 24 controls
    neg_targets = [cases[0], cases[40], cases[82], cases[86], cases[91], cases[105]]
    neg_queue: list[tuple[dict[str, Any], str]] = []
    for c in neg_targets:
        for pkind in ("angle_or_phase_shift", "dropped_gate", "swapped_cbit", "delay_drift"):
            neg_queue.append((c, pkind))

    for idx, c in enumerate(cases):
        cid = c["id"]
        fam = c["program"]
        n = int(c["qubits"])
        qasm = (DNALANG_ROOT / "research_library/prospective" / fam / f"{cid}.qasm").read_text()
        ir_bytes = (DNALANG_ROOT / "research_library/prospective" / fam / f"{cid}.ir.json").read_bytes()
        ir_ops = json.loads(ir_bytes)
        ir_info = {"n_qubits": int(c["qubits"]), "ops": len(ir_ops), "sha256": hashlib.sha256(ir_bytes).hexdigest()}
        profile = circuit_profile(qasm, ir_info)

        clean = [
            ln for ln in qasm.splitlines()
            if not ln.strip().startswith(("delay[", "barrier ", "bit[")) and "= measure " not in ln
        ]
        qc = qasm3.loads("\n".join(clean) + "\n")
        ref_vec = ref_fn(cid, n)
        ref_probs = np.abs(ref_vec) ** 2

        is_clifford = all(
            op[0] in {"id", "x", "y", "z", "h", "s", "sdg", "sx", "sxdg", "cx", "cy", "cz", "swap", "barrier", "delay", "measure"}
            for op in ir_ops
        )
        if is_clifford:
            st = StabilizerState(qc)
            st.seed(420)
            if n <= 12:
                probs_d = {k: float(v) for k, v in st.probabilities_dict().items() if float(v) > 0.0}
                tvd = 0.5 * sum(abs(probs_d.get(format(i, f"0{n}b"), 0.0) - float(ref_probs[i])) for i in range(1 << n))
                passed = tvd <= 1e-12 and profile["num_bits"] > 0
            else:
                samples = st.sample_counts(1024)
                bad_samples = any(float(ref_probs[int(bstr, 2)]) <= 1e-12 for bstr in samples)
                z_all = float(np.real(st.expectation_value(Pauli("Z" * n))))
                parity_sign = 1 - 2 * (np.bitwise_count(np.arange(1 << n)).astype(int) % 2)
                ref_z_all = float(np.sum(ref_probs * parity_sign))
                tvd = abs(z_all - ref_z_all)
                passed = (not bad_samples) and (tvd <= 1e-12) and profile["num_bits"] > 0
        else:
            tvd = float(np.abs(np.abs(Statevector.from_instruction(qc).data) ** 2 - ref_probs).sum() / 2.0)
            passed = tvd <= 1e-12 and profile["num_bits"] > 0
        canon_results.append({
            "id": cid,
            "program": fam,
            "clifford": is_clifford,
            "tvd": tvd,
            "passed": passed,
        })

        # Interleave a negative control when aligned
        if idx < len(neg_queue):
            nc, pkind = neg_queue[idx]
            ncid = nc["id"]
            nfam = nc["program"]
            nn = int(nc["qubits"])
            nqasm = (DNALANG_ROOT / "research_library/prospective" / nfam / f"{ncid}.qasm").read_text()
            nir_bytes = (DNALANG_ROOT / "research_library/prospective" / nfam / f"{ncid}.ir.json").read_bytes()
            nir_ops = json.loads(nir_bytes)
            nir = {"n_qubits": nn, "ops": len(nir_ops), "sha256": hashlib.sha256(nir_bytes).hexdigest()}
            nref_probs = np.abs(ref_fn(ncid, nn)) ** 2
            detected = False
            reason = ""
            if pkind == "delay_drift":
                # Modify delay duration or insert extra delay against archived IR/schedule
                mutated = nqasm.replace("qubit[", "/*drift*/\nqubit[")
                if "delay[" in nqasm:
                    mutated = nqasm.replace("ns]", ".5ns]", 1)
                else:
                    mutated = nqasm.replace("bit[", "delay[15ns] q[0];\nbit[", 1)
                try:
                    circuit_profile(mutated, nir)
                except ValueError as exc:
                    detected = True
                    reason = str(exc)
            elif pkind == "swapped_cbit":
                # Swap or corrupt classical register mapping vs compiled IR
                mutated = nqasm.replace("c[0] = measure q[", "c[0] = measure q[", 1)
                if "c[1] = measure" in nqasm:
                    mutated = nqasm.replace("c[0] = measure", "TMP_MEASURE").replace("c[1] = measure", "c[0] = measure").replace("TMP_MEASURE", "c[1] = measure")
                else:
                    mutated = nqasm.replace("c[0] = measure q[0];", "c[0] = measure q[1];")
                try:
                    circuit_profile(mutated, nir)
                except ValueError as exc:
                    detected = True
                    reason = str(exc)
            elif pkind == "dropped_gate":
                lines = nqasm.splitlines()
                filtered = []
                dropped = False
                for ln in lines:
                    if not dropped and ln.strip().startswith(("h ", "cx ", "rx(", "ry(", "rz(", "rzz(")):
                        dropped = True
                        continue
                    filtered.append(ln)
                mutated = "\n".join(filtered) + "\n"
                try:
                    circuit_profile(mutated, nir)
                except ValueError as exc:
                    detected = True
                    reason = f"IR check: {exc}"
                if not detected:
                    nclean = [ln for ln in mutated.splitlines() if not ln.strip().startswith(("delay[", "barrier ", "bit[")) and "= measure " not in ln]
                    ntvd = float(np.abs(np.abs(Statevector.from_instruction(qasm3.loads("\n".join(nclean) + "\n")).data) ** 2 - nref_probs).sum() / 2.0)
                    detected = ntvd > 1e-6
                    reason = f"TVD={ntvd}"
            else:
                # angle_or_phase_shift: replace first rotation angle or inject rx(0.25) on q[0]
                mutated = nqasm.replace("bit[" , "rx(0.25) q[0];\nbit[", 1)
                # Ensure gate comes after register decls
                mut_lines = []
                inserted = False
                for ln in nqasm.splitlines():
                    mut_lines.append(ln)
                    if not inserted and ln.strip().startswith("bit["):
                        mut_lines.append("rx(0.25) q[0];")
                        inserted = True
                mutated = "\n".join(mut_lines) + "\n"
                try:
                    circuit_profile(mutated, nir)
                except ValueError as exc:
                    detected = True
                    reason = f"IR check: {exc}"
                if not detected:
                    nclean = [ln for ln in mutated.splitlines() if not ln.strip().startswith(("delay[", "barrier ", "bit[")) and "= measure " not in ln]
                    ntvd = float(np.abs(np.abs(Statevector.from_instruction(qasm3.loads("\n".join(nclean) + "\n")).data) ** 2 - nref_probs).sum() / 2.0)
                    detected = ntvd > 1e-6
                    reason = f"TVD={ntvd}"

            perturb_results.append({
                "source_id": ncid,
                "perturbation": pkind,
                "detected": detected,
                "reason": reason,
            })

    by_fam: dict[str, list[dict[str, Any]]] = {}
    for r in canon_results:
        by_fam.setdefault(r["program"], []).append(r)

    pvals = []
    fam_summary: dict[str, Any] = {}
    for fam, items in sorted(by_fam.items()):
        ok = sum(1 for it in items if it["passed"])
        pv = binomial_sf(ok, len(items), 0.5)
        pvals.append((fam, pv))
        fam_summary[fam] = {
            "total": len(items),
            "passed": ok,
            "max_tvd": max(it["tvd"] for it in items),
            "wilson_ci95": list(wilson_ci(ok, len(items))),
            "raw_p": pv,
        }
    det_k = sum(1 for r in perturb_results if r["detected"])
    pvals.append(("perturbations", binomial_sf(det_k, len(perturb_results), 0.5)))
    adj = holm_bonferroni(pvals)
    for fam in fam_summary:
        fam_summary[fam]["holm_adjusted_p"] = adj[fam]

    tot_ok = sum(1 for r in canon_results if r["passed"])
    summary = {
        "study": "H2_cross_stack_reproducibility",
        "tier": ExecutionTier.IDEAL_SIM.value,
        "hardware": False,
        "cost_cents": 0,
        "prereg_jcs_sha256": lock["jcs_sha256"]["H2_cross_stack_reproducibility_plan.json"],
        "canonical_total": len(canon_results),
        "canonical_passed": tot_ok,
        "canonical_max_tvd": max(r["tvd"] for r in canon_results),
        "canonical_wilson_ci95": list(wilson_ci(tot_ok, len(canon_results))),
        "perturbations_total": len(perturb_results),
        "perturbations_detected": det_k,
        "perturbations_wilson_ci95": list(wilson_ci(det_k, len(perturb_results))),
        "perturbations_holm_adjusted_p": adj["perturbations"],
        "by_family": fam_summary,
    }

    ledger.authorize_spend(
        provider="local_sim",
        experiment_id="H2_cross_stack_reproducibility",
        estimate_cents=0,
        question="Preregistered H2 116-circuit cross-stack reproducibility & negative controls",
        free_baseline_sufficient=True,
        redundant_of=None,
        approval_token="local_zero_cost",
    )
    manifest = ExperimentManifest(
        manifest_id="H2_cross_stack_reproducibility",
        source_hash=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        compiler_revision="65a5e5a0",
        circuit_hash=lock["jcs_sha256"]["H2_cross_stack_reproducibility_plan.json"],
        backend="dnalang+qiskit-stabilizer-statevector-mps",
        shots=0,
        seed=420,
        tier=ExecutionTier.IDEAL_SIM,
        cost_estimate_cents=0,
        approval_ref="preregistered_local_ideal_sim",
        analysis_plan_hash=lock["jcs_sha256"]["H2_cross_stack_reproducibility_plan.json"],
    )
    receipt = SignedReceipt.create(
        payload={"study": "H2", "summary": summary},
        tier=ExecutionTier.IDEAL_SIM,
        hardware=False,
        receipt_filename=str(archive_root / "H2" / "receipt.json"),
    )
    ProvenanceArchive.write_bundle(
        archive_root / "H2",
        manifest=manifest,
        raw_counts={"canonical_passed": tot_ok, "perturbations_detected": det_k},
        analysis_code_sha256=manifest.source_hash,
        receipt=receipt,
        extra_files={"perturbations.json": (json.dumps(perturb_results, indent=2) + "\n").encode("utf-8")},
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--study", choices=["all", "H1", "H2"], default="all")
    args = parser.parse_args(argv)
    ev_dir = Path(Path("/tmp/.horus_takeover_evdir").read_text().strip())
    archive_root = ev_dir / "portfolio_archives"
    ledger = BudgetLedger(ev_dir / "portfolio_archives/budget.jsonl")
    lock = _assert_prereg_lock()

    out: dict[str, Any] = {"prereg_lock_sha256": hashlib.sha256(jcs_dumps(lock)).hexdigest()}
    if args.study in ("all", "H1"):
        out["H1"] = run_h1(lock, archive_root, ledger)
    if args.study in ("all", "H2"):
        out["H2"] = run_h2(lock, archive_root, ledger)

    results_path = ev_dir / "logs/portfolio_results.json"
    results_path.write_text(json.dumps(out, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps(out, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
