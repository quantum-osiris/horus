#!/usr/bin/env python3
"""Follow generator provenance tags through every stage of the published level-4 solver.

The generator knows what each gate is (CORE, BLOCK_A/B, SWAP_A/B, COUPLE, ...). The solver
rewrites the circuit three ways before readout -- it undoes inserted couples, folds Z
byproducts, and excises mirror blocks -- and none of those stages carries a label. This tool
reconstructs, exactly, which original gate each surviving gate is, so "what is left when the
solver hands over to readout" can be answered by role instead of guessed.

How the mapping is recovered, stage by stage:

  undo    The solver's certificate lists the uid of every CZ it removed, and a uid is the gate's
          index in the input circuit. Survivors keep their order.
  fold    Only moves Z byproducts into the next u gate; order and count of u/cz are unchanged.
  excise  The cut is recomputed with the solver's own ``excise.envelope_cut`` under the settings
          ``mkred_multi.py`` uses. The reduced circuit is then, by construction of
          ``sectioned.py``: [gates before the cut] [measured-D corrections] [gates after the cut,
          wires relabelled through tau].

Nothing is inferred: after each stage the reconstruction is compared gate by gate (type and
wires) against the circuit the solver actually wrote. Any mismatch aborts.

The solver's ``excise`` module is imported from ``--winner-src`` at run time. It is AGPL-3.0
code that is NOT copied into this repository.

Usage:
    <python with numpy> -I trace_provenance.py \
        --qasm gen.qasm --tags gen_tags.json --work <solver workdir>/a1_v3 \
        --winner-src <hqp-solutions>/solutions/level-4/hqp4/winner [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path


def role_of(tag: str | None) -> str:
    """Coarse role: the text before the first ':' (CORE, BLOCK_A, SWAP_B, COUPLE, ...)."""
    return "NEW" if tag is None else tag.split(":", 1)[0]


def cz_table(cur: list[tuple[int | None, str | None]], gates: list) -> Counter:
    return Counter(role_of(tag) for (_, tag), g in zip(cur, gates) if g[0] == "cz")


def fmt(counter: Counter) -> str:
    return ", ".join(f"{k} {v}" for k, v in sorted(counter.items())) or "none"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--qasm", required=True, help="the generated circuit given to the solver")
    ap.add_argument("--tags", required=True, help="generator tag file, one tag per gate")
    ap.add_argument("--work", required=True, help="the solver attempt directory (holds result.json)")
    ap.add_argument("--winner-src", required=True, help="hqp4/winner directory of the level-4 solver")
    ap.add_argument("--json", help="write the full report here")
    args = ap.parse_args()

    # mirror mkred_multi.py's cut settings exactly
    os.environ.setdefault("EXC_MIN_EVIDENCE", "3")
    os.environ.setdefault("EXC_PEEL_MODE", "close")
    os.environ["EXC_EXTEND"] = "1"
    sys.path.insert(0, args.winner_src)
    import excise as X  # noqa: E402,PLC0415  (upstream, AGPL-3.0, imported not copied)

    work = Path(args.work)
    n, g0 = X.parse_qasm(Path(args.qasm).read_text())
    tags = json.loads(Path(args.tags).read_text())
    tags = tags["tags"] if isinstance(tags, dict) else tags
    if len(tags) != len(g0):
        raise SystemExit(f"tag file has {len(tags)} tags for {len(g0)} gates")
    report: dict = {"n_qubits": n, "stages": []}

    cur = [(i, tags[i]) for i in range(len(g0))]
    gates = g0
    t0 = cz_table(cur, gates)
    print(f"input            : {len(gates)} gates, {sum(t0.values())} CZ  [{fmt(t0)}]")
    report["stages"].append({"stage": "input", "cz": dict(t0)})

    # ---- undo + fold -------------------------------------------------------------------
    stem = "circuit"
    cert_path = next(iter(work.glob("*_undo/certificate.json")), None)
    uf_path = next(iter(work.glob("*_uf.qasm")), None)
    if cert_path is None or uf_path is None:
        raise SystemExit("no undo certificate / folded circuit in the work directory")
    stem = uf_path.name[: -len("_uf.qasm")]
    records = json.loads(cert_path.read_text())
    removed = {int(u) for rec in records for u in rec["removed_cz_uids"]}
    snapped = {int(c["uid"]) for rec in records for c in rec["changes"]}
    removed_by_role = Counter(role_of(tags[i]) for i in removed)
    snapped_by_role = Counter(role_of(tags[i]) for i in snapped)
    cur = [(i, tags[i]) for i in range(len(g0)) if i not in removed]
    _, guf = X.parse_qasm(uf_path.read_text())
    if len(guf) != len(cur):
        raise SystemExit(f"undo alignment: {len(cur)} survivors expected, folded circuit has {len(guf)}")
    for (i, _), g in zip(cur, guf):
        if g0[i][0] != g[0] or tuple(g0[i][1]) != tuple(g[1]):
            raise SystemExit(f"undo alignment broken at original gate {i}: {g0[i][:2]} vs {g[:2]}")
    gates = guf
    t1 = cz_table(cur, gates)
    print(f"after undo+fold  : {len(gates)} gates, {sum(t1.values())} CZ  [{fmt(t1)}]")
    print(f"   undo removed  : {len(removed)} CZ in {len(records)} pairs  [{fmt(removed_by_role)}]")
    print(f"   undo snapped  : {len(snapped)} u gates to monomial  [{fmt(snapped_by_role)}]")
    wrong = [rec for rec in records
             if {role_of(tags[int(u)]) for u in rec["removed_cz_uids"]} != {"COUPLE"}]
    if wrong:
        kinds = Counter("+".join(sorted(role_of(tags[int(u)]) for u in rec["removed_cz_uids"])) for rec in wrong)
        moved = [abs(c["before"][0] - c["after"][0]) for rec in wrong for c in rec["changes"]]
        print(f"   NOT couples   : {len(wrong)} of the undone pairs were host gates  [{fmt(kinds)}]"
              f"  largest angle the solver moved to cancel them: {max(moved) if moved else 0.0:.3g} rad")
    report["stages"].append({"stage": "undo+fold", "cz": dict(t1), "removed": dict(removed_by_role),
                             "snapped_u": dict(snapped_by_role), "pairs": len(records),
                             "non_couple_pairs": len(wrong)})

    # ---- excision rounds ---------------------------------------------------------------
    result = json.loads((work / "result.json").read_text())
    stages = {s["name"]: s for s in result["stages"]}
    r = 0
    while f"round {r} applied" in stages:
        applied, cands = stages[f"round {r} applied"], stages[f"round {r} candidates"]["cands"]
        k = next(j for j, (kind, c, w) in enumerate(cands)
                 if (kind, c, w) == (applied["kind"], applied["centre"], applied["win"]))
        blk = json.loads((work / f"{stem}_r{r}c{k}.json").read_text())["blocks"][0]
        centre, tau, win, N = blk["centre"], blk["tau"], applied["win"], len(gates)
        X.EXC_MAX_DIST = max(1500, N) if win >= N else 1500
        X.EXC_TWIN_TOL = 1e-3
        cut, twins = X.envelope_cut(gates, n, centre, tau, window=win, log=lambda m: None)
        W, _ = X.wire_ops(gates, n)
        kpos = {(i, x): kk for x in range(n) for kk, i in enumerate(W[x])}
        region0, region1, excised = [], [], []
        for i, (t, q, p) in enumerate(gates):
            if any(cut.s[x] <= kpos[(i, x)] <= cut.e[x] for x in q):
                excised.append(i)
            elif all(kpos[(i, x)] > cut.e[x] for x in q):
                region1.append(i)
            elif all(kpos[(i, x)] < cut.s[x] for x in q):
                region0.append(i)
            else:
                raise SystemExit(f"round {r}: gate {i} straddles the cut")
        _, gred = X.parse_qasm((work / f"{stem}_r{r}c{k}_red.qasm").read_text())
        ncorr = len(gred) - len(region0) - len(region1)
        if ncorr < 0:
            raise SystemExit(f"round {r}: reduced circuit shorter than the recomputed survivors")
        for j, i in enumerate(region0):
            if gates[i][0] != gred[j][0] or tuple(gates[i][1]) != tuple(gred[j][1]):
                raise SystemExit(f"round {r}: recomputed cut disagrees with the solver before the cut (gate {i})")
        off = len(region0) + ncorr
        for j, i in enumerate(region1):
            want = tuple(tau[x] for x in gates[i][1])
            if gates[i][0] != gred[off + j][0] or want != tuple(gred[off + j][1]):
                raise SystemExit(f"round {r}: recomputed cut disagrees with the solver after the cut (gate {i})")

        ex_cz = Counter(role_of(cur[i][1]) for i in excised if gates[i][0] == "cz")
        in_pairs = sum(1 for rr, ll in twins.items() if rr in set(excised) and ll in set(excised))
        probe = X.Cut(gates, n, centre, tau)
        ev = Counter(X.evidence(probe, ll, rr, X.EXC_TWIN_TOL) for rr, ll in twins.items())
        left = [(rr, ll) for rr, ll in twins.items() if rr not in set(excised) and ll not in set(excised)]
        ev_left = Counter(X.evidence(probe, ll, rr, X.EXC_TWIN_TOL) for rr, ll in left)
        cur = [cur[i] for i in region0] + [(None, None)] * ncorr + [cur[i] for i in region1]
        gates = gred
        tr = cz_table(cur, gates)
        print(f"round {r} excision : {applied['kind']} centre {centre} window {win}  model_err {applied['err']:.3g}")
        print(f"   excised       : {sum(ex_cz.values())} CZ  [{fmt(ex_cz)}]   corrections added: {ncorr} gates")
        print(f"   mirror twins  : {len(twins)} pairs found, {in_pairs} inside the cut, {len(left)} left outside")
        print(f"   angle evidence: pairs by matching theta-neighbours (0..4)  all {dict(sorted(ev.items()))}"
              f"  left-outside {dict(sorted(ev_left.items()))}")
        print(f"   remaining     : {len(gates)} gates, {sum(tr.values())} CZ  [{fmt(tr)}]")
        report["stages"].append({"stage": f"round {r}", "kind": applied["kind"], "centre": centre, "window": win,
                                 "model_err": applied["err"], "excised_cz": dict(ex_cz), "cz": dict(tr),
                                 "twin_pairs": len(twins), "twin_pairs_inside": in_pairs,
                                 "twin_pairs_left_outside": len(left), "evidence_all": dict(ev),
                                 "evidence_left_outside": dict(ev_left), "correction_gates": ncorr})
        r += 1

    final = cz_table(cur, gates)
    core = final.get("CORE", 0)
    added = final.get("NEW", 0)          # gates the solver wrote itself (its measured-D corrections)
    leaked = sum(final.values()) - core - added
    print(f"handed to readout: {sum(final.values())} CZ = {core} core + {leaked} leaked + {added} added "
          f"by the solver  [{fmt(final)}]")
    # where in each block the leaked mirror CZs sit. v2 tags (BLOCK_A:U:40): ordinal 0 is the
    # block's outer edge. v3 tags split each half into inner and outer parts (BLOCK_A:Ui:3,
    # BLOCK_A:Uod:40); in both parts ordinal 0 is the CZ farthest from the centre.
    for role in sorted(k for k in final if k.startswith("BLOCK")):
        parts: dict[str, list[int]] = {}
        for (_, tag), g in zip(cur, gates):
            head = (tag or "").split("+", 1)[0].split(":")
            if g[0] == "cz" and role_of(tag) == role and len(head) == 3 and head[2].isdigit():
                parts.setdefault(head[1], []).append(int(head[2]))
        for part, ords in sorted(parts.items()):
            ords.sort()
            print(f"   {role} leak   : {part} ordinals {ords[0]}..{ords[-1]} "
                  f"(median {ords[len(ords) // 2]}, {len(ords)} CZ)")
    report["final_cz"] = dict(final)
    report["leaked_cz"] = leaked
    report["solver_added_cz"] = added
    if args.json:
        Path(args.json).write_text(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
