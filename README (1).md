# HORUS-BIRE: saved logs into checked records

29 Dec 2026. Made against HORUS main b93c612. **Nothing here has been pushed, merged or installed.**

| Folder | What it is | State |
|---|---|---|
| `1-protocol/` | v1.0.0, v1.1.0, the change log with the reason for stopping, round 1 | GENERATED |
| `2-tool/horus-devlog.patch` | the reader, schema, template, command, tests and docs | EXECUTED: tests below |
| `3-analysis/` | `corpus-analysis.md` to read; `bundle/` with one record per prompt, better prompts and digests | EXECUTED |
| `4-horus/` | integration, timeline, contradictions, capabilities, prompt library, backlog | GENERATED |
| `5-dnalang/` | the same steps in DNA-Lang, the rejected draft and the parser output | VERIFIED syntax; simulated only |
| `6-evidence/` | new tests, the full HORUS suite with and without the patch, tests with deliberate faults, two reproduced defects | EXECUTED |

`MANIFEST.sha256` lists the digest of every file.

## Try it

From a clean HORUS checkout on a new branch:

```bash
git switch -c feat/devlog origin/main
git apply --check /path/to/horus-devlog.patch
git apply /path/to/horus-devlog.patch
.venv/bin/python -m pytest -q -p no:cacheprovider tests/test_devlog.py
horus devlog analyze YOUR_LOG.md --out ~/devlog-first
horus devlog verify ~/devlog-first
```

## The 16 things asked for

| # | Asked for | Where |
|---|---|---|
| 1 | Corpus analysis | `3-analysis/corpus-analysis.md` |
| 2 | Both-ways intent report | `3-analysis/bundle/report.md`; detail in `records.jsonl` (forward, backward, reconciled) |
| 3 | Timeline | `4-horus/timeline.md` |
| 4 | Record per prompt | `3-analysis/bundle/records.jsonl` |
| 5 | Original to better prompt | `3-analysis/bundle/refinements.jsonl` |
| 6 | Prompt library | `4-horus/prompt-library.md` |
| 7 | Capabilities | `4-horus/capability-registry.md` |
| 8 | Contradictions | `4-horus/contradiction-register.md` |
| 9, 12 | HORUS integration and plan | `4-horus/integration-spec.md` |
| 10 | Schema | `3-analysis/bundle/intent-record.schema.json` |
| 11 | DNA-Lang | `5-dnalang/` |
| 13 | Backlog | `4-horus/backlog.md`, `backlog.json` |
| 14 | Tests | in the patch; output in `6-evidence/` |
| 15 | Manifest | `MANIFEST.sha256`, `3-analysis/bundle/manifest.json` |
| 16 | Refined directive | `1-protocol/HORUS-BIRE-001-v1.1.0.md` |

DNA-Lang was checked with dnalang-core main 3f89aa8. Its `rfc8785` package was not installed; HORUS's own canonical JSON function stood in for it, so repeat the check on Node Beta before relying on the digests.
