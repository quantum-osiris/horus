#!/usr/bin/env bash
# Run the published level-4 HQP solver (qbittensor-labs/hqp-solutions@dc9676d,
# solutions/level-4) on one GENERATED circuit, network-free and with a clean environment.
#
# Usage: run_hqp4.sh <circuit.qasm> <run_dir> [cap_seconds, default 1800]
# Needs:  HQP4_SRC  = .../hqp-solutions/solutions/level-4
#         HQP4_ENV  = a native rebuild of its Dockerfile pins, with
#                     $HQP4_ENV/pp/bin/python (torch, numpy, qiskit, quimb),
#                     $HQP4_ENV/p9/bin/p9solve and $HQP4_ENV/py312 (a CPython 3.12 binary).
# The cap is applied the solver's own way (its watchdog emits the best answer at cap-100 s,
# no new attempt after cap-300 s), plus an outer timeout at cap+60 s.
# Never point this at the held-out sample circuits.
set -uo pipefail
: "${HQP4_SRC:?set HQP4_SRC}" "${HQP4_ENV:?set HQP4_ENV}"
QASM=$(readlink -f "$1"); RUN=$(readlink -m "$2"); CAP=${3:-1800}
NAME=$(basename "$QASM" .qasm)
mkdir -p "$RUN/home" "$RUN/tmp" "$RUN/work" "$RUN/out"
PROBLEM="{\"difficulty\": 4, \"qasm_file\": \"$QASM\"}"
T0=$(date +%s.%N)
unshare -rn env -i PATH=/usr/bin:/bin HOME="$RUN/home" TMPDIR="$RUN/tmp" \
    NUMBA_CACHE_DIR="$RUN/tmp" MPLCONFIGDIR="$RUN/tmp" XDG_CACHE_HOME="$RUN/tmp" \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HQP4_PY="$HQP4_ENV/pp/bin/python" HQP4_P9SOLVE="$HQP4_ENV/p9/bin/p9solve" \
    HQP_WORKDIR="$RUN/work" OUTPUT_DIR="$RUN/out" \
    HQP_WATCHDOG_AT=$((CAP - 100)) HQP_DEADLINE=$((CAP - 300)) \
    timeout $((CAP + 60)) "$HQP4_ENV/py312" "$HQP4_SRC/hardening_quantum_proof.py" "bench-$NAME" "$PROBLEM" \
    > "$RUN/stdout.bin" 2> "$RUN/stderr.log"
rc=$?
T1=$(date +%s.%N)
WALL=$(python3 -I -c "import sys;print(f'{float(sys.argv[2])-float(sys.argv[1]):.1f}')" "$T0" "$T1")
echo "exit=$rc wall=${WALL}s stdout=$(stat -c%s "$RUN/stdout.bin") bytes cap=${CAP}s" | tee "$RUN/run.txt"
exit $rc
