# ADR 0013: Individual OIDC Authentication & Server-Side Browser Sessions

- **Status:** Accepted (Implemented & locally verified in Phase 4B.2–4B.4, `rev-e1dce20`; real Microsoft Entra ID & production HTTPS edge acceptance pending Phase 4D)
- **Date:** 2026-12-04
- **Amends:** [ADR 0009](0009-api-contracts-auth-topology-and-operations.md) (§3 Read-Only Separation & Token Auth), [ADR 0012](0012-controlled-sync-enqueue-authorization.md) (§1 Narrow HTTP Write Boundary)

## Context

Phase 3 and Phase 4A established a portable single-VM operational stack using `AUTH_MODE=token` with loopback Nginx Bearer injection (`trusted_loopback`). For an internal multi-user pilot (Phase 5, provisionally on Google Compute Engine), coworkers require individual authenticated identities, explicit application admission, Analyst vs. Operator separation, immediate session revocation, and per-user audit attribution in `sync_jobs.triggered_by_principal_id` without introducing a custom password database, Redis, or vendor-locked edge authentication.

## Decisions

### 1. Thin Server-Side OIDC BFF in FastAPI + PostgreSQL Opaque Sessions
- `AUTH_MODE=oidc_session` introduces a maintained **Authlib / `joserfc` + HTTPX** OpenID Connect Authorization Code + **PKCE (`S256`)** + **`state`** + **`nonce`** boundary directly inside FastAPI, with four typed routes:
  - `GET /api/v1/auth/login` (validates safe relative `next` path, issues single-use `HttpOnly` browser-binding cookie, redirects `302` to configured trusted IdP)
  - `GET /api/v1/auth/callback` (atomically consumes browser-bound single-use flow, verifies ID token via cached/rotating JWKS with strict `RS256`/`ES256`, `iss`, `aud`, `exp`/`nbf`/`iat`, `nonce`, and Entra `tid`/`oid` validation, replaces any prior session to prevent fixation, sets opaque session cookie)
  - `GET /api/v1/auth/me` (returns non-sensitive principal, admission status, `access_level`, `can_trigger_sync`, and `auth_context_fingerprint` without extending idle expiry)
  - `POST /api/v1/auth/logout` (CSRF-guarded via `Origin` + `Host` + `X-PIP-Auth-Request: 1`, revokes DB session immediately, clears cookie)
- Protected analytical/API routes continue returning strict JSON `401`/`403` (never HTML `302` redirects) with `Cache-Control: no-store`.
- Machine Bearer tokens (`API_AUTH_TOKENS_JSON`) are **disabled** in `oidc_session` mode for the initial shared pilot. Existing `local_dev` and `token` modes remain unchanged.

### 2. Second Narrow HTTP Write Exception (`0018_auth_sessions`)
- Amends ADR 0009 and ADR 0012 to permit strictly bounded writes to two dedicated authentication tables (`auth_oidc_flows` and `auth_sessions`) separated from analytical `open_readonly_session` transactions.
- Only SHA-256 hashes of `state`, browser binding, and opaque 32-byte `session_id` are persisted. **No raw OIDC ID tokens, access tokens, or refresh tokens are stored.**
- Cookie attributes: `HttpOnly; SameSite=Lax; Path=/`, `Secure` mandatory in production with `__Host-` prefix (`__Host-pip_session`, `__Host-pip_oidc_flow`) and no `Domain` attribute.
- Session policy: 8-hour idle timeout (`OIDC_SESSION_IDLE_MINUTES=480`), 24-hour absolute maximum (`OIDC_SESSION_MAX_HOURS=24`), throttled activity updates (`300s`), and **routine background polling (`/api/v1/sync/status`, `/api/v1/sync/jobs`, `/api/v1/auth/me`) never extends human-idle expiry**.

### 3. Canonical Identity, Default-Deny Admission & Revocation Semantics
- **Microsoft Entra ID:** `entra:<tid>:<oid>` (79 chars, immutable UUIDs, tenant-validated).
- **Generic OIDC:** `oidc:<64-char sha256(json([issuer, sub]))>` (`69` chars, unambiguous encoding, full 256-bit digest, fits `sync_jobs.triggered_by_principal_id` `String(128)` without truncation). Mutable emails/names are display-only.
- **Admission (`OIDC_ACCESS_ASSIGNMENTS_JSON`):** Default-deny; validates non-duplicate, non-contradictory `analyst` (`can_trigger_sync=false`) and `operator` (`can_trigger_sync=true`) entries at startup; re-evaluated on every request.
- **Reload & revocation contract:**
  - *Immediate local revocation:* `POST /api/v1/auth/logout` or host CLI `revoke-user-sessions --principal-id <id>` / `purge-auth-sessions` revokes DB sessions immediately across all HTTP workers.
  - *Assignment updates:* Editing host `.env` requires container recreate/restart (`pip-ops.sh up`) so all Uvicorn workers load the updated environment.
  - *External IdP disablement:* Blocks new logins immediately; existing PIP sessions persist until idle/absolute expiry or local `revoke-user-sessions` (PIP does not claim instantaneous external back-channel IdP revocation).
- **Backup, restore & logging:**
  - `pip-ops.sh backup` excludes transient table data (`--exclude-table-data=public.auth_sessions --exclude-table-data=public.auth_oidc_flows`) while retaining table schemas, and `pip-ops.sh restore` unconditionally truncates both tables as defense in depth (failing closed if truncation fails).
  - Backend logging attaches `_SensitiveAuthRedactionFilter` to root, `uvicorn.access`, and `httpx` loggers so `/api/v1/auth/callback?code=...&state=...` query values are redacted to `[REDACTED]`. Phase 4B.4 must also strip/avoid logging query strings on `/api/v1/auth/callback` in the shared Nginx/TLS edge access log format.

## Consequences & Handoff Boundaries
- **Phase 4B.3 (Frontend):** Consumes `GET /api/v1/auth/me`, renders Sign-In / Access-Denied / header user badge, triggers atomic `queryClient.cancelQueries()` + `queryClient.clear()` + `resetSyncInvalidationTracking()` on logout, `401`, or `auth_context_fingerprint` change.
- **Phase 4B.4 (Shared Profile & Acceptance — Implemented `2026-12-04`):** Unlocks `PIP_DEPLOYMENT_PROFILE=shared_oidc` with `deploy/ops/docker-compose.shared-oidc.yml` and `deploy/ops/nginx.shared-oidc.conf.template` (zero static Bearer injection, sanitized `$uri` access logging, proportionate IP edge rate limiting on sync mutations & auth routes, dynamic Docker DNS `127.0.0.11`, loopback-only `/healthz`, `Cache-Control: no-store` on SPA routes, fail-closed post-restore session purge with quarantine), verified end-to-end with an isolated local HTTPS TLS-edge + RS256/PKCE OIDC IdP + `UVICORN_WORKERS=2`. See [shared-oidc-deployment.md](../engineering/shared-oidc-deployment.md) for the Phase 4D TLS/proxy contract and Microsoft Entra checklist.
