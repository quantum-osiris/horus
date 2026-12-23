#!/usr/bin/env python3
"""Set each mirror block's masking angle so the published solver's excision model error at
the planted block lands in a target band.

For one seed, and for block A and block B separately, it searches the masking angle
(``hqp_gen.py --mask-eps A B``): each probe generates the seed's calibration-only circuit
(same blocks, masking sites, couples and gauge as the trained circuit; only the core's angles
differ, and ``--measure`` re-checks the trained circuit itself), then runs the solver's own
``mkred_multi.py`` at the generator's planted centre and tau with a fixed window (the
solver's default module window, 1200) and reads the model error it reports. The search is
a grid scan with refinement where the error crosses the band (see ``search``): the error
is steep, and it jumps.

Generated circuits only: never point this at the held-out sample circuits.

Usage:
    HQP4_SRC=.../solutions/level-4 HQP4_ENV=<rebuilt env> \\
        calib_residual.py --seed 301 --target 7.07e-5 --json out.json [--band 1.414] [--window 1200] \\
        [-- extra hqp_gen.py arguments]
    ... calib_residual.py --measure circuit.qasm circuit_meta.json --json out.json
"""
from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

GEN = Path(__file__).resolve().parent.parent / "generator" / "hqp_gen.py"
FLOOR = 1e-12            # below this the solver's truncation stripped the residual completely


def measure(qasm: Path, meta: dict, letter: str, window: int, hqp4: Path, py: Path, d: Path) -> dict:
    """The solver's mkred_multi.py on one planted block of a circuit: verdict and model error."""
    blk = next(b for b in meta["mirror_blocks"] if b["name"] == f"block_{letter.lower()}")
    census = d / f"census_{letter}.json"
    census.write_text(json.dumps({"blocks": [{"centre": blk["centre"], "tau": blk["tau"], "method": "planted"}]}))
    env = {"PATH": "/usr/bin:/bin", "HOME": str(d), "TMPDIR": str(d),
           "WINNER_SRC": str(hqp4 / "winner"), "PYTHONPATH": str(hqp4 / "winner"),
           "PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1",
           "OMP_NUM_THREADS": "8", "OPENBLAS_NUM_THREADS": "8", "MKL_NUM_THREADS": "8",
           "EXC_MAX_DIST": "1500", "MKRED_MAX_ERR": "0.1", "MKRED_BUDGET": "900", "SYNCD_BUDGET_S": "900"}
    t0 = time.time()
    r = subprocess.run(["unshare", "-rn", str(py), str(hqp4 / "mkred_multi.py"), str(qasm.resolve()),
                        str(census), str(d / f"red_{letter}"), f"{blk['centre']}:{window}"],
                       cwd=hqp4, env=env, capture_output=True, text=True, timeout=1800)
    log = r.stdout + r.stderr
    out = {"block": letter, "eps": meta["params"]["mask_eps"]["AB".index(letter)],
           "eps_pair": meta["params"]["mask_eps"], "centre": blk["centre"], "window": window,
           "seconds": round(time.time() - t0, 1), "exit": r.returncode,
           "masking_light_cones": [s["light_cone"] for s in blk["masking_sites"]]}
    m = re.search(r"(EXCISED|REJECTED) model_err (\S+) cz (\S+) resid_gates (\S+)", log)
    if m:
        out["verdict"] = m.group(1)
        for k, v in zip(("model_err", "cz_excised", "resid_gates"), m.groups()[1:]):
            out[k] = None if v == "None" else (float(v) if k == "model_err" else int(v))
    if "did not decode" in log:
        out["verdict"] = "NO_DECODE"
    return out


def probe(work: Path, seed: int, eps: tuple[float, float], letter: str, window: int, gen_args: list[str],
          hqp4: Path, py: Path) -> dict:
    """Generate the seed's calibration-only circuit at these angles and measure one block."""
    d = Path(tempfile.mkdtemp(dir=work, prefix=f"s{seed}_{letter}_"))
    try:
        stem = d / "c"
        subprocess.run([sys.executable, "-I", str(GEN), "--n", "52", "--seed", str(seed), "--calibration-only",
                        "--mask-eps", f"{eps[0]:.6g}", f"{eps[1]:.6g}", "--out", str(stem), *gen_args],
                       check=True, capture_output=True, text=True)
        meta = json.loads((d / "c_meta.json").read_text())
        return measure(d / "c.qasm", meta, letter, window, hqp4, py, d)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def search(letter: str, start: float, target: float, band: float, steps: int, run) -> tuple[float, list[dict]]:
    """Grid scan, then refinement where the error crosses the band.

    The model error is neither continuous nor monotonic in the angle: the solver's SVD
    truncation keeps or drops whole singular values, so the error jumps (on seed 301,
    block B: 2.7e-7 at 0.0955 rad, 2.2e-4 at 0.0960 rad) and the band can fall inside a
    jump. A bisection stalls there, so the search scans 17 angles from 0.05 to 0.6 rad, then
    six angles inside each of the two crossings nearest the band, then six around the best
    point. It stops at the first angle in the band, else returns the angle whose error is
    nearest the target in log scale. ``start`` and ``steps`` are kept for the CLI only.
    """
    lo_t, hi_t = target / band, target * band
    rows: list[dict] = []
    seen: dict[float, float] = {}

    def ev(eps: float) -> bool:
        eps = float(f"{eps:.6g}")
        if eps in seen:
            return lo_t <= seen[eps] <= hi_t
        r = run(eps)
        rows.append(r)
        err = r.get("model_err")
        err = math.inf if err is None or r.get("verdict") != "EXCISED" else err
        seen[eps] = err
        print(f"  block {letter} eps {eps:.5f} -> model_err {err:.3g} ({r.get('verdict')})", file=sys.stderr,
              flush=True)
        return lo_t <= err <= hi_t

    def dist(err: float) -> float:
        return abs(math.log(max(err, FLOOR) / target)) if math.isfinite(err) else math.inf

    def best() -> float:
        return min(seen, key=lambda e: dist(seen[e]))

    for i in range(17):
        if ev(0.05 * 12.0 ** (i / 16)):
            return best(), rows
    grid = sorted(seen)
    crossings = [(a, b) for a, b in zip(grid, grid[1:])
                 if (seen[a] < lo_t and seen[b] > hi_t) or (seen[a] > hi_t and seen[b] < lo_t)]
    crossings.sort(key=lambda ab: min(dist(seen[ab[0]]), dist(seen[ab[1]])))
    for a, b in crossings[:2]:
        for j in range(1, 7):
            if ev(a * (b / a) ** (j / 7)):
                return best(), rows
    e0 = best()
    for f in (0.96, 0.98, 0.99, 1.01, 1.02, 1.04):
        if ev(e0 * f):
            return best(), rows
    return best(), rows


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--seed", type=int)
    ap.add_argument("--target", type=float, help="target model error (geometric centre of the band)")
    ap.add_argument("--measure", nargs=2, metavar=("QASM", "META"),
                    help="only measure both planted blocks of an existing circuit")
    ap.add_argument("--band", type=float, default=math.sqrt(2.0), help="accept target/band .. target*band")
    ap.add_argument("--window", type=int, default=1200)
    ap.add_argument("--start", type=float, default=0.15)
    ap.add_argument("--steps", type=int, default=10)
    ap.add_argument("--work", default=None, help="scratch directory (default: a new temp dir)")
    ap.add_argument("--json", required=True)
    ap.add_argument("gen_args", nargs="*", help="extra hqp_gen.py arguments, after --")
    a = ap.parse_args()
    hqp4 = Path(os.environ["HQP4_SRC"]) / "hqp4"
    py = Path(os.environ["HQP4_ENV"]) / "pp" / "bin" / "python"
    work = Path(a.work or tempfile.mkdtemp(prefix="calib_residual_"))
    work.mkdir(parents=True, exist_ok=True)
    if a.measure:
        meta = json.loads(Path(a.measure[1]).read_text())
        d = Path(tempfile.mkdtemp(dir=work, prefix="measure_"))
        try:
            rows = [measure(Path(a.measure[0]), meta, letter, a.window, hqp4, py, d) for letter in "AB"]
        finally:
            shutil.rmtree(d, ignore_errors=True)
        Path(a.json).write_text(json.dumps({"seed": meta["seed"], "window": a.window, "blocks": rows}, indent=1) + "\n")
        print(json.dumps({"seed": meta["seed"], "mask_eps": meta["params"]["mask_eps"],
                          "model_err": [r.get("model_err") for r in rows], "verdict": [r.get("verdict") for r in rows]}))
        return 0
    if a.seed is None or a.target is None:
        ap.error("--seed and --target are required unless --measure is given")
    eps = [a.start, a.start]
    rows: list[dict] = []
    for i, letter in enumerate("AB"):
        def run(e: float, i=i, letter=letter) -> dict:
            pair = list(eps)
            pair[i] = e
            return probe(work, a.seed, (pair[0], pair[1]), letter, a.window, a.gen_args, hqp4, py)
        eps[i], got = search(letter, a.start, a.target, a.band, a.steps, run)
        rows += got
    final = [probe(work, a.seed, (eps[0], eps[1]), letter, a.window, a.gen_args, hqp4, py) for letter in "AB"]
    res = {"seed": a.seed, "target": a.target, "band": [a.target / a.band, a.target * a.band],
           "window": a.window, "mask_eps": eps, "final": final, "search": rows,
           "in_band": all(f.get("verdict") == "EXCISED" and f.get("model_err") is not None
                          and a.target / a.band <= f["model_err"] <= a.target * a.band for f in final)}
    Path(a.json).write_text(json.dumps(res, indent=1) + "\n")
    print(json.dumps({"seed": a.seed, "target": a.target, "mask_eps": [round(x, 5) for x in eps],
                      "model_err": [f.get("model_err") for f in final], "in_band": res["in_band"]}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
