#!/usr/bin/env python3
"""Offline repeatability checks for the 2026-12-20 HORUS assessment. Python 3.12+.

  python3 -I horus_evidence_check.py
  python3 -I horus_evidence_check.py --osiris-cli /path/to/osiris-cli
  python3 -I horus_evidence_check.py --horus /path/to/horus

No network, model, QPU, package install or repository writes. The default uses
reduced historical marginals, not raw payloads. --osiris-cli reads the pinned
original data. --horus loads only the exact audited experiments.py by byte hash
with an in-memory test toolchain and temporary data. A different file is refused.
Exit 0 means the selected evidence checks match the reference observations.
Exit 1 means an integrity or input error. Exit 2 flags an observed contract gap.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

OSIRIS_REV = "283b51ad812e17fa658c7c1ecbb5dbc0b0e8525c"
HORUS_REV = "0b161682525213450519a1d66bdca5588fcd4f1e"
MODULE_SHA = "c1cce7e96fe975e63826dc33c71ef7b40a83c9e48b353b57db541eec80e69d6a"
# These reference hashes pin repository files, not the origin of the observation.
CN01_HASHES = {
    "live_prereg_lock": "38ebfe7f7c007633281039bca551af963e8335db54e6e6915a1e3f5be4a64fd8",
    "live_raw_counts": "585bb1bc1d48fe3ad2f7b18e92930442dae11ada22988d65b61972b39cc10b9d",
    "live_analysis": "22116f59ae4ef1753767b8551bf293506a67016eda6744af2b9cfafaac718688",
    "live_analysis_A3": "b9d4640222bffd818a095a1c2b1b34a88fe02f0f8f221f86ca05ba485dfb3d24",
}
# Pooled zero counts at each slot across five blocks of 2,048 shots.
# Key = condition ID in the lock, label units follow the archive.
ZERO_COUNTS = {
    "ramsey_2us":  [9658, 9812, 9951, 10001, 9947, 10004, 9991, 9853, 9495, 9626],
    "ramsey_4us":  [9490, 9538, 9721, 9791, 9871, 9776, 9662, 9819, 7849, 9413],
    "ramsey_8us":  [9335, 8540, 9313, 9211, 9617, 9433, 8675, 9505, 3704, 8821],
    "ramsey_16us": [8827, 6570, 8503, 7518, 9136, 8704, 5836, 9174, 1827, 7915],
}
COHORTS = {"locked_train": [0, 1, 2, 3], "A3_slots_descriptive_only": [1, 2, 4, 7],
           "all_slots": list(range(10))}
REFERENCE = {"locked_train": [0.96245, 0.94092, 0.88865, 0.76704],
             "all_slots": [0.96033, 0.92705, 0.84135, 0.72275]}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def pinned(path, sha):
    data = path.read_bytes()
    check(hashlib.sha256(data).hexdigest() == sha, f"Different bytes for {path.name}")
    return data


def reject_constant(name):
    raise ValueError(f"Nonfinite number {name}")


def unique_object(pairs):
    out = dict(pairs)
    check(len(out) == len(pairs), "Duplicate JSON member")
    return out


def roll_up(schedule, counts):
    check(len(schedule) == len(counts) == 244, "Incomplete schedule or count list")
    zeros = {key: [0] * 10 for key in ZERO_COUNTS}
    seen = {key: set() for key in zeros}
    widths = {10: 0, 20: 0}
    for i, (row, hist) in enumerate(zip(schedule, counts, strict=True)):
        check(type(row["pub_idx"]) is int and row["pub_idx"] == i, f"Schedule order at PUB {i}")
        width = 10 if row["kind"] == "1q" else 20
        widths[width] += 1
        check(isinstance(hist, dict) and bool(hist), f"Empty counts at PUB {i}")
        check(all(len(b) == width and set(b) <= {"0", "1"} and type(n) is int and n >= 0
                  for b, n in hist.items()), f"Count or bit width at PUB {i}")
        check(sum(hist.values()) == 2048, f"Shots at PUB {i}")
        label = row["condition_id"]
        if label in zeros:
            check(width == 10 and row["basis"] == "X", f"Ramsey basis at PUB {i}")
            check(row["block"] not in seen[label], f"Duplicate Ramsey block at PUB {i}")
            seen[label].add(row["block"])
            for b, n in hist.items():
                for slot, bit in enumerate(reversed(b)):
                    if bit == "0":
                        zeros[label][slot] += n
    check(widths == {10: 60, 20: 184}, "Register counts")
    check(all(s == set(range(5)) for s in seen.values()), "Missing Ramsey block")
    check(zeros == ZERO_COUNTS, "Marginals differ from the reviewed archive")
    return zeros


def read_cn01(repo):
    data = {}
    for name, expected in CN01_HASHES.items():
        path = repo / "docs" / "phase3" / f"correlated_noise_01_{name}.json"
        data[name] = json.loads(pinned(path, expected), parse_constant=reject_constant,
                                object_pairs_hook=unique_object)
    lock, raw = data["live_prereg_lock"], data["live_raw_counts"]
    locked, amended = data["live_analysis"], data["live_analysis_A3"]
    check(locked["job_id"] == amended["job_id"] == raw["job_id"] == "dbtp67dav06s73cfbsm0", "Job ID")
    for item in (locked, amended):
        check(item["prereg_lock_sha256"] == CN01_HASHES["live_prereg_lock"], "Lock reference")
        check(item["qpy_sha256"] == lock["qpy_sha256"], "Circuit digest reference")
    check(lock["shots_per_pub"] == 2048 and lock["total_pubs"] == 244, "Shot plan")
    check([v["slot_idx"] for v in lock["coupler_cohort"] if v["role"] == "train"]
          == COHORTS["locked_train"], "Locked training slots")
    check(amended["train_slots"] == COHORTS["A3_slots_descriptive_only"], "A3 slots")
    check(set(amended["fit_conditions"]).isdisjoint(ZERO_COUNTS), "Ramsey entered amended fit")
    for key, values in (("locked_train", locked["training_mean_curve_23conds"]),
                        ("all_slots", amended["ramsey_descriptive_mean"])):
        check([values[k] for k in ZERO_COUNTS] == REFERENCE[key], "Stored values changed")
    return roll_up(lock["pub_schedule"], raw["pub_counts"])


def summarize(zeros):
    rows = {}
    for idx, (condition, values) in enumerate(zeros.items()):
        row = {}
        for name, slots in COHORTS.items():
            hits = sum(values[k] for k in slots)
            denom = 2048 * 5 * len(slots)
            mean = float(Fraction(hits, denom))
            if name in REFERENCE:
                check(round(mean, 5) == REFERENCE[name][idx], "Stored summary mismatch")
            row[name] = {"zeros": hits, "observations": denom, "p0": mean}
        rows[condition] = row
    return rows


def probe_horus(root):
    """Run the inspected module with a fixed fake adapter. No package imports from the repo."""
    src = pinned(root / "src/horus/research/experiments.py", MODULE_SHA)
    with tempfile.TemporaryDirectory(prefix="horus-evidence-") as directory:
        base = Path(directory)
        circuit = base / "fixture.dna"
        circuit.write_text("synthetic fixture, never compiled", encoding="utf-8")
        tc = SimpleNamespace(available=True, simulator="FIXTURE_ONLY", python_version="fixture",
                             dnalang_version="fixture", dnalang_source="fixture", dnalang_revision="fixture-a")
        modules = {k: ModuleType(k) for k in ("horus", "horus.config", "horus.research",
                                             "horus.research.toolchain")}
        modules["horus"].__version__ = "fixture"
        modules["horus.config"].get_horus_home = lambda: base
        stub = modules["horus.research.toolchain"]
        stub.Toolchain = SimpleNamespace
        stub.discover = lambda: tc
        qasm = ('OPENQASM 3.0;\ninclude "stdgates.inc";\nqubit[2] q;\nbit[2] c;\n'
                'h q[0];\ncx q[0], q[1];\nc[0] = measure q[0];\nc[1] = measure q[1];\n')
        stub.run_dnalang = lambda t, op, *a: (0, qasm + "// " + t.dnalang_revision
                                             if op == "qasm" else t.payload, "", "fixture")
        mod = ModuleType("audited_horus_experiments")
        with patch.dict(sys.modules, modules):
            exec(compile(src, "pinned/experiments.py", "exec"), mod.__dict__)
            tests = {
                "valid": '{"00":489,"11":511}',
                "short_total": '{"00":489,"11":510}',
                "negative": '{"00":1001,"11":-1}',
                "empty": '{}',
                "boolean": '{"00":true,"11":999}',
                "fractional": '{"00":489.9,"11":511}',
                "duplicate_key": '{"00":2,"00":489,"11":511}',
                "invalid_bit": '{"00":489,"1X":511}',
                "mixed_width": '{"0":489,"11":511}',
                "non_json": 'bad-json',
            }
            outcomes, gaps = {}, []
            for label, payload in tests.items():
                tc.payload = payload
                result = mod.simulate(circuit, shots=1000, seed=7, toolchain=tc)
                outcomes[label] = result["status"]
                if label == "valid":
                    check(result["status"] == "completed", "Valid control failed")
                    baseline = result["experiment_id"]
                elif result["status"] == "completed":
                    gaps.append(label)
            check(outcomes["non_json"] == "failed", "Malformed control was accepted")
            tc.payload = tests["valid"]
            tc.dnalang_revision = "fixture-b"
            repeat = mod.rerun(baseline, toolchain=tc)
            return {"fixture_only": True, "horus_revision": HORUS_REV, "status_by_input": outcomes,
                    "invalid_counts_marked_completed": gaps,
                    "changed_compiler_and_qasm_marked_reproduced": repeat["reproduced"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--osiris-cli", type=Path, help="Check four archive files at the pinned revision")
    ap.add_argument("--horus", type=Path, help="Probe only the digest-pinned experiments.py in isolation")
    opt = ap.parse_args()
    zeros = read_cn01(opt.osiris_cli) if opt.osiris_cli else ZERO_COUNTS
    report = {"osiris_revision": OSIRIS_REV, "input": "pinned_raw_files" if opt.osiris_cli
              else "embedded_reduced_marginals", "ramsey": summarize(zeros),
              "scope": "Archived descriptive means only. No model fit or provider verification."}
    if opt.osiris_cli:
        report["validated_circuit_shots"] = 244 * 2048
    rc = 0
    if opt.horus:
        obs = report["probe"] = probe_horus(opt.horus)
        if obs["invalid_counts_marked_completed"] or obs["changed_compiler_and_qasm_marked_reproduced"]:
            rc = 2
    print(json.dumps(report, indent=2, allow_nan=False))
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, TypeError, IndexError) as err:
        print(f"CHECK FAILED: {err}", file=sys.stderr)
        sys.exit(1)
