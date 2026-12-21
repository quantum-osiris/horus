#!/usr/bin/env python3
"""
test_experiment_e1_schedule.py
Pre-flight verification of Experiment E1 (Bell-State Fidelity Stagger Comparison):
  - Uses antisymmetric bilateral staggering (u shifted by -offset_dt//2, v shifted by +offset_dt//2)
    so that lead_u, trail_u, lead_v, trail_v are strictly positive (>0) for all offsets (0, 80, 160, 240 ns)
    at both 4 us (1000 dt) and 8 us (2000 dt), eliminating any boundary clamping or duration mismatch.
  - Verifies that with zero delay (ideal unitary), all XY8 sequences preserve |Phi+> with F_Bell = 1.0000.
"""
from __future__ import annotations

from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector, Pauli

DT_NS = 4.0
PULSE_DT = 9  # 36 ns native single-qubit gate duration on ibm_marrakesh
XY8_PULSES = ["x", "y", "x", "y", "y", "x", "y", "x"]

def compute_dd_delays(total_dt: int, offset_dt: int) -> tuple[int, int, int, int, int]:
    """
    Computes (lead_u, inter_dt, trail_u, lead_v, trail_v) using bilateral symmetric staggering:
      lead_u = base_lead - (offset_dt // 2)
      trail_u = base_trail + (offset_dt // 2)
      lead_v = base_lead + (offset_dt - offset_dt // 2)
      trail_v = base_trail - (offset_dt - offset_dt // 2)
    Strictly guarantees:
      1. lead_u + 8 * PULSE_DT + 7 * inter_dt + trail_u == total_dt
      2. lead_v + 8 * PULSE_DT + 7 * inter_dt + trail_v == total_dt
      3. lead_v - lead_u == offset_dt (exact center-to-center stagger on every pulse)
      4. All delays strictly positive (no boundary truncation).
    """
    free_dt = total_dt - 8 * PULSE_DT
    inter_dt = free_dt // 8
    rem = free_dt - 7 * inter_dt
    base_lead = rem // 2
    base_trail = rem - base_lead
    
    shift_u = offset_dt // 2
    shift_v = offset_dt - shift_u
    
    lead_u = base_lead - shift_u
    trail_u = base_trail + shift_u
    lead_v = base_lead + shift_v
    trail_v = base_trail - shift_v
    
    assert lead_u > 0 and trail_u > 0, f"Invalid u delays: lead_u={lead_u}, trail_u={trail_u}"
    assert lead_v > 0 and trail_v > 0, f"Invalid v delays: lead_v={lead_v}, trail_v={trail_v}"
    assert lead_u + 8 * PULSE_DT + 7 * inter_dt + trail_u == total_dt
    assert lead_v + 8 * PULSE_DT + 7 * inter_dt + trail_v == total_dt
    assert lead_v - lead_u == offset_dt
    return lead_u, inter_dt, trail_u, lead_v, trail_v

def main():
    print("=" * 90)
    print("EXPERIMENT E1 PRE-FLIGHT TIMING & UNITARY FIDELITY AUDIT (BILATERAL STAGGER)")
    print("=" * 90)
    
    for dur_ns in [4000, 8000]:
        total_dt = int(dur_ns // DT_NS)
        print(f"\nEvolution Window: {dur_ns} ns ({total_dt} dt)")
        for proto, off_ns in [("SYNC_XY8", 0), ("STAG_XY8_80", 80), ("STAG_XY8_160", 160), ("STAG_XY8_240", 240)]:
            off_dt = int(off_ns // DT_NS)
            lead_u, inter_dt, trail_u, lead_v, trail_v = compute_dd_delays(total_dt, off_dt)
            tot_u = lead_u + 8 * PULSE_DT + 7 * inter_dt + trail_u
            tot_v = lead_v + 8 * PULSE_DT + 7 * inter_dt + trail_v
            stagger_actual_ns = (lead_v - lead_u) * DT_NS
            print(f"  {proto:14s} | u_tot={tot_u} dt ({tot_u*DT_NS:.0f} ns), v_tot={tot_v} dt ({tot_v*DT_NS:.0f} ns) | "
                  f"u=(lead {lead_u}, inter {inter_dt}, trail {trail_u}) | "
                  f"v=(lead {lead_v}, inter {inter_dt}, trail {trail_v}) | Stagger={stagger_actual_ns:.1f} ns")
                  
    # Verify ideal unitary preservation of |Phi+> under XY8 + basis rotations
    print("\nVerifying ideal unitary preservation of |Phi+> under XY8 (8 X/Y pulses per qubit)...")
    for basis, exp_val in [("XX", +1.0), ("YY", -1.0), ("ZZ", +1.0)]:
        qc = QuantumCircuit(2)
        qc.h(0)
        qc.h(1)
        qc.cz(0, 1)
        qc.h(1)
        for op in XY8_PULSES:
            getattr(qc, op)(0)
            getattr(qc, op)(1)
        if basis == "XX":
            qc.h(0)
            qc.h(1)
        elif basis == "YY":
            qc.sdg(0)
            qc.h(0)
            qc.sdg(1)
            qc.h(1)
        sv = Statevector.from_instruction(qc)
        val = float(sv.expectation_value(Pauli("ZZ")).real)
        assert abs(val - exp_val) < 1e-9, f"Unitary check failed for {basis}: got {val}"
        print(f"  [PASS] Ideal XY8 on |Phi+> in basis {basis}: <{basis}> = {val:+.4f} (Expected: {exp_val:+.4f})")
        
    print("\nALL EXPERIMENT E1 TIMING AND UNITARY AUDITS PASSED!")

if __name__ == "__main__":
    main()
