#!/usr/bin/env bash
# Run the candidate "Enigma_Peak_Solver" (from an extracted copy of Enigma_Peak_Solver.zip)
# in direct mode, the way its Dockerfile starts it (python -B -E): no network, a scrubbed
# environment, an empty HOME and one BLAS thread. stdout is captured as bytes.
#
# Usage: run_peak.sh <circuit.qasm> <run_dir> [difficulty, default 4] [cap_seconds, default 14400]
# Needs:  PEAK_SOLVER = the extracted solver directory (holding hardening_quantum_proof.py)
#         PEAK_PY     = a Python 3.12 with the archive's pinned numpy==2.5.4
set -uo pipefail
: "${PEAK_SOLVER:?set PEAK_SOLVER}" "${PEAK_PY:?set PEAK_PY}"
QASM="$(realpath "$1")"; RUN="$2"; DIFF="${3:-4}"; CAP="${4:-14400}"
mkdir -p "$RUN/home" "$RUN/cwd"
PROBLEM=$(printf '{"difficulty": %d, "qasm_file": "%s"}' "$DIFF" "$QASM")
t0=$(date +%s.%N)
( cd "$RUN/cwd" && unshare -rn env -i HOME="$RUN/home" PATH=/usr/bin:/bin \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
    timeout "$CAP" "$PEAK_PY" -B -E "$PEAK_SOLVER/hardening_quantum_proof.py" \
    "bench-$(basename "$QASM" .qasm)" "$PROBLEM" > "$RUN/stdout.bin" 2> "$RUN/stderr.log" )
rc=$?
t1=$(date +%s.%N)
WALL=$(python3 -I -c "import sys;print(f'{float(sys.argv[2])-float(sys.argv[1]):.2f}')" "$t0" "$t1")
echo "exit=$rc wall=${WALL}s stdout=$(stat -c%s "$RUN/stdout.bin") bytes" | tee "$RUN/run.txt"
exit $rc
