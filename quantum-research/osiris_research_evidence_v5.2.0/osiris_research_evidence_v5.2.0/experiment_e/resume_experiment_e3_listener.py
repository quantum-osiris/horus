#!/usr/bin/env python3
"""
OSIRIS EXPERIMENT E3: Job Listener & Post-Processing Resume Script
=================================================================
Resumes monitoring for already-submitted Job ID: dblvsnl8ft8s738tsi6g on ibm_kingston.
Retrieves counts, calculates Bell fidelities, and generates analysis_exp_e3.json.
"""

import hashlib
import json
import math
import sys
import time
from datetime import datetime
from pathlib import Path
from qiskit_ibm_runtime import QiskitRuntimeService

EXP_DIR = Path(__file__).resolve().parent
REPO_ROOT = EXP_DIR.parents[1]
CRED_PATH = REPO_ROOT / "Downloads" / "dnalang.json"
PREREG_PATH = EXP_DIR / "preregistered_predictions_exp_e3.json"
QPY_PATH = EXP_DIR / "submitted_circuits_exp_e3.qpy"
EXEC_SCRIPT_PATH = EXP_DIR / "execute_experiment_e3_transfer.py"

JOB_ID = "dblvsnl8ft8s738tsi6g"
TARGET_BACKEND = "ibm_kingston"
NUM_BLOCKS = 3
EDGES_KINGSTON = [(61, 62), (25, 37), (88, 89)]
OSIRIS_FROZEN_OFFSETS_NS = {"(61,62)": 0, "(25,37)": 80, "(88,89)": 0}

from execute_experiment_e3_transfer import build_all_e3_circuits, parity_expectation


def main():
    print("=" * 90)
    print(f"OSIRIS EXPERIMENT E3 LISTENER: RESUMING JOB {JOB_ID}")
    print("=" * 90)

    # Reconstruct exact deterministic circuit manifest
    all_circuits, manifest = build_all_e3_circuits()
    assert len(manifest) == 81

    prereg_sha = hashlib.sha256(PREREG_PATH.read_bytes()).hexdigest()
    payload_sha = hashlib.sha256(EXEC_SCRIPT_PATH.read_bytes()).hexdigest()
    qpy_sha = hashlib.sha256(QPY_PATH.read_bytes()).hexdigest()

    creds = json.loads(CRED_PATH.read_text())
    service = QiskitRuntimeService(channel="ibm_quantum_platform", token=creds["apikey"])
    job = service.job(JOB_ID)

    while True:
        status = str(job.status())
        now_str = datetime.now().strftime("%H:%M:%S")
        print(f"  [{now_str}] Job {JOB_ID} Status: {status}")
        if status in ["DONE", "ERROR", "CANCELLED"]:
            break
        time.sleep(15)

    if str(job.status()) != "DONE":
        print(f"Job failed with status: {job.status()}")
        sys.exit(1)

    print("\nJob completed successfully! Fetching PUB results...")
    res = job.result()
    metrics = job.metrics() if hasattr(job, "metrics") else {}
    qpu_seconds = metrics.get("usage", {}).get("quantum_seconds", None)
    print(f"Real QPU compute consumed: {qpu_seconds} s")

    raw_records = []
    for idx, meta in enumerate(manifest):
        pub_res = res[idx]
        counts = pub_res.data.c.get_counts()
        exp_val = parity_expectation(counts)
        rec = dict(meta)
        rec["counts"] = counts
        rec["expectation"] = exp_val
        raw_records.append(rec)

    raw_out = {
        "job_id": JOB_ID,
        "backend": TARGET_BACKEND,
        "qpu_seconds": qpu_seconds,
        "payload_sha256": payload_sha,
        "prereg_sha256": prereg_sha,
        "qpy_sha256": qpy_sha,
        "records": raw_records,
    }
    raw_path = EXP_DIR / "raw_results_exp_e3.json"
    raw_path.write_text(json.dumps(raw_out, indent=2))
    print(f"Saved raw results to: {raw_path.name}")

    by_cell_block = {}
    for rec in raw_records:
        key = (rec["edge"], rec["protocol"], rec["block"])
        by_cell_block.setdefault(key, {})[rec["basis"]] = rec["expectation"]

    edge_summaries = {}
    all_transfer_blocks = []
    all_stag_blocks = []

    for u, v in EDGES_KINGSTON:
        edge_key = f"({u},{v})"
        f_sync_blks = []
        f_stag_blks = []
        f_osiris_blks = []
        delta_transfer_blks = []
        delta_stag_blks = []

        for b in range(NUM_BLOCKS):
            p_sync = by_cell_block[(edge_key, "SYNC_XY8", b)]
            p_stag = by_cell_block[(edge_key, "STAG_XY8_80", b)]
            p_osiris = by_cell_block[(edge_key, "OSIRIS_ADAPTIVE_V1", b)]

            f_sync = 0.25 * (1.0 + p_sync["XX"] - p_sync["YY"] + p_sync["ZZ"])
            f_stag = 0.25 * (1.0 + p_stag["XX"] - p_stag["YY"] + p_stag["ZZ"])
            f_osiris = 0.25 * (1.0 + p_osiris["XX"] - p_osiris["YY"] + p_osiris["ZZ"])

            f_sync_blks.append(f_sync)
            f_stag_blks.append(f_stag)
            f_osiris_blks.append(f_osiris)

            d_trans = f_osiris - f_stag
            d_stag = f_stag - f_sync
            delta_transfer_blks.append(d_trans)
            delta_stag_blks.append(d_stag)
            all_transfer_blocks.append(d_trans)
            all_stag_blocks.append(d_stag)

        def mean_se(vals):
            m = sum(vals) / len(vals)
            sd = math.sqrt(sum((x - m) ** 2 for x in vals) / (len(vals) - 1))
            return m, sd / math.sqrt(len(vals))

        m_trans, se_trans = mean_se(delta_transfer_blks)
        m_stag, se_stag = mean_se(delta_stag_blks)

        edge_summaries[edge_key] = {
            "osiris_selected_offset_ns": OSIRIS_FROZEN_OFFSETS_NS[edge_key],
            "F_Bell_SYNC_mean": sum(f_sync_blks) / NUM_BLOCKS,
            "F_Bell_STAG_80_mean": sum(f_stag_blks) / NUM_BLOCKS,
            "F_Bell_OSIRIS_ADAPTIVE_mean": sum(f_osiris_blks) / NUM_BLOCKS,
            "Delta_F_transfer_mean": m_trans,
            "Delta_F_transfer_SE": se_trans,
            "Delta_F_transfer_blocks": delta_transfer_blks,
            "Delta_F_stag_mean": m_stag,
            "Delta_F_stag_SE": se_stag,
            "Delta_F_stag_blocks": delta_stag_blks,
        }

    def global_stats(vals):
        m = sum(vals) / len(vals)
        sd = math.sqrt(sum((x - m) ** 2 for x in vals) / (len(vals) - 1))
        se = sd / math.sqrt(len(vals))
        t_val = m / se if se > 0 else 0.0
        return {"mean": m, "se": se, "t_stat": t_val, "df": len(vals) - 1}

    analysis_out = {
        "job_id": JOB_ID,
        "backend": TARGET_BACKEND,
        "qpu_seconds": qpu_seconds,
        "qpu_ru": round(qpu_seconds / 60.0, 4) if qpu_seconds is not None else None,
        "prereg_sha256": prereg_sha,
        "payload_sha256": payload_sha,
        "qpy_sha256": qpy_sha,
        "primary_outcome_Delta_F_transfer": global_stats(all_transfer_blocks),
        "secondary_outcome_Delta_F_stag": global_stats(all_stag_blocks),
        "edges": edge_summaries,
    }
    analysis_path = EXP_DIR / "analysis_exp_e3.json"
    analysis_path.write_text(json.dumps(analysis_out, indent=2))
    print(f"Saved E3 cross-chip analysis to: {analysis_path.name}")


if __name__ == "__main__":
    main()
