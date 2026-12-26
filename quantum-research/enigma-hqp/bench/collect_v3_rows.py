"""Collect the v3 benchmark's case directories into one JSONL row per case, and print markdown tables.

Usage: python3 -I collect_v3_rows.py <cases root> <rows.jsonl> [<regenerated metas dir>]

A case directory is what run_v3_case.sh writes (calib.json, measure.json, circuit_meta.json, both
score files, the solvers' run directories, and trace.json when trace_provenance.py succeeded).
Rows hold numbers only: no label, no answer, no QASM. The optional third argument is the output
directory of a regeneration check; it fills fields a later generator added (mask_free_*) for
cases generated before them.
"""
import json
import math
import re
import sys
from pathlib import Path

root = Path(sys.argv[1]); out = Path(sys.argv[2])
regen = Path(sys.argv[3]) if len(sys.argv) > 3 else None   # regenerated metas, for fields added later


def load(p):
    return json.loads(p.read_text()) if p.exists() else None


def regime(name):
    return "B160" if name.startswith("B_core160") else name.split("_", 1)[0]


rows = []
for case in sorted(p for p in root.iterdir() if p.is_dir() and (p / "circuit_meta.json").exists()):
    meta = load(case / "circuit_meta.json"); cal = load(case / "calib.json"); mea = load(case / "measure.json") or {}
    if "mask_free_hamming" not in meta and regen and (regen / f"{case.name}_meta.json").exists():
        newer = load(regen / f"{case.name}_meta.json")
        for k in ("mask_free_hamming", "mask_free_label_probability", "mask_free_certified"):
            meta[k] = newer.get(k)
    row = {"case": case.name, "regime": regime(case.name), "seed": meta["seed"],
           "target_model_err": cal["target"], "mask_eps": meta["params"]["mask_eps"],
           "extra_core_cz": meta["params"]["extra_core_cz"], "core_cz": meta["core"]["cz"],
           "gates": meta["counts"]["total_gates"], "cz": meta["counts"]["cz"],
           "calib_in_band": cal["in_band"], "calib_probes": len(cal.get("search", [])),
           "calib_proxy_model_err": [f.get("model_err") for f in cal.get("final", [])] or None,
           "planted_centre": [b.get("centre") for b in mea.get("blocks", [])],
           "planted_centre_model_err": [b.get("model_err") for b in mea.get("blocks", [])] or None,
           "planted_centre_verdict": [b.get("verdict") for b in mea.get("blocks", [])] or None,
           "exact_top1": meta["exact_top1_probability"], "exact_top2": meta["exact_top2_probability"],
           "exact_ratio": meta["exact_top1_top2_ratio"],
           "cluster_top1": [round(c["top1"], 4) for c in meta["clusters"]],
           "collapse_core": meta["zero_cz_collapse_hamming"],
           "collapse_literal": meta["zero_cz_full_circuit_hamming"],
           "mask_free_hamming": meta.get("mask_free_hamming"),
           "mask_free_label_probability": meta.get("mask_free_label_probability"),
           "mask_free_certified": meta.get("mask_free_certified")}
    s = load(case / "score_peak.json")
    if s:
        row["peak"] = {k: s.get(k) for k in ("exit", "wall_s", "status", "hamming_fwd", "hamming_rev", "correct",
                                             "remaining_cz", "readout", "peak_weight", "local_loss_sum",
                                             "agreeing_trials", "distinct_candidates")}
    s = load(case / "score_hqp4.json")
    if s:
        h = {k: s.get(k) for k in ("exit", "wall_s", "status", "hamming_fwd", "hamming_rev", "correct")}
        h["attempts"] = []
        for a in s.get("attempts") or []:
            st = a.get("stages", [])
            h["attempts"].append({
                "attempt": a.get("attempt"), "ratio": a.get("ratio"), "answer_from": a.get("answer_from"),
                "undo_cz_after": next((x.get("cz_after") for x in st if x.get("name") == "undo+fold"), None),
                "rounds": [{k: x.get(k) for k in ("kind", "centre", "win", "err")}
                           for x in st if x.get("name", "").endswith("applied")],
                "readout": [{k: x.get(k) for k in ("name", "centre", "cz")}
                            for x in st if not x.get("name", "").endswith("applied") and x.get("name") != "undo+fold"]})
        route = case / "hqp4" / "work" / "a1_v3" / "route.log"
        if route.exists():
            txt = route.read_text()
            m = re.search(r"p9solve: .*?cz=(\d+).*?secs=([\d.]+)(?:, termination=([\w-]+))?", txt)
            if m:
                h["p9solve"] = {"cz": int(m.group(1)), "secs": float(m.group(2)), "termination": m.group(3)}
            m = re.search(r"total ([\d.]+) s", txt)
            h["solver_total_s"] = float(m.group(1)) if m else None
        so = case / "hqp4" / "stdout.bin"
        if so.exists():
            txt = so.read_bytes().decode("utf-8", "replace")
            m = re.search(r"EMIT \(([^)]*)\)", txt)
            h["emit"] = m.group(1) if m else None          # "final" or "no candidate: placeholder"
            m = re.search(r"\+\s*([\d.]+)s\] EMIT", txt)
            h["emit_at_s"] = float(m.group(1)) if m else None
        for sc in sorted(case.glob("score_hqp4_cap*.json")):   # reruns with another time cap
            cap = int(sc.stem.rsplit("cap", 1)[1])
            r2 = load(sc) or {}
            x = {k: r2.get(k) for k in ("exit", "wall_s", "status", "hamming_fwd", "correct")}
            d2 = case / f"hqp4_cap{cap}"
            t2 = (d2 / "work" / "a1_v3" / "route.log")
            if t2.exists():
                m = re.search(r"p9solve: .*?cz=(\d+).*?secs=([\d.]+)(?:, termination=([\w-]+))?", t2.read_text())
                if m:
                    x["p9solve"] = {"cz": int(m.group(1)), "secs": float(m.group(2)), "termination": m.group(3)}
            if (d2 / "stdout.bin").exists():
                m = re.search(r"EMIT \(([^)]*)\)", (d2 / "stdout.bin").read_bytes().decode("utf-8", "replace"))
                x["emit"] = m.group(1) if m else None
            h.setdefault("reruns", {})[cap] = x
        t = load(case / "trace.json")
        if t:
            h["readout_cz_by_role"] = t.get("final_cz"); h["leaked_cz"] = t.get("leaked_cz")
            h["solver_added_cz"] = t.get("solver_added_cz")
        row["hqp4"] = h
    # deletion bound: each cluster has mask_sites rotations per block; ||rot - I|| = 2 sin(|eps|/4)
    sites = meta["params"]["mask_sites"]
    delta = sites * sum(2 * math.sin(abs(x) / 4) for x in row["mask_eps"])
    margins = [(math.sqrt(c["top1"]) - math.sqrt(c["top2"])) / math.sqrt(2) for c in meta["clusters"]]
    row["mask_delete_bound"] = {"delta": delta, "min_margin": min(margins), "certified": delta < min(margins)}
    me, tg = row["planted_centre_model_err"], row["target_model_err"]
    row["trained_in_band"] = (None if not me or tg is None or None in me else
                              all(tg / 2 ** 0.5 <= x <= tg * 2 ** 0.5 for x in me))
    rows.append(row)

out.write_text("".join(json.dumps(r) + "\n" for r in rows))


def e(x):
    return "—" if x is None else f"{x:.2g}"


for reg in sorted({r["regime"] for r in rows}):
    print(f"\n### {reg}\n")
    print("| Seed | target | mask eps A / B | measure_D A / B (planted) | in band | top-1 | ratio | mask-free H "
          "| candidate s / H / CZ left / readout | hqp4-v7 s / H / applied errors / readout CZ |")
    print("|---|---|---|---|---|---|---|---|---|---|")
    for r in (x for x in rows if x["regime"] == reg):
        p, h = r.get("peak") or {}, r.get("hqp4") or {}
        att = (h.get("attempts") or [{}])[-1] if h.get("attempts") else {}
        errs = ", ".join(e(x["err"]) for x in att.get("rounds", [])) or "—"
        rd = (h.get("readout_cz_by_role") or {})
        lk = sum(rd.values()) - rd.get("CORE", 0) - rd.get("NEW", 0)
        rd_s = (f"{sum(rd.values())} ({rd.get('CORE', 0)} core, {lk} leaked, {rd.get('NEW', 0)} new)" if rd else
                str((h.get("p9solve") or {}).get("cz", "—")))
        hq = f"{h.get('wall_s')} / {h.get('hamming_fwd')}"
        if h.get("emit") and h["emit"] != "final":
            hq = f"{h.get('wall_s')} / timeout, {h['emit']} (H {h.get('hamming_fwd')})"
        for cap, x in sorted((h.get("reruns") or {}).items()):
            hq += f"; cap {cap}: {x.get('wall_s')} / {x.get('hamming_fwd')}"
        mf = (r.get("mask_free_hamming") or {}).get("AB", "—")
        me = r.get("planted_centre_model_err") or [None, None]
        me = [x if x is not None else None for x in me]
        tgt = "fixed" if r["target_model_err"] is None else f"{r['target_model_err']:.2g}"
        ib = {True: "yes", False: "no", None: "—"}[r["trained_in_band"]]
        print(f"| {r['seed']} | {tgt} | {r['mask_eps'][0]:.4f} / {r['mask_eps'][1]:.4f} "
              f"| {e(me[0])} / {e(me[1])} | {ib} | {r['exact_top1']:.3f} "
              f"| {r['exact_ratio']:.1f} | {mf} "
              f"| {p.get('wall_s')} / {p.get('hamming_fwd')} / {p.get('remaining_cz')} / {p.get('readout')} "
              f"| {hq} / {errs} / {rd_s} |")
