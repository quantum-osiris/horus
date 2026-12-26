#!/usr/bin/env bash
# Node Beta (this PC) <-> Node Alpha (the Fold) link, osiris-adb compliant: TLS Wireless Debugging only.
#
# Daily keyboard/app traffic does NOT depend on ADB: the phone calls the HORUS worker directly at
# http://100.116.225.71:8790 over Tailscale (bearer token), and uses http://127.0.0.1:8790 via
# `adb reverse` only when USB or Wireless debugging happens to be up.
#
# Usage:
#   scripts/horus-link-tailnet.sh pair <PAIR_PORT> <CODE>   # once: Developer options > Wireless debugging > Pair with code
#   scripts/horus-link-tailnet.sh connect [TLS_PORT]        # TLS port from the Wireless debugging screen, or mDNS discovery
#   scripts/horus-link-tailnet.sh watch                     # keep `adb reverse` alive on whatever transport is up
#   scripts/horus-link-tailnet.sh status
#
# Never uses `adb tcpip` or cleartext :5555 (osiris-adb refuses both).
# Android turns Wireless debugging off when the phone leaves Wi-Fi. On 5G use Termux sshd for a shell:
#   ssh -p 8022 <termux-user>@100.88.179.24      (Termux: pkg install openssh; sshd)
set -euo pipefail
ALPHA="${HORUS_ALPHA_TAILNET:-100.88.179.24}"
USB_SERIAL="${HORUS_ALPHA_USB_SERIAL:-RFGLA2L296N}"
ADB="$(command -v osiris-adb || command -v adb)"
REVERSE_PORTS=(${HORUS_REVERSE_PORTS:-8790})
INTERVAL="${HORUS_LINK_INTERVAL:-20}"
STATE="${HOME}/.horus/link/adb_tls_target"

die() { echo "horus-link: $*" >&2; exit 1; }
refuse_cleartext() { [[ "$1" == "5555" ]] && die "port 5555 is cleartext adb; use the Wireless debugging TLS port"; return 0; }

discover_tls() {
    # mDNS works only when the phone and PC share a Wi-Fi segment.
    "$ADB" mdns services 2>/dev/null | awk '/_adb-tls-connect\._tcp/ {print $NF; exit}'
}

serial() {
    if "$ADB" devices | grep -q "^${USB_SERIAL}[[:space:]]*device"; then echo "$USB_SERIAL"; return; fi
    local t; t="$(cat "$STATE" 2>/dev/null || true)"
    if [[ -n "$t" ]] && "$ADB" devices | grep -q "^${t}[[:space:]]*device"; then echo "$t"; return; fi
    return 1
}

cmd_pair() {
    [[ $# -eq 2 ]] || die "usage: pair <PAIR_PORT> <CODE>"
    refuse_cleartext "$1"
    "$ADB" pair "${ALPHA}:$1" "$2"
}

cmd_connect() {
    local target
    if [[ -n "${1:-}" ]]; then refuse_cleartext "$1"; target="${ALPHA}:$1"; else target="$(discover_tls)"; fi
    [[ -n "$target" ]] || die "no TLS port given and mDNS found none (phone off Wi-Fi?)"
    refuse_cleartext "${target##*:}"
    "$ADB" connect "$target"
    mkdir -p "$(dirname "$STATE")"; umask 077; echo "$target" > "$STATE"
}

link_once() {
    local s; s="$(serial)" || { echo "$(date -u +%FT%TZ) no adb transport (direct Tailscale :8790 still serves the phone)"; return 1; }
    for p in "${REVERSE_PORTS[@]}"; do "$ADB" -s "$s" reverse "tcp:$p" "tcp:$p" >/dev/null; done
    echo "$(date -u +%FT%TZ) $s reverse ${REVERSE_PORTS[*]}"
}

cmd_status() {
    local s; s="$(serial 2>/dev/null)" || s=""
    echo "adb transport: ${s:-none}"
    [[ -n "$s" ]] && "$ADB" -s "$s" shell 'curl -s -m 4 -o /dev/null -w "phone->127.0.0.1:8790 %{http_code}\n" http://127.0.0.1:8790/health; curl -s -m 8 -o /dev/null -w "phone->100.116.225.71:8790 (no token, expect 401) %{http_code}\n" http://100.116.225.71:8790/health' || true
}

case "${1:-watch}" in
    pair) shift; cmd_pair "$@" ;;
    connect) shift; cmd_connect "$@" ;;
    once) link_once ;;
    status) cmd_status ;;
    watch) while true; do link_once || true; sleep "$INTERVAL"; done ;;
    *) die "unknown command '$1'" ;;
esac
