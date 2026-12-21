# quantum-ide code patterns

- id: `20261207-quantum-ide-patterns`
- updated: 2026-12-07
- volatility: medium
- tags: `ide`, `tests`
- related: `20261207-quantum-ide-production`, `20261207-dnalang-qec-providers`, `20261207-repo-state`
- sources: root AGENTS.md (2026-12-07); DEV-ENVIRONMENT-AND-ROADMAP v0.8 (P26, P27, C06, C07); Antigravity walkthroughs of 2026-12-06 and 2026-12-07 for file paths (AUDIT-REPORTED)
- summary: How quantum-ide and the portfolio app are built and tested, and the code patterns for the model router, Research Radar, proposals, icons and the capsule worker.

File paths marked AUDIT-REPORTED come from agent walkthroughs; `git grep`
before you rely on them. Current HEAD and test counts: [Repo state](repo-state.md).
Origin, OAuth, Vercel and Supabase: [Quantum Agent Lab production](quantum-ide-production.md).

## Build and test

- Next.js 16 App Router and TypeScript, pnpm through corepack, plus a Python
  worker. v0.8 records 73/73 routes building on `94b0a31f`.
- `corepack pnpm test` runs `node scripts/run-tests.mjs`, which imports `.ts`
  files directly through Node's type stripping. Keep TypeScript erasable: no
  `enum`, no `namespace` with runtime code, no constructor parameter
  properties, no `import x = require()`. Write relative imports with the `.ts`
  extension. Planner tests are Python `unittest` (`test:planner`). Worker
  conformance and receipt-provenance tests are `test:worker`.
- A secret-token scan test guards commits and logs (C07, `ok 12` at v0.8).

## Model routing (L1 BYOK auto-router)

- `lib/osiris/router.ts`, `lib/osiris/ai-model-resolver.ts` and
  `app/api/osiris/copilot/route.ts` (AUDIT-REPORTED paths). Intents:
  `codegen_patch`, `quantum_reasoning`, `research_synthesis`, `general`. The
  route carries 15 Tier 1-3 tools: add routing around them, never drop or
  rename one. VERIFIED as behavior in v0.8 (P27).
- AI SDK `ai@6.0.97` with `@ai-sdk/openai` and `@ai-sdk/anthropic`. For
  OpenAI-compatible endpoints (Mistral, Gemini's OpenAI endpoint, Ollama), call
  `createOpenAI({ baseURL, apiKey }).chat(modelId)`, not `provider(modelId)`,
  so requests use Chat Completions instead of `/v1/responses`.
- Read the first stream chunk before flushing headers, so a 401, 429 or 5xx
  on step 0 trips the sliding-window circuit breaker (60 s transient, 300 s
  auth) and fails over in the same turn. Keep the `X-OSIRIS-Copilot-Source`
  and `X-Osiris-Route-Trace` headers. Breaker keys are masked as
  `provider:lenN:sha256_8`, never raw keys (C07).
- Vault providers include `google` and `bluequbit` (migration
  `20261206000001`); see the production note.

## Research Radar

- `lib/osiris/research-radar.ts` (AGENTS.md), with
  `app/api/osiris/research-radar/route.ts` and
  `components/workbench/osiris-research-radar.tsx` (AUDIT-REPORTED).
- Pass 1 searches canonical physics with the OSIRIS-specific tokens stripped.
  Pass 2 scopes to the OSIRIS and DNA-Lang ecosystem on Zenodo and GitHub. The
  passes are fused by reciprocal rank fusion (k = 60, 1.25x ecosystem boost).
  VERIFIED as behavior in v0.8 (P27).
- External titles, abstracts and metadata pass `sanitizeExternalText` (strip
  HTML, ASCII control characters and prompt-injection directives, leaving
  `[SYS-025-REDACTED]`) before the UI or a model sees them (C06). HTTP goes
  through an injected fetch with `AbortSignal.timeout(8000)`. Server-side calls
  to zenodo.org send `OSIRIS_HTTP_USER_AGENT`.
- One invalid GitHub `user:` qualifier fails a whole search with HTTP 422.
  Retry each handle on its own, drop the invalid ones, and broaden the query
  when it returns zero hits. Never add network access to pass a test.

## Proposals and the editor

- Edits proposed by a model (`.dna` or code) stay in a pending proposal with a
  diff preview (the `GovernedPatchProposal` pattern). Never write to
  `editorSource` automatically. Applying is a separate user action. Confirm
  the type exists before importing it.
- Icons live in `public/` with a `?v=osiris2` cache-busting query in
  `app/layout.tsx` (OSIRIS Helix, P26). Do not add a second `app/icon.svg`
  (route conflict).

## Capsules and the worker

- `lib/osiris/capsule.ts` builds `osiris.execution-capsule.v1`.
  `worker/osiris_capsule_handler.py` produces `osiris.evidence-bundle.v2` and
  runs on Beta as the 127.0.0.1:8788 capsule handler. From AGENTS.md.
- `worker/test_phase2_conformance.py` keeps the Python worker and the
  TypeScript engine on the same gate set. A gate missing from either side must
  raise, never fall through (the `ccx` lesson in [DNA-Lang, QEC and providers](dnalang-qec-providers.md)).

## quantum-osiris-portfolio (quantumosiris.com)

- Next.js 16 (pnpm@12.3.4): `pnpm dev`, `pnpm build`, `pnpm typecheck`,
  `pnpm test` (`scripts/run-tests.mjs`).
- Tests need Node with TypeScript type stripping (>=22.18 or >=23.6). The
  runner checks `process.features.typescript` and otherwise looks for another
  Node (`$OSIRIS_NODE_BIN`, `$OSIRIS_TEST_NODE`, `PATH`, Termux
  `$PREFIX/bin/node`, `../toolchains/*/bin/node`).
- Records live in the browser under `osiris.mission.v1` with a hash-chained
  activity log. An unreadable store is set aside, never deleted.
