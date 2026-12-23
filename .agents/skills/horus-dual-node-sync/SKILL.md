---
name: horus-dual-node-sync
description: >-
  Coordinate deterministic Git alignment, ADB/SSH/Bluetooth PAN transport, quarantine staging,
  and workload routing between Node Alpha (Fold aarch64/Termux edge) and Node Beta (Predator x86_64/WSL2)
  with verified adapter endpoints and HORUS workspace hygiene.
---

# HORUS Dual-Node Sync

Coordinate deterministic Git alignment, quarantine staging, and workload routing between **Node Alpha** (`aarch64` mobile edge, Termux) and **Node Beta** (`x86_64` Windows 11 + WSL2 `Ubuntu-D` workstation) without leaking credentials, breaking substrate invariants, or exceeding HORUS's `64 MiB` checkpoint scan ceiling.

## Verified Node Beta Network Adapters (Windows Host Snapshot `2026-12-22`)

| Adapter | Description / Network | IPv4 Address | Gateway / DNS | Role |
|---|---|---|---|---|
| `vEthernet (WSL (Hyper-V firewall))` | Hyper-V Virtual Ethernet | `192.168.137.1/24` | — (Disconnected host vSwitch) | Windows <-> WSL2 bridge |
| `Wi-Fi` | Killer Wi-Fi 6E AX1675i (`Osiris`) | `10.120.62.107/24` | `10.120.62.21` | Primary LAN / Wireless ADB (`_adb-tls-connect._tcp`) |
| `Ethernet` | Killer E3100G 2.5GbE | `169.254.183.246/16` | — | Unidentified link-local |
| `Bluetooth Network Connection` | Bluetooth PAN (`bnep0` peer) | `172.21.46.111/24` | `172.21.46.187` | Portable tethering SSH fallback (`port 8022`) |

> **Transport selection rule:** Prefer USB ADB / loopback tunnels (`127.0.0.1:18022 -> 8022`) or Wi-Fi Wireless Debugging (`10.120.62.x`, resolved dynamically via `adb mdns services`). Use Bluetooth PAN (`172.21.46.187:8022` when Node Alpha hosts the PAN AP) when Wi-Fi LAN isolation blocks ADB mDNS.

## Procedure

1. **Substrate & Workspace Budget Discipline:** Detect `aarch64` (`$PREFIX`) vs `x86_64`; keep large `.zip`/`.tar.gz` archives parked in `~/_osiris_attic/` so `horus` stays under `WorkspaceScan` limits (`16 MiB`/file, `64 MiB` total) and `/checkpoint` stays clean. Prefix read-only HORUS prompts with `?` when workspace reconciliation is pending.
2. **ADB / SSH / PAN Transport:** Keep Windows `adb server nodaemon` running via daemon if needed; run `adb mdns services`; pin `-s <SERIAL_OR_TLS>` for loopback-only tunnels (`tcp:18022->8022`, `tcp:8080->8080`, reverse `8788`, `8790`, `11435->11434`); never `adb uninstall` keystore APKs (`install -r` only); probe SSH with `BatchMode=yes` (`127.0.0.1:18022` or PAN `172.21.46.187:8022`).
3. **Quarantine Staging & Checksums:** Stage incoming bundles in `$HORUS_HOME/.quarantine/<run>/` or `~/src/staging/<bundle>/`, preview with `rsync --dry-run --itemize-changes` excluding `.env*`/`*.key`/`*.pem`, verify SHA-256 checksums, and run AST checks before touching active repos.
4. **Verify Parity:** Confirm `git rev-parse HEAD`, LF line endings, and `horus status` / `pytest`. Never push, merge to `main`, or print raw credentials.
