# OSIRIS knowledge base index

This folder is the skill's knowledge base: dated, sourced notes about OSIRIS
facts that change. SKILL.md holds the procedure and the rules; the notes hold
the facts. This index is the only registry: a note that is not listed here is
not part of the knowledge base.

## How to use (agents)

1. Read this index, pick one to three notes by their summaries, and open only
   those. Each note has short H2 sections; read the one you need.
2. Check the note's `updated` date and `volatility` before trusting it.
   `high` means state on that date: capture it again (each high note says how)
   and quote your own output. `medium` means paths, commands and schemas: check
   again when one fails. `low` means rules and lessons.
3. Inline tags outrank the date: `VERIFIED` (terminal, probe, commit or CI on
   the stated date), `AUDIT-REPORTED` (audit, walkthrough or roadmap entry; raw
   evidence not reproduced here), `CLAIMED`, `TODO`, `SPEC`.
4. Cite note ids in your handover. List anything you saw that contradicts a
   note under `KB drift`. Do not edit the skill unless the operator asks.

## How to update (maintainers)

- Edit the master copy only (see `20261207-skill-roots-and-sync`).
- Same topic, new facts: edit the note in place and bump `updated`. A new
  topic: a new note with a new id, registered here in the same change. Never
  reuse or change an id; never delete a lesson.
- The `summary` line of a note and its registry line below must be identical,
  and the registry title must equal the note's H1.
- A link from one note to another needs the target id in `related`.
- Use only the tags listed below. Add a tag here before using it.
- ASCII only, no em or en dashes; every file starts with `# ` and has 10-500
  lines (the OSIRIS bootstrap validator rejects anything else).
- Then run `python3 -I scripts/check-skill.py` and the sync script.

## Note metadata

Each note starts with its H1, a blank line, then exactly these seven lines in
this order:

```text
- id: `YYYYMMDD-slug`          slug = file name without .md; permanent
- updated: YYYY-MM-DD
- volatility: high | medium | low
- tags: `tag`, `tag`
- related: `id`, `id`          or: none
- sources: where the facts come from, with dates
- summary: one sentence, identical to the registry line
```

## Controlled tags

`workspace`, `tests`, `git`, `state`, `defects`, `deploy`, `net`, `adb`,
`android`, `alpha`, `beta`, `security`, `governance`, `receipts`,
`approvals`, `dnalang`, `qec`, `providers`, `ide`, `oauth`, `skills`,
`lessons`

## Registry

### Volatility high: state on the stated date, capture again before acting

- `20261207-repo-state` -- [Repo state](repo-state.md) -- Last recorded branch, HEAD, CI and deploy state of the four core repos on 2026-12-07, and how to capture it again before relying on it.
- `20261207-open-defects` -- [Open defects and roadmap gates](open-defects.md) -- Open defects with priority and acceptance test, the defects closed on 2026-12-07, older known failures to re-check, and the open operator questions.
- `20261207-ports-and-adb-alpha` -- [Ports, ADB and Node Alpha](ports-and-adb-alpha.md) -- Both nodes' hardware, every known port with its owner, required policy and last state, the reverse-tunnel exposure, the ADB and APK install rules, and Termux limits.
- `20261207-quantum-ide-production` -- [Quantum Agent Lab production](quantum-ide-production.md) -- The production surface of quantum-ide on 2026-12-07, covering canonical origin and cookies, OAuth routes and the Zenodo flow, Vercel projects and env aliases, and the Supabase project and vault.

### Volatility medium: paths, commands and schemas

- `20261207-workspace-and-tests` -- [Workspace layout and offline tests](workspace-and-tests.md) -- What each top-level folder of the quantum-osiris workspace is, the exact offline test commands per repo, and the test-isolation rules to keep true.
- `20261207-jcs-pqc-governance` -- [Canonical JSON, receipts and ledgers](jcs-pqc-governance.md) -- How OSIRIS canonicalizes, hashes and chains evidence (RFC 8785, golden Bell parity, JSONL ledgers), the schema registry with implementation status, and what is and is not true about keys and post-quantum signatures.
- `20261207-dnalang-qec-providers` -- [DNA-Lang, QEC and quantum providers](dnalang-qec-providers.md) -- The quantum execution path from DNA-Lang source through simulators and QEC to provider adapters, with the conformance rules, preregistration rules and provider denial-first rules.
- `20261207-quantum-ide-patterns` -- [quantum-ide code patterns](quantum-ide-patterns.md) -- How quantum-ide and the portfolio app are built and tested, and the code patterns for the model router, Research Radar, proposals, icons and the capsule worker.
- `20261207-skill-roots-and-sync` -- [Skill roots and sync](skill-roots-and-sync.md) -- Where each agent harness discovers skills, the eight OSIRIS skills and the five roots they are synced to, the bootstrap validator rules, and how this skill is validated and synced.
- `20261210-google-oauth-readonly-knowledge` -- [Google OAuth read-only knowledge connectors](google-oauth-readonly-knowledge.md) -- How OSIRIS mints persistent read-only Google OAuth tokens (Drive, Gmail, Notebooks) and ingests external files into governed knowledge stores without leaking secrets.

### Volatility low: rules and lessons

- `20261207-governance-authority` -- [Authority, gates and execution classes](governance-authority.md) -- Who or what may authorize an action in OSIRIS, the approval objects and their implementation status, the SYS gates, the four execution classes, BGAO and the Microsoft Agent Framework Phase 0 boundary.
- `20261207-lessons-learned` -- [Lessons learned](lessons-learned.md) -- Dated traps that cost real time in OSIRIS work, each with the symptom, the actual cause and the check that would have caught it.
