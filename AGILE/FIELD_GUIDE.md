# HORUS Agile field guide

> Historical baseline and prior adoption procedure. See [current operations](README.md) for the integrated CLI. This checkout already includes the planner. Skip the archive installer and adoption patch.

Read `HORUS_AGILE_PLAN.md` for objectives and sprint order. `AGENTS.md` in this directory is the short agent handoff. `templates/records.md` supplies optional field lists for existing records. `Backlog/roadmap.json` contains 14 proposed work items. The code has no scheduling or production write commands.

## Reconcile the starting point

Inspected [HORUS main](https://github.com/quantum-osiris/horus/tree/8cd092fee94afc44af201111bee28bb92a63c6c6) at `8cd092fee94afc44af201111bee28bb92a63c6c6` and [dnalang-core](https://github.com/quantum-osiris/dnalang-core/tree/4069d445e5bba91ec151fe01ef5b80dfc776fd72) at `4069d445e5bba91ec151fe01ef5b80dfc776fd72`. The earlier engineering baseline used HORUS `0b16168`. The active Beta checkout may contain further commits and untracked work. Inspect it before acting.

```bash
cd /home/osiris/src/quantum-osiris/horus
git rev-parse --show-toplevel
git rev-parse HEAD
git status --short --branch --untracked-files=normal
git worktree list
command -v horus
ROOT="$PWD"
( cd /tmp && "$ROOT/.venv/bin/python" -I -c 'import horus; print(horus.__file__)' )
```

Compare paths with the intended environment. Never print credential-bearing remotes or secret values. If the import disagrees, diagnose the launcher and environment before editing. Keep operator edits intact. A divergent checkout is evidence to reconcile. It is never a reason to reset or discard work automatically.

The reviewed root contains [operating instructions](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/AGENTS.md), [a master specification](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/CLAUDE.md), [TASKS.md](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/TASKS.md), a project scheduler and sprint reports. No tracked AGILE directory appeared in that main revision. A previously reported local AGILE directory may contain work that has never reached main.

### Intake from the supplied directory listing

| Item | Disposition |
|---|---|
| `HORUS_procedure_diagnostics.patch` and `HORUS_write_accounting_tests.patch` | Reverse application checks passed on the corresponding files at the inspected HORUS revision. TASKS.md also records incorporation. Preserve the originals. Recheck local behavior before proposing more edits. |
| `HORUS_Research_Integrity.patch` | The earlier review patch passed a forward applicability check on the inspected files. HA-06 requires actual simulator and regression checks. No patch is automatically applied. |
| `horus_evidence_check.py` | Previous numerical diagnostic. Its default uses reduced historical observations. Use original archive inputs for HA-11. |
| `AGILE_PROJECT_MANAGEMENT_PLAN.txt`, `Quantum Agent Lab repositioning staged plan.md` and `Mistral Vibe v3.2.6 coding session.txt` | Only these names were present in the listing. Compare each local file with the current decision and backlog before importing any unique requirements. This kit leaves them in place. |
| `directory-tree.txt` and Zone.Identifier entries | Local inventory and download metadata. Exclude from work admission. Preserve existing files. |

For an existing patch, use `git apply --check <patch>` and `git apply --reverse --check <patch>` without applying it. A reverse match suggests it is already present. A forward match says it may apply. Both or neither require inspection of the owning code and tests. Record a disposition of present, candidate, superseded, conflicting or unresolved.

## Daily commands

```bash
python3 -I AGILE/plan.py list
python3 -I AGILE/plan.py next
python3 -I AGILE/plan.py brief HA-01
python3 -I AGILE/plan.py check
python3 -I -B AGILE/tests/test_plan.py
```

The first three inspect proposals. The last two check planning integrity. Test the actual product separately. In an inspected checkout, the following opt-in witness exercises only an in-memory SQLite database, with the installed source selected from `src/`.

```bash
python3 -I -B AGILE/witness.py
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_eqd_quality_directorate.py tests/test_s4_projects_scheduler.py
```

Run the appropriate broader offline suite after the focused tests. For the documented non-Windows profile, use `.venv/bin/python -m pytest -q -p no:cacheprovider --ignore=tests/test_s3_browser_desktop.py`. Record Windows desktop, live model, device and provider coverage separately. The planning kit does not install dependencies.

### Why the first two stories are open

The witness imports the reviewed [requirement functions](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/src/horus/quality/service.py#L182-L249) and [enqueue function](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/src/horus/projects/service.py#L454-L502). Under in-memory fixtures the following behavior was observed.

| Case | Baseline observation | Required disposition |
|---|---|---|
| Same verified R1 submitted again | Receipt retained | Keep this control green |
| R1 text or mandatory flag changed | Old verified status and receipt retained in both cases | Explicitly reject conflict or open a pending revision. Preserve the historical binding. |
| Two submissions without an intent key | Two queue rows with distinct generated keys | At accepted intake, require stable identity or reject a retry that cannot be safely linked. Two intentional independent jobs need separate decision IDs. |
| Same key and payload repeated | One row | Keep this control green |
| Changed objective using same key | Original row returned as a duplicate | Return a conflict without altering the original |

A different problem deserves a race test in HA-03. The [scheduler](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/src/horus/projects/service.py#L648-L668) requeues expired claims. Inspect the [completion update](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/src/horus/projects/service.py#L962-L980) for an owner and lease-generation comparison before accepting a late result. I identified this risk in source. A concurrent failure has yet to be reproduced. The [scheduled worker](https://github.com/quantum-osiris/horus/blob/8cd092fee94afc44af201111bee28bb92a63c6c6/src/horus/projects/service.py#L848-L869) currently sets `allow_new_tests=False`. Preserve protected tests while deliberately providing a governed route for a requested new regression.

## How the planning contract meets the product

1. `brief` returns `horus.agile.proposal.v1` with `authority = NONE`. The story key is `ha1/<repo>/<HA-ID>/<digest>`. The digest is SHA-256 over the card encoded using Python JSON with sorted keys, ASCII escapes and compact separators. This is a planning fingerprint. Keep it separate from signed mission bytes, runtime operation keys and attempt IDs.
2. Before accepting a proposal, reconcile existing operator intents, local drafts and open tasks, including tasks created without these identifiers. Freeze the decision, acceptance bytes, exact targets and destination. Check effective policy, eligible employee, original workspace and budget using existing HORUS services. The planning kit deliberately has no import-to-queue action.
3. The optional read-only projection recognizes the repository slug and an explicit `scheduled_tasks.dedup_key` equal to the story key in a reviewed **snapshot**. This is a proposed one-story mapping for analysis. The installed CLI does not automatically populate it. Unmapped tasks may still exist. Do not rewrite live rows for this view. For a future multi-attempt integration, preserve the story fingerprint as a separate link on the existing assignment and keep a distinct operation identity.
4. `RECORDED` requires a completed task, a passing nonempty receipt for the task and candidate path, unchanged mandatory R1…Rn behavior and links, a matching assignment, one passing non-fixture-class evaluation and a distinct accepting reviewer for the same diff and receipt. A conflicting contemporary review, missing evidence, stale contract or duplicate evaluation cannot advance the projection. This checks field relationships only. Re-verify the source revision, candidate bytes, grant, signer, actual independence, required sandbox and protected tests before relying on the result.
5. Optional use with a private, consistent, standalone SQLite backup is `python3 -I AGILE/plan.py next --snapshot /path/to/offline-backup.db --json`. Use a backup made with the SQLite backup API and validate its freshness. Never point this immutable reader at the live service database or a file copied without its WAL. Preserve the backup outside the repository. A busy writer prevents a fresh suggested assignment. Missing project data calls for inspection. An unrecognized mapping has no effect on the live product.

### Verify the language program

```bash
python3 -I -B AGILE/check_dna.py ../dnalang-core
```

The checker verifies nine reviewed pure module byte hashes before using those modules in an isolated Python process. It skips the package initializer and provider dependencies. It runs the strict 0.5 parser, semantic checks, [regulator lowering](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/rules_ir.py#L126-L173) and [reference execution](https://github.com/quantum-osiris/dnalang-core/blob/4069d445e5bba91ec151fe01ef5b80dfc776fd72/dnalang/semantics.py#L146-L203) on every eight-bit observation. Each tick must yield one expected signal and no other effect. The lock binds source, graph, trace and signal table. Normal planning needs no compiler installation.

If source pins differ, review the compiler changes before replacing pins. To propose an intentional policy change, edit the organism, independent expected priorities and negative tests together. Use `--emit` to write the proposed table to a separate temporary file. Compare changed decisions before updating the lock and its checksum. The checks detect drift. They do not authenticate the code supplying the checks.

## Optional repository adoption

```bash
git apply --check AGILE/adoption.patch
```

Inspect the two hunks. They add a pointer in root AGENTS.md and offline checks in the existing HORUS CI job. If adopting these local edits use `git apply AGILE/adoption.patch`, review `git diff -- AGENTS.md .github/workflows/ci.yml` and run the checks above. No remote operation is required. Roll back only matching hunks after `git apply --reverse --check AGILE/adoption.patch`. If the checkout differs, preserve recent edits and reconcile manually. The installer never applies this patch.

A conflict on install stops before writing when detected in preflight. Exclusive creation also refuses files created concurrently. An interrupted installation can leave a subset of new files. Inspect that subset and rerun to add only missing files. The installer neither deletes local files nor imports the plan into HORUS.

## Validation record

The isolated Linux workspace used selected source files from the indicated revisions. This was not the user's running WSL service.

| Exercise | Observed result |
|---|---|
| Planning tests on Python 3.12 and 3.13, standalone and with the reviewed HORUS schema | 18 test methods passed on each profile |
| Strict DNA-Lang triage | 256 of 256 evaluations matched the independent precedence rule |
| Product witness on the reviewed modules | Five methods. Two unchanged-input controls passed. Three methods exposed four failing assertions including the two R1 variants. Exit 1 is expected on this baseline. |
| Disposable Git repository | Preview, origin checks, conflict and symlink refusal, existing draft preservation, idempotent installation, optional patch apply and reversal checked |
| Live project scheduler, full regression suite, WSL service, device, hosted Lab, inference, Aer, QPU, deployment | NOT_RUN for this delivery |

The kit creates no credentials, receives no approval and contains no provider or database snapshot. The included manifest checks packaging consistency only.
