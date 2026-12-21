#!/usr/bin/env python3
"""
osiris_adaptive_scheduler_v1.py
OSIRIS Coupler-Aware Adaptive Dynamical Decoupling Scheduler (v1.0 — Frozen Model)

Physical Control Law derived from Experiment E1 (Job dblutq9kbkrc73cofcg0):
  Given physical coupler e = (u, v), backend calibration properties (T1, T2, tau_CZ),
  and target evolution duration T:
  1. Compute single-qubit pure dephasing rates:
       Gamma_phi(q) = max(0, 1/T2(q) - 1/(2*T1(q)))   [in us^-1]
  2. Compute the dimensionless Single-Qubit Dephasing Saturation Ratio:
       eta_phi(e, T) = T_us * max(Gamma_phi(u), Gamma_phi(v))
  3. Decision Rule (Frozen Parameters: eta_low = 0.15, eta_high = 0.35, fast_cz_ns = 72.0):
       - Regime I (Low-Dephasing / Slow-Coupler Saturation: tau_CZ > 72 ns OR eta_phi < 0.15):
           Synchronous XY8 already saturates single- and two-qubit coherence.
           Predicted Regime: NEUTRAL_SYNC_OPTIMAL -> Select SYNC_XY8 (0 ns)
       - Regime II (Cross-Dephasing Refocusing Window: tau_CZ <= 72 ns AND 0.15 <= eta_phi <= 0.35):
           Inter-pulse window accumulates cross-qubit ZZ / correlated dephasing while single-qubit
           CPMG boundary symmetry remains below breakdown.
           Predicted Regime: STAGGER_SUPERIOR -> Select STAG_XY8_80 (80 ns bilateral stagger)
       - Regime III (Single-Qubit CPMG Boundary Breakdown: eta_phi > 0.35):
           Evolution duration exceeds 35% of the limiting qubit's pure dephasing time; shifting
           pulse boundaries away from symmetric CPMG midpoints degrades single-qubit refocusing.
           Predicted Regime: STAGGER_DEGRADED_SYNC_OPTIMAL -> Select SYNC_XY8 (0 ns)
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

EXP_DIR = Path("/mnt/c/Users/Ron/experiments/experiment_e")

# Frozen model hyperparameters (calibrated strictly on E1 training set: (14,15), (19,35), (33,32))
ETA_LOW = 0.15
ETA_HIGH = 0.35
FAST_CZ_MAX_NS = 72.0

def predict_schedule(edge_feat: dict, duration_ns: int) -> dict:
    t_us = duration_ns / 1000.0
    g_u = edge_feat["Gamma_phi_u_MHz"]
    g_v = edge_feat["Gamma_phi_v_MHz"]
    g_max = max(g_u, g_v)
    cz_len = edge_feat["cz_len_ns"]
    
    eta_phi = round(t_us * g_max, 4)
    
    if cz_len > FAST_CZ_MAX_NS or eta_phi < ETA_LOW:
        regime = "REGIME_I_NEUTRAL_SATURATED"
        recommended_protocol = "SYNC_XY8"
        recommended_offset_ns = 0
        predicted_sign_delta_F = "NEAR_ZERO (|Delta F_Bell| <= 0.005)"
    elif eta_phi <= ETA_HIGH:
        regime = "REGIME_II_STAGGER_BENEFICIAL"
        recommended_protocol = "STAG_XY8_80"
        recommended_offset_ns = 80
        predicted_sign_delta_F = "POSITIVE (Delta F_Bell > 0, STAG_XY8_80 > SYNC_XY8)"
    else:
        regime = "REGIME_III_CPMG_BOUNDARY_BREAKDOWN"
        recommended_protocol = "SYNC_XY8"
        recommended_offset_ns = 0
        predicted_sign_delta_F = "NEGATIVE (Delta F_Bell < 0, SYNC_XY8 > STAG_XY8)"
        
    return {
        "duration_ns": duration_ns,
        "eta_phi": eta_phi,
        "cz_len_ns": cz_len,
        "regime": regime,
        "recommended_protocol": recommended_protocol,
        "recommended_offset_ns": recommended_offset_ns,
        "predicted_sign_delta_F": predicted_sign_delta_F,
    }

def main():
    cal_data = json.loads((EXP_DIR / "marrakesh_edge_calibration_features.json").read_text())
    edge_features = cal_data["edge_features"]
    e1_data = json.loads((EXP_DIR / "analysis_exp_e1.json").read_text())
    
    train_edges = ["(14,15)", "(19,35)", "(33,32)"]
    heldout_edges = ["(15,19)", "(32,31)", "(34,33)", "(35,34)", "(45,46)"]
    
    print("=" * 105)
    print("OSIRIS ADAPTIVE SCHEDULER v1.0 — TRAINING FIT VERIFICATION (EXPERIMENT E1)")
    print("=" * 105)
    
    training_summary = {}
    for ek in train_edges:
        training_summary[ek] = {}
        for dur_ns in [4000, 8000]:
            pred = predict_schedule(edge_features[ek], dur_ns)
            obs_delta_80 = e1_data["edges"][ek][f"{dur_ns}ns"]["paired_deltas_vs_sync"]["STAG_XY8_80"]["Delta_F_Bell_mean"]
            pred["observed_E1_Delta_F_80ns"] = round(obs_delta_80, 4)
            training_summary[ek][f"{dur_ns}ns"] = pred
            print(f"  Train {ek:7s} @ {dur_ns:4d}ns | eta_phi={pred['eta_phi']:.3f} | {pred['regime']:34s} | "
                  f"Rec: {pred['recommended_protocol']:11s} | Obs E1 Delta_F(80ns) = {obs_delta_80:+.4f}")
                  
    print("\n" + "=" * 105)
    print("OSIRIS ADAPTIVE SCHEDULER v1.0 — FROZEN PROSPECTIVE PREDICTIONS ON UNSEEN HELD-OUT EDGES (E2)")
    print("=" * 105)
    
    prospective_predictions = {}
    for ek in heldout_edges:
        prospective_predictions[ek] = {
            "calibration_features": edge_features[ek],
            "predictions": {}
        }
        for dur_ns in [4000, 8000]:
            pred = predict_schedule(edge_features[ek], dur_ns)
            prospective_predictions[ek]["predictions"][f"{dur_ns}ns"] = pred
            print(f"  Held-Out {ek:7s} @ {dur_ns:4d}ns | eta_phi={pred['eta_phi']:.3f} | {pred['regime']:34s} | "
                  f"Rec: {pred['recommended_protocol']:11s} | Pred: {pred['predicted_sign_delta_F']}")
                  
    manifest = {
        "model_id": "OSIRIS_ADAPTIVE_SCHEDULER_V1.0",
        "frozen_timestamp_utc": "2026-11-05T03:00:00Z",
        "target_backend": "ibm_marrakesh",
        "hyperparameters": {
            "eta_low": ETA_LOW,
            "eta_high": ETA_HIGH,
            "fast_cz_max_ns": FAST_CZ_MAX_NS
        },
        "training_verification_e1": training_summary,
        "prospective_heldout_predictions_e2": prospective_predictions,
        "primary_evaluation_criteria": [
            "1. Directional Sign Accuracy: Does sign(Delta F_Bell) match Regime II (>0) vs Regime III (<0) on unseen edges?",
            "2. Policy Regret / Advantage: Does selecting the OSIRIS-recommended protocol per (edge, duration) outperform fixed universal SYNC_XY8 and fixed universal STAG_XY8_80 across the held-out edge-duration testbed?"
        ]
    }
    out_path = EXP_DIR / "preregistered_predictions_exp_e2.json"
    out_path.write_text(json.dumps(manifest, indent=2))
    sha = hashlib.sha256(out_path.read_bytes()).hexdigest()
    print(f"\nFrozen Pre-Registration Manifest written: {out_path.name} (SHA-256: {sha})")

if __name__ == "__main__":
    main()
