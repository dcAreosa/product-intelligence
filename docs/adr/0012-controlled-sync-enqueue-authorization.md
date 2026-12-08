# ADR 0012: Controlled Asynchronous Synchronization Enqueue Authorization

- **Status:** Accepted (Phase 3C.1; amended by [ADR 0013](0013-oidc-authentication-and-server-side-sessions.md) in Phase 4B.2 to add the narrow `auth_oidc_flows` / `auth_sessions` persistence boundary)
- **Date:** 2026-12-03
- **Amends:** [ADR 0009](0009-api-contracts-auth-topology-and-operations.md) (§3 Complete Endpoint Authorization & Read-Only Separation)

## Context

ADR 0009 established that the HTTP API exposes strictly read-only analytical and observability endpoints, confining all catalog mutations and external source acquisitions to explicit CLI/worker processes. Following Phase 3A (durable PostgreSQL synchronization state and queue) and Phase 3B (dedicated single-worker executor and DST-aware scheduler), operators need a controlled way to trigger bounded refreshes of already-configured datasets from the trusted operational interface without opening general write endpoints, exposing external credentials to the HTTP backend, or allowing arbitrary CLI execution.

## Decisions

### 1. Single Narrow HTTP Write Exception

- All analytical, product, comparison, channel, reconciliation, stewardship, and AI Analyst endpoints remain **strictly read-only** (`open_readonly_session`).
- External source acquisition (WooCommerce, WPML, GSC, GA4, Google Ads) remains **exclusively inside `worker` and `cli` processes**. The HTTP backend never holds external store or Google credentials and never opens outbound connector connections.
- The **sole** HTTP write capability permitted by this ADR is authenticated, policy-bounded insertion/deduplication of `sync_jobs` records via `POST /api/v1/sync/trigger` and `POST /api/v1/sync/trigger-all`, returning `HTTP 202 Accepted` for asynchronous execution by the dedicated worker.
- Browser schedule editing, job cancellation, credential management, unrestricted historical backfill (`mode=backfill`), arbitrary date ranges, arbitrary CLI execution, and general administrative roles remain explicitly prohibited.

### 2. Default-Deny `can_trigger_sync` Principal Capability

- `PrincipalContext` (`domain/auth.py`) adds `can_trigger_sync: bool = False`, defaulting to `False` in **every** environment (`development`, `test`, `production`) and in every `ApiAuthTokenSpec` entry (`API_AUTH_TOKENS_JSON`).
- Existing read-only analyst principals (`local_analyst`, `scoped_analyst`, `admin_readonly`) remain unable to trigger synchronization unless explicitly granted `can_trigger_sync: true`.
- In `AUTH_MODE=local_dev` (non-production only), `can_trigger_sync` remains `False` unless `ALLOW_LOCAL_DEV_SYNC_TRIGGER=true` is explicitly configured.
- **Non-escalation for AI Analyst and MCP:** `resolve_mcp_principal()` unconditionally clamps `can_trigger_sync=False` even when `AI_MCP_AUTH_TOKEN` matches a token with `can_trigger_sync=True`. `AiToolRegistry` never registers synchronization enqueue tools.
- Every read and enqueue request enforces server-side store (`source_code`), GSC property, GA4 property, and Google Ads account authorization before returning records, aggregate counts, pagination totals, or enqueueing jobs.
- **Implicit dependent job authorization:** Before enqueueing a parent job that will atomically chain dependent acquisitions (for example, `woocommerce_products` `complete` chaining `woocommerce_metadata` and `wpml_localization`), the service verifies that the caller is authorized for the store and all implicitly chained dependent targets.

### 3. Browser Request & Proxy-Injected-Token Safeguards

Because the local operational deployment injects a server-side Bearer token in Nginx (`deploy/ops/nginx.ops.conf.template`) on loopback, `POST /api/v1/sync/*` enforces layered defenses against cross-site request forgery (CSRF), DNS rebinding, and runaway enqueue loops:

1. **Explicit `Origin` allowlist (`SYNC_TRIGGER_ALLOWED_ORIGINS`):** Browser-originated state-changing requests must present an `Origin` header matching an explicitly configured allowed origin. `Sec-Fetch-Site` is checked as defense-in-depth (rejecting `cross-site` / `same-site` mismatches) but is **never** accepted as a substitute for a valid `Origin` when browser-request protection is active.
2. **Strict `Host` / trusted-proxy validation (`SYNC_TRIGGER_ALLOWED_HOSTS`):** Requests with unrecognized `Host` or untrusted `X-Forwarded-Host` headers are rejected with `403`.
3. **Non-simple custom header + JSON content type:** Requires `X-PIP-Sync-Request: 1` and `Content-Type: application/json`, blocking HTML form and simple-request CSRF.
4. **Per-principal sliding-window rate limiting + queue deduplication:** Bounds manual trigger bursts (`SYNC_TRIGGER_RATE_LIMIT_MAX_REQUESTS` per `SYNC_TRIGGER_RATE_LIMIT_WINDOW_SECONDS`, returning `429 Too Many Requests` with `Retry-After`), layered over PostgreSQL `sync_jobs` deduplication/superseding.
5. **Auditability:** Enqueued jobs record `trigger_kind="manual"`, `triggered_by_principal_id=principal.principal_id`, and `correlation_id=request.state.request_id`.

### 4. Known Phase 4 Shared-Deployment Limitations

- **Shared proxy token identity:** In the single-operator loopback pilot, all browser-originated manual triggers share the proxy token's `principal_id`. Shared multi-user deployment (Phase 4) must replace proxy-injected shared tokens with per-user identity (Google IAP / OIDC / OAuth2 Proxy) and per-user RBAC.
- **Per-process rate limiting:** The Phase 3C.1 in-memory rate limiter is per Uvicorn worker process (under `WEB_CONCURRENCY=2`, the effective burst ceiling is up to `2 × limit`). This is acceptable for trusted local single-operator use without adding Redis/external infrastructure; Phase 4 shared deployments should enforce rate limits at the edge proxy or via shared storage.

## Consequences

- Operators gain safe, auditable manual synchronization controls without weakening analytical read-only guarantees, leaking credentials to the HTTP process, or opening unguarded write paths.
- AI Analyst, MCP clients, and read-only analyst tokens remain strictly isolated from state-changing synchronization operations.
