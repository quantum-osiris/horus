# Open defects and roadmap gates

- id: `20261207-open-defects`
- updated: 2026-12-07
- volatility: high
- tags: `defects`, `state`, `security`
- related: `20261207-repo-state`, `20261207-ports-and-adb-alpha`, `20261207-jcs-pqc-governance`, `20261207-dnalang-qec-providers`
- sources: DEV-ENVIRONMENT-AND-ROADMAP v0.8 (2026-12-07; sections 3, 5.2, 6 and appendix B-D); v0.6 and v0.7 for the older known failures
- summary: Open defects with priority and acceptance test, the defects closed on 2026-12-07, older known failures to re-check, and the open operator questions.

Pick work from here only after checking that the defect is still open. A
defect closes on evidence (the acceptance test passing on a named commit),
never on an agent summary.

## Open (v0.8 section 5.2 and appendix C)

| ID | Pri | Defect | Acceptance test (v0.8 roadmap) | Repos |
|---|---|---|---|---|
| B10 | P0 | No mutual-auth, non-ADB Alpha->Beta LAN transport; reverse tunnels are unauthenticated | R-04: IPv4 and IPv6 bind check plus a second-LAN-device refusal test; zero wildcard listeners (C01) and a short-lived capability token (C05) | osiris-cli, osiris-mobile-termux |
| B05 | P1 | Production Android release keystore not yet provisioned beside debug lane (CI + SBOM workflows are now active) | R-05: separate release key while preserving debug `14655b0c...` and `94b33f7c...` `SIGNER_MATCH` on Fold 8 | osiris-android, osiris-edge-bridge |
| B02 | P1 | `.env` ignore rules and git-history secret scan pending on older secondary repos (`osiris-android` and `osiris-edge-bridge` `.gitignore` updated) | `.gitignore` audit plus history scan (names and fingerprints only) | dna-evolver, intersect-multi-experiment-workflow, osiris (v0.6 list) |
| B18 | n/a | Fold 8 host-app battery and thermal matrix not run | none recorded | osiris-android |

Other `TODO` items in v0.8: second-device LAN negative test (C01), nonce and
audience binding for pairing (C05), repo-wide untrusted-input fuzzing (C06),
git-history secret scan of 5 older repos (C07), cross-adapter execution-class
unification in the CLI (C10), browser-bridge E2E (G4), automated rollback
drill (G5).

Detail for B10 and the reverse tunnels: [Ports, ADB and Node Alpha](ports-and-adb-alpha.md).
For B13: [Canonical JSON, receipts and ledgers](jcs-pqc-governance.md). For
B08: [DNA-Lang, QEC and providers](dnalang-qec-providers.md).

## Closed on 2026-12-07 (v0.8 and v0.9)

- B13: durable file-locked `alpha_beta_sync_store.py` merged in `osiris-governance` `91412450` (CI `47845955029` green, 408 passed).
- B14: `.wslconfig` tuned to `10GB/8GB` and verified with concurrent Next.js 16 production build (`18.0s`) + 3 consecutive RTX 5070 Ti `qwen2.5-coder:7b` runs (`57.14 -> 63.71 -> 74.36 tok/s`, `8,077 / 12,227 MiB` VRAM, `0` OOM).
- B08: 4-provider denial-first `GovernedQpuGateway` merged in `osiris-cli` `bf14cc6a` (`16/16` CI green).
- V12 & V01-V02: `com.example` namespace migrated to `org.osiris.android.app` in `osiris-android` `159c488f` (Android CI `47848615480` green); `scripts/verify_p0.sh` verified `13 passed, 0 failed` in `osiris-cli` `bf14cc6a`.

- B15: the four core repos committed, merged and pushed (R26). See
  [Repo state](repo-state.md).
- B16: the `bt2t002` offline `rfc8785` import regression. A pure-Python
  `jcs_canonicalize` fallback went into `bluequbit_adapter.py`,
  `mobile_cli_worker.py` and `vaultmind_gate.py`; 3,741 CI tests green. v0.7
  had recorded `test_bt2t002...reproducibility` failing on the clean base
  `4d7656ce` (P10, E20). Run that test on current `main` before calling either
  state current.

## Older known failures (re-check before relying on them)

| Item | Last status |
|---|---|
| `quantum-ide/osiris/backend/devos_backend.py` did not compile (IndentationError, line 65) | VERIFIED at v0.7 (P16). v0.8 lists the file among loopback-enforced files but does not say the compile error is fixed. Run `python3 -m py_compile` on it. |
| `com.example` source namespace in osiris-android | VERIFIED open at v0.6 (V12); not mentioned since |
| `verify-p0.sh` resolved the wrong root (`/home/osiris`) | VERIFIED at v0.6 (V01-V02). The fix sat on `fix/operator-footguns`, which PR #113 merged; find the file with `git ls-files '*verify-p0*'` and confirm with `git log --oneline -n 3 -- <path>` |
| No CI workflows in osiris-edge-bridge and osiris-android | Still open as B05 |

## Open operator questions (v0.8 appendix B)

1. Enable `loginctl enable-linger osiris` in WSL2 so user systemd workers
   (capsule handler :8788, `mobile_cli_worker` :8790) survive WSL idle
   shutdown?
2. Provision a production Android release keystore beside the debug lane (B05)?
3. Lower `%USERPROFILE%\.wslconfig` memory from 14GB to 8-10GB if a concurrent
   CUDA and Next.js build hits host commit limits (B14)?

These are decisions for the operator. Raise them; do not act on them.
