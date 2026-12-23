"""Read the pinned OSIRIS CLI snapshot. No provider, QPY deserialization or fit."""

import ast
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path


def require(ok, why):
    if not ok:
        raise ValueError(why)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate key")
    return obj


def invalid(token):
    raise ValueError(f"invalid JSON constant {token}")


def read(data):
    return json.loads(data, object_pairs_hook=unique, parse_constant=invalid)


def main(snapshot):
    expected = read(Path("/home/osiris/.horus/evidence/p0-wsl-20261221T162618Z-f68b7885/extract/audit/horus/cn01_sha256.json").read_bytes())
    rows = {}
    hashes = {}
    for name, sha in expected.items():
        data = (snapshot / "docs/phase3" / ("correlated_noise_01_" + name)).read_bytes()
        actual = hashlib.sha256(data).hexdigest()
        require(sha == actual, name + " mismatch")
        hashes[name] = actual
        if name.endswith(".qpy"):
            require(data[:6] == b"QISKIT", "QPY header")
            require(int.from_bytes(data[10:18], "big") == 244, "QPY count")
            version = data[6]
        else:
            rows[name[:-5]] = read(data)
    lock, raw, receipt, analysis, amended, amendment = (
        rows[key]
        for key in (
            "live_prereg_lock",
            "live_raw_counts",
            "submission_receipt",
            "live_analysis",
            "live_analysis_A3",
            "A3_amendment",
        )
    )
    for item in (receipt, analysis, amended):
        require(item["job_id"] == raw["job_id"] == "dbtp67dav06s73cfbsm0", "job")
        require(item["backend"] == lock["backend_name"] == "ibm_marrakesh", "backend")
        require(item["prereg_lock_sha256"] == hashes["live_prereg_lock.json"], "prereg")
        require(item["qpy_sha256"] == hashes["live_pubs.qpy"], "qpy")
    require(
        raw["execution_time_calibration"]["backend_name"] == lock["backend_name"],
        "calibration",
    )
    require(
        amendment["qpy_sha256"] == lock["qpy_sha256"] == hashes["live_pubs.qpy"],
        "circuit link",
    )
    require(
        amendment["base_lock_sha256"] == hashes["live_prereg_lock.json"], "A3 lock link"
    )
    require(
        amended["analysis_amendment_sha256"] == hashes["A3_amendment.json"],
        "A3 analysis link",
    )
    methods = [
        "phase2/correlated_noise_01/correlated_noise_models.py",
        "phase2/correlated_noise_01/simulate_correlated_noise.py",
        "phase3/cn01_amendment_a3.py",
        "phase3/execute_and_analyze_live.py",
    ]
    actual_methods = {
        f: hashlib.sha256((snapshot / f).read_bytes()).hexdigest() for f in methods
    }
    require(
        actual_methods == amendment["analysis_files_sha256"], "A3 method file drift"
    )
    require(amended["fit_conditions"] == amendment["fit_conditions"], "A3 population")
    require(
        len(lock["pub_schedule"])
        == lock["total_pubs"]
        == len(raw["pub_counts"])
        == 244,
        "size",
    )
    require(
        lock["n_blocks"] == 5
        and lock["shots_per_pub"] == 2048
        and lock["dt_s"] == 4e-9,
        "parameters",
    )
    cohorts = {
        "original": [
            x["slot_idx"] for x in lock["coupler_cohort"] if x["role"] == "train"
        ],
        "A3_descriptive_only": amendment["train_slots"],
        "all": list(range(10)),
    }
    require(cohorts["original"] == [0, 1, 2, 3], "original cohort")
    require(
        cohorts["A3_descriptive_only"] == amended["train_slots"] == [1, 2, 4, 7],
        "A3 cohort",
    )
    labels = {f"ramsey_{n}us": n * 256 for n in [2, 4, 8, 16]}
    require(set(labels).isdisjoint(amendment["fit_conditions"]), "Ramsey in fit")
    hits = {k: {} for k in labels}
    widths = Counter()
    total = 0
    for j, (p, h) in enumerate(
        zip(lock["pub_schedule"], raw["pub_counts"], strict=True)
    ):
        require(j == p["pub_idx"] and type(p["pub_idx"]) is int, "index")
        width = 10 if p["kind"] == "1q" else 20
        widths[width] += 1
        require(type(h) is dict and len(h) > 0, "histogram")
        for bits, n in h.items():
            require(len(bits) == width and set(bits) <= set("01"), "outcome")
            require(type(n) is int and n >= 0, "count")
        require(sum(h.values()) == lock["shots_per_pub"], "nonconservation")
        total += sum(h.values())
        k = p["condition_id"]
        if k in labels:
            block = p["block"]
            require(
                type(block) is int and block in range(5) and block not in hits[k],
                "block",
            )
            require(
                width == 10 and p["basis"] == "X" and p["total_dt"] == labels[k],
                "Ramsey metadata",
            )
            hits[k][block] = [
                sum(n for bits, n in h.items() if not int(bits, 2) & (1 << i))
                for i in range(width)
            ]
    require(total == lock["total_circuit_shots"] == 499712, "experiment shots")
    require(widths == {10: 60, 20: 184}, "widths")
    # Parameterized: compare raw counts directly against analysis + archived cn01_results.json (external #15 absent in P0 zip)
    summary = {}
    for k, dt in labels.items():
        require(set(hits[k]) == set(range(5)), "missing block")
        totals = list(map(sum, zip(*hits[k].values(), strict=True)))
        rec = {
            "microseconds": round(dt * lock["dt_s"] * 1e6, 6),
            "zero_counts_by_slot": totals,
        }
        for name, indices in cohorts.items():
            by_block = [sum(hits[k][j][i] for i in indices) for j in range(5)]
            n = len(indices) * lock["shots_per_pub"]
            rec[name] = {
                "zeroes": sum(by_block),
                "bit_observations": n * 5,
                "p0": sum(by_block) / (n * 5),
                "by_block": [b / n for b in by_block],
            }
        require(
            round(rec["original"]["p0"], 5)
            == analysis["training_mean_curve_23conds"][k],
            "original",
        )
        require(
            round(rec["all"]["p0"], 5) == amended["ramsey_descriptive_mean"][k],
            "amended",
        )
        summary[k] = rec
    return {
        "class": "ARCHIVED_COUNTS_REANALYSIS",
        "verified_method_files": actual_methods,
        "job": raw["job_id"],
        "backend": lock["backend_name"],
        "QPY_header_version": version,
        "programs_in_header": 244,
        "shots": total,
        "circuit_shots_in_ramsey": sum(map(len, hits.values())) * 2048,
        "widths": dict(widths),
        "amendment_recorded": amendment["recorded_utc"],
        "submitted": receipt["submitted_utc"],
        "fit_conditions_A3": len(amendment["fit_conditions"]),
        "ramsey_in_fit_A3": False,
        "slots": cohorts,
        "ramsey": summary,
    }


if __name__ == "__main__":
    print(
        json.dumps(main(Path(sys.argv[1])), indent=2, sort_keys=True, allow_nan=False)
    )
