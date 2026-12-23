#!/usr/bin/env bash
# Keep Node Beta (this PC, WSL) connected to Node Alpha (the Fold) over Tailscale, on any network.
# Usage: HORUS_ALPHA_TAILNET=<phone tailnet name or 100.x IP> scripts/horus-link-tailnet.sh [--once]
# Prereqs: Tailscale on Windows and on the phone (same tailnet); phone Wireless debugging paired once
# (Developer options > Wireless debugging > Pair). horus-cli stays on 127.0.0.1; the phone reaches it
# only through `adb reverse`, which rides the ADB connection, so nothing listens on 0.0.0.0.
set -euo pipefail
ALPHA="${HORUS_ALPHA_TAILNET:?set HORUS_ALPHA_TAILNET to the phone tailnet name or 100.x address}"
PORT="${HORUS_ALPHA_ADB_PORT:-5555}"
ADB="$(command -v osiris-adb || command -v adb)"
REVERSE_PORTS=(${HORUS_REVERSE_PORTS:-8790 8775})
INTERVAL="${HORUS_LINK_INTERVAL:-20}"

link_once() {
    if ! "$ADB" devices | grep -q "^${ALPHA}:${PORT}[[:space:]]*device"; then
        "$ADB" disconnect "${ALPHA}:${PORT}" >/dev/null 2>&1 || true
        "$ADB" connect "${ALPHA}:${PORT}" >/dev/null 2>&1 || { echo "$(date -u +%FT%TZ) alpha unreachable"; return 1; }
    fi
    for p in "${REVERSE_PORTS[@]}"; do
        "$ADB" -s "${ALPHA}:${PORT}" reverse "tcp:$p" "tcp:$p" >/dev/null
    done
    echo "$(date -u +%FT%TZ) linked ${ALPHA}:${PORT} reverse ${REVERSE_PORTS[*]}"
}

if [[ "${1:-}" == "--once" ]]; then link_once; exit; fi
# Wi-Fi <-> 5G handoffs drop the ADB socket; re-link on every tick.
while true; do link_once || true; sleep "$INTERVAL"; done
