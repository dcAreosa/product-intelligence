# ADR 0009: API Contracts, Authorization Boundaries, Process Topology, and Operational Readiness

- **Status:** Accepted (Phase 6.2D; amended by [ADR 0012](0012-controlled-sync-enqueue-authorization.md) for controlled sync enqueueing and [ADR 0013](0013-oidc-authentication-and-server-side-sessions.md) for narrow `auth_oidc_flows`/`auth_sessions` persistence)
- **Date:** 2026-11-25

## Context

Following completion of Phase 6.2C (`0013_id_hist_and_hosts`), PIP is ready to enter Phase 7.1 (local AI analyst) and parallel UI/client development (existing React web UI + future DAM multiplatform client). Before opening those workstreams, three API and operational hardening gaps had to be closed and documented:

1. **Unfrozen machine-readable API contract:** OpenAPI existed only implicitly at runtime in non-production environments; there was no deterministic committed schema artifact or drift check linking FastAPI Pydantic schemas with TypeScript types or DAM consumers.
2. **Inconsistent HTTP error envelopes and partial principal enforcement:** Validation errors, timeouts, authentication/authorization rejections, and unexpected `500` failures lacked a shared envelope and correlation header (`X-Request-ID`). Additionally, the observability routes (`/api/v1/ingestion/*` and `/api/v1/reconciliation/*`) previously queried PostgreSQL without passing a resolved `PrincipalContext`.
3. **Undocumented operational procedures:** PostgreSQL custom backup and isolated restore workflows, process separation between read-only HTTP serving and CLI write jobs, offline multi-store demonstration seeding, and the maintenance runbook for the accumulated `80,127` pending / `75,827` superseded reconciliation candidates had not yet been formalized.

## Decisions

### 1. Reproducible OpenAPI v1 Export & Incremental TypeScript Adoption

- `product_intelligence.openapi_export` (`python -m product_intelligence.openapi_export [--check]`) builds the FastAPI app offline without opening database pools and deterministically exports `docs/api/openapi.v1.json` (currently 31 API paths and 86 component schemas).
- `openapi-typescript` generates `frontend/src/api/generated/schema.ts` via `pnpm generate:api-types` and validates zero drift via `pnpm check:api-types` (wired into `./scripts/task.sh openapi-check` and GitHub Actions CI).
- **Incremental TypeScript evaluation finding:** In OpenAPI 3.1, Pydantic v2 emits `Decimal` fields as `"anyOf": [{"type": "number"}, {"type": "string"}]`, whereas FastAPI JSON responses serialize `Decimal` values as canonical strings (for example `"495.203730"`). Therefore, `schema.ts` is adopted immediately for structured errors (`ApiErrorResponse`), health responses (`frontend/src/api/health.ts`), and observability endpoints (`frontend/src/api/observability.ts`), while preserving explicit string-typed `Decimal` TypeScript interfaces in `frontend/src/api/intelligence.ts`, `frontend/src/api/ads.ts`, and `frontend/src/api/analytics.ts` until analytical schemas introduce dedicated string-format annotations or custom serializers.
- Contract additions remain additive within `/api/v1/*`; breaking changes require a versioned route bump (`/api/v2/*`).

### 2. Unified Structured Error Envelope & Request Correlation

- `api/errors.py` defines `ApiErrorResponse` (`detail`, `code`, `request_id`, `errors`) and `ApiValidationErrorItem` (`loc`, `message`, `type`), attached globally in `api/v1/router.py` for `401`, `403`, `422`, and `504` responses.
- `RequestCorrelationMiddleware` (`main.py`) honors safe inbound `X-Request-ID` headers (`sanitize_request_id`) or generates UUIDv4 IDs, sets `X-Request-ID` on every HTTP response, and binds `request_id_var` (`infrastructure/logging.py`) so server logs correlate `[req=<request_id>]` cleanly without logging secrets, tokens, or connection credentials.
- Exception handlers return structured envelopes across `RequestValidationError` (`422`), `HTTPException`, `AnalyticalAuthenticationError` (`401`), `AnalyticalAuthorizationError` (`403`), `AnalyticalTimeoutError` (`504`), and unexpected unhandled exceptions (`500` opaque generic message without traceback leaks).
- `frontend/src/api/client.ts` retains `detail` readability and extracts `code`, `request_id`, and `validationErrors` into `ApiError`.

### 3. Complete Endpoint Authorization & Read-Only Separation

- Every non-health route under `/api/v1/*` enforces `require_principal` (`api/dependencies.py`). Only `/api/v1/health/live` and `/api/v1/health/ready` remain unauthenticated for infrastructure probes.
- `ObservabilityQueryService`, `SqlAlchemyObservabilityQueryRepository`, and `ReconciliationService` now enforce `PrincipalContext` and filter SQL queries by `allowed_source_codes` across `/api/v1/reconciliation/*` and `/api/v1/ingestion/*` — closing the pre-Phase 6.2D observability authorization gap.
- OpenAPI docs routes (`/api/docs`, `/api/redoc`, `/api/openapi.json`) remain disabled when `APP_ENV=production`. HTTP analytical and stewardship endpoints remain strictly **read-only** (`GET` + read-only `POST` comparison/cohort evaluation); catalog mutations and external syncs remain confined to explicit CLI/worker processes. *(Amended by [ADR 0012](0012-controlled-sync-enqueue-authorization.md) for the single narrow exception of authenticated, policy-bounded asynchronous synchronization job enqueueing via `POST /api/v1/sync/trigger*`.)*

### 4. Process Topology, Native Backup/Restore, Offline Demo, & Reconciliation Runbook

- **Process Topology:** The HTTP server handles read-only serving (`uvicorn` with `--profile full` behind Nginx proxy or hybrid localhost Vite proxy). External connectors (WooCommerce, GA4, GSC, Google Ads), Alembic migrations, and reconciliation candidate maintenance run as discrete CLI/batch processes, preventing slow ingestion runs from contending with user-facing API latency.
- **PostgreSQL Backup & Restore:** `scripts/pg_backup.sh` creates verified `pg_dump -Fc --no-owner --no-privileges` archives with SHA-256 sidecars, and `scripts/pg_restore.sh` enforces primary database overwrite protection while streamlining isolated restore verification.
- **Offline Multi-Store Demo:** `python -m product_intelligence.cli seed-demo` (`./scripts/task.sh seed-demo`) deterministically seeds isolated synthetic stores (`demo_store_eu` EUR, `demo_store_us` USD) exercising disambiguated categories, WPML localized URLs + fallback, ambiguous SKU blocking (`SSD`), identifier conflicts, zero/missing data, legacy currency exclusion, and Ads residual cost — runnable 100% offline.
- **Reconciliation Backlog Maintenance:** Formalizes a dry-run-first runbook for clearing `75,827` legacy superseded pairs from `80,127` pending `match_candidates` rows without affecting live Zoca/Digalco analytical metrics.

## Consequences

- Phase 7.1 AI analyst tools and the future DAM client inherit frozen OpenAPI schemas, uniform error envelopes, request ID correlation, and fail-closed `PrincipalContext` scoping on every analytical and observability endpoint.
- Production and staging deployments have repeatable, tested backup/restore scripts and a clear single-operator reconciliation maintenance procedure.
