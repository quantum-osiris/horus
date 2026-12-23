#!/usr/bin/env python3
"""Call the published solver's measure_D exactly as mkred_multi.py does, but with its log
printed and the returned info summarised (model error, bond profile, truncation loss).

Usage (cwd = the solver's hqp4 dir, PYTHONPATH = its winner dir):
    probe_measure.py <circuit.qasm> <centre> <tau as comma list> <window>

Generated circuits only: never point this at the held-out sample circuits.
"""
import json
import os
import sys
import time

os.environ.setdefault("EXC_MIN_EVIDENCE", "3")
os.environ.setdefault("EXC_PEEL_MODE", "close")
os.environ["HQP_D_ENGINE"] = "sync_only"
os.environ["EXC_EXTEND"] = "1"
import excise as X  # noqa: E402  (upstream, imported at run time)
import excision_solver as ES  # noqa: E402
from qiskit import qasm2  # noqa: E402
from qiskit.circuit.library import UGate  # noqa: E402

q, c, tau, win = sys.argv[1], int(sys.argv[2]), [int(x) for x in sys.argv[3].split(",")], int(sys.argv[4])
circ = qasm2.load(q, custom_instructions=[qasm2.CustomInstruction("u", 3, 1, lambda t, p, l: UGate(t, p, l),
                                                                  builtin=True)])
n = circ.num_qubits
g = ES._circ_to_gates(circ)
X.EXC_MAX_DIST = int(os.environ.get("EXC_MAX_DIST", "1500"))
X.EXC_TWIN_TOL = 1e-3
t0 = time.time()
cut, corr, info = ES.measure_D(g, n, c, tau, win, None, lambda m: print("LOG", m, flush=True),
                               budget=float(os.environ.get("MKRED_BUDGET", "900")), cutoff=6e-4, seed=123)


def small(v):
    if isinstance(v, (int, float, str, bool)) or v is None:
        return v
    if isinstance(v, (list, tuple)):
        return v if len(v) <= 12 else f"<{type(v).__name__} len {len(v)}>"
    if isinstance(v, dict):
        return {k: small(x) for k, x in list(v.items())[:30]}
    return f"<{type(v).__name__}>"


print("INFO", json.dumps({k: small(v) for k, v in info.items()}, default=str))
print(f"RESULT excised={cut is not None} model_err={info.get('model_err')} cz={info.get('cz_excised')} "
      f"seconds={time.time() - t0:.1f}")
