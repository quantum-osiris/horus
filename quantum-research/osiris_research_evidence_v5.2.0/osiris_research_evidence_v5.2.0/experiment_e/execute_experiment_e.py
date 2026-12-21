#!/usr/bin/env python3
"""
execute_experiment_e.py
OSIRIS Frontier Quantum-Control Program — Experiment E: Correlated-Noise Fingerprinting
Target: IBM Marrakesh (Heron r2, 156 qubits)

Operator: Devin Phillip Davis / Enki
Invariants: SYS-021 (Zero Self-Supplied Authorization, Payload-Bound Grants)
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from qiskit import QuantumCircuit, QuantumRegister, ClassicalRegister, transpile
from qiskit_ibm_runtime import QiskitRuntimeService, SamplerV2

EXP_DIR = Path("/mnt/c/Users/Ron/experiments/experiment_e")
EXP_DIR.mkdir(parents=True, exist_ok=True)

LEDGER_JSONL = EXP_DIR / "ledger.jsonl"
EVIDENCE_DB = Path("/mnt/c/Users/Ron/evidence_ledger.db")

KEY_FILE = Path("/mnt/c/Users/Ron/Downloads/dnalang.json")
with open(KEY_FILE) as f:
    key_info = json.load(f)
TOKEN = key_info["apikey"]

OPERATOR_ID = "Devin Phillip Davis / Enki"
OP_SCHEMA = "OSIRIS_QPU_EXP_E_CORRELATED_NOISE_V1"
TARGET_BACKEND = "ibm_marrakesh"
EDGES = [(14, 15), (19, 35), (33, 32)]
STATES = ["BELL_PHI_PLUS", "PRODUCT_00", "PRODUCT_PLUS_0", "PRODUCT_PLUS_PLUS"]
PROTOCOLS = [
    ("IDLE", 0),
    ("SYNC_XY8", 0),
    ("STAG_XY8", 80),
    ("STAG_XY8", 160),
    ("STAG_XY8", 240),
    ("STAG_XY8", 480),
]
BASES = ["XX", "YY", "ZZ"]
TOTAL_TIME_NS = 4000.0
DT_NS = 4.0
TOTAL_DT = int(TOTAL_TIME_NS / DT_NS)  # 1000 dt
PULSE_DT = 9                           # 36.0 ns
SHOTS = 1024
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

def build_circuit(edge: tuple[int, int], state_kind: str, protocol: str, offset_ns: float, basis: str) -> QuantumCircuit:
    u, v = edge
    offset_dt = int(round(offset_ns / DT_NS))
    
    qr = QuantumRegister(156, "q")
    cr = ClassicalRegister(2, "c")
    qc = QuantumCircuit(qr, cr, name=f"expE_{state_kind}_{protocol}_dt{offset_dt}_{basis}_q{u}_q{v}")
    
    # 1. State Prep
    if state_kind == "BELL_PHI_PLUS":
        qc.h(qr[u])
        qc.cz(qr[u], qr[v])
        qc.h(qr[v])
    elif state_kind == "PRODUCT_00":
        pass
    elif state_kind == "PRODUCT_PLUS_0":
        qc.h(qr[u])
    elif state_kind == "PRODUCT_PLUS_PLUS":
        qc.h(qr[u])
        qc.h(qr[v])
        
    qc.barrier([qr[u], qr[v]])
    
    # 2. DD / Idle
    if protocol == "IDLE":
        qc.delay(TOTAL_DT, qr[u], unit="dt")
        qc.delay(TOTAL_DT, qr[v], unit="dt")
    elif protocol in ("SYNC_XY8", "STAG_XY8"):
        tau_dt = TOTAL_DT // 8
        tau_half_dt = tau_dt // 2
        
        # Q0 / u schedule
        qc.delay(tau_half_dt, qr[u], unit="dt")
        for i, p in enumerate(XY8_PULSES):
            if p == "x":
                qc.x(qr[u])
            elif p == "y":
                qc.y(qr[u])
            if i < len(XY8_PULSES) - 1:
                qc.delay(tau_dt - PULSE_DT, qr[u], unit="dt")
            else:
                qc.delay(tau_half_dt - PULSE_DT, qr[u], unit="dt")
                
        # Q1 / v schedule
        stagger = offset_dt if protocol == "STAG_XY8" else 0
        lead_v = tau_half_dt + stagger
        trail_v = max(0, tau_half_dt - PULSE_DT - stagger)
        
        qc.delay(lead_v, qr[v], unit="dt")
        for i, p in enumerate(XY8_PULSES):
            if p == "x":
                qc.x(qr[v])
            elif p == "y":
                qc.y(qr[v])
            if i < len(XY8_PULSES) - 1:
                qc.delay(tau_dt - PULSE_DT, qr[v], unit="dt")
            else:
                qc.delay(trail_v, qr[v], unit="dt")
                
    qc.barrier([qr[u], qr[v]])
    
    # 3. Measurement
    if basis == "XX":
        qc.h(qr[u])
        qc.h(qr[v])
    elif basis == "YY":
        qc.sdg(qr[u])
        qc.h(qr[u])
        qc.sdg(qr[v])
        qc.h(qr[v])
    elif basis == "ZZ":
        pass
        
    qc.measure(qr[u], cr[0])
    qc.measure(qr[v], cr[1])
    return qc

def calc_exp(cnts: dict[str, int]) -> float:
    n = sum(cnts.values())
    if n == 0:
        return 0.0
    p = 0
    for bs, c in cnts.items():
        b_clean = bs.replace(" ", "")
        b0 = int(b_clean[-1])
        b1 = int(b_clean[-2])
        sign = 1 if b0 == b1 else -1
        p += sign * c
    return p / n

def main():
    print("=" * 80)
    print("OSIRIS EXPERIMENT E: CORRELATED-NOISE FINGERPRINTING — GOVERNED EXECUTION")
    print("=" * 80)
    
    # 1. Payload digest
    self_path = Path(__file__).resolve()
    payload_bytes = self_path.read_bytes()
    payload_sha256 = hashlib.sha256(payload_bytes).hexdigest()
    schema_sha256 = hashlib.sha256(OP_SCHEMA.encode("utf-8")).hexdigest()
    print(f"Operational Payload SHA-256: {payload_sha256}")
    print(f"Operation Schema: {OP_SCHEMA} ({schema_sha256[:16]}...)")
    
    # 2. SYS-021 Operator Grant
    priv_key_path = Path("/home/enki/.osiris/keystore/node_beta_operator.key")
    if not priv_key_path.exists():
        print(f"CRITICAL: Operator private key missing at {priv_key_path}")
        sys.exit(1)
        
    priv_seed = priv_key_path.read_bytes()
    priv = Ed25519PrivateKey.from_private_bytes(priv_seed)
    pub = priv.public_key()
    pub_hex = pub.public_bytes(Encoding.Raw, PublicFormat.Raw).hex()
    
    now = time.time()
    nonce = f"ads-sys021-expE-{uuid.uuid4().hex}"
    grant_data = {
        "expires_at": now + 86400,
        "nonce": nonce,
        "operation_schema_sha256": schema_sha256,
        "operator_id": OPERATOR_ID,
        "payload_sha256": payload_sha256,
        "public_key": pub_hex,
        "timestamp": now,
    }
    canonical_grant_bytes = json.dumps(grant_data, sort_keys=True, separators=(",", ":")).encode("utf-8")
    grant_data["signature"] = priv.sign(canonical_grant_bytes).hex()
    
    (EXP_DIR / "sys021_grant.json").write_text(json.dumps(grant_data, indent=2))
    
    # Commit Block Sequence #6 to evidence_ledger.db
    conn = sqlite3.connect(EVIDENCE_DB)
    with conn:
        latest = conn.execute("SELECT block_hash, sequence_index FROM ledger_blocks ORDER BY sequence_index DESC LIMIT 1").fetchone()
        prev_hash = latest[0] if latest else "0" * 64
        seq = (latest[1] + 1) if latest else 1
        
        block_content = {
            "sequence_index": seq,
            "prev_block_hash": prev_hash,
            "timestamp": now,
            "event_type": "SYS021_EXP_E_DISPATCH_GRANT",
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
        """, (prev_hash, b_hash, now, "SYS021_EXP_E_DISPATCH_GRANT", OPERATOR_ID, payload_sha256, schema_sha256, nonce, json.dumps(grant_data)))
        
    print(f"Ledger Block #{seq} committed to {EVIDENCE_DB} (Hash: {b_hash[:16]}...)")
    append_jsonl("GRANT_COMMITTED", {
        "sequence": seq,
        "block_hash": b_hash,
        "payload_sha256": payload_sha256,
        "nonce": nonce
    })
    
    # 3. Connect to IBM Quantum & Transpile
    print(f"Connecting to IBM Quantum Runtime Service for backend: {TARGET_BACKEND}...")
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=TOKEN)
    backend = service.backend(TARGET_BACKEND)
    
    circuits_to_run = []
    metadata_list = []
    print("Constructing 216 ISA-compliant circuits for Experiment E...")
    for e in EDGES:
        for s in STATES:
            for p, off in PROTOCOLS:
                for b in BASES:
                    qc = build_circuit(e, s, p, off, b)
                    meta = {
                        "edge": [e[0], e[1]],
                        "state": s,
                        "protocol": p,
                        "offset_ns": off,
                        "basis": b,
                        "name": qc.name
                    }
                    circuits_to_run.append(qc)
                    metadata_list.append(meta)
                    
    print(f"Transpiling {len(circuits_to_run)} circuits with optimization_level=0, scheduling_method=asap...")
    t_start = time.time()
    isa_circuits = transpile(circuits_to_run, backend=backend, optimization_level=0, scheduling_method="asap")
    print(f"Transpilation completed in {time.time() - t_start:.2f} s.")
    
    # 4. Dispatch via SamplerV2
    print(f"Dispatching SamplerV2 job with {SHOTS} shots per circuit across {len(isa_circuits)} circuits...")
    sampler = SamplerV2(mode=backend)
    job = sampler.run(isa_circuits, shots=SHOTS)
    job_id = job.job_id()
    print(f"JOB SUBMITTED SUCCESSFULLY! Job ID: {job_id}")
    
    receipt = {
        "job_id": job_id,
        "backend": TARGET_BACKEND,
        "circuit_count": len(isa_circuits),
        "shots_per_circuit": SHOTS,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "payload_sha256": payload_sha256,
        "ledger_sequence": seq,
        "metadata": metadata_list
    }
    (EXP_DIR / "job_receipts_exp_e.json").write_text(json.dumps(receipt, indent=2))
    append_jsonl("JOB_SUBMITTED", {
        "job_id": job_id,
        "circuit_count": len(isa_circuits),
        "shots": SHOTS
    })
    
    # 5. Monitor Job Status
    print("\nMonitoring QPU execution...")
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
        print(f"Execution failed or canceled with status: {last_status}")
        sys.exit(1)
        
    print("\nQPU Execution Complete! Fetching raw shot results...")
    res = job.result()
    raw_counts = []
    for pub_res in res:
        cnts = pub_res.data.c.get_counts()
        raw_counts.append(cnts)
        
    (EXP_DIR / "raw_results_exp_e.json").write_text(json.dumps(raw_counts))
    
    qpu_seconds = None
    try:
        qpu_seconds = job.usage()
    except Exception:
        pass
    print(f"Real QPU compute consumed: {qpu_seconds} s")
    
    counts_hash = hashlib.sha256(json.dumps(raw_counts, sort_keys=True).encode()).hexdigest()
    append_jsonl("RESULT_FETCHED", {
        "job_id": job_id,
        "qpu_seconds": qpu_seconds,
        "counts_sha256": counts_hash
    })
    
    # 6. Analyze discriminating observables
    print("\nComputing Pauli expectations across initial states and stagger offsets...")
    analysis = {
        "job_id": job_id,
        "backend": TARGET_BACKEND,
        "qpu_seconds": qpu_seconds,
        "data_by_edge": {}
    }
    for meta, cnts in zip(metadata_list, raw_counts):
        ek = f"({meta['edge'][0]},{meta['edge'][1]})"
        st = meta["state"]
        pr = meta["protocol"]
        off = meta["offset_ns"]
        ba = meta["basis"]
        exp_val = calc_exp(cnts)
        
        if ek not in analysis["data_by_edge"]:
            analysis["data_by_edge"][ek] = {}
        if st not in analysis["data_by_edge"][ek]:
            analysis["data_by_edge"][ek][st] = {}
        cfg_key = f"{pr}_{off}ns"
        if cfg_key not in analysis["data_by_edge"][ek][st]:
            analysis["data_by_edge"][ek][st][cfg_key] = {}
        analysis["data_by_edge"][ek][st][cfg_key][ba] = float(exp_val)
        
    (EXP_DIR / "analysis_exp_e.json").write_text(json.dumps(analysis, indent=2))
    print(f"Analysis saved to {EXP_DIR / 'analysis_exp_e.json'}")
    print("\nEXPERIMENT E EXECUTION FINISHED SUCCESSFULLY!")

if __name__ == "__main__":
    main()
