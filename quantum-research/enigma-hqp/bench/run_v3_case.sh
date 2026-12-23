#!/usr/bin/env bash
# One v3 benchmark case, end to end, one heavy job at a time:
#   1. calibrate each block's masking angle so the published solver's excision model error at
#      the planted block lands in target/sqrt2 .. target*sqrt2 (calib_residual.py);
#   2. generate the trained circuit at those angles (hqp_gen.py);
#   3. measure both planted blocks of that circuit (calib_residual.py --measure);
#   4. copy the QASM alone into a fresh directory (no label file next to it) and run the
#      candidate, then hqp4-v7, on that copy, each capped at CAP seconds;
#   5. score both against the planted peak (score.py).
#
# Usage: run_v3_case.sh <seed> <target_model_err> <case_dir> [extra hqp_gen.py arguments]
#        EPS="<eps_A> <eps_B>" run_v3_case.sh <seed> fixed <case_dir> [...]   (no calibration; for
#        angles past the solver's 0.1 acceptance bar, where no target can be met)
# Needs: HQP4_SRC, HQP4_ENV (run_hqp4.sh, calib_residual.py), PEAK_SOLVER, PEAK_PY (run_peak.sh).
# CAP defaults to 1800. Generated circuits only: never point this at the held-out samples.
set -uo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
GEN="$HERE/../generator/hqp_gen.py"
SEED=$1; TARGET=$2; CASE=$(readlink -m "$3"); shift 3
CAP=${CAP:-1800}
mkdir -p "$CASE"
log() { echo "[$(date -u +%T)] seed $SEED: $*" | tee -a "$CASE/case.log"; }

if [ "$TARGET" = fixed ]; then
    log "fixed mask eps ${EPS:?EPS must hold two angles}"
    python3 -I -c "import json,sys; a,b=map(float,sys.argv[1].split()); json.dump({'seed':int(sys.argv[2]),'target':None,'mask_eps':[a,b],'fixed':True,'in_band':None,'final':[],'search':[]},open(sys.argv[3],'w'))" \
        "$EPS" "$SEED" "$CASE/calib.json" || { log "bad EPS"; exit 1; }
else
    log "calibrating to $TARGET"
    python3 -I "$HERE/calib_residual.py" --seed "$SEED" --target "$TARGET" --work "$CASE/calib_work" \
        --json "$CASE/calib.json" -- "$@" 2> "$CASE/calib.log" | tee -a "$CASE/case.log" || { log "calibration failed"; exit 1; }
    rmdir "$CASE/calib_work" 2> /dev/null
fi
read -r EA EB < <(python3 -I -c "import json,sys; e=json.load(open(sys.argv[1]))['mask_eps']; print(f'{e[0]:.6g} {e[1]:.6g}')" "$CASE/calib.json")

log "generating at mask eps $EA $EB"
T0=$(date +%s)
python3 -I "$GEN" --n 52 --seed "$SEED" --mask-eps "$EA" "$EB" --out "$CASE/circuit" "$@" > "$CASE/gen.txt" 2>&1 \
    || { log "generation failed"; tail -3 "$CASE/gen.txt" | tee -a "$CASE/case.log"; exit 1; }
log "generated in $(( $(date +%s) - T0 )) s: $(tail -1 "$CASE/gen.txt")"

python3 -I "$HERE/calib_residual.py" --measure "$CASE/circuit.qasm" "$CASE/circuit_meta.json" \
    --work "$CASE/measure_work" --json "$CASE/measure.json" 2> "$CASE/measure.log" | tee -a "$CASE/case.log"
rmdir "$CASE/measure_work" 2> /dev/null

mkdir -p "$CASE/input"
cp "$CASE/circuit.qasm" "$CASE/input/circuit.qasm"
log "candidate"
"$HERE/run_peak.sh" "$CASE/input/circuit.qasm" "$CASE/peak" 4 "$CAP" > /dev/null 2>&1
python3 -I "$HERE/score.py" "$CASE/peak" "$CASE/circuit_meta.json" peak > "$CASE/score_peak.json"
log "candidate: $(python3 -I -c "import json,sys; r=json.load(open(sys.argv[1])); print({k: r.get(k) for k in ('wall_s','status','hamming_fwd','correct','remaining_cz','readout')})" "$CASE/score_peak.json")"
log "hqp4-v7"
"$HERE/run_hqp4.sh" "$CASE/input/circuit.qasm" "$CASE/hqp4" "$CAP" > /dev/null 2>&1
python3 -I "$HERE/score.py" "$CASE/hqp4" "$CASE/circuit_meta.json" hqp4 > "$CASE/score_hqp4.json"
log "hqp4-v7: $(python3 -I -c "import json,sys; r=json.load(open(sys.argv[1])); print({k: r.get(k) for k in ('wall_s','status','hamming_fwd','correct')})" "$CASE/score_hqp4.json")"
