# Shared OIDC Deployment & Operations Guide (`shared_oidc`)

Authoritative deployment, trust-boundary, user-assignment, revocation, and Phase 4D Microsoft Entra handover guide for `PIP_DEPLOYMENT_PROFILE=shared_oidc` ([ADR 0013](../adr/0013-oidc-authentication-and-server-side-sessions.md)).

## 1. Supported Topology & Trust Boundary

```text
Browser (HTTPS)
  -> External HTTPS TLS Terminator (Caddy / Nginx TLS / Google Cloud Load Balancer)
       * Terminates TLS 1.2+, sets X-Forwarded-Proto: https, preserves Host
       * MUST log sanitized $uri only (NEVER $request_uri / ?code= / ?state=)
  -> Loopback PIP Frontend Nginx (127.0.0.1:${FRONTEND_PORT} -> :8080)
       * Uses deploy/ops/nginx.shared-oidc.conf.template
       * Zero static Authorization: Bearer injection; strips Authorization & forged identity headers
       * Strips X-Forwarded-Host; dynamic Docker DNS resolver (127.0.0.11)
       * Proportionate IP edge rate limits on sync mutations & auth routes only (routine GETs unrestricted)
       * Cache-Control: no-store on SPA HTML/routes (prevents post-logout back/forward exposure)
       * Loopback-only /healthz liveness probe; default-deny 444 on unknown Host
  -> Internal-Only PIP Backend (backend:8000, UVICORN_WORKERS=2, NO host/public ports)
       * AUTH_MODE=oidc_session, OIDC_COOKIE_SECURE=true, __Host-pip_session HttpOnly/SameSite=Lax
       * Direct OIDC discovery/JWKS/token exchange over verified HTTPS
       * Enforces Host/Origin/CSRF, per-principal rate limits, and PrincipalContext scopes
  -> Internal-Only PostgreSQL 17 (postgres:5432, NO host/public ports)
       * Stores auth_oidc_flows (single-use PKCE/state/nonce) & auth_sessions (opaque SHA-256 hashes)
```

- **External acquisition credential isolation:** WooCommerce, GA4, GSC, and Google Ads credentials are mounted exclusively into `cli` and `worker` containers, never `backend` or `frontend`.
- **AI/MCP non-escalation:** `AI_ANALYST_ALLOW_REMOTE=false`, `AI_ANALYST_ALLOW_REAL_DATA_REMOTE=false`, and `AI_MCP_ALLOW_REAL_DATA=false` remain enforced.

## 2. Required Environment Configuration

`deploy/ops/pip-ops.sh` enforces fail-closed validation in both `validate` and mandatory startup guards (`up`, `worker-up`, `migrate`):

| Variable | Requirement in `shared_oidc` |
| :--- | :--- |
| `PIP_DEPLOYMENT_PROFILE` | `shared_oidc` |
| `AUTH_MODE` | `oidc_session` (rejects `local_dev`, `token`) |
| `FRONTEND_BIND_HOST` | Loopback only (`127.0.0.1` or `::1`, behind external TLS edge) |
| `FRONTEND_SERVER_NAMES` | Exact public hostname(s), e.g. `pip.example.com` |
| `OIDC_PROVIDER_KIND` | `entra` (requires `OIDC_TENANT_ID`) or `generic` |
| `OIDC_ISSUER_URL` | Exact `https://` issuer URL matching discovery `issuer` and ID token `iss` |
| `OIDC_CLIENT_ID` / `OIDC_CLIENT_SECRET` | Confidential web-app client credentials |
| `OIDC_REDIRECT_URI` | Exact `https://<host>/api/v1/auth/callback` |
| `OIDC_COOKIE_SECURE` | `true` (`__Host-` Secure cookies; `false` rejected) |
| `OIDC_ACCESS_ASSIGNMENTS_JSON` | Non-empty JSON array of explicit least-privilege principal assignments |
| `SYNC_TRIGGER_ALLOWED_ORIGINS` | Comma-separated `https://` origin(s) only |
| `SYNC_TRIGGER_ALLOWED_HOSTS` | Comma-separated exact `Host` header value(s) |
| `OPS_PROXY_BEARER_TOKEN` / `API_AUTH_TOKENS_JSON` | **MUST be empty/unset** (static Bearer tokens forbidden) |

## 3. User Assignment & Configuration Reload Procedure

1. Edit `OIDC_ACCESS_ASSIGNMENTS_JSON` in the protected host `.env` (`chmod 600`), granting each user an explicit `subject` (`entra:<tid>:<oid>` or `oidc:<64-char sha256>`), `access_level` (`analyst` default; `operator` only when required), and exact store/property/account scopes.
2. Validate without disrupting traffic:
   ```bash
   ./pip-ops.sh --env-file /srv/pip-ops/.env validate
   ```
3. Recreate `backend` so all Uvicorn workers load the updated assignments:
   ```bash
   ./pip-ops.sh --env-file /srv/pip-ops/.env up
   ```
   - Dynamic Docker DNS resolution in `nginx.shared-oidc.conf.template` picks up the recreated backend without leaving Nginx on a stale container IP.
   - Same-principal scope or role changes update `auth_context_fingerprint`; active browsers automatically tear down and replace their `QueryClient` on the next revalidation.
   - Removing a principal from `OIDC_ACCESS_ASSIGNMENTS_JSON` immediately blocks all analytical and sync API requests (`403`) across all workers.

## 4. Individual Session Revocation & Lifetime Limitations

- **Revoke one user immediately across all workers:**
  ```bash
  ./pip-ops.sh --env-file /srv/pip-ops/.env cli revoke-user-sessions --principal-id "entra:<tid>:<oid>"
  ```
- **Emergency purge of all browser sessions and pending OIDC flows:**
  ```bash
  ./pip-ops.sh --env-file /srv/pip-ops/.env cli purge-auth-sessions
  ```
- **Session lifetime & external-provider limitation (important):**
  - Application sessions expire after **8 hours idle** (`OIDC_SESSION_IDLE_MINUTES=480`; routine `/api/v1/auth/me` and sync polling do NOT extend idle expiry) and **24 hours absolute** (`OIDC_SESSION_MAX_HOURS=24`).
  - PIP does **not** receive real-time push notifications when an account is disabled or modified in Microsoft Entra ID. Until idle/absolute expiry, an already-issued PIP session remains valid unless an operator runs `revoke-user-sessions` or removes the user from `OIDC_ACCESS_ASSIGNMENTS_JSON` and reloads `backend`.

## 5. Backup, Recovery & Rollback Authentication Invariants

- **Routine backups (`pip-ops.sh backup`):** Exclude `public.auth_sessions` and `public.auth_oidc_flows` row data via `--exclude-table-data` while preserving their table schemas.
- **Primary restore (`pip-ops.sh restore --confirm-empty-db`):** Performs an atomic `--single-transaction` restore into an empty DB, executes a mandatory post-restore `TRUNCATE` of `public.auth_sessions` and `public.auth_oidc_flows`, and verifies `0` rows remain. If the purge fails or non-zero rows remain, the script quarantines the restored schema and exits non-zero so historical sessions can never be resurrected.
- **Rollback boundary:** Schema `0018_auth_sessions` is strictly additive; compatible prior application revisions (`rev-2a5415a` / `0017_sync_worker_runtime`) can run against `0018` in `trusted_loopback` mode without destructive downgrade, while unknown future schemas remain fail-closed.

## 6. Production Microsoft Entra Registration Checklist (Phase 4D)

Do not execute until Phase 4D cloud deployment begins:

1. Register a single-tenant confidential **Web** application in Microsoft Entra ID (never SPA/public client; no implicit/hybrid grant).
2. Configure exact Redirect URI: `https://<production-hostname>/api/v1/auth/callback`.
3. Configure Front-channel / Post-logout Redirect URI: `https://<production-hostname>/`.
4. Issue a time-bounded client secret (store only in host `.env` `chmod 600` or secret manager; track rotation date).
5. Request strictly minimal OIDC scopes (`openid profile email`); do **not** grant Microsoft Graph directory permissions.
6. Set `OIDC_PROVIDER_KIND=entra`, exact `OIDC_TENANT_ID`, and `OIDC_ISSUER_URL=https://login.microsoftonline.com/<tenant-id>/v2.0`.
7. Collect each pilot coworker's immutable Entra Object ID (`oid`) and populate `OIDC_ACCESS_ASSIGNMENTS_JSON` with least-privilege `analyst` or `operator` scopes.
8. Configure the production TLS edge (Caddy / Nginx TLS / Cloud Load Balancer) to enforce HTTPS, set `X-Forwarded-Proto: https`, strip spoofed forwarding/identity headers, and log sanitized paths (`$uri`) without query strings.

## 7. Security Tests to Repeat with Real Entra in Phase 4D

1. Real Entra Authorization Code + PKCE login for Analyst, Operator, and an authenticated-but-unassigned coworker.
2. Verify `__Host-pip_session` cookie attributes (`HttpOnly`, `Secure`, `SameSite=Lax`, `Path=/`) over production HTTPS.
3. Verify Analyst `403` on direct `POST /api/v1/sync/trigger` and cross-store/cross-property queries; verify Operator `202` records exact `entra:<tid>:<oid>` in `sync_jobs.triggered_by_principal_id`.
4. Verify cross-origin `POST /api/v1/auth/logout` and `POST /api/v1/sync/trigger` return `403`, and direct backend/Postgres ports are unreachable externally.
5. Verify assignment reload updates `auth_context_fingerprint` across all Uvicorn workers and `cli revoke-user-sessions` immediately invalidates the target user's session (`401`).
6. Inspect production TLS-edge, Nginx, Uvicorn, and FastAPI logs after a real callback to confirm zero `code=`, `state=`, cookies, or client secrets appear.

## 8. Reproducible Sanitized Local OIDC Acceptance Procedure

To verify `shared_oidc` locally without touching Microsoft Entra ID or Google Cloud:

1. Build or extract an immutable release bundle (`deploy/ops/pip-ops.sh build --rev <sha>` and `package-release --rev <sha> --output-dir <dir>`).
2. Outside Git and outside the release bundle, generate an ephemeral X.509v3 local CA and leaf certificates for a local test hostname (e.g. `pip.localtest.me` and `idp.localtest.me`).
3. Run an isolated local RS256 OIDC test provider (supporting discovery, JWKS, Authorization Code + PKCE `S256`, and synthetic identities) behind a local HTTPS TLS-edge terminator configured with sanitized `$uri` access logs and `X-Forwarded-Proto: https`.
4. Mount the test CA into `backend` via `SSL_CERT_FILE` in a test-only Compose overlay (never in production Compose or release bundles) so backend `httpx` performs full TLS certificate verification.
5. Seed synthetic fixtures (`seed-demo --allow-non-dev`, `sync-bootstrap`, worker stopped) and execute browser + API checks covering unauthenticated `401`, unassigned `403`, Analyst scope/sync denial, Operator synthetic enqueue audit attribution (`sync_jobs.triggered_by_principal_id`), multi-worker session validity, assignment reload fingerprint change, CLI `revoke-user-sessions`, cross-tab logout, rate limiting, and sentinel log redaction.
6. Tear down all ephemeral containers and volumes (`down -v`) when finished.

> **Scope distinction:** Local OIDC acceptance verifies PIP's OIDC client, PKCE/state/nonce handling, session lifecycle, proxy trust boundary, and UI/API authorization against a real RS256/HTTPS provider, but does **not** substitute for Phase 4D acceptance against the production Microsoft Entra ID tenant and production TLS terminator.

