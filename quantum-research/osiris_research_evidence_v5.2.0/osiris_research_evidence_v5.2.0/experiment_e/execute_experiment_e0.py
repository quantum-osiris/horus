#!/usr/bin/env python3
"""
execute_experiment_e0.py
OSIRIS Frontier Quantum-Control Program — Experiment E0: Bell-State & State-Preparation Certification
Target: IBM Marrakesh (Heron r2, 156 qubits)

Specification:
  - Physical edges: (14,15), (19,35), (33,32) [3 edges]
  - Initial states: |00>, |++>, |Phi+> [3 states]
  - DD protocol: None (Idle)
  - Evolution delays: 0 us (0 dt) and 4 us (1000 dt) [2 delays]
  - Measurement bases: XX, YY, ZZ [3 bases]
  - Shots: 2,048 per circuit
  - Randomized blocks: 2
  - Total circuits: 108 | Total shots: 221,184

Operator: Devin Phillip Davis / Enki
Invariants: SYS-021 (Zero Self-Supplied Authorization, Payload-Bound Grants)
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import time
import uuid
from pathlib import Path

import numpy as np
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from qiskit import QuantumCircuit, QuantumRegister, ClassicalRegister, transpile
from qiskit.quantum_info import Statevector, Pauli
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
OP_SCHEMA = "OSIRIS_QPU_EXP_E0_BELL_CERTIFICATION_V1"
TARGET_BACKEND = "ibm_marrakesh"

EDGES = [(14, 15), (19, 35), (33, 32)]
STATES = ["PRODUCT_00", "PRODUCT_PLUS_PLUS", "BELL_PHI_PLUS"]
DELAYS_NS = [0, 4000]
BASES = ["XX", "YY", "ZZ"]
DT_NS = 4.0
SHOTS = 2048
BLOCKS = 2

EXPECTED_IDEAL = {
    "PRODUCT_00": {"XX": 0.0, "YY": 0.0, "ZZ": +1.0, "fid": 0.50},
    "PRODUCT_PLUS_PLUS": {"XX": +1.0, "YY": 0.0, "ZZ": 0.0, "fid": 0.50},
    "BELL_PHI_PLUS": {"XX": +1.0, "YY": -1.0, "ZZ": +1.0, "fid": 1.00},
}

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

def run_preflight_statevector_gate():
    """Mandatory pre-flight algebraic verification gate before QPU compilation."""
    print("Running Pre-Flight Statevector Certification Gate...")
    for state_kind, exp in EXPECTED_IDEAL.items():
        results = {}
        for basis in BASES:
            qc = QuantumCircuit(2)
            if state_kind == "PRODUCT_00":
                pass
            elif state_kind == "PRODUCT_PLUS_PLUS":
                qc.h(0)
                qc.h(1)
            elif state_kind == "BELL_PHI_PLUS":
                qc.h(0)
                qc.h(1)
                qc.cz(0, 1)
                qc.h(1)
            if basis == "XX":
                qc.h(0)
                qc.h(1)
            elif basis == "YY":
                qc.sdg(0)
                qc.h(0)
                qc.sdg(1)
                qc.h(1)
            sv = Statevector.from_instruction(qc)
            results[basis] = float(sv.expectation_value(Pauli("ZZ")).real)
        fid = (1.0 + results["XX"] - results["YY"] + results["ZZ"]) / 4.0
        if (
            abs(results["XX"] - exp["XX"]) > 1e-9
            or abs(results["YY"] - exp["YY"]) > 1e-9
            or abs(results["ZZ"] - exp["ZZ"]) > 1e-9
            or abs(fid - exp["fid"]) > 1e-9
        ):
            raise RuntimeError(f"Statevector gate FAILED for {state_kind}: got {results}, expected {exp}")
        print(f"  [PASS] {state_kind:18s}: <XX>={results['XX']:+.2f}, <YY>={results['YY']:+.2f}, <ZZ>={results['ZZ']:+.2f}, F_Bell={fid:.2f}")

def build_e0_circuit(edge: tuple[int, int], state_kind: str, delay_ns: int, basis: str, block_idx: int) -> QuantumCircuit:
    u, v = edge
    delay_dt = int(round(delay_ns / DT_NS))
    
    qr = QuantumRegister(156, "q")
    cr = ClassicalRegister(2, "c")
    qc = QuantumCircuit(qr, cr, name=f"expE0_b{block_idx}_{state_kind}_del{delay_ns}ns_{basis}_q{u}_q{v}")
    
    # 1. Verified State Preparation
    if state_kind == "PRODUCT_00":
        pass
    elif state_kind == "PRODUCT_PLUS_PLUS":
        qc.h(qr[u])
        qc.h(qr[v])
    elif state_kind == "BELL_PHI_PLUS":
        # Explicit native CZ decomposition: H(u), H(v) -> CZ(u, v) -> H(v)
        qc.h(qr[u])
        qc.h(qr[v])
        qc.cz(qr[u], qr[v])
        qc.h(qr[v])
    else:
        raise ValueError(f"Unknown state_kind: {state_kind}")
        
    qc.barrier([qr[u], qr[v]])
    
    # 2. Evolution Delay (0 us or 4 us)
    if delay_dt > 0:
        qc.delay(delay_dt, qr[u], unit="dt")
        qc.delay(delay_dt, qr[v], unit="dt")
        qc.barrier([qr[u], qr[v]])
        
    # 3. Measurement Basis Rotation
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
    print("OSIRIS EXPERIMENT E0: BELL-STATE CERTIFICATION — GOVERNED EXECUTION")
    print("=" * 80)
    
    # 0. Pre-Flight Algebraic Gate
    run_preflight_statevector_gate()
    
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
    nonce = f"ads-sys021-expE0-{uuid.uuid4().hex}"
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
    
    (EXP_DIR / "sys021_grant_e0.json").write_text(json.dumps(grant_data, indent=2))
    
    # Commit Block Sequence #7 to evidence_ledger.db
    conn = sqlite3.connect(EVIDENCE_DB)
    with conn:
        latest = conn.execute("SELECT block_hash, sequence_index FROM ledger_blocks ORDER BY sequence_index DESC LIMIT 1").fetchone()
        prev_hash = latest[0] if latest else "0" * 64
        seq = (latest[1] + 1) if latest else 1
        
        block_content = {
            "sequence_index": seq,
            "prev_block_hash": prev_hash,
            "timestamp": now,
            "event_type": "SYS021_EXP_E0_CERTIFICATION_GRANT",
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
        """, (prev_hash, b_hash, now, "SYS021_EXP_E0_CERTIFICATION_GRANT", OPERATOR_ID, payload_sha256, schema_sha256, nonce, json.dumps(grant_data)))
        
    print(f"Ledger Block #{seq} committed to {EVIDENCE_DB} (Hash: {b_hash[:16]}...)")
    append_jsonl("GRANT_E0_COMMITTED", {
        "sequence": seq,
        "block_hash": b_hash,
        "payload_sha256": payload_sha256,
        "nonce": nonce
    })
    
    # 3. Build 108 Circuits across 2 Randomized Blocks
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=TOKEN)
    backend = service.backend(TARGET_BACKEND)
    
    rng = np.random.default_rng(20261105)
    circuits_to_run = []
    metadata_list = []
    for b_idx in range(BLOCKS):
        block_items = []
        for e in EDGES:
            for s in STATES:
                for d_ns in DELAYS_NS:
                    for ba in BASES:
                        qc = build_e0_circuit(e, s, d_ns, ba, b_idx)
                        meta = {
                            "block": b_idx,
                            "edge": [e[0], e[1]],
                            "state": s,
                            "delay_ns": d_ns,
                            "basis": ba,
                            "name": qc.name
                        }
                        block_items.append((qc, meta))
        rng.shuffle(block_items)
        for qc, meta in block_items:
            circuits_to_run.append(qc)
            metadata_list.append(meta)
            
    print(f"Transpiling {len(circuits_to_run)} circuits to {TARGET_BACKEND} ISA (optimization_level=0, scheduling_method=asap)...")
    isa_circuits = transpile(circuits_to_run, backend=backend, optimization_level=0, scheduling_method="asap")
    
    print(f"Dispatching SamplerV2 job with {SHOTS} shots per circuit ({len(isa_circuits) * SHOTS:,} total shots)...")
    sampler = SamplerV2(mode=backend)
    job = sampler.run(isa_circuits, shots=SHOTS)
    job_id = job.job_id()
    print(f"JOB SUBMITTED! Job ID: {job_id}")
    
    receipt = {
        "job_id": job_id,
        "backend": TARGET_BACKEND,
        "circuit_count": len(isa_circuits),
        "shots_per_circuit": SHOTS,
        "total_shots": len(isa_circuits) * SHOTS,
        "blocks": BLOCKS,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "payload_sha256": payload_sha256,
        "ledger_sequence": seq,
        "metadata": metadata_list
    }
    (EXP_DIR / "job_receipts_exp_e0.json").write_text(json.dumps(receipt, indent=2))
    append_jsonl("JOB_E0_SUBMITTED", {
        "job_id": job_id,
        "circuit_count": len(isa_circuits),
        "shots": SHOTS
    })
    
    # Monitor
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
        print(f"Execution failed with status: {last_status}")
        sys.exit(1)
        
    res = job.result()
    raw_counts = [pub_res.data.c.get_counts() for pub_res in res]
    (EXP_DIR / "raw_results_exp_e0.json").write_text(json.dumps(raw_counts))
    
    qpu_seconds = getattr(job, "usage", lambda: None)()
    print(f"Real QPU compute consumed: {qpu_seconds} s")
    
    # Compute certification metrics
    summary = {}
    for meta, cnts in zip(metadata_list, raw_counts):
        ek = f"({meta['edge'][0]},{meta['edge'][1]})"
        st = meta["state"]
        dl = f"{meta['delay_ns']}ns"
        ba = meta["basis"]
        val = calc_exp(cnts)
        summary.setdefault(ek, {}).setdefault(st, {}).setdefault(dl, {}).setdefault(ba, []).append(val)
        
    final_e0 = {
        "job_id": job_id,
        "qpu_seconds": qpu_seconds,
        "edges": {}
    }
    for ek, s_dict in summary.items():
        final_e0["edges"][ek] = {}
        for st, d_dict in s_dict.items():
            final_e0["edges"][ek][st] = {}
            for dl, b_dict in d_dict.items():
                xx_m = float(np.mean(b_dict["XX"]))
                yy_m = float(np.mean(b_dict["YY"]))
                zz_m = float(np.mean(b_dict["ZZ"]))
                fid = (1.0 + xx_m - yy_m + zz_m) / 4.0
                final_e0["edges"][ek][st][dl] = {
                    "XX_mean": xx_m,
                    "YY_mean": yy_m,
                    "ZZ_mean": zz_m,
                    "bell_fidelity": float(fid),
                    "XX_blocks": b_dict["XX"],
                    "YY_blocks": b_dict["YY"],
                    "ZZ_blocks": b_dict["ZZ"],
                }
                
    (EXP_DIR / "analysis_exp_e0.json").write_text(json.dumps(final_e0, indent=2))
    print("Experiment E0 certification analysis saved to analysis_exp_e0.json")

if __name__ == "__main__":
    main()
