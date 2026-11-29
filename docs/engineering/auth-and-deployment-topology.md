# Authentication, Authorization Matrix, and Deployment Topology

## 1. Authentication & Caller Scope Contract (`domain/auth.py`)

PIP enforces a read-only `PrincipalContext` on every analytical and observability endpoint via `api/dependencies.py`:

| `APP_ENV` | `AUTH_MODE` | Behavior |
| :--- | :--- | :--- |
| `development` / `test` | `local_dev` | Default local single-operator workflow (anonymous localhost resolves default read-only principal across configured sources). Arbitrary spoofed headers (`X-User-Id`, `X-Allowed-Sources`, etc.) are ignored. |
| `development` / `test` | `token` | Requires `Authorization: Bearer <token>` matching an entry in `API_AUTH_TOKENS_JSON`. Enforces token's `allowed_source_codes`, `allowed_ga4_properties`, `allowed_gsc_properties`, and `allowed_ads_accounts`. |
| `production` | `local_dev` | **Fails closed at startup** (`Settings` rejects `AUTH_MODE=local_dev` when `APP_ENV=production`). |
| `production` | `token` | Required. OpenAPI interactive docs (`/api/docs`, `/api/redoc`, `/api/openapi.json`) are disabled. |

## 2. Full Endpoint Authorization Matrix

| Route Group | Paths | Auth Requirement | Scope Enforcement | DB Session Mode |
| :--- | :--- | :--- | :--- | :--- |
| **Health** | `GET /api/v1/health/live`, `/ready` | **Public** | None (minimal liveness/readiness only) | Probe connection (`SELECT 1`) |
| **Products** | `GET /api/v1/products`, `/{id}` | **Required** (`401`) | `allowed_source_codes` | `open_readonly_session` + timeout |
| **Ingestion Observability** | `GET /api/v1/ingestion/sources`, `/runs` | **Required** (`401`) | `allowed_source_codes` SQL filter | `open_readonly_session` + timeout (`504`) |
| **Reconciliation Read API** | `GET /api/v1/reconciliation/summary`, `/sources`, `/candidates` | **Required** (`401`) | `allowed_source_codes` SQL filter on both sides | `open_readonly_session` + timeout (`504`) |
| **GSC Reporting** | `GET /api/v1/gsc/properties`, `/summary`, `/products`, `/pages`, `/imports` | **Required** (`401`) | `allowed_gsc_properties` + source scope | `open_readonly_session` + timeout |
| **GA4 Analytics** | `GET /api/v1/analytics/properties`, `/summary`, `/products`, `/items`, `/daily`, `/imports` | **Required** (`401`) | `allowed_ga4_properties` + source scope | `open_readonly_session` + timeout |
| **Google Ads Reporting** | `GET /api/v1/ads/accounts`, `/imports`, `/summary`, `/campaigns`, `/products` | **Required** (`401`) | `allowed_ads_accounts` + source scope | `open_readonly_session` + timeout |
| **Intelligence** | `GET /api/v1/intelligence/context`, `/products`, `/products/{id}`, `/products/{id}/performance` | **Required** (`401`) | `allowed_source_codes` + window limits (`366` / `180` days) | `open_readonly_session` + timeout (`504`) |
| **Comparisons & Cohorts** | `POST /api/v1/intelligence/comparisons/products`, `/periods`, `/cohort` | **Required** (`401`) | `allowed_source_codes` + single-store/currency invariant + window bounds (`180` days) | `open_readonly_session` + timeout (`504`) |
| **AI Analyst (Phase 7.1A)** | `POST /api/v1/intelligence/analyst/query` | **Required** (`401`) | `PrincipalContext` + tool-arg scope narrowing (`<=` principal) + bounded tokens/windows | `open_readonly_session` via tools (`503`/`504`) |

- **HTTP Read-Only Guarantee:** There are zero HTTP catalog-mutation, candidate-decision (`accept`/`reject`), or external-sync trigger endpoints. All writes run via audited CLI commands.
- **Model/AI Tool Rule (Phase 7.1A/B):** Model-supplied arguments can narrow within the caller's `PrincipalContext` (`<=` scope) and can never broaden beyond `PrincipalContext`.

## 3. Clean Process Topology

PIP cleanly separates read-only request serving from ingestion and maintenance workers:

```
┌─────────────────────────── Serving Plane (Read-Only HTTP) ───────────────────────────┐
│  React UI (:5173 Vite dev / Nginx container) ──► FastAPI / Uvicorn (127.0.0.1:8000)  │
│  Future DAM Multiplatform Client (Bearer token) ──────►  (/api/v1/*, READ ONLY SQL)  │
│  Phase 7.1A AI Analyst (/api/v1/intelligence/analyst/query) ─► LlmClient (127.0.0.1) │
└─────────────────────────────────────────┬────────────────────────────────────────────┘
                                          │ postgresql+psycopg (read-only TXs)
                                          ▼
┌────────────────────────────── PostgreSQL 17 Database ────────────────────────────────┐
│                  docker-compose.yml (127.0.0.1:5432 / volume postgres_data)           │
└─────────────────────────────────────────▲────────────────────────────────────────────┘
                                          │ advisory locks + explicit write TXs
┌────────────────────────── Control & Sync Plane (CLI / Batch) ────────────────────────┐
│  - Alembic migrations (`uv run alembic upgrade head`)                                │
│  - WooCommerce / WPML / GSC / GA4 / Google Ads connectors (`product_intelligence.cli`) │
│  - Reconciliation generation & review CLI (`reconcile-candidates`, `accept-candidate`) │
│  - Backup / isolated restore scripts (`scripts/pg_backup.sh`, `scripts/pg_restore.sh`) │
└──────────────────────────────────────────────────────────────────────────────────────┘
```

### Operational Rules for DAM & Staging Clients
1. Bind Nginx / Uvicorn behind TLS or reverse proxy in staging/shared hosts; never commit real `API_AUTH_TOKENS_JSON` tokens.
2. Issue separate least-privilege tokens per client integration (e.g., DAM client read token vs. internal Phase 7.1 AI evaluation token) rather than sharing credentials.
3. Pass `X-Request-ID` from external clients so client failures can be matched directly against FastAPI logs (`[req=<request_id>]`).
4. **Browser SPA authentication boundary under `AUTH_MODE=token`:** The React SPA issues same-origin `/api/v1/*` requests without a built-in browser login form or local-storage bearer token. In staging/production deployments where `AUTH_MODE=token` is active, an authenticating reverse proxy (e.g., SSO/OAuth2 proxy or ingress gateway) must inject `Authorization: Bearer <token>` on proxied `/api/` requests; unauthenticated browser calls fail closed with HTTP `401` and render an explicit authorization-required state.
5. **Frontend Nginx CSP policy (`frontend/nginx.conf`):** Keeps `script-src 'self'` and `style-src-attr 'none'` strict while permitting `style-src-elem 'self' 'unsafe-inline'` solely so Mantine v8's runtime `<style data-mantine-styles>` elements (`cssVariablesResolver` WCAG 2.2 AA contrast tokens and responsive rules) apply without dynamic server-side nonce infrastructure. No wildcard CORS middleware is enabled in FastAPI; browser API access relies on same-origin reverse proxying.
