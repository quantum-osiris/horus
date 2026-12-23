#!/usr/bin/env python3
"""Core-concentration calibration for generator v3: what the trained core reaches.

For each seed and layer-1 mode it runs the full ``hqp_gen.generate()`` with every core check
switched off (one attempt, no thresholds) and reports the exact per-cluster top-1
probability, the top1/top2 ratio, the zero-CZ collapse distance and how far the peak is
from the core's own input string. ``band`` trains layer 1 with theta kept in the band
(the generator's default); ``frozen`` freezes layer 1 at random in-band angles and trains
layer 2 only, as first specified. Generated circuits only; no sample circuit is read.

v2's version of this script (``--concentration`` tilts) is in commit e0eac8c.

Usage: python3 -I calib_concentration.py [--seeds 401-403] [--modes band,frozen] [--json out.json]
"""
import argparse
import json
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqp_gen as G  # noqa: E402


def seeds_arg(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    return out


def core_stats(n: int, k: int, seed: int, mode: str, eps: float) -> dict:
    t0 = time.time()
    _, meta, _ = G.generate(n=n, seed=seed, n_clusters=k, core_l1=mode, mask_eps=(eps, eps), attempts=1,
                            min_cluster_p=0.0, min_ratio=0.0, min_collapse=0)
    tau_a = meta["mirror_blocks"][0]["tau"]
    tau_b = meta["mirror_blocks"][1]["tau"]
    mask = meta["prep_x_mask"]
    relabelled_input = ["0"] * n
    for c in range(n):                       # the core's input bit on wire c, carried through block B
        relabelled_input[tau_b[c]] = mask[tau_a[c]]
    answer = meta["answer_q0_left"]
    return {"seed": seed, "mode": mode, "mask_eps": eps, "seconds": round(time.time() - t0, 1),
            "top1": meta["exact_top1_probability"], "ratio": meta["exact_top1_top2_ratio"],
            "cluster_top1": [c["top1"] for c in meta["clusters"]],
            "cluster_ratio": [c["ratio"] for c in meta["clusters"]],
            "cluster_target_is_peak": [c["target_is_peak"] for c in meta["clusters"]],
            "zero_cz_collapse_hamming": meta["zero_cz_collapse_hamming"],
            "zero_cz_full_circuit_hamming": meta["zero_cz_full_circuit_hamming"],
            "hamming_peak_vs_input_string": sum(a != b for a, b in zip(answer, relabelled_input)),
            "mask_free_hamming": meta.get("mask_free_hamming"), "mask_free_certified": meta.get("mask_free_certified")}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=52)
    ap.add_argument("--clusters", type=int, default=4)
    ap.add_argument("--seeds", default="401-403")
    ap.add_argument("--modes", default="band,frozen")
    ap.add_argument("--mask-eps", type=float, default=0.3)
    ap.add_argument("--json", help="write every row here")
    a = ap.parse_args()
    rows = []
    for mode in a.modes.split(","):
        for s in seeds_arg(a.seeds):
            rows.append(core_stats(a.n, a.clusters, s, mode, a.mask_eps))
            print(json.dumps(rows[-1]), file=sys.stderr, flush=True)
    print("| layer 1 | cluster top-1, median (range) | cluster top1/top2, median (range) "
          "| 52-qubit top-1 | 52-qubit top1/top2 | zero-CZ collapse (bits) | peak vs input string (bits) |")
    print("|---|---|---|---|---|---|---|")
    for mode in a.modes.split(","):
        r = [x for x in rows if x["mode"] == mode]
        ct = [p for x in r for p in x["cluster_top1"]]
        cr = [p for x in r for p in x["cluster_ratio"]]
        print(f"| {mode} | {statistics.median(ct):.3f} ({min(ct):.3f}–{max(ct):.3f}) "
              f"| {statistics.median(cr):.1f} ({min(cr):.1f}–{max(cr):.1f}) "
              f"| {min(x['top1'] for x in r):.3g}–{max(x['top1'] for x in r):.3g} "
              f"| {min(x['ratio'] for x in r):.2f}–{max(x['ratio'] for x in r):.2f} "
              f"| {min(x['zero_cz_collapse_hamming'] for x in r)}–{max(x['zero_cz_collapse_hamming'] for x in r)} "
              f"| {min(x['hamming_peak_vs_input_string'] for x in r)}–"
              f"{max(x['hamming_peak_vs_input_string'] for x in r)} |")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
