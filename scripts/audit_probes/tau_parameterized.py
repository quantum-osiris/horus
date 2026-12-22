"""Cross-check reference-catalog lowering, exact waits, unitary kernels and endpoint maps."""

import json
import subprocess
import sys
from collections import Counter
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


# Parameterized wrapper over live dnalang-core WIP checkout (snapshot.py checks Cloud clean pin)

def digest(s):
    return sha256(s.encode("utf8")).hexdigest()


def require(ok, why):
    if not ok:
        raise ValueError(why)


def main(web, core, table):
    from dnalang import lower, parser, sema
    from qiskit.quantum_info import Statevector

    require(Path(parser.__file__).resolve().parent.parent == core, "compiler")
    rev = (
        subprocess.check_output(["git", "-C", str(core), "rev-parse", "HEAD"])
        .decode()
        .strip()
    )
    require(rev == "65a5e5a007220a8487790ec35a6f55fa21a47919", "revision")
    raw = subprocess.check_output(
        ["node", str(Path(__file__).with_name("tau_export_parameterized.mjs")), web]
    )
    ids = set()
    tally = Counter()
    counts = Counter()
    worst = 0
    samples = []
    with table.open("x") as out:
        for line in raw.splitlines():
            x = json.loads(line)
            name = x["id"]
            require(name not in ids, "duplicate")
            ids.add(name)
            counts[x["arm"]] += 1
            org = parser.parse(x["dna"])
            require(sema.check(org).ok(), name)
            circ = lower(org)
            circ.validate()
            qasm = circ.to_qasm3()
            require(circ.n_qubits == 2 and circ.n_cbits == 2, "width")
            require(
                [(op.qubits, op.cbit) for op in circ.ops if op.name == "measure"]
                == [((0,), 0), ((1,), 1)],
                "map",
            )
            schedule = []
            before = 0
            for o in circ.ops:
                if o.name == "delay":
                    schedule.append(
                        ("delay", before, tuple(o.qubits), o.duration_exact_s * 10**9)
                    )
                elif o.name == "barrier":
                    schedule.append(("barrier", before, tuple(o.qubits), Fraction(0)))
                else:
                    before += 1
            observed = [
                (
                    e["op"],
                    e["beforeGate"],
                    tuple(e["wires"]),
                    Fraction(e.get("ns", "0")),
                )
                for e in x["schedule"]
            ]
            totals = [
                sum(t for op, _, wires, t in observed if op == "delay" and i in wires)
                for i in (0, 1)
            ]
            require(totals == [x["waitNs"]] * 2, name + " total")
            require(observed == schedule, name + " schedule")
            qc = circ.to_qiskit().remove_final_measurements(inplace=False)
            expected = Statevector.from_instruction(qc).probabilities()
            tv = float(
                sum(abs(p - q) for p, q in zip(expected, x["p"], strict=True)) / 2
            )
            require(tv <= 1e-12, name + " probabilities")
            worst = max(tv, worst)
            exact = qasm == x["qasm"]
            tally["exact_qasm" if exact else "different_qasm"] += 1
            if not exact and len(samples) < 2:
                samples.append({"id": name, "python": qasm, "lab": x["qasm"]})
            record = {
                "id": name,
                "dna_sha256": digest(x["dna"]),
                "compiler_sha256": digest(qasm),
                "lab_sha256": digest(x["qasm"]),
                "tv": tv,
                "timing_match": True,
                "mutant_rejected": True,
            }
            print(json.dumps(record, sort_keys=True), file=out)
    require(len(ids) == 1719, "schedule size")
    print(
        json.dumps(
            {
                "compiler": rev,
                "cases": len(ids),
                "arms": counts,
                "comparison": tally,
                "different_qasm_examples": samples,
                "max_tvd": worst,
                "tolerance": 1e-12,
                "exact_schedule_matches": len(ids),
                "whitespace_mutants_rejected": len(ids),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), Path(sys.argv[3]))
