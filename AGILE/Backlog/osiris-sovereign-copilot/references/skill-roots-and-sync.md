# Skill roots and sync

- id: `20261207-skill-roots-and-sync`
- updated: 2026-12-07
- volatility: medium
- tags: `skills`, `workspace`
- related: `20261207-workspace-and-tests`, `20261207-lessons-learned`
- sources: osiris-cli `scripts/bootstrap_osiris_agents.py` and AGENTS.md v6.0.0 section 5 (operator-supplied, 2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.8 (2.1, P29, E31); Antigravity session log of 2026-12-07 (AUDIT-REPORTED); vendor skill docs as read on 2026-12-06; this skill's scripts
- summary: Where each agent harness discovers skills, the eight OSIRIS skills and the five roots they are synced to, the bootstrap validator rules, and how this skill is validated and synced.

## Discovery roots by harness

| Harness | Project roots | Personal roots | Source |
|---|---|---|---|
| GitHub Copilot (VS Code agent mode, coding agent, CLI) | `.github/skills`, `.claude/skills`, `.agents/skills` | `~/.copilot/skills`, `~/.agents/skills` | GitHub docs as read 2026-12-06; VS Code itself reads `.github/skills` and `~/.copilot/skills` |
| Claude Code | `.claude/skills` | `~/.claude/skills` | Anthropic docs |
| Antigravity (`agy`) | `.agents/skills` | Windows `%USERPROFILE%\.gemini\config\skills` | Antigravity docs and v0.8 |
| OSIRIS (osiris-cli) | `./.agents/skills`, which overrides a global skill of the same name and fails closed if invalid | `~/.agents/skills` (opt-in) | osiris-cli AGENTS.md section 5 |
| M365 Copilot Cowork | none | OneDrive `Documents/Cowork/skills/<name>/` | Cowork docs |

Vendor roots change. If a harness does not pick up a skill, check its current
docs before moving files. Skills launched from Windows (for example
Antigravity started in `C:\Windows\System32`) do not see WSL folders unless
the skill is mirrored to a Windows root (AUDIT-REPORTED, 2026-12-07).

## The eight OSIRIS skills (v0.8 P29)

| Skill | Use it for | Companion files |
|---|---|---|
| `osiris-preflight-check` | Read-only preflight: ledgers, sibling repos, Ollama tags, orphan runs, sandbox suites | none |
| `osiris-sandbox-patch` | Minimal zero-stub osiris-cli patches under SYS-025 and `SafePathGuard` | none |
| `osiris-dual-node-sync` | Wireless ADB pairing, SSH and ADB forwards, commit alignment, bundle staging | none |
| `osiris-claims-grounding-audit` | SYS-024 claims register, citations, metrics, SYS-026 Speaking Gate | none |
| `osiris-session-audit` | A pasted terminal session turned into a numbered evidence record | none |
| `devn` | Steward of DEV-ENVIRONMENT-AND-ROADMAP | `references/agents-workspace-guide.md`, `references/audit-phase0.md` |
| `exotic-physics-paper` | CRSM results translated into peer-review language, templates, statistics checklist | none |
| `osiris-node-beta-bootstrap` | Node Beta Windows bootstrap; only the operator runs the script | `scripts/bootstrap_node_beta_windows.ps1` |

The osiris-cli bootstrap MANIFEST also ships `deep-research` (with
`references/researcher.md`, `references/report-writer.md`) and
`deploy-to-vercel`.

v0.8 records all eight synced to five roots with `36/36` `verify_skill_schema`
checks and `31/31` `test_unified_skills` / `test_skill_router` tests passing
(E31, E33): `C:\Users\osiri\.gemini\config\skills`,
`C:\Users\osiri\.agents\skills`, WSL `~/.agents/skills`,
`~/src/quantum-osiris/.agents/skills` and
`~/src/quantum-osiris/osiris-cli/.agents/skills` (with
`.claude/skills -> ../.agents/skills`).

## Skills inside osiris-cli

- `tests/test_unified_skills.py` asserts that the `*.md` files under
  `.agents/skills` are exactly the bootstrap MANIFEST entries, that MANIFEST
  text equals disk text, and that every skill found by
  `discover_skills(workspace_root, home_dir)` is in
  `osiris_cli/skill_router.SKILL_ROUTES` with a `## Model Routing` section
  naming `osiris skills route <name>`. Test source seen in a session log;
  AUDIT-REPORTED.
- So this skill stays out of `osiris-cli/.agents/skills` unless the operator
  approves a MANIFEST and router change in that repo.

## Bootstrap validator rules

From `verify_skill_schema` and `verify_reference_doc` in the supplied
`bootstrap_osiris_agents.py`:

- No em dash (U+2014) or en dash (U+2013) anywhere in SKILL.md or a reference.
- SKILL.md matches `^---\n(.*?)\n---\n(.+)$`; every frontmatter line contains
  `:`; the keys are exactly `name` and `description`.
- `name` matches `^[a-z0-9]+(-[a-z0-9]+)*$`, is at most 64 characters and
  equals the folder name. `description` is 20-1024 characters and contains
  "use when" (any case).
- The body has 1-500 lines, and every `references/<file>.md` it mentions
  exists. Nested paths such as `references/a/b.md` are not checked at all.
- A reference starts with `# ` and has 10-500 lines.
- `verify_installation` adds: no CR byte, valid UTF-8, trailing LF.
- `--verify-only` checks only MANIFEST files and the two repo symlinks
  (`CLAUDE.md -> AGENTS.md`, `.claude/skills -> ../.agents/skills`).
- `--global-links` (opt-in) makes `~/.agents/skills` canonical, copies
  non-conflicting entries from `~/.claude/skills`, `~/.gemini/skills`,
  `~/.vibe/skills` and `~/.copilot/skills` into it, and replaces
  `~/.claude/skills` and `~/.gemini/skills` with absolute symlinks to it
  (real folders are renamed `*.bak.<UTC stamp>`). `~/.copilot/skills` stays a
  real folder. Note that it links `~/.gemini/skills`, not
  `~/.gemini/config/skills`.

## This skill

- Master: `C:\Users\osiri\OneDrive\Documents\Cowork\skills\osiris-sovereign-copilot\`
  (WSL: `/mnt/c/Users/osiri/OneDrive/Documents/Cowork/skills/osiris-sovereign-copilot`).
  Edit only the master; every other copy is a mirror.
- Validate: `python3 -I scripts/check-skill.py` runs the bootstrap rules
  above, this knowledge base's rules (registry, metadata, tags, links) and a
  credential scan. It reads files only.
- Sync from WSL: `bash scripts/sync-skill.sh` copies to
  `$WS/.github/skills/<name>` and `$WS/.agents/skills/<name>`
  (`WS=${OSIRIS_WORKSPACE:-$HOME/src/quantum-osiris}`). `--home` adds
  `~/.agents/skills`, `~/.copilot/skills` and `~/.claude/skills`, skipping any
  that resolve to the same folder (after `--global-links`, `~/.claude/skills`
  is `~/.agents/skills`). `--dry-run`, `--prune` and `--mode link` exist.
- Sync from Windows: `scripts\Sync-OsirisSkill.ps1` validates through WSL,
  copies to `%USERPROFILE%\.copilot\skills`, `%USERPROFILE%\.agents\skills`
  and `%USERPROFILE%\.gemini\config\skills` with `-WindowsHome`, then runs the
  WSL sync.
- Both copy only `SKILL.md`, `references/*.md` and `scripts/*.sh|*.ps1|*.py`,
  check SHA-256 after copying, never commit, and delete only with `--prune`.
- The PowerShell-to-WSL quoting trap is lesson L4 in
  [Lessons learned](lessons-learned.md).
