# Architecture Overview

## High-Level Topology

### 1. Hybrid Development Mode (Default)

```
Browser (http://127.0.0.1:5173)
  │
  ▼
Vite Dev Server (WSL2 native, :5173)
  │  /api/* proxied to 127.0.0.1:8000
  ▼
FastAPI / Uvicorn (WSL2 native, 127.0.0.1:8000)
  │  postgresql+psycopg://127.0.0.1:5432
  ▼
PostgreSQL 17 (Docker container, 127.0.0.1:5432 -> :5432)
```

### 2. Full-Containerized Mode (`--profile full`)

```
Browser (http://127.0.0.1:5173)
  │
  ▼
Nginx Container (:8080 mapped to 127.0.0.1:5173)
  │  /api/* proxied to http://backend:8000
  ▼
FastAPI Container (backend:8000)
  │  postgresql+psycopg://postgres:5432
  ▼
PostgreSQL 17 Container (postgres:5432)
```

## Native WSL2 vs. Docker Networking

| Setting | Native WSL2 (`.env`) | Docker `full` Profile |
| :--- | :--- | :--- |
| `POSTGRES_HOST` | `127.0.0.1` | `postgres` (Compose service DNS) |
| `POSTGRES_PORT` | `5432` | `5432` |
| Frontend `/api` target | `http://127.0.0.1:8000` (Vite proxy) | `http://backend:8000` (Nginx `proxy_pass`) |

## Backend Modular Monolith Layers

Dependency direction flows strictly inward: `api` -> `application` -> `domain` <- `infrastructure`.

1. `domain/` — Pure Python business contracts, Protocol ports, metric semantics, analytical calculations, and attribution rules (`products`, `woocommerce`, `localization`, `reconciliation`, `analytics`, `gsc`, `ads`, `intelligence`, `intelligence_ports`, `intelligence_calculations`, `quality`, `comparison`, `policies`, `auth`, `health`, `ai_analyst`). Never imports `api`, `application`, `infrastructure`, or frameworks.
2. `application/` — Query, ingestion, and AI orchestration services (`ProductQueryService`, `UnifiedIntelligenceService`, `UnifiedIntelligenceCoordinator`, `AnalyticsQueryService`, `GscQueryService`, `AdsQueryService`, `ReconciliationService`, `ObservabilityQueryService`, `HealthService`, CLI/connector sync services `woocommerce_sync`, `localization_sync`, `ga4_sync`, `gsc_sync`, `ads_sync`, plus Phase 7.1A `AiToolRegistry`, `AiEvidenceNormalizer`, and `AiAnalystService`). Enforces `AnalyticalWindowPolicy` and `PrincipalContext` caller scopes at trusted service boundaries.
3. `infrastructure/` — `Settings` (`pydantic-settings`), structured logging, `DatabaseManager`, `open_readonly_session` (`SET TRANSACTION READ ONLY` + `statement_timeout`), SQLAlchemy 2.x repositories & Alembic migrations, shared column-projected catalog lookups (`infrastructure/db/catalog_lookups.py`), source-specific intelligence read adapters (`infrastructure/db/intelligence/{read_session,catalog_reader,gsc_reader,ga4_reader,ads_reader}.py`), external read-only HTTP connectors (`WooCommerce`, `GA4`, `GSC`, `Google Ads`), and `infrastructure/llm/llama_cpp_client.py` (`LlamaCppHttpClient`).
4. `api/v1/` — FastAPI routers (`/health`, `/products`, `/ingestion`, `/reconciliation`, `/analytics`, `/gsc`, `/ads`, `/intelligence`, `/intelligence/analyst/query`) and `Depends()` providers in `api/dependencies.py`.

See [Architecture Module Map](architecture/module-map.md), [Data Contracts & Grains](architecture/data-contracts.md), and [Extension Guides](architecture/extension-guides.md) for detailed module inventories and extension steps.

## Analytical Boundaries, Policies & Caller Scope

- **Bounded Reporting Windows (`domain/policies.py`):** Configured centrally in `Settings` with defaults `366` inclusive calendar days for Explorer and source overviews and `180` inclusive calendar days for product performance, product/period comparisons, and cohort comparisons.
- **Bounded Read Execution (`open_readonly_session`):** Analytical read repositories run inside `SET TRANSACTION READ ONLY` with transaction-local `statement_timeout` (`ANALYTICAL_STATEMENT_TIMEOUT_MS`, default `10000` ms -> HTTP `504` on timeout), without affecting ingestion write transactions.
- **Missing vs Zero vs Ambiguity vs Incompatibility:** Preferred active vs legacy properties (`zoca-ga4` `100000010` vs uninstrumented `zoca-es` `100000020`), duplicate-SKU ambiguity (`SSD480SATA25` -> `observations_unmatched` with `null` metrics), currency mismatches (withholding monetary/ROAS fields while keeping nonmonetary counts), historical SKU swaps/reuses recorded in append-only `source_product_identifier_history`, and unadvertised/quiet periods remain distinct across Explorer, Detail, Daily Trends, and Comparisons.
- **Store Host & Normalization Boundaries:** Each `source_systems` record carries configured `canonical_hosts` and `local_hosts` (complemented by registered `gsc_properties` hosts) so product permalinks are verified per store without hardcoded domains. SKU attribution uses explicit `SkuNormalizationPolicy` (`exact_trimmed` for WooCommerce/GA4; store-scoped `upper_trimmed` for Google Ads with intra-store collision ambiguity).
- **Caller Scope Contract (`domain/auth.py`):** Every read query across products, intelligence, GSC, GA4, Ads, ingestion observability, and reconciliation resolves a trusted `PrincipalContext` (`allowed_source_codes`, GSC/GA4/Ads resource scopes, read-only role). In `APP_ENV=development`/`test`, `AUTH_MODE=local_dev` provides a single-user localhost workflow while `AUTH_MODE=token` verifies static Bearer tokens against `API_AUTH_TOKENS_JSON`. Arbitrary HTTP scope headers and model-supplied tool arguments are never trusted for authorization. `APP_ENV=production` fails closed unless `AUTH_MODE=token` with configured tokens and disables OpenAPI docs routes.
- **Frozen Contracts & Correlation (`api/errors.py`, `openapi_export.py`):** Deterministic OpenAPI 3.1 contract exported to [api/openapi.v1.json](api/openapi.v1.json) (`./scripts/task.sh openapi-check`), unified `ApiErrorResponse` error envelopes across HTTP errors/validation/timeouts/500s, and `X-Request-ID` propagation bound into structured server logs (`[req=<request_id>]`).

## Architecture Suite & Operational Guides

- [Module Map](architecture/module-map.md)
- [Data Contracts, Attribution Grains & Metric Semantics](architecture/data-contracts.md)
- [Extension Guides](architecture/extension-guides.md)
- [Development Workflow & CI Parity](engineering/development-workflow.md)
- [Multi-Agent Collaboration & Handoffs](engineering/agent-collaboration.md)
- [API Contracts and Compatibility](engineering/api-contracts-and-compatibility.md)
- [Authentication, Authorization Matrix & Deployment Topology](engineering/auth-and-deployment-topology.md)
- [PostgreSQL Backup & Isolated Recovery](engineering/backup-and-recovery.md)
- [Reconciliation Backlog Maintenance Runbook](engineering/reconciliation-maintenance-runbook.md)
- [Offline Multi-Store Demo Setup](engineering/demo-offline-setup.md)

## Architecture Decision Records

- [ADR 0001: Hybrid Dev & Modular Monolith](adr/0001-hybrid-dev-and-modular-monolith.md)
- [ADR 0002: Canonical vs Source Product Identity](adr/0002-canonical-vs-source-product-identity.md)
- [ADR 0003: Deterministic Reconciliation & Audit](adr/0003-deterministic-reconciliation-and-audit.md)
- [ADR 0004: GA4 Analytical Grain & Attribution](adr/0004-ga4-analytical-grain-and-attribution.md)
- [ADR 0005: Analytical Quality & Comparison Contract](adr/0005-analytical-quality-and-comparison-contract.md)
- [ADR 0006: Local AI Analyst Architecture](adr/0006-local-ai-analyst-architecture.md)
- [ADR 0007: Analytical Read Adapters & Application Orchestration](adr/0007-analytical-read-adapters-and-orchestration.md)
- [ADR 0008: Identifier History, SKU Normalization & Store Configuration](adr/0008-identifier-history-and-store-configuration.md)
- [ADR 0009: API Contracts, Auth Matrix, Process Topology & Operations](adr/0009-api-contracts-auth-topology-and-operations.md)
- [ADR 0010: Provider-Neutral AI Inference & Evaluation Strategy](adr/0010-provider-neutral-ai-inference.md)
