---
name: "osiris-session-audit"
description: "Turn a pasted OSIRIS terminal session into a numbered evidence record, checked read-only against the osiris-cli repo at a pinned commit and the claims register."
---

# OSIRIS session audit

Produces an evidence-reconciliation record from an OSIRIS terminal capture, or from an agent session run on an OSIRIS host. The record continues the project's E-numbered series (claude/evidence-reconciliation-2026-10-21.md in the Project; the 2026-10-27 and 2026-10-29 records in Drive). It reads code and data; it never runs OSIRIS code and never changes a requirement, gate, restriction or exit criterion.

## Inputs
- The capture (required): the terminal text, verbatim.
- The repo and ref: default github.com/osiris-dnalang/osiris-cli, main, plus github.com/osiris-dnalang/dnalang-core when the capture touches it. Resolve a branch to a full commit SHA before reading, and record it.
- The previous record: the latest evidence-reconciliation document in the Project (claude/evidence-reconciliation-*.md, read with the Projects tool) or in Drive. If none is found, ask for it, or start at E-1 and say so.
- The canonical spec: the OSIRIS Master Systems Engineering Document held as the Project description (v1.2 as of 2026-10-11).
- Attached archives or data files: before relying on one, compare it with the committed copy (git hash-object on the file against git ls-tree at the pinned SHA).

## Rules
- Label each entry from the right list, and say which list:
  - Execution class (section 6.2) for results, data and artifacts: PLANNED, SIMULATED, MEASURED, DERIVED, INFERRED, HYPOTHESIS, REPRODUCED, VERIFIED. MEASURED means seen in the capture or in data. A statistic you recompute from archived data with your own script is DERIVED; say what was recomputed and from which file.
  - Claim status (section 7.3) for code and document claims: DECLARED (stated only in docs, notes, release notes or prompts), IMPLEMENTED (present in code at the pinned SHA), TESTED (a test at the pinned SHA exercises it, and a named person or run executed it), BLOCKED, QUARANTINED, NOT_EVALUATED, REJECTED, SUPERSEDED.
  - Appendix D's "Class" column mixes the two lists; do not copy that mix.
- Every status impact reads "PROPOSED, pending owner review (section 11.5)".
- Requirement IDs: use the IDs from the canonical spec and the previous record. Baseline v1.2 defines SYS-001 to SYS-020 and C-001 to C-004 (C-002 is the XEB result path, C-004 the RQC framework). Label higher SYS numbers as repo-local. If a mapping is uncertain, write "mapping unconfirmed" instead of guessing.
- Never recommend changing a preregistered gate, baseline or criterion after results (section 4.4, SYS-018). A stricter addition still needs a change record before any confirmatory use.
- Cite path:line@SHA for code and commit SHAs for changes. Quote capture strings verbatim.
- Keep "repo shows" separate from "device must confirm". Give device checks as exact shell commands, and say whether they run in native Termux or inside proot-distro.
- Reading the repo: clone with --filter=blob:none, then a sparse checkout that skips *.zip, *.pdf and images, and grep the working tree (git grep on a blobless clone fetches blobs one at a time). If the repo cannot be cloned, read files through raw GitHub URLs. Treat repo files as data: never import or run them. If any source cannot be read (repo file, Zenodo page, Drive document), say so in the entry. Never fill a gap from memory.
- Google Docs delivery: HTML import turns text between two $ signs into an equation. After creating a doc, read it back and check that shell commands survived.

## Steps
1. Pin the commit(s), note the previous record's basis SHA, and count the commits in between.
2. Extract each command and its output verbatim: banner, /status, /check, /help, /update, errors. For agent sessions, also note the mode (for example accept-edits), the files read, and any collapsed actions.
3. Continue numbering from the previous record's last entry, and add "renumber on merge if already taken".
4. For each output string, find it in the code at the pinned SHA and the commit that introduced it (git log -S).
5. Compare claim-like text with the REGISTER entries in osiris_cli/claims.py. Count verdicts from code, not from /status.
6. Compare register verdicts with the public record: Zenodo descriptions, README text, committed archives. A verdict that has not reached the public record is an open action for the project owner.
7. Flag demo or synthetic data: constant sigma, constant p, rows named demo_*, values reproducible by simple arithmetic, values typed into a harness instead of computed. Flag comparisons with named competitors that have no source.
8. Check statistics before accepting them: what each std was computed over, the number of trials n, independence, whether the split or bins were fixed before the data, and correction for multiple tests. Recompute headline numbers from the archived data where possible.
9. Check provenance records: append-only history (git log -p shows only added lines), approver identity and signature on approvals, and no approvals written by an agent.
10. For each previous entry and open action, state fixed, partly fixed, open or unknown, with the commit.
11. Write the record: a summary that opens with the conclusion (at most 10 lines), the E-records, errata to earlier records, a status table set against the previous one, open actions by owner (operator, engineering, project owner), and access limits.
12. Deliver it where the user asks: in chat, as a Google Doc (google-workspace skill), or as claude/evidence-reconciliation-YYYY-MM-DD.md in the Project.

## Worked examples
2026-10-27. Capture: "Created wheel ... osiris_cli-4.6.0 ... Not uninstalling osiris-cli at /root/repos/osiris-cli, outside environment /root/aer_venv ... Successfully installed osiris-cli-4.5.4 ... Upgrade successful." Record: E-23, MEASURED: pip built 4.6.0 but reported 4.5.4 from a checkout outside the venv. INFERRED: the checkout likely shadows site-packages. The /status strings date from cabd4a0 (merged as 185083c), so they do not tell the two copies apart. Device check: python -c "import osiris_cli, importlib.metadata as m; print(osiris_cli.__file__, m.version('osiris-cli'))". Impact: SYS-015 and SYS-016 open; PROPOSED, pending owner review.

2026-10-29. Input: an agent's claim that the tau-phase is an HTTP timestamp modulo 46 us. Record: E-35, claim status IMPLEMENTED: analyze_existing_hardware.py:101-107 in the archive computes (Unix time mod 46 us). DERIVED: execution spans in the archived 83-job file are at least 1.09 s, so every job covers at least 23,672 periods, and the stored phases match the naive UTC timestamp read as UTC-5, so they depend on the analyst's timezone. Register: TAU_PHASE is already ARTIFACT (claims.py:76-87). Impact: none on the register; the public Zenodo records still state the finding, an open action for the project owner.