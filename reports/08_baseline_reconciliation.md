# Sprint 08 baseline reconciliation

29 December 2026 · Cloud workspace · workstream 1

We created the Sprint 08 integration branches in both repositories as `feat/sprint-08-qualification`. The revisions below identify the baseline before new qualification changes. Status is limited to source history and artifact availability. Device qualification and deployment remain open.

## Source history

| Repository | Evidence | Disposition |
| --- | --- | --- |
| HORUS | [Main at intake](https://github.com/quantum-osiris/horus/commit/3d967dfb2cda002e0f0831864c36d39b6621b313) adds the integrated lab to `b93c612`. [PR #69](https://github.com/quantum-osiris/horus/pull/69) at `1323ba7` adds four keyboard commits to the same base. | [Merge dbf2b9d](https://github.com/quantum-osiris/horus/commit/dbf2b9d61eb00ac0bb32dbd2eddae8ec86a867d6) combines these parents. The main change touched 18 paths and the keyboard changes touched 19, with zero overlapping paths. All 37 file blob IDs in the merge matched the corresponding parent. This comparison does not establish an external review or approval of PR #69. |
| Quantum Agent Lab | [PR #113](https://github.com/quantum-osiris/quantum-ide/pull/113) from `feat/mcmr-golden-hygiene-20261227` at `c87d36e` was squash-merged as `39ab8c4`. Both commits have the same parent `cee0b62` and identical tree `304bd2596a5ac632e3b037ec79b26a3c00fa60ec`. | Started from [main at intake](https://github.com/quantum-osiris/quantum-ide/commit/9d2f07d65c31df9d04e3e862a25657f7c2f028b6), two commits ahead of the initial `4bb8fec` checkout. `39ab8c4` is an ancestor. All five PR paths were unchanged through `9d2f07d`. No replay of the feature branch was needed. |
| HORUS Sprint 07 | No local or remote branch named `horus/sprint-07-consolidation` was visible. | **Unresolved.** Obtain the original commit or bundle from the authoring checkout and compare its tree to the integrated baseline. No assumption of equivalence to main. |

The existing HORUS edits to `.gitignore` and the untracked Neon configuration, npm manifests and storage-check files were outside this baseline reconciliation.

## Missing Sprint 07 artifacts

**SOURCE_UNAVAILABLE.** The original `07_workforce_qualification_and_product_integration.md` was absent from the accessible workspace, reachable history in both repositories and the release assets inspected. A filename search under the workspace, home directory and temporary directory found neither this file nor `horus_sprint07_sync_final.tar.gz`. Four source archives in the repositories were also checked by member name. The connected Drive search returned no matching report.

**Copy pending.** Retrieve the original report with its source revision and checksum. Once provenance is verified, copy the original into `reports/` under its exact name. This reconciliation does not confer any workforce qualification.

## Node Alpha

**NOT_RUN.** The cloud host was Linux x86-64 with no USB bus mounted. The Android SDK listed zero attached devices. The Fold 8 wake state and installed revision were unknown. The staged path `/tmp/horus_sprint07_sync_final.tar.gz` was absent on this host. No file transfer, installation, promotion or device test occurred.

At handoff, confirm that the intended Fold 8 is awake, authorized and reachable from the operator host. Inspect its current revision and local changes. Compare the archive manifest and SHA-256 against the intended reviewed revision. Rebuild from the qualified tree if the archive is stale or cannot be verified. Preserve the device rollback point and record the installed revision and smoke-test result after promotion.

### Separate Sprint 08 CLI candidate

An independently staged **Linux-tested CLI source archive** is available in the Cloud workspace as `horus-sprint08-212a6d2-cli.tar.gz`. It excludes the Android application, raw devlogs, local settings and untracked files. Its provenance is the Sprint 08 commit, so the original Sprint 07 recovery item remains open.

```bash
git archive --format=tar.gz --prefix=horus-sprint08-212a6d2/ -o /workspace/horus-sprint08-212a6d2-cli.tar.gz 212a6d2 pyproject.toml README.md LICENSE src
python -m venv /tmp/s8/alpha-test
/tmp/s8/alpha-test/bin/python -m pip install -q /workspace/horus-sprint08-212a6d2-cli.tar.gz
printf 'User: Review the source.\nAssistant: Change sentinel.txt.\n' | /tmp/s8/alpha-test/bin/horus devlog - --json
```

All 277 file names and bytes matched the tracked inputs. The fresh install returned exactly the user excerpt with empty actions and edit targets. The archive passed `sha256sum --check horus-sprint08-212a6d2-cli.tar.gz.sha256` in the workspace. SHA-256 is `d20d3490ac37acd5f6d4d73d7fe0b3f7bccdec7a5ca6c5618cf30d3586768fa5`. Termux dependency compatibility is untested.

## Checks at intake

| Command | Observed result |
| --- | --- |
| `git status --short --branch`, `git branch -a`, `git ls-remote --heads origin` in each repository | Branches and intake heads as summarized above |
| `git merge-base 3d967df 1323ba7` in HORUS | `b93c61234fb3d7b0bc8da8dd9eb115e07f021b48` |
| `git merge-base --is-ancestor 3d967df dbf2b9d`, `git merge-base --is-ancestor 1323ba7 dbf2b9d`, `git diff --check 3d967df..dbf2b9d` | All passed |
| `git merge-base --is-ancestor 39ab8c4 9d2f07d` and `git rev-list --count 4bb8fec..9d2f07d` in Quantum Agent Lab | Ancestry passed and count was 2 |
| `python3 -I -B AGILE/plan.py check` in HORUS | Passed for 14 cards, five review sprints and the pinned policy. This planning check does not validate product behavior. |
| `/tmp/and/sdk/platform-tools/adb devices -l` | Empty device list |

Recovery, design and Edge Gallery kits and the MidQWest OTOC solvers are deferred to Sprint 09.
