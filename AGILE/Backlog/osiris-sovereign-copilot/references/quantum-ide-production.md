# Quantum Agent Lab production

- id: `20261207-quantum-ide-production`
- updated: 2026-12-07
- volatility: high
- tags: `ide`, `oauth`, `deploy`, `security`
- related: `20261207-quantum-ide-patterns`, `20261207-lessons-learned`, `20261207-repo-state`
- sources: DEV-ENVIRONMENT-AND-ROADMAP v0.8 (2026-12-07; C06, C11, P23, P28, P30, R24, R25, section 4, E26-E32); Antigravity walkthrough of 2026-12-07 for file names and Vercel scopes (AUDIT-REPORTED); root AGENTS.md (2026-12-07)
- summary: The production surface of quantum-ide on 2026-12-07, covering canonical origin and cookies, OAuth routes and the Zenodo flow, Vercel projects and env aliases, and the Supabase project and vault.

Everything here is production. Read and probe only with approval for network
access; every change is an operator action (SKILL.md I3). Deploy IDs and
commits: [Repo state](repo-state.md).

## Origin and cookies (C11)

- Canonical origin `https://www.quantumagentlab.com`. Bare
  `quantumagentlab.com` answers `308` to the same path on `www` (Vercel Edge),
  backed by `next.config.mjs`, `lib/osiris-hosted-workspace/proxy.ts` and
  `resolveCanonicalOAuthOrigin`. VERIFIED (v0.8 E29).
- Auth and OAuth state cookies are scoped to `.quantumagentlab.com` only on
  `*.quantumagentlab.com` hosts (`sharedCookieDomain(hostname)` in
  `config.ts`); localhost and `*.vercel.app` stay host-scoped. Behavior
  VERIFIED (C11); file names AUDIT-REPORTED.
- Drift: the root AGENTS.md (2026-12-07 copy) still says apex and `www` both
  serve the app with host-scoped cookies. Production no longer does. Report the
  drift in your handover; do not edit AGENTS.md unless asked.
- Probe redirects with a no-follow client (`curl -sSI <url>`), never a
  browser, and only with network approval.

## OAuth and the Zenodo flow

- Routes: `app/api/osiris/oauth/[provider]/start/route.ts` and
  `.../callback/route.ts`. Primary Zenodo callback
  `https://www.quantumagentlab.com/api/osiris/oauth/zenodo/callback`; the
  legacy `/api/integrations/zenodo/callback` is a 307 query-preserving alias.
  Refresh worker `scripts/osiris-oauth-refresh-worker.mjs`. AUDIT-REPORTED
  paths.
- `OSIRIS_HTTP_USER_AGENT` (`OSIRIS-Quantum-IDE/1.0 (+https://www.quantumagentlab.com)`)
  is exported from `lib/osiris/oauth-providers.ts` and used by the callback,
  the refresh worker, `research-radar.ts` and `zenodo-deposit.ts`. Every new
  server-side call to zenodo.org must send it: the CERN WAF answers Node's
  default `User-Agent: node` with `403` `text/html` (R24, lesson L1 in
  [Lessons learned](lessons-learned.md)). The callback reports the upstream
  status in `X-OSIRIS-OAuth-Upstream-Status`.
- OAuth error codes that reach the UI are whitelisted
  (`normalizeOAuthErrorCode`, C06). Never echo a provider's error body.
- The Zenodo app is a Confidential client (R25 closed). Scopes
  `deposit:write deposit:actions user:email`. The vault row in Supabase
  `tenant_provider_secrets` (provider `zenodo`, `auth_kind=oauth`) holds access
  and refresh tokens; access expires 2027-02-05 unless the refresh worker runs.
  VERIFIED (v0.8 E32). Revoke from the Integrations UI
  (`DELETE /api/osiris/integrations`).
- Env names: the code accepts `ZENODO_OAUTH_CLIENT_*` and `ZENODO_CLIENT_*`
  (`resolveOAuthClientCredentials`). A fingerprint mismatch between the two
  names is usually vocabulary drift. Compare names, lengths and `sha256[:10]`
  only; v0.8 section 2.3 lists the recorded fingerprints.

## Vercel

| Project | Scope | Serves | Token env (name only) |
|---|---|---|---|
| Quantum Agent Lab `prj_R2STKCjKlmAhszmnNAfdsDxBrAWq` | team `osirisdnalang-3344s-projects` | `www.quantumagentlab.com` production | `VERCEL_ACCESS_TOKEN` |
| `osiris-ef51` `prj_6oHRLX2sgJfM7rClEcLa38pKNe8T` | mirror | `quantum-ide-snowy.vercel.app` | `VERCEL_API_TOKEN` |

- `.vercel/project.json` in quantum-ide pointed at the mirror (`osiris-ef51`),
  not production (AUDIT-REPORTED, 2026-12-07). Confirm the scope
  (`vercel whoami`, `vercel teams ls`, `vercel project ls`) before reading or
  changing env vars. Pass a token through `VERCEL_TOKEN` in the environment,
  never `--token` on argv.
- Aliases that move together, in all three environments on both projects
  (11 synced at v0.8 E26):
  - publishable: `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`,
    `OSIRIS_WORKSPACE_SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_PUBLISHABLE_KEY`
  - URL: `NEXT_PUBLIC_SUPABASE_URL`, `OSIRIS_WORKSPACE_SUPABASE_URL`,
    `SUPABASE_URL`
  - server only, never `NEXT_PUBLIC_*`: `SUPABASE_SECRET_KEY`,
    `OSIRIS_MCP_SUPABASE_SECRET_KEY`
- `NEXT_PUBLIC_*` values are inlined at build time, so an env change needs a
  fresh deployment. Preview first; production deploys, promotions and env
  changes are operator actions (plan them with the `deploy-to-vercel` skill if
  installed). `vercel env pull` writes secrets to disk: treat that file as a
  secret file.

## Supabase (project `eirdsaeutzkzepibnfxf`)

- Keys: `sb_publishable_*` (client and SSR) and `sb_secret_*` (server only).
  Legacy `anon` and `service_role` JWT keys are disabled after the rotation
  (P23). `Unregistered API key` means a stale publishable key; `Legacy API keys
  are disabled` means a legacy JWT is still configured.
- Migration `20261206000001_osiris_google_bluequbit_providers.sql` adds
  `google` and `bluequbit` to the provider check. Live (v0.8 E26).
- Vault: AES-256-GCM with `OSIRIS_VAULT_MASTER_KEY` (server only). The browser
  gets connection status and a short fingerprint, never a token.
- Schema changes: inspect the existing tables first, apply to a branch, run RLS
  denial tests, write the down-migration. A production migration is an
  operator action.
