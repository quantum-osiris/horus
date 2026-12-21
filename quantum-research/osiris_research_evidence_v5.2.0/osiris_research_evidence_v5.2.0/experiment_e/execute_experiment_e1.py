#!/usr/bin/env python3
"""
execute_experiment_e1.py
OSIRIS Frontier Quantum-Control Program — Experiment E1: Bell-State Fidelity Stagger Comparison
Target: IBM Marrakesh (Heron r2, 156 qubits)

Specification:
  - Physical edges: (14,15), (19,35), (33,32) [3 edges]
  - Initial state: Validated Bell state |Phi+> = (|00> + |11>)/sqrt(2) via h(u); h(v); cz(u,v); h(v)
  - Protocols: IDLE, SYNC_XY8 (0 ns), STAG_XY8 (80, 160, 240 ns) [5 protocols]
  - Evolution durations: 4 us (1000 dt) and 8 us (2000 dt) [2 durations]
  - Measurement bases: XX, YY, ZZ [3 bases]
  - Randomized blocks: 3 blocks (90 circuits/block = 270 total circuits)
  - Shots: 1,024 per circuit (276,480 total shots; 3,072 shots/basis/cell; 9,216 shots/F_Bell)
  - Primary outcome: Bell-state fidelity F_Bell = (1 + <XX> - <YY> + <ZZ>) / 4
    and paired fidelity difference Delta F_Bell = F_STAG - F_SYNC.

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

KEY_FILE = Path("/mnt/c/Users/Ron/Downloads/dnalang.json")
with open(KEY_FILE) as f:
    key_info = json.load(f)
TOKEN = key_info["apikey"]

OPERATOR_ID = "Devin Phillip Davis / Enki"
OP_SCHEMA = "OSIRIS_QPU_EXP_E1_BELL_FIDELITY_STAGGER_V1"
TARGET_BACKEND = "ibm_marrakesh"

EDGES = [(14, 15), (19, 35), (33, 32)]
DURATIONS_NS = [4000, 8000]
PROTOCOLS = [
    ("IDLE", 0),
    ("SYNC_XY8", 0),
    ("STAG_XY8_80", 80),
    ("STAG_XY8_160", 160),
    ("STAG_XY8_240", 240),
]
BASES = ["XX", "YY", "ZZ"]
DT_NS = 4.0
PULSE_DT = 9  # 36.0 ns native single-qubit gate duration
SHOTS = 1024
BLOCKS = 3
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
    """Bilateral symmetric staggering guaranteeing exact total_dt on both qubits and >0 boundary delays."""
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

def run_preflight_e1_gate() -> dict:
    """Mandatory pre-flight unitary and timing verification before QPU compilation."""
    print("Running Pre-Flight E1 Statevector & Timing Certification Gate...")
    schedule_manifest = {}
    for dur_ns in DURATIONS_NS:
        total_dt = int(dur_ns // DT_NS)
        schedule_manifest[f"{dur_ns}ns"] = {}
        for proto, off_ns in PROTOCOLS:
            if proto == "IDLE":
                schedule_manifest[f"{dur_ns}ns"][proto] = {
                    "u_total_dt": total_dt,
                    "v_total_dt": total_dt,
                    "stagger_ns": 0.0
                }
            else:
                off_dt = int(off_ns // DT_NS)
                lu, inter, tu, lv, tv = compute_dd_delays(total_dt, off_dt)
                schedule_manifest[f"{dur_ns}ns"][proto] = {
                    "lead_u_dt": lu,
                    "inter_dt": inter,
                    "trail_u_dt": tu,
                    "lead_v_dt": lv,
                    "trail_v_dt": tv,
                    "u_total_dt": lu + 8 * PULSE_DT + 7 * inter + tu,
                    "v_total_dt": lv + 8 * PULSE_DT + 7 * inter + tv,
                    "stagger_ns": float((lv - lu) * DT_NS)
                }
                
    # Verify ideal unitary preservation of |Phi+> under XY8 + basis rotations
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
        if abs(res["XX"] - 1.0) > 1e-9 or abs(res["YY"] + 1.0) > 1e-9 or abs(res["ZZ"] - 1.0) > 1e-9 or abs(fid - 1.0) > 1e-9:
            raise RuntimeError(f"Pre-flight unitary gate failed for {mode}: {res}")
        print(f"  [PASS] {mode:6s} on |Phi+>: <XX>={res['XX']:+.4f}, <YY>={res['YY']:+.4f}, <ZZ>={res['ZZ']:+.4f}, F_Bell={fid:.4f}")
    return schedule_manifest

def build_e1_circuit(edge: tuple[int, int], dur_ns: int, proto: str, off_ns: int, basis: str, blk: int) -> QuantumCircuit:
    u, v = edge
    total_dt = int(dur_ns // DT_NS)
    off_dt = int(off_ns // DT_NS)
    
    qr = QuantumRegister(156, "q")
    cr = ClassicalRegister(2, "c")
    qc = QuantumCircuit(qr, cr, name=f"expE1_b{blk}_{proto}_{dur_ns}ns_{basis}_q{u}_q{v}")
    
    # 1. Validated Bell State |Phi+> Preparation
    qc.h(qr[u])
    qc.h(qr[v])
    qc.cz(qr[u], qr[v])
    qc.h(qr[v])
    qc.barrier([qr[u], qr[v]])
    
    # 2. Matched Evolution Window
    if proto == "IDLE":
        qc.delay(total_dt, qr[u], unit="dt")
        qc.delay(total_dt, qr[v], unit="dt")
    else:
        lu, inter, tu, lv, tv = compute_dd_delays(total_dt, off_dt)
        
        # Qubit u schedule
        qc.delay(lu, qr[u], unit="dt")
        for idx, op in enumerate(XY8_PULSES):
            if op == "x":
                qc.x(qr[u])
            else:
                qc.y(qr[u])
            if idx < 7:
                qc.delay(inter, qr[u], unit="dt")
            else:
                qc.delay(tu, qr[u], unit="dt")
                
        # Qubit v schedule
        qc.delay(lv, qr[v], unit="dt")
        for idx, op in enumerate(XY8_PULSES):
            if op == "x":
                qc.x(qr[v])
            else:
                qc.y(qr[v])
            if idx < 7:
                qc.delay(inter, qr[v], unit="dt")
            else:
                qc.delay(tv, qr[v], unit="dt")
                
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

def calc_exp_and_var(cnts: dict[str, int]) -> tuple[float, float]:
    n = sum(cnts.values())
    if n == 0:
        return 0.0, 0.0
    p = 0
    for bs, c in cnts.items():
        b_clean = bs.replace(" ", "")
        b0 = int(b_clean[-1])
        b1 = int(b_clean[-2])
        sign = 1 if b0 == b1 else -1
        p += sign * c
    exp_val = p / n
    var_val = max(0.0, (1.0 - exp_val ** 2) / n)
    return float(exp_val), float(var_val)

def main():
    print("=" * 85)
    print("OSIRIS EXPERIMENT E1: BELL-STATE FIDELITY STAGGER COMPARISON — GOVERNED EXECUTION")
    print("=" * 85)
    
    # 0. Pre-Flight Gate
    schedule_manifest = run_preflight_e1_gate()
    (EXP_DIR / "schedule_audit_exp_e1.json").write_text(json.dumps(schedule_manifest, indent=2))
    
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
    nonce = f"ads-sys021-expE1-{uuid.uuid4().hex}"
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
    (EXP_DIR / "sys021_grant_e1.json").write_text(json.dumps(grant_data, indent=2))
    
    # Commit Block Sequence #8 to evidence_ledger.db
    conn = sqlite3.connect(EVIDENCE_DB)
    with conn:
        latest = conn.execute("SELECT block_hash, sequence_index FROM ledger_blocks ORDER BY sequence_index DESC LIMIT 1").fetchone()
        prev_hash = latest[0] if latest else "0" * 64
        seq = (latest[1] + 1) if latest else 1
        
        block_content = {
            "sequence_index": seq,
            "prev_block_hash": prev_hash,
            "timestamp": now,
            "event_type": "SYS021_EXP_E1_DISPATCH_GRANT",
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
        """, (prev_hash, b_hash, now, "SYS021_EXP_E1_DISPATCH_GRANT", OPERATOR_ID, payload_sha256, schema_sha256, nonce, json.dumps(grant_data)))
        
    print(f"Ledger Block #{seq} committed to {EVIDENCE_DB} (Hash: {b_hash[:16]}...)")
    append_jsonl("GRANT_E1_COMMITTED", {
        "sequence": seq,
        "block_hash": b_hash,
        "payload_sha256": payload_sha256,
        "nonce": nonce
    })
    
    # 3. Build 270 Circuits across 3 Randomized Blocks
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=TOKEN)
    backend = service.backend(TARGET_BACKEND)
    
    rng = np.random.default_rng(2026110501)
    circuits_to_run = []
    metadata_list = []
    for blk in range(BLOCKS):
        block_items = []
        for e in EDGES:
            for dur_ns in DURATIONS_NS:
                for proto, off_ns in PROTOCOLS:
                    for ba in BASES:
                        qc = build_e1_circuit(e, dur_ns, proto, off_ns, ba, blk)
                        meta = {
                            "block": blk,
                            "edge": [e[0], e[1]],
                            "duration_ns": dur_ns,
                            "protocol": proto,
                            "offset_ns": off_ns,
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
    
    # Freeze QPY binary before dispatch
    qpy_path = EXP_DIR / "submitted_circuits_exp_e1.qpy"
    with open(qpy_path, "wb") as f:
        qpy_dump(isa_circuits, f)
    qpy_sha256 = hashlib.sha256(qpy_path.read_bytes()).hexdigest()
    print(f"Frozen QPY manifest written: {qpy_path.name} (SHA-256: {qpy_sha256})")
    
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
        "qpy_sha256": qpy_sha256,
        "timestamp_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "payload_sha256": payload_sha256,
        "ledger_sequence": seq,
        "metadata": metadata_list
    }
    (EXP_DIR / "job_receipts_exp_e1.json").write_text(json.dumps(receipt, indent=2))
    append_jsonl("JOB_E1_SUBMITTED", {
        "job_id": job_id,
        "circuit_count": len(isa_circuits),
        "shots": SHOTS,
        "qpy_sha256": qpy_sha256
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
    (EXP_DIR / "raw_results_exp_e1.json").write_text(json.dumps(raw_counts))
    
    qpu_seconds = getattr(job, "usage", lambda: None)()
    print(f"Real QPU compute consumed: {qpu_seconds} s")
    counts_sha256 = hashlib.sha256(json.dumps(raw_counts, sort_keys=True).encode()).hexdigest()
    append_jsonl("RESULT_E1_FETCHED", {
        "job_id": job_id,
        "qpu_seconds": qpu_seconds,
        "counts_sha256": counts_sha256
    })
    
    # Paired Bell-Fidelity Analysis
    grouped = {}
    for meta, cnts in zip(metadata_list, raw_counts):
        ek = f"({meta['edge'][0]},{meta['edge'][1]})"
        dur = f"{meta['duration_ns']}ns"
        pr = meta["protocol"]
        blk = meta["block"]
        ba = meta["basis"]
        val, var = calc_exp_and_var(cnts)
        grouped.setdefault(ek, {}).setdefault(dur, {}).setdefault(pr, {}).setdefault(blk, {})[ba] = (val, var)
        
    analysis = {
        "job_id": job_id,
        "qpu_seconds": qpu_seconds,
        "qpy_sha256": qpy_sha256,
        "counts_sha256": counts_sha256,
        "edges": {}
    }
    for ek, dur_dict in grouped.items():
        analysis["edges"][ek] = {}
        for dur, pr_dict in dur_dict.items():
            analysis["edges"][ek][dur] = {"protocols": {}, "paired_deltas_vs_sync": {}}
            for pr, blk_dict in pr_dict.items():
                f_blocks = []
                xx_blocks, yy_blocks, zz_blocks = [], [], []
                var_sum = 0.0
                for b in sorted(blk_dict):
                    xx_v, xx_var = blk_dict[b]["XX"]
                    yy_v, yy_var = blk_dict[b]["YY"]
                    zz_v, zz_var = blk_dict[b]["ZZ"]
                    f_b = (1.0 + xx_v - yy_v + zz_v) / 4.0
                    f_blocks.append(float(f_b))
                    xx_blocks.append(float(xx_v))
                    yy_blocks.append(float(yy_v))
                    zz_blocks.append(float(zz_v))
                    var_sum += (xx_var + yy_var + zz_var) / 16.0
                f_mean = float(np.mean(f_blocks))
                se_shot = float(math.sqrt(var_sum) / len(f_blocks))
                se_blk = float(np.std(f_blocks, ddof=1) / math.sqrt(len(f_blocks)))
                se_cons = max(se_shot, se_blk)
                analysis["edges"][ek][dur]["protocols"][pr] = {
                    "F_Bell_mean": f_mean,
                    "F_Bell_blocks": f_blocks,
                    "SE_shot": se_shot,
                    "SE_block": se_blk,
                    "CI95": [f_mean - 1.96 * se_cons, f_mean + 1.96 * se_cons],
                    "XX_mean": float(np.mean(xx_blocks)),
                    "YY_mean": float(np.mean(yy_blocks)),
                    "ZZ_mean": float(np.mean(zz_blocks)),
                }
            # Paired comparison Delta F_Bell = F_STAG - F_SYNC across the 3 blocks
            sync_f = np.array(analysis["edges"][ek][dur]["protocols"]["SYNC_XY8"]["F_Bell_blocks"])
            for pr in ["STAG_XY8_80", "STAG_XY8_160", "STAG_XY8_240", "IDLE"]:
                stag_f = np.array(analysis["edges"][ek][dur]["protocols"][pr]["F_Bell_blocks"])
                diffs = stag_f - sync_f
                d_mean = float(np.mean(diffs))
                d_se = float(np.std(diffs, ddof=1) / math.sqrt(len(diffs)))
                analysis["edges"][ek][dur]["paired_deltas_vs_sync"][pr] = {
                    "Delta_F_Bell_mean": d_mean,
                    "Delta_F_Bell_blocks": [float(x) for x in diffs],
                    "SE_paired": d_se,
                    "CI95_paired": [d_mean - 1.96 * d_se, d_mean + 1.96 * d_se]
                }
                
    (EXP_DIR / "analysis_exp_e1.json").write_text(json.dumps(analysis, indent=2))
    print("Experiment E1 analysis saved to analysis_exp_e1.json")

if __name__ == "__main__":
    main()
