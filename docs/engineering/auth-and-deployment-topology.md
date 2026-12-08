# Authentication, Authorization Matrix, and Deployment Topology

## 1. Authentication & Caller Scope Contract (`domain/auth.py`)

PIP enforces a server-resolved `PrincipalContext` on every protected analytical, observability, stewardship, and synchronization endpoint via `api/dependencies.py`:

| `APP_ENV` | `AUTH_MODE` | Behavior |
| :--- | :--- | :--- |
| `development` / `test` | `local_dev` | Default local single-operator workflow (anonymous localhost resolves default read-only principal across configured sources; `can_trigger_sync` remains `False` unless `ALLOW_LOCAL_DEV_SYNC_TRIGGER=true`). Arbitrary spoofed headers (`X-User-Id`, `X-Allowed-Sources`, etc.) are ignored. |
| `development` / `test` | `token` | Requires `Authorization: Bearer <token>` matching an entry in `API_AUTH_TOKENS_JSON`. Enforces token's `allowed_source_codes`, `allowed_ga4_properties`, `allowed_gsc_properties`, `allowed_ads_accounts`, and explicit `can_trigger_sync` (`False` by default per [ADR 0012](../adr/0012-controlled-sync-enqueue-authorization.md)). |
| `production` | `local_dev` | **Fails closed at startup** (`Settings` rejects `AUTH_MODE=local_dev` when `APP_ENV=production`). |
| `production` | `token` | Supported for isolated trusted loopback operation (`PIP_DEPLOYMENT_PROFILE=trusted_loopback`). OpenAPI interactive docs (`/api/docs`, `/api/redoc`, `/api/openapi.json`) are disabled. |
| `development` / `test` / `production` | `oidc_session` | Individual server-side OIDC Authorization Code + PKCE (`S256`) BFF with PostgreSQL opaque sessions (`0018_auth_sessions`, `HttpOnly`/`__Host-` Secure cookies in production) and default-deny `OIDC_ACCESS_ASSIGNMENTS_JSON` Analyst/Operator mapping ([ADR 0013](../adr/0013-oidc-authentication-and-server-side-sessions.md), [Shared OIDC Deployment Guide](shared-oidc-deployment.md)). Static Bearer tokens (`API_AUTH_TOKENS_JSON`) are disabled in `shared_oidc` mode. |

## 2. Full Endpoint Authorization Matrix

| Route Group | Paths | Auth Requirement | Scope Enforcement | DB Session Mode |
| :--- | :--- | :--- | :--- | :--- |
| **Health** | `GET /api/v1/health/live`, `GET /api/v1/health/ready` | **Public** | None (minimal liveness/readiness only) | Probe connection (`SELECT 1`) |
| **OIDC Auth & Sessions (`ADR 0013`)** | `GET /api/v1/auth/login`, `GET /api/v1/auth/callback`, `GET /api/v1/auth/me`, `POST /api/v1/auth/logout` | Mode-specific (`login`/`callback` initiate/finish OIDC; `me` returns current session/principal state; `logout` CSRF-guarded via `Origin` + `Host` + `X-PIP-Auth-Request: 1`) | Default-deny `OIDC_ACCESS_ASSIGNMENTS_JSON` (`analyst` vs `operator`); `auth_context_fingerprint` | Bounded writes strictly to `auth_oidc_flows` & `auth_sessions` |
| **Products** | `GET /api/v1/products` | **Required** (`401`) | `allowed_source_codes` | `open_readonly_session` + timeout |
| **Ingestion Observability** | `GET /api/v1/ingestion/sources`, `GET /api/v1/ingestion/runs` | **Required** (`401`) | `allowed_source_codes` SQL filter | `open_readonly_session` + timeout (`504`) |
| **Reconciliation & Stewardship Read API** | `GET /api/v1/reconciliation/summary`, `/candidates`, `/candidates/page`, `/decisions`; `GET /api/v1/stewardship/intra-store-issues`, `/attribution-quality` | **Required** (`401`) | `allowed_source_codes` / all-affected-source SQL filter (fail-closed) | `open_readonly_session` + timeout (`504`) |
| **Sync Observability & Controlled Enqueue (`ADR 0012`)** | `GET /api/v1/sync/status`, `GET /api/v1/sync/jobs`; `POST /api/v1/sync/trigger`, `POST /api/v1/sync/trigger-all` | **Required** (`401`); `POST` requires `can_trigger_sync=true` (`403` for Analysts) + `Origin`/`Host`/`X-PIP-Sync-Request: 1` + rate limit | Caller store/property/account scopes + implicit chained-dependent authorization | `GET`: `open_readonly_session`; `POST`: bounded `sync_jobs` insert/dedup only (`HTTP 202`) |
| **GSC Reporting** | `GET /api/v1/gsc/properties`, `/summary`, `/products`, `/pages`, `/imports` | **Required** (`401`) | `allowed_gsc_properties` + source scope | `open_readonly_session` + timeout |
| **GA4 Analytics** | `GET /api/v1/analytics/properties`, `/summary`, `/products`, `/items`, `/daily`, `/imports` | **Required** (`401`) | `allowed_ga4_properties` + source scope | `open_readonly_session` + timeout |
| **Google Ads Reporting** | `GET /api/v1/ads/accounts`, `/imports`, `/summary`, `/campaigns`, `/products` | **Required** (`401`) | `allowed_ads_accounts` + source scope | `open_readonly_session` + timeout |
| **Intelligence** | `GET /api/v1/intelligence/context`, `/products`, `/products/{canonical_product_id}`, `/products/{canonical_product_id}/performance` | **Required** (`401`) | `allowed_source_codes` + window limits (`366` / `180` days) | `open_readonly_session` + timeout (`504`) |
| **Comparisons & Cohorts** | `POST /api/v1/intelligence/comparisons/products`, `/periods`, `/cohort` | **Required** (`401`) | `allowed_source_codes` + single-store/currency invariant + window bounds (`180` days) | `open_readonly_session` + timeout (`504`) |
| **AI Analyst (Phase 7.1A)** | `POST /api/v1/intelligence/analyst/query` | **Required** (`401`) | `PrincipalContext` + tool-arg scope narrowing (`<=` principal) + unconditional `can_trigger_sync=False` | `open_readonly_session` via tools (`503`/`504`) |

- **Analytical Read-Only Guarantee & Narrow Write Exceptions:** All analytical, product, channel, comparison, stewardship, and AI endpoints remain strictly read-only (`open_readonly_session`), and there are zero HTTP catalog-mutation, candidate-decision (`accept`/`reject`), schedule-editing, or synchronous external-connector endpoints. Only two narrowly scoped HTTP write exceptions are authorized: asynchronous policy-bounded `sync_jobs` enqueue ([ADR 0012](../adr/0012-controlled-sync-enqueue-authorization.md)) and OIDC flow/session persistence ([ADR 0013](../adr/0013-oidc-authentication-and-server-side-sessions.md)).
- **Model/AI Tool Rule (Phase 7.1A/B):** Model-supplied arguments can narrow within the caller's `PrincipalContext` (`<=` scope) and can never broaden beyond `PrincipalContext` or escalate `can_trigger_sync`.

## 3. Clean Process Topology

PIP cleanly separates request serving from ingestion, scheduled synchronization, and maintenance workers (external store/Google credentials live exclusively in `cli` and `worker` containers, never HTTP `backend` or `frontend`):

```
┌──────────────────────────── Serving Plane (HTTP / Nginx + FastAPI) ──────────────────────────┐
│  React UI (Vite dev / Nginx) ──► FastAPI / Uvicorn (UVICORN_WORKERS=2)                       │
│    • trusted_loopback: AUTH_MODE=token (loopback proxy Bearer injection)                     │
│    • shared_oidc:      AUTH_MODE=oidc_session (external HTTPS TLS edge + OIDC BFF, ADR 0013) │
│  Phase 7.1A AI Analyst (/api/v1/intelligence/analyst/query) ─► LlmClient (127.0.0.1)         │
└───────────────────────────────────────────────┬──────────────────────────────────────────────┘
                                                │ postgresql+psycopg (read-only analytics +
                                                │ narrow ADR 0012/0013 sync/auth tables)
                                                ▼
┌──────────────────────────────────── PostgreSQL 17 Database ──────────────────────────────────┐
│  Isolated Docker volume (`pip_zoca_ops` internal-only in ops; 127.0.0.1:5432 in local dev)   │
└───────────────────────────────────────────────▲──────────────────────────────────────────────┘
                                                │ advisory locks, fencing & explicit write TXs
┌──────────────────── Control, Ingestion & Scheduled Sync Plane (CLI + Worker) ────────────────┐
│  - Dedicated single-worker scheduler/executor (`python -m product_intelligence.cli sync-worker`) │
│  - Alembic migrations (`alembic upgrade head`)                                               │
│  - WooCommerce / WPML / GSC / GA4 / Google Ads connectors (`product_intelligence.cli`)       │
│  - Reconciliation review & session revocation CLI (`accept-candidate`, `revoke-user-sessions`)│
│  - Portable ops packaging, backup, restore & retention (`deploy/ops/pip-ops.sh`)             │
└──────────────────────────────────────────────────────────────────────────────────────────────┘
```

### Operational Rules for Loopback, Shared OIDC & Future Clients
1. Bind Nginx / Uvicorn strictly to loopback (`127.0.0.1` / `::1`) behind an external HTTPS TLS terminator in shared hosts; never commit real `API_AUTH_TOKENS_JSON` or `OIDC_CLIENT_SECRET` values.
2. Pass `X-Request-ID` from external clients so failures match directly against FastAPI logs (`[req=<request_id>]`).
3. **Browser SPA authentication boundary by mode:**
   - Under `AUTH_MODE=token` (`trusted_loopback`), the React SPA holds no browser credentials and relies on loopback Nginx Bearer injection (`deploy/ops/nginx.ops.conf.template`); suitable strictly for single-host trusted loopback use.
   - Under `AUTH_MODE=oidc_session` (`shared_oidc`, [ADR 0013](../adr/0013-oidc-authentication-and-server-side-sessions.md)), the React SPA (`AuthProvider` + `AuthBoundaryScreens`) authenticates users via `/api/v1/auth/login` → IdP → `/api/v1/auth/callback` using `HttpOnly` `__Host-pip_session` cookies, zero static Bearer injection, and automatic `QueryClient` wipe on logout, `401`, or `auth_context_fingerprint` change. See [Shared OIDC Deployment Guide](shared-oidc-deployment.md).
4. **Frontend Nginx CSP policy (`frontend/nginx.conf.template`, `deploy/ops/nginx.*.conf.template`):** Keeps `script-src 'self'` and `style-src-attr 'none'` strict while permitting `style-src-elem 'self' 'unsafe-inline'` solely so Mantine v8's runtime `<style data-mantine-styles>` elements apply without dynamic server-side nonce infrastructure. No wildcard CORS middleware is enabled in FastAPI; browser API access relies on same-origin reverse proxying.
