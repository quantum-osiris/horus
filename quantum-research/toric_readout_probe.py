#!/usr/bin/env python3
"""Read-only exploratory replay for Logical-loops-replication.zip (v2).

Python 3.10+, standard library. Run with --self-test or pass the original ZIP.
No archive modules are imported or extracted. The digest pins this copy, not its
provider. Outputs are empirical diagnostics, not tests of quantum interference.
"""
import argparse
import csv
import hashlib
import io
import itertools
import json
import math
import sys
import zipfile
from collections import Counter
from pathlib import Path

PIN = "44e17fde679f1b7d7a0aa9274f2d2f01533811e37cc22ec79e9d4c0084ed26b9"
PAIRS = ("tor_line_even", "tor_line_odd", "tor_bent_even", "tor_bent_odd")
FAULT = "tor_fault_y"
CASES = tuple(p + s for p in PAIRS for s in ("_x", "_y")) + ("tor_pi_even", "tor_pi_odd", FAULT)
WIDTH = 19
N_DATA = 18
FAULT_BIT = 2
ROLES = tuple(itertools.permutations(range(WIDTH), 2))


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(blob):
    return hashlib.sha256(blob).hexdigest()


def unique_fields(pairs):
    check(len({k for k, _ in pairs}) == len(pairs), "Duplicate JSON key")
    return dict(pairs)


def parse(blob):
    return json.loads(blob, object_pairs_hook=unique_fields)


def histogram(raw, shots):
    check(type(raw) is dict and len(raw) > 0, "Missing counts")
    result = Counter()
    for key, count in raw.items():
        check(len(key) == WIDTH and set(key) <= {"0", "1"}, "Invalid 19-bit word")
        check(type(count) is int and count > 0, "Invalid multiplicity")
        result[int(key, 2)] += count
    check(sum(result.values()) == shots, "Shot mismatch")
    return result


def read_bundle(path):
    with path.open("rb") as stream:
        blob = stream.read(1_000_001)
    check(len(blob) <= 1_000_000 and sha(blob) == PIN, "Expected the exact original v2 ZIP")
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        check(len(z.namelist()) == len(set(z.namelist())), "Duplicate ZIP member")
        plan_bytes = z.read("hardware/plan.json")
        plan = parse(plan_bytes)
        records = [r for r in plan["records"] if r["study"] == "torus"]
        schedule = {r["case"]: r for r in records}
        rows = list(csv.DictReader(io.StringIO(z.read("jobs.csv").decode())))
        jobs = {r["case"]: r for r in rows}
        check(len(rows) == len(records) == len(CASES) and set(jobs) == set(schedule) == set(CASES),
              "Unexpected set of settings")
        manifest = sha(z.read("baseline/torus/build/manifest.json"))
        panels = {"cpu": {}, "quantum": {}}
        ids = set()
        for name in CASES:
            job, ref = jobs[name], schedule[name]
            build = "baseline/torus/build/" + name
            qasm = z.read(build + ".qasm")
            check(sha(qasm) == ref["qasm"] == job["qasm_sha256"], "QASM digest mismatch")
            check(sha(z.read(build + ".dna")) == ref["source"], "Source digest mismatch")
            measured = [s.strip() for s in qasm.decode().splitlines() if "measure" in s]
            check(measured == [f"c[{b}] = measure q[{b}];" for b in range(WIDTH)], "Map mismatch")
            for dev, prefix, label, n in (("cpu", "baseline/torus/cloud/", "cpu", 32768),
                                           ("quantum", "hardware/torus/", "qpu", 1000)):
                body = z.read(prefix + name + ".json")
                r = parse(body)
                jid = r["job_id"]
                check(jid == job[label + "_job"] and jid and jid not in ids, "Invalid job binding")
                ids.add(jid)
                check(r["case"] == name and r["device"] == dev and r["status"] == "COMPLETED",
                      "Wrong case, device label or status")
                check(r["width"] == ref["width"] == WIDTH and r["shots"] == int(job[label + "_shots"]) == n,
                      "Invalid width or shot declaration")
                check(r["tags"]["qasm"] == ref["qasm"] and r["manifest"] == ref["manifest"] == manifest,
                      "Input reference mismatch")
                if dev == "cpu":
                    check(sha(body) == ref["baseline_sha256"] and jid == ref["baseline_job"],
                          "Wrong baseline")
                else:
                    check(r["tags"]["plan"] == sha(plan_bytes) and n == plan["shots_per_case"],
                          "Plan mismatch")
                panels[dev][name] = histogram(r["counts"], n)
        return panels


def recovery(panel):
    # A 19-bit wire permutation has only two relevant roles here. All data
    # bits except the injected fault must be zero. The ancilla is unconstrained.
    totals = Counter()
    independent = unrestricted = shots = 0
    for name, h in panel.items():
        row = {}
        for ancilla, fault in ROLES:
            word = (1 << fault) if name == FAULT else 0
            row[ancilla, fault] = h[word] + h[word | (1 << ancilla)]
        totals.update(row)
        independent += max(row.values())
        # A bijection of the full word alphabet maps at most two source
        # words into the two accepted words. This optimum is attainable.
        unrestricted += sum(n for _, n in h.most_common(2))
        shots += sum(h.values())
    declared = totals[N_DATA, FAULT_BIT]
    fixed = max(totals.values())
    check(declared <= fixed <= independent <= unrestricted <= shots, "Non-nested match bounds")
    return dict(shots=shots, declared=declared, best_shared_wire_permutation=fixed,
                best_per_case_wire_permutation=independent,
                best_per_case_bijection_of_words=unrestricted)


def marginals(h, width):
    return [sum(n for word, n in h.items() if word & (1 << i)) for i in range(width)]


def pair_scores(panel, width, sort_bits=False, power=1):
    # Exact integer L1 or squared-L2 costs. Common divisor converts to mean
    # per-position probability differences or squared differences.
    ns = {sum(panel[p + s].values()) for p in PAIRS for s in ("_x", "_y")}
    check(len(ns) == 1, "Require balanced cases")
    shots = ns.pop()
    def vector(name):
        v = marginals(panel[name], width)
        return sorted(v) if sort_bits else v
    x = [vector(p + "_x") for p in PAIRS]
    y = [vector(p + "_y") for p in PAIRS]
    matrix = [[sum(abs(i-j)**power for i, j in zip(u, v)) for v in y] for u in x]
    scores = [sum(matrix[i][j] for i, j in enumerate(perm))
              for perm in itertools.permutations(range(len(PAIRS)))]
    assigned = scores[0]  # itertools yields the identity first
    norm = len(PAIRS) * width * shots**power
    return dict(cost_matrix=matrix, assigned=assigned, best_other=min(scores[1:]),
                divisor=norm, assigned_mean=assigned/norm, best_other_mean=min(scores[1:])/norm,
                lower_cost=sum(d < assigned for d in scores),
                tied_including_assigned=scores.count(assigned), assignments=len(scores))


def summarize(panel):
    def zero(name):
        h = panel[name]
        return sum(n for word, n in h.items() if word < (1 << N_DATA)) / sum(h.values())
    return dict(return_bounds=recovery(panel),
                bent_odd_minus_even_y=zero("tor_bent_odd_y") - zero("tor_bent_even_y"),
                pairing={f"{w}_{'sorted' if s else 'indexed'}_{'L1' if k==1 else 'L2_squared'}":
                         pair_scores(panel, w, s, k) for w in (18, 19) for s in (False, True) for k in (1, 2)})


def crossed_score(table):
    """One prospective day of 4 circuits x 4 placements x 2 bases, balanced shots.

    Each cell is a tuple of 18 one-counts. Distances are L1 on marginals.
    Historical measurements lack this design. Only synthetic examples use it.
    """
    idx = range(4)
    check(set(table) == set(itertools.product(idx, idx, "xy")), "Incomplete crossed design")
    for v in table.values():
        check(len(v) == N_DATA and all(type(m) is int and 0 <= m <= 1000 for m in v),
              "Invalid cell in 1000-shot design")
    def dist(x, y):
        return sum(abs(i-j) for i, j in zip(x, y))
    same_layout = same_circuit = 0
    for c, layout in itertools.product(idx, repeat=2):
        x = table[c, layout, "x"]
        same_layout += sum(dist(x, table[other, layout, "y"]) for other in idx if other != c)
        same_circuit += sum(dist(x, table[c, other, "y"]) for other in idx if other != layout)
    return (same_layout - same_circuit) / (48 * N_DATA * 1000)


def crossed_controls():
    # Synthetic one-counts from 1000 trials per cell. Each distinct profile
    # raises a different bit by 100 counts. The scale is a fixture parameter.
    values = {}
    for mechanism in ("circuit", "layout", "flat"):
        cells = {}
        for c, layout, basis in itertools.product(range(4), range(4), "xy"):
            tag = {"circuit": c, "layout": layout, "flat": -1}[mechanism]
            cells[c, layout, basis] = [500 + 100 * (j == tag) for j in range(N_DATA)]
        values[mechanism] = crossed_score(cells)
    check(values["circuit"] == 1/90 and values["layout"] == -1/90 and values["flat"] == 0,
          "Crossed-design polarity check")
    return values


def planning():
    # Conditional design sensitivity for independent, identically distributed days.
    def tail(p):
        return sum(math.comb(20, j) * p**j * (1-p)**(20-j) for j in range(15, 21))
    return {"days": 20, "wins": 15, "one_tail_at_half": tail(.5),
            "power_if_direction_wins_80pct_of_days": tail(.8)}


def self_test():
    crossed_controls()
    ideal = {c: Counter({w: 5, w | (1 << 18): 3}) for c in CASES
             for w in [4 if c == FAULT else 0]}
    check(recovery(ideal)["declared"] == 88, "Known word control")
    check(pair_scores(ideal, 18)["tied_including_assigned"] == 24, "Flat control")
    flip = {c: Counter({int(f"{w:019b}"[::-1], 2): n for w, n in h.items()})
            for c, h in ideal.items()}
    a = recovery(flip)
    check(a["declared"] < 88 == a["best_shared_wire_permutation"], "Reversal control")
    flip[CASES[0]] = ideal[CASES[0]]
    b = recovery(flip)
    check(b["best_shared_wire_permutation"] < 88 == b["best_per_case_wire_permutation"],
          "Setting-specific permutation control")
    check(recovery({"toy": Counter({i: 1 for i in range(16)})})["best_per_case_bijection_of_words"] == 2,
          "Diffuse control")
    fixture = {p + s: Counter({0: 8-i, 1: i+1}) for i, p in enumerate(PAIRS) for s in ("_x", "_y")}
    check(pair_scores(fixture, 18)["assigned"] == 0 < pair_scores(fixture, 18)["best_other"],
          "Separable matching control")
    fixture[PAIRS[0]+"_y"], fixture[PAIRS[1]+"_y"] = fixture[PAIRS[1]+"_y"], fixture[PAIRS[0]+"_y"]
    check(pair_scores(fixture, 18)["best_other"] == 0 < pair_scores(fixture, 18)["assigned"],
          "Pair-swap control")
    for bad in ({"0": 1}, {"0"*19: True}, {"1"*19: 2}, {"0"*18+"2": 1}):
        try:
            histogram(bad, 1)
        except ValueError:
            continue
        raise ValueError("Invalid histogram accepted")
    check(planning()["one_tail_at_half"] < .025 and
          planning()["power_if_direction_wins_80pct_of_days"] > .8, "Power check")


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("archive", nargs="?", type=Path)
    cli.add_argument("--self-test", action="store_true")
    args = cli.parse_args()
    if not args.archive and not args.self_test:
        cli.error("Supply Logical-loops-replication.zip or use --self-test")
    self_test()
    if not args.archive:
        print("PASS - synthetic controls and design arithmetic only")
        return
    panels = read_bundle(args.archive)
    out = {"scope": "Retrospective sample diagnostics only. No provider authentication.",
           "archive_sha256": PIN, "self_test": "PASS", "matrix_order": PAIRS,
           "synthetic_crossed_controls": crossed_controls(),
           "planning_assumptions_only": planning()}
    out.update({key: summarize(value) for key, value in panels.items()})
    print(json.dumps(out, indent=2, allow_nan=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        sys.exit(f"REJECTED: {exc}")
