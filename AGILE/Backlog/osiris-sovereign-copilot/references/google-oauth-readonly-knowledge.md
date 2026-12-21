# Google OAuth read-only knowledge connectors

- id: `20261210-google-oauth-readonly-knowledge`
- updated: 2026-12-10
- volatility: medium
- tags: `oauth`, `security`, `workspace`, `ide`
- related: `20261207-quantum-ide-production`, `20261207-workspace-and-tests`, `20261207-lessons-learned`
- sources: Google OAuth 2.0 Playground flow observed with operator (2026-12-10); osiris-cli `osiris_cli/google_readonly.py` and `osiris_cli/artifact_ingest.py` (2026-12-10); quantum-ide `lib/osiris/google-readonly-import.ts` (2026-12-10)
- summary: How OSIRIS mints persistent read-only Google OAuth tokens (Drive, Gmail, Notebooks) and ingests external files into governed knowledge stores without leaking secrets.

## Scope boundary (read-only only)

OSIRIS uses only these three Google OAuth 2.0 data scopes (plus optional `openid` and `userinfo.email` identity scopes):

- `https://www.googleapis.com/auth/drive.readonly`
- `https://www.googleapis.com/auth/gmail.readonly`
- `https://www.googleapis.com/auth/notebooks.readonly`

Write, send, modify or delete scopes (`drive`, `gmail.modify`, `gmail.send`, `cloud-platform`) are never requested by the OSIRIS read-only knowledge connector. Every upstream data fetch uses HTTP `GET` (only `https://oauth2.googleapis.com/token` uses `POST`, strictly to exchange a refresh token for a short-lived access token in memory).

## OAuth 2.0 Playground gotchas and persistent tokens

1. **Legacy Chrome Webstore banner:** Selecting any `drive.*` scope in `https://developers.google.com/oauthplayground` displays a banner recommending the Chrome Webstore "OAuth 2.0 Playground Drive app". Click **Dismiss**; no browser extension is required.
2. **Authorization code lifetime:** Step 1 redirects back with `?code=4/0A...`. That authorization code is single-use, expires after about 10 minutes, and is bound to the OAuth Client ID and Client Secret that initiated Step 1. If Step 2 (`Exchange authorization code for tokens`) returns `invalid_grant`, re-run Step 1 (`Authorize APIs`).
3. **24-hour Playground auto-revocation:** Refresh tokens minted under Google OAuth Playground's shared default Client ID are automatically revoked by Google after 24 hours. Use them only for one-off interactive checks.
4. **Minting a persistent Refresh Token (own GCP OAuth client):**
   - In Google Cloud Console (`APIs & Services -> Credentials`), create an **OAuth 2.0 Client ID** of type **Web application** and add `https://developers.google.com/oauthplayground` under **Authorized redirect URIs**.
   - Enable **Google Drive API**, **Gmail API** and **Notebooks API** (Vertex AI Workbench) on that GCP project.
   - In OAuth 2.0 Playground, open the top-right **OAuth 2.0 configuration** gear menu, check **Use your own OAuth credentials**, and enter your **OAuth Client ID** and **OAuth Client secret** before running Step 1 and Step 2.
5. **7-day Testing consent-screen cap:** If the GCP OAuth Consent Screen publishing status is left in **Testing**, Google still expires refresh tokens after 7 days. Set the consent screen to **In production** (or **Internal** inside a Google Workspace org) for long-lived refresh tokens.

## Local secret storage and I2 fingerprint rules

Store credentials outside git in `$OSIRIS_HOME/google_oauth.env` (default `~/.osiris/google_oauth.env`, mode `0600`) or inject them via environment variables:

- `GOOGLE_CLIENT_ID` (or `OSIRIS_GOOGLE_CLIENT_ID`)
- `GOOGLE_CLIENT_SECRET` (or `OSIRIS_GOOGLE_CLIENT_SECRET`)
- `GOOGLE_REFRESH_TOKEN` (or `OSIRIS_GOOGLE_REFRESH_TOKEN`)
- `GOOGLE_ACCESS_TOKEN` (optional short-lived override for testing)
- `GOOGLE_CLOUD_PROJECT` (optional GCP project ID for Vertex AI Notebooks listing)

Per invariant I2 and [Lessons learned](lessons-learned.md) L14:

- Never paste, log, commit or print raw `4/0A...` codes, `ya29...` access tokens, `1//...` refresh tokens or client secrets.
- `osiris google status` and the `google_auth_status` MCP tool report only variable names, byte lengths and `sha256[:10]` fingerprints.
- Any token-shaped substring inside fetched Gmail messages, Drive docs or `.ipynb` cell outputs is scrubbed to `[REDACTED:<KIND>:sha256:<10hex>]` before touching disk, receipts or model context.

## Three OSIRIS integration surfaces

1. **Antigravity MCP server (`osiris-google-readonly`):**
   - Registered in `%USERPROFILE%\.gemini\config\mcp_config.json` as a local `wsl.exe` stdio MCP server invoking `python -m osiris_cli.google_readonly --mcp-stdio`.
   - Reads credentials from `~/.osiris/google_oauth.env` (`0600`) so `mcp_config.json` holds zero plaintext secrets.
   - Exposes six read-only tools: `google_auth_status`, `google_drive_search`, `google_drive_ingest`, `google_notebooks_list`, `google_gmail_search` and `google_gmail_read`.
2. **`osiris-cli` CLI and REPL (`osiris_cli/google_readonly.py`):**
   - CLI: `osiris google status | drive-list | drive-ingest | notebooks-list | gmail-list | gmail-ingest | mcp`.
   - REPL: `/google status | drive <query> | ingest-drive <file_id> [--index] | notebooks [query] | gmail <query> | ingest-gmail <msg_id> [--index]`.
   - Every ingested item writes untouched secret-screened bytes and an RFC 8785 manifest to `$OSIRIS_HOME/artifacts/ingest/` via `artifact_ingest.ingest_bytes_artifact` with `learnable: false` and `training_eligible: false` (see [Workspace layout and offline tests](workspace-and-tests.md)).
   - Passing `--index` also appends an active retrieval note (`status: "active"`, citing the `artifact_sha256`) to `$OSIRIS_HOME/living/notes.jsonl`, making it immediately searchable by `Knowledge.lookup()` on every subsequent OSIRIS mentor turn and revocable via `/unlearn`.
3. **Quantum Agent Lab (`quantum-ide`):**
   - `GET/POST /api/osiris/integrations/google-readonly` and the **Google Drive & Notebooks (Read-Only Import)** panel on `/ide-platform/integrations` (see [Quantum Agent Lab production](quantum-ide-production.md)).
   - Parses `.dna`, `.qasm`, Markdown/Docs and `.ipynb` notebooks (extracting markdown and code cells), passes external metadata through `sanitizeExternalText`, sends `Cache-Control: no-store`, never persists raw OAuth tokens to Postgres, and mints an RFC 8785 `osiris.google-readonly-import.v1` SHA-256 receipt (`CLASSICAL_SIMULATOR`, `hardware: false`, `training_eligible: false`).
