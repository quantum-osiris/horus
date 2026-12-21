#!/usr/bin/env python3
"""
test_experiment_e0_certification.py
Pre-Flight Algebraic Statevector & Schedule Audit for Experiment E0 (Bell-State Certification)
Verifies that |00>, |++>, and |Phi+> state preparation subcircuits produce exact ideal Pauli
expectations prior to any QPU compilation.
"""
from __future__ import annotations

from qiskit import QuantumCircuit
from qiskit.quantum_info import Statevector, Pauli

EXPECTED_SIGNATURES = {
    "PRODUCT_00": {"XX": 0.0, "YY": 0.0, "ZZ": +1.0, "bell_fidelity": 0.50},
    "PRODUCT_PLUS_PLUS": {"XX": +1.0, "YY": 0.0, "ZZ": 0.0, "bell_fidelity": 0.50},
    "BELL_PHI_PLUS": {"XX": +1.0, "YY": -1.0, "ZZ": +1.0, "bell_fidelity": 1.00},
}

def build_state_prep_2q(state_kind: str) -> QuantumCircuit:
    qc = QuantumCircuit(2, name=f"prep_{state_kind}")
    if state_kind == "PRODUCT_00":
        pass
    elif state_kind == "PRODUCT_PLUS_PLUS":
        qc.h(0)
        qc.h(1)
    elif state_kind == "BELL_PHI_PLUS":
        # True Bell state |Phi+> = (|00> + |11>)/sqrt(2)
        # Using explicit native CZ decomposition: H(0), H(1) -> CZ(0,1) -> H(1)
        qc.h(0)
        qc.h(1)
        qc.cz(0, 1)
        qc.h(1)
    else:
        raise ValueError(f"Unknown state_kind: {state_kind}")
    return qc

def verify_measurement_circuit_2q(state_kind: str, basis: str) -> float:
    """Simulates the exact state preparation + measurement basis rotation on 2 qubits
    and computes the Z-basis parity expectation <Z0 Z1>, which must match <P0 P1>."""
    qc = build_state_prep_2q(state_kind)
    if basis == "XX":
        qc.h(0)
        qc.h(1)
    elif basis == "YY":
        qc.sdg(0)
        qc.h(0)
        qc.sdg(1)
        qc.h(1)
    elif basis == "ZZ":
        pass
    else:
        raise ValueError(f"Unknown basis: {basis}")
        
    sv = Statevector.from_instruction(qc)
    # In computational basis measurement, parity b0 == b1 corresponds to operator ZZ
    return float(sv.expectation_value(Pauli("ZZ")).real)

def main():
    print("=" * 80)
    print("EXPERIMENT E0 PRE-FLIGHT STATEVECTOR & TOMOGRAPHY CERTIFICATION GATE")
    print("=" * 80)
    
    all_passed = True
    for state_kind, expected in EXPECTED_SIGNATURES.items():
        qc_prep = build_state_prep_2q(state_kind)
        sv = Statevector.from_instruction(qc_prep)
        
        xx = verify_measurement_circuit_2q(state_kind, "XX")
        yy = verify_measurement_circuit_2q(state_kind, "YY")
        zz = verify_measurement_circuit_2q(state_kind, "ZZ")
        fid = (1.0 + xx - yy + zz) / 4.0
        
        match_xx = abs(xx - expected["XX"]) < 1e-9
        match_yy = abs(yy - expected["YY"]) < 1e-9
        match_zz = abs(zz - expected["ZZ"]) < 1e-9
        match_fid = abs(fid - expected["bell_fidelity"]) < 1e-9
        passed = match_xx and match_yy and match_zz and match_fid
        if not passed:
            all_passed = False
            
        print(f"State: {state_kind:18s} | Amplitudes: {sv.data.round(4)}")
        print(f"  Measured Rotated Parity -> <XX>: {xx:+.4f} (Exp: {expected['XX']:+.4f}) | "
              f"<YY>: {yy:+.4f} (Exp: {expected['YY']:+.4f}) | "
              f"<ZZ>: {zz:+.4f} (Exp: {expected['ZZ']:+.4f}) | "
              f"F_Bell: {fid:.4f} -> {'PASS' if passed else 'FAIL'}")
              
    assert all_passed, "Pre-flight statevector certification gate FAILED!"
    print("\nALL STATE PREPARATION AND MEASUREMENT ROTATION GATES VERIFIED EXACTLY!")

if __name__ == "__main__":
    main()
