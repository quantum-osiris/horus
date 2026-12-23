#!/usr/bin/env python3
"""Score one solver run on a generated circuit against the generator's planted peak.

Usage: score.py <run_dir> <meta.json> <solver: peak|hqp4>
Prints one JSON line: wall, status, Hamming distance (forward and reversed bit order),
and whatever confidence the solver logs (candidate: the selected trial's surrogate weight,
remaining CZ, summed local loss and readout kind; hqp4:
top1/top2 ratio of the emitted attempt, plus its excision stages). No bitstrings.
"""
import base64
import io
import json
import re
import sys
import zipfile
from pathlib import Path

SEP = "----- ENIGMA-SOLUTION-OUTPUT-BEGIN-a8c7f3e2-9d4b-4c5a-8f1e-2b6d3a4e5f7c -----"
run, meta_p, solver = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
meta = json.loads(meta_p.read_text())
want = meta["peaked_state"]
out = {"seed": meta["seed"], "solver": solver}
m = re.search(r"exit=(-?\d+) wall=([0-9.]+)s", (run / "run.txt").read_text())
out["exit"], out["wall_s"] = int(m.group(1)), float(m.group(2))
raw = (run / "stdout.bin").read_bytes().decode("utf-8", "replace")
got, info = None, {}
if SEP in raw:
    body = raw.split(SEP, 1)[1].split("-----", 1)[0].strip()
    zf = zipfile.ZipFile(io.BytesIO(base64.b64decode(body)))
    res = json.loads(zf.read("result.json"))
    info = json.loads(zf.read("solve_info.json")) if "solve_info.json" in zf.namelist() else {}
    out["status"] = res.get("status")
    got = res.get("peaked_state")
else:
    out["status"] = "no output"
if got:
    out["hamming_fwd"] = sum(a != b for a, b in zip(got, want)) + abs(len(got) - len(want))
    out["hamming_rev"] = sum(a != b for a, b in zip(got[::-1], want)) + abs(len(got) - len(want))
    out["correct"] = out["hamming_fwd"] == 0 or out["hamming_rev"] == 0
else:
    out["correct"] = False
if solver == "peak" and info.get("trials"):
    sel = info["trials"][info.get("selected_trial", 0)]
    out["peak_weight"] = sel.get("weight")
    out["remaining_cz"] = sel.get("remaining_cz")
    out["local_loss_sum"] = sel.get("local_loss_sum")
    out["readout"] = sel.get("readout")
    out["agreeing_trials"] = info.get("agreeing_trials")
    out["distinct_candidates"] = info.get("distinct_candidates")
if solver == "hqp4":
    atts = []
    for rj in sorted((run / "work").glob("a*/result.json")):
        r = json.loads(rj.read_text())
        st = []
        for s in r.get("stages", []):
            nm = s.get("name", "")
            if nm.endswith("applied") or nm.startswith("undo") or nm.startswith("p9"):
                st.append({k: s[k] for k in ("name", "kind", "centre", "win", "err", "cz", "cz_after", "error")
                           if k in s})
        atts.append({"attempt": rj.parent.name, "ratio": r.get("ratio"), "answer_from": r.get("answer_from"),
                     "mps_agrees": r.get("mps_agrees"), "stages": st})
    out["attempts"] = atts
    for k in ("ratio", "attempt", "attempts_run", "source"):
        if k in info:
            out[f"info_{k}"] = info[k]
print(json.dumps(out))
