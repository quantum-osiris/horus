#!/usr/bin/env python3
"""
execute_experiment_e2_heldout.py
OSIRIS Frontier Quantum-Control Program — Experiment E2: Prospective Held-Out Scheduler Validation
Target: IBM Marrakesh (Heron r2, 156 qubits)

Prospective Held-Out Specification:
  - Frozen Pre-Registration Hash: ddcbeda3a1d6d752c68cd5e9f6fd21bf4eeab9782660df834e4ffe268e0e206e
  - Unseen Held-Out Edges (4): (15,19), (32,31), (34,33), (35,34) [0 overlap with E0/E1]
  - Evolution Durations (2): 4 us (1000 dt) and 8 us (2000 dt) [8 held-out (edge, duration) test cells]
  - Protocols (3): IDLE, SYNC_XY8 (0 ns), STAG_XY8_80 (80 ns bilateral stagger)
  - Measurement Bases (3): XX, YY, ZZ (evaluating certified Bell-state fidelity F_Bell)
  - Randomized Acquisition Blocks: 4 blocks (72 circuits/block = 288 total ISA circuits)
  - Shots: 1,024 per circuit (294,912 total physical shots)

Pre-Registered Hypotheses (from preregistered_predictions_exp_e2.json):
  - H1 (Regime II Stagger Advantage): On the 3 pre-registered Regime-II cells
      {(15,19)@8000ns, (32,31)@8000ns, (34,33)@4000ns} where 0.15 <= eta_phi <= 0.35,
      mean paired Delta F_Bell = F_STAG_80 - F_SYNC > 0.
  - H2 (Regime III CPMG Boundary Breakdown): On the pre-registered Regime-III cell
      {(34,33)@8000ns} where eta_phi = 0.520 > 0.35,
      mean paired Delta F_Bell = F_STAG_80 - F_SYNC < 0 (SYNC_XY8 outperforms STAG_XY8_80).
  - H3 (Compiler Policy Advantage): Across all 8 held-out (edge, duration) cells, the
      OSIRIS Adaptive Scheduler v1.0 achieves higher mean Bell-state fidelity than both
      fixed universal SYNC_XY8 and fixed universal STAG_XY8_80.

Operator: Devin Phillip Davis / Enki
Invariants: SYS-021 (Zero Self-Supplied Authorization, Payload-Bound Grants)
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from scipy import stats
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from qiskit import QuantumCircuit, QuantumRegister, ClassicalRegister, transpile
from qiskit.qpy import dump as qpy_dump
from qiskit.quantum_info import Statevector, Pauli
from qiskit_ibm_runtime import QiskitRuntimeService, SamplerV2

EXP_DIR = Path("/mnt/c/Users/Ron/experiments/experiment_e")
EXP_DIR.mkdir(parents=True, exist_ok=True)

LEDGER_JSONL = EXP_DIR / "ledger.jsonl"
EVIDENCE_DB = Path("/mnt/c/Users/Ron/evidence_ledger.db")
PREREG_FILE = EXP_DIR / "preregistered_predictions_exp_e2.json"
EXPECTED_PREREG_SHA256 = "ddcbeda3a1d6d752c68cd5e9f6fd21bf4eeab9782660df834e4ffe268e0e206e"

KEY_FILE = Path("/mnt/c/Users/Ron/Downloads/dnalang.json")
with open(KEY_FILE) as f:
    key_info = json.load(f)
TOKEN = key_info["apikey"]

OPERATOR_ID = "Devin Phillip Davis / Enki"
OP_SCHEMA = "OSIRIS_QPU_EXP_E2_PROSPECTIVE_HELDOUT_V1"
TARGET_BACKEND = "ibm_marrakesh"

HELDOUT_EDGES = [(15, 19), (32, 31), (34, 33), (35, 34)]
DURATIONS_NS = [4000, 8000]
PROTOCOLS = [
    ("IDLE", 0),
    ("SYNC_XY8", 0),
    ("STAG_XY8_80", 80),
]
BASES = ["XX", "YY", "ZZ"]
DT_NS = 4.0
PULSE_DT = 9
SHOTS = 1024
BLOCKS = 4
XY8_PULSES = ["x", "y", "x", "y", "y", "x", "y", "x"]

def append_jsonl(entry_kind: str, data: dict):
    prev_hash = "0" * 64
    if LEDGER_JSONL.exists() and LEDGER_JSONL.stat().st_size > 0:
        lines = [l.strip() for l in LEDGER_JSONL.read_text().splitlines() if l.strip()]
        if lines:
            last = json.loads(lines[-1])
            prev_hash = last.get("hash", "0" * 64)
            
    record = {
        "kind": entry_kind,
        "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "prev": prev_hash,
        **data
    }
    raw = json.dumps(record, sort_keys=True, separators=(",", ":")).encode("utf-8")
    record["hash"] = hashlib.sha256(raw).hexdigest()
    with open(LEDGER_JSONL, "a") as f:
        f.write(json.dumps(record, separators=(",", ":")) + "\n")
    return record

def compute_dd_delays(total_dt: int, offset_dt: int) -> tuple[int, int, int, int, int]:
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
    
    assert lead_u > 0 and trail_u > 0 and lead_v > 0 and trail_v > 0
    assert lead_u + 8 * PULSE_DT + 7 * inter_dt + trail_u == total_dt
    assert lead_v + 8 * PULSE_DT + 7 * inter_dt + trail_v == total_dt
    assert lead_v - lead_u == offset_dt
    return lead_u, inter_dt, trail_u, lead_v, trail_v

def verify_preregistration_and_unitary_gate() -> dict:
    print("Verifying Frozen Pre-Registration Lock & Statevector Gate...")
    if not PREREG_FILE.exists():
        raise RuntimeError(f"Missing pre-registration file: {PREREG_FILE}")
    actual_sha = hashlib.sha256(PREREG_FILE.read_bytes()).hexdigest()
    if actual_sha != EXPECTED_PREREG_SHA256:
        raise RuntimeError(f"Pre-registration hash mismatch! Expected {EXPECTED_PREREG_SHA256}, got {actual_sha}")
    print(f"  [PASS] Pre-registration manifest locked: {actual_sha}")
    
    for mode in ["IDLE", "XY8"]:
        res = {}
        for basis in BASES:
            qc = QuantumCircuit(2)
            qc.h(0)
            qc.h(1)
            qc.cz(0, 1)
            qc.h(1)
            if mode == "XY8":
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
            res[basis] = float(sv.expectation_value(Pauli("ZZ")).real)
        fid = (1.0 + res["XX"] - res["YY"] + res["ZZ"]) / 4.0
        assert abs(fid - 1.0) < 1e-9
    print("  [PASS] Certified |Phi+> preparation and XY8 unitary preservation verified.")
    return json.loads(PREREG_FILE.read_text())

def build_e2_circuit(edge: tuple[int, int], dur_ns: int, proto: str, off_ns: int, basis: str, blk: int) -> QuantumCircuit:
    u, v = edge
    total_dt = int(dur_ns // DT_NS)
    off_dt = int(off_ns // DT_NS)
    
    qr = QuantumRegister(156, "q")
    cr = ClassicalRegister(2, "c")
    qc = QuantumCircuit(qr, cr, name=f"expE2_b{blk}_{proto}_{dur_ns}ns_{basis}_q{u}_q{v}")
    
    qc.h(qr[u])
    qc.h(qr[v])
    qc.cz(qr[u], qr[v])
    qc.h(qr[v])
    qc.barrier([qr[u], qr[v]])
    
    if proto == "IDLE":
        qc.delay(total_dt, qr[u], unit="dt")
        qc.delay(total_dt, qr[v], unit="dt")
    else:
        lu, inter, tu, lv, tv = compute_dd_delays(total_dt, off_dt)
        qc.delay(lu, qr[u], unit="dt")
        for idx, op in enumerate(XY8_PULSES):
            getattr(qc, op)(qr[u])
            qc.delay(inter if idx < 7 else tu, qr[u], unit="dt")
        qc.delay(lv, qr[v], unit="dt")
        for idx, op in enumerate(XY8_PULSES):
            getattr(qc, op)(qr[v])
            qc.delay(inter if idx < 7 else tv, qr[v], unit="dt")
            
    qc.barrier([qr[u], qr[v]])
    if basis == "XX":
        qc.h(qr[u])
        qc.h(qr[v])
    elif basis == "YY":
        qc.sdg(qr[u])
        qc.h(qr[u])
        qc.sdg(qr[v])
        qc.h(qr[v])
    qc.measure(qr[u], cr[0])
    qc.measure(qr[v], cr[1])
    return qc

def calc_exp_and_var(cnts: dict[str, int]) -> tuple[float, float]:
    n = sum(cnts.values())
    if n == 0:
        return 0.0, 0.0
    p = sum((1 if bs.replace(" ", "")[-1] == bs.replace(" ", "")[-2] else -1) * c for bs, c in cnts.items())
    exp_val = p / n
    return float(exp_val), float(max(0.0, (1.0 - exp_val ** 2) / n))

def main():
    print("=" * 90)
    print("OSIRIS EXPERIMENT E2: PROSPECTIVE HELD-OUT SCHEDULER VALIDATION — GOVERNED EXECUTION")
    print("=" * 90)
    
    prereg = verify_preregistration_and_unitary_gate()
    
    self_path = Path(__file__).resolve()
    payload_sha256 = hashlib.sha256(self_path.read_bytes()).hexdigest()
    schema_sha256 = hashlib.sha256(OP_SCHEMA.encode("utf-8")).hexdigest()
    print(f"Operational Payload SHA-256: {payload_sha256}")
    
    priv_key_path = Path("/home/enki/.osiris/keystore/node_beta_operator.key")
    if not priv_key_path.exists():
        sys.exit(1)
    priv = Ed25519PrivateKey.from_private_bytes(priv_key_path.read_bytes())
    pub_hex = priv.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    
    now = time.time()
    nonce = f"ads-sys021-expE2-{uuid.uuid4().hex}"
    grant_data = {
        "expires_at": now + 86400,
        "nonce": nonce,
        "operation_schema_sha256": schema_sha256,
        "operator_id": OPERATOR_ID,
        "payload_sha256": payload_sha256,
        "prereg_sha256": EXPECTED_PREREG_SHA256,
        "public_key": pub_hex,
        "timestamp": now,
    }
    grant_data["signature"] = priv.sign(json.dumps(grant_data, sort_keys=True, separators=(",", ":")).encode()).hex()
    (EXP_DIR / "sys021_grant_e2.json").write_text(json.dumps(grant_data, indent=2))
    
    conn = sqlite3.connect(EVIDENCE_DB)
    with conn:
        latest = conn.execute("SELECT block_hash, sequence_index FROM ledger_blocks ORDER BY sequence_index DESC LIMIT 1").fetchone()
        prev_hash = latest[0] if latest else "0" * 64
        seq = (latest[1] + 1) if latest else 1
        block_content = {
            "sequence_index": seq,
            "prev_block_hash": prev_hash,
            "timestamp": now,
            "event_type": "SYS021_EXP_E2_HELDOUT_GRANT",
            "operator_id": OPERATOR_ID,
            "payload_sha256": payload_sha256,
            "operation_schema_sha256": schema_sha256,
            "nonce": nonce,
        }
        b_hash = hashlib.sha256(json.dumps(block_content, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        conn.execute("""
            INSERT INTO ledger_blocks (
                prev_block_hash, block_hash, timestamp, event_type,
                operator_id, payload_sha256, operation_schema_sha256,
                nonce, raw_grant_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (prev_hash, b_hash, now, "SYS021_EXP_E2_HELDOUT_GRANT", OPERATOR_ID, payload_sha256, schema_sha256, nonce, json.dumps(grant_data)))
    print(f"Ledger Block #{seq} committed to {EVIDENCE_DB} (Hash: {b_hash[:16]}...)")
    
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=TOKEN)
    backend = service.backend(TARGET_BACKEND)
    
    rng = np.random.default_rng(2026110502)
    circuits_to_run, metadata_list = [], []
    for blk in range(BLOCKS):
        block_items = []
        for e in HELDOUT_EDGES:
            for dur_ns in DURATIONS_NS:
                for proto, off_ns in PROTOCOLS:
                    for ba in BASES:
                        qc = build_e2_circuit(e, dur_ns, proto, off_ns, ba, blk)
                        block_items.append((qc, {
                            "block": blk,
                            "edge": [e[0], e[1]],
                            "duration_ns": dur_ns,
                            "protocol": proto,
                            "offset_ns": off_ns,
                            "basis": ba,
                            "name": qc.name
                        }))
        rng.shuffle(block_items)
        for qc, meta in block_items:
            circuits_to_run.append(qc)
            metadata_list.append(meta)
            
    print(f"Transpiling {len(circuits_to_run)} circuits to {TARGET_BACKEND} ISA...")
    isa_circuits = transpile(circuits_to_run, backend=backend, optimization_level=0, scheduling_method="asap")
    qpy_path = EXP_DIR / "submitted_circuits_exp_e2.qpy"
    with open(qpy_path, "wb") as f:
        qpy_dump(isa_circuits, f)
    qpy_sha256 = hashlib.sha256(qpy_path.read_bytes()).hexdigest()
    
    sampler = SamplerV2(mode=backend)
    job = sampler.run(isa_circuits, shots=SHOTS)
    job_id = job.job_id()
    print(f"JOB SUBMITTED! Job ID: {job_id}")
    
    (EXP_DIR / "job_receipts_exp_e2.json").write_text(json.dumps({
        "job_id": job_id,
        "backend": TARGET_BACKEND,
        "circuit_count": len(isa_circuits),
        "shots_per_circuit": SHOTS,
        "blocks": BLOCKS,
        "qpy_sha256": qpy_sha256,
        "prereg_sha256": EXPECTED_PREREG_SHA256,
        "payload_sha256": payload_sha256,
        "ledger_sequence": seq,
        "metadata": metadata_list
    }, indent=2))
    
    last_status = None
    while True:
        status = str(job.status())
        if status != last_status:
            print(f"  [{time.strftime('%H:%M:%S')}] Job {job_id} Status: {status}")
            last_status = status
        if "DONE" in status.upper() or "CANCEL" in status.upper() or "ERROR" in status.upper():
            break
        time.sleep(10)
        
    if "DONE" not in last_status.upper():
        sys.exit(1)
        
    res = job.result()
    raw_counts = [pub_res.data.c.get_counts() for pub_res in res]
    (EXP_DIR / "raw_results_exp_e2.json").write_text(json.dumps(raw_counts))
    qpu_seconds = getattr(job, "usage", lambda: None)()
    print(f"Real QPU compute consumed: {qpu_seconds} s")
    
    # Evaluate prospective predictions
    grouped = {}
    for meta, cnts in zip(metadata_list, raw_counts):
        ek = f"({meta['edge'][0]},{meta['edge'][1]})"
        dur = f"{meta['duration_ns']}ns"
        pr = meta["protocol"]
        blk = meta["block"]
        ba = meta["basis"]
        grouped.setdefault(ek, {}).setdefault(dur, {}).setdefault(pr, {}).setdefault(blk, {})[ba] = calc_exp_and_var(cnts)
        
    out_cells = {}
    for ek, dur_dict in grouped.items():
        out_cells[ek] = {}
        for dur, pr_dict in dur_dict.items():
            f_by_proto = {}
            for pr, blk_dict in pr_dict.items():
                f_blks = [(1.0 + blk_dict[b]["XX"][0] - blk_dict[b]["YY"][0] + blk_dict[b]["ZZ"][0]) / 4.0 for b in sorted(blk_dict)]
                f_by_proto[pr] = f_blks
            diffs = np.array(f_by_proto["STAG_XY8_80"]) - np.array(f_by_proto["SYNC_XY8"])
            pred_info = prereg["prospective_heldout_predictions_e2"][ek]["predictions"][dur]
            rec_proto = pred_info["recommended_protocol"]
            out_cells[ek][dur] = {
                "predicted_regime": pred_info["regime"],
                "recommended_protocol": rec_proto,
                "F_Bell_IDLE": float(np.mean(f_by_proto["IDLE"])),
                "F_Bell_SYNC": float(np.mean(f_by_proto["SYNC_XY8"])),
                "F_Bell_STAG_80": float(np.mean(f_by_proto["STAG_XY8_80"])),
                "F_Bell_OSIRIS_SELECTED": float(np.mean(f_by_proto[rec_proto])),
                "Delta_F_Bell_mean": float(np.mean(diffs)),
                "Delta_F_Bell_SE": float(np.std(diffs, ddof=1) / math.sqrt(len(diffs))),
                "Delta_F_Bell_blocks": [float(x) for x in diffs],
            }
            
    (EXP_DIR / "analysis_exp_e2.json").write_text(json.dumps({
        "job_id": job_id,
        "qpu_seconds": qpu_seconds,
        "prereg_sha256": EXPECTED_PREREG_SHA256,
        "cells": out_cells
    }, indent=2))
    print("Saved prospective evaluation to analysis_exp_e2.json")

if __name__ == "__main__":
    main()
