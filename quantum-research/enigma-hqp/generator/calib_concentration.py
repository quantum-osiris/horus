#!/usr/bin/env python3
"""Core-concentration calibration: ideal top1/top2, top-1 probability and certificate bound.

Replays the first draws of hqp_gen.generate() (partition, X-prep string, both involutions,
core) for each seed and concentration, and computes the core's exact peak. Those draws come
before every block, couple and masking draw, so the numbers equal what the full generator
records for the same seed. Generated circuits only; no sample circuit is read.

Usage: python3 -I calib_concentration.py [--seeds 101-108,201-205] [--conc 0.09,0.10,0.11,0.12]
"""
import argparse
import json
import math
import statistics
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import hqp_gen as G  # noqa: E402


def seeds_arg(text: str) -> list[int]:
    out: list[int] = []
    for part in text.split(","):
        lo, _, hi = part.partition("-")
        out.extend(range(int(lo), int(hi or lo) + 1))
    return out


def core_stats(n: int, seed: int, conc: float, core_cz: int, max_cluster: int) -> dict:
    rng = np.random.default_rng(seed)
    clusters = G.partition(n, max_cluster, rng)
    mask = [int(x) for x in rng.integers(0, 2, size=n)]
    tau_a, _tau_b = G.random_involution(n, rng), G.random_involution(n, rng)
    core_in = [0] * n
    for wq in range(n):
        core_in[tau_a[wq]] = mask[wq]
    core = G.build_core(n, core_cz, rng, conc, clusters)
    ideal = [G.ugate(q, G.X_PARAMS, "X") for q in range(n) if core_in[q]] + core
    peak, p1, p2, ratio = G.exact_peak(n, ideal)
    return {"seed": seed, "conc": conc, "p1": p1, "p2": p2, "ratio": ratio,
            "bound": (math.sqrt(p1) - math.sqrt(p2)) / math.sqrt(2.0),
            "peak_is_input": peak == "".join(map(str, core_in))}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--n", type=int, default=52)
    ap.add_argument("--seeds", default="101-108,201-205")
    ap.add_argument("--conc", default="0.09,0.10,0.11,0.12")
    ap.add_argument("--core-cz", type=int, default=97)
    ap.add_argument("--max-cluster", type=int, default=18)
    ap.add_argument("--json", help="write every row here")
    a = ap.parse_args()
    rows = [core_stats(a.n, s, float(c), a.core_cz, a.max_cluster)
            for c in a.conc.split(",") for s in seeds_arg(a.seeds)]
    print("| concentration | top1/top2 median (range) | top1 probability | bound median | peak = input |")
    print("|---|---|---|---|---|")
    for c in a.conc.split(","):
        r = [x for x in rows if x["conc"] == float(c)]
        q = [x["ratio"] for x in r]
        print(f"| {c} | {statistics.median(q):.1f} ({min(q):.1f}–{max(q):.1f}) "
              f"| {min(x['p1'] for x in r):.2f}–{max(x['p1'] for x in r):.2f} "
              f"| {statistics.median(x['bound'] for x in r):.3f} "
              f"| {sum(x['peak_is_input'] for x in r)}/{len(r)} |")
    if a.json:
        Path(a.json).write_text(json.dumps(rows, indent=1) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
