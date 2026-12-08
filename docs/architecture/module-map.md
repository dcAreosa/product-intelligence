# Module Map — Product Intelligence Platform (PIP)

This document maps PIP's actual modules, layer boundaries, data flow, and test suites as implemented on the `rev-e1dce20` (`0018_auth_sessions`) codebase.

## 1. Layer Dependency Architecture

PIP is a FastAPI / SQLAlchemy / PostgreSQL **modular monolith** paired with a React / TypeScript / Vite SPA and a dedicated single-worker synchronization process:

```mermaid
flowchart LR
  UI["React SPA<br/>(frontend/src/)"] -->|"/api/v1/* (Read-Only Analytics +<br/>ADR 0012 Sync Enqueue / ADR 0013 Auth)"| API["API Layer<br/>(api/ + main.py)"]
  CLI["CLI & Sync Worker Plane<br/>(cli.py / sync-worker)"] --> APP["Application Layer<br/>(application/)"]
  API --> APP
  APP -->|"Protocols & Pure Math"| DOM["Domain Layer<br/>(domain/)"]
  INF["Infrastructure Layer<br/>(infrastructure/)"] -->|"Implements Protocols"| DOM
  API -.->|"DI Wiring (dependencies.py)"| INF
  INF --> PG["PostgreSQL 17"]
  INF --> EXT["External APIs, OIDC IdP & LLM<br/>(Woo / GSC / GA4 / Ads / OIDC / llama.cpp)"]
```

- **Strict inner dependency rule** (enforced automatically in `backend/tests/unit/test_architecture_boundaries.py`):
  - `domain/` imports **neither** `application/`, `infrastructure/`, `api/`, nor web/DB/HTTP/LLM frameworks.
  - `application/` imports only `domain/` (plus Pydantic solely for strict boundary schemas) and never `infrastructure/`, `api/`, SQLAlchemy, FastAPI, or concrete LLM adapters.
  - `infrastructure/` implements `domain/` `Protocol` interfaces and Alembic/SQLAlchemy persistence.
  - `api/` wires dependencies (`dependencies.py`), parses/validates HTTP payloads, enforces `PrincipalContext`, and delegates to `application/` services.

---

## 2. Backend Modules (`backend/src/product_intelligence/`)

### Domain Layer (`domain/`)
| Module | Primary Responsibility | Key Contracts / Symbols |
| :--- | :--- | :--- |
| `auth.py` | Caller identity, read-only authorization scope, `can_trigger_sync` & OIDC session contracts | `PrincipalContext`, `AnalyticalAuthenticationError`, `AnalyticalAuthorizationError` |
| `policies.py` | Central reporting-window bounds & query timeouts | `AnalyticalWindowPolicy` (`366`/`180` days), `validate_inclusive_date_window`, `AnalyticalTimeoutError` |
| `health.py` | Database probe abstraction & liveness/readiness types | `DatabaseProbe`, `LivenessReport`, `ReadinessReport` |
| `products.py` & `categories.py` | Catalog normalization, SKU policy, category hierarchy resolution, catalog ports | `NormalizedProductInput`, `normalize_sku_with_policy`, `resolve_category_hierarchy`, `ProductIngestionRepository`, `ProductQueryRepository` |
| `woocommerce.py` | Spanish `simple` WooCommerce product normalization, payload sanitizer & client port | `WooCommerceSourceConfig`, `WooCommerceRestClient`, `normalize_woocommerce_simple_product`, `sanitize_woocommerce_raw_payload` |
| `localization.py` | WPML localization snapshot & REST sync contracts | `LocalizationSnapshot`, `VerifiedTranslationEntry`, `LocalizationSyncRepository` |
| `reconciliation.py` & `stewardship.py` | Identifier hygiene, blocked matching rules, group merge safety, intra-store identity & attribution quality | `is_valid_gtin`, `is_valid_mpn_or_sku`, `generate_candidate_proposals`, `validate_canonical_group_merge`, `ReconciliationRepository` |
| `sync.py` & `sync_planning.py` | Durable sync state/job contracts, fencing, DST-aware & source-TZ scheduling math | `SyncDatasetState`, `SyncJob`, `SyncExecutionFence`, `compute_next_scheduled_at` |
| `gsc.py` & `gsc_auth.py` | GSC host normalization, URL alias resolution, search ports | `normalize_url_for_store`, `resolve_gsc_page_url`, `GscSearchAnalyticsClient`, `GscIngestionRepository`, `GscQueryRepository` |
| `analytics.py` & `ga4_connector.py` | GA4 item grain hashing, runtime attribution, GA4 Data API port | `resolve_ga4_item_identity`, `Ga4DataApiClient`, `AnalyticsIngestionRepository`, `AnalyticsQueryRepository` |
| `ads.py` | Google Ads customer/SKU normalization, cost micros math, Ads port | `micros_to_currency_decimal`, `resolve_ads_product_sku`, `GoogleAdsApiClient`, `AdsIngestionRepository`, `AdsQueryRepository` |
| `quality.py` | Multi-dimensional analytical quality contracts | `AnalyticalQualityMetadata`, `SourceFreshnessDimension`, `ImportCompletenessDimension`, `IdentityCoverageDimension` |
| `comparison.py` & `explorer_filters.py` | Authoritative 19-metric registry, deltas, window coverage, quantiles & composable Explorer filter grammar | `METRIC_REGISTRY`, `METRIC_REGISTRY_BY_ID`, `compute_metric_delta`, `build_window_coverage_report`, `compute_metric_distribution` |
| `intelligence.py` | Unified explorer, detail, performance, comparison, cohort models | `IntelligenceContext`, `UnifiedProductDetail`, `ProductComparisonResult`, `CohortComparisonResult`, `IntelligenceQueryRepository` |
| `intelligence_ports.py` | Opaque read scope & source-aligned analytical read ports | `AnalyticalReadScopeProvider`, `CatalogIntelligenceReader`, `GscIntelligenceReader`, `Ga4IntelligenceReader`, `AdsIntelligenceReader` |
| `intelligence_calculations.py` | Pure cross-source calculations & quality assembly | `classify_ga4_purchase_instrumentation`, `summarize_wpml_language_coverage`, `build_analytical_quality_metadata`, `assemble_target_period_slice`, `compute_cohort_analysis` |
| `ai_analyst.py` | Provider-neutral LLM port, 7-status contracts, remote data policy, redaction & budgets | `ALLOWED_AI_TOOLS`, `AiMetricStatus`, `AiCoverageStatus`, `AiDataOrigin`, `AiRemoteExecutionPolicy`, `LlmClient`, `LlmError` hierarchy (`LlmRateLimitError`), `LlmProviderCapabilities`, `AiAnalystLimits`, `wrap_untrusted_data` |

### Application Layer (`application/`)
| Module | Responsibility | Key Symbols |
| :--- | :--- | :--- |
| `health_service.py` | Liveness and PostgreSQL readiness checks | `HealthService` |
| `auth_service.py` | OIDC Authorization Code + PKCE flow, opaque session lifecycle, default-deny assignment mapping & revocation | `OidcAuthService` |
| `product_ingestion.py` & `product_queries.py` | Fixture catalog import validation & catalog list queries | `ProductIngestionService`, `ProductQueryService` |
| `woocommerce_sync.py` & `woocommerce_metadata_sync.py` | WooCommerce complete/incremental/sample sync, payload sanitation, category hierarchy & tax-basis acquisition | `WooCommerceSyncService`, `WooCommerceMetadataSyncService` |
| `localization_sync.py` | WPML REST & snapshot sync, conflict detection, rollback `--dry-run` | `LocalizationSyncService` |
| `reconciliation_service.py`, `reconciliation_eval.py` & `stewardship_service.py` | Candidate generation, decision audit (`accept`/`reject`/`split`), eval, intra-store identity & attribution stewardship | `ReconciliationService`, `ObservabilityQueryService`, `StewardshipQueryService`, `evaluate_against_ground_truth` |
| `sync_operations.py`, `sync_scheduler.py`, `sync_worker.py` & `sync_diagnostics.py` | Operational sync status/enqueue orchestration (`ADR 0012`), DST-aware scheduler, single-worker lease/heartbeat executor & diagnostics | `SyncOperationsService`, `SyncScheduler`, `SyncWorker` |
| `gsc_sync.py`, `gsc_queries.py` | GSC sync, WPML alias import, GSC query orchestration | `GscReportSyncService`, `GscAliasImportService`, `GscQueryService` |
| `ga4_sync.py`, `analytics_ingestion.py`, `analytics_queries.py`, `analytics_eval.py` | GA4 sync, complete-snapshot ingestion, runtime attribution & supplementary classification queries | `Ga4ReportSyncService`, `AnalyticsIngestionService`, `AnalyticsQueryService`, `evaluate_analytics_attribution` |
| `ads_sync.py`, `ads_queries.py` | Google Ads campaign + Shopping combined sync & channel/product queries | `AdsSyncService`, `AdsQueryService` |
| `intelligence_service.py` & `intelligence_coordinator.py` | Cross-source read orchestration, 19-field sorting/filtering, policy & principal checks | `UnifiedIntelligenceService`, `UnifiedIntelligenceCoordinator` |
| `ai_tool_registry.py` | 7 strictly typed analytical tool adapters (`extra="forbid"`) | `AiToolRegistry`, `GetIntelligenceContextArgs` .. `GetChannelOverviewArgs` |
| `ai_evidence_normalizer.py` | Deterministic JSON compaction & metric status/coverage mapping | `AiEvidenceNormalizer` |
| `ai_analyst_service.py` | Bounded multi-turn tool orchestration, remote policy & budget/timeout control | `AiAnalystService` |
| `ai_cost.py` | Configurable USD cost estimation (`actual`/`estimated`/`zero_local`/`unavailable`) | `estimate_inference_cost`, `ModelPricingRate`, `load_pricing_table_from_json` |
| `ai_eval_runner.py` | Provider-independent 19-case offline evaluation & deterministic numeric scorer | `run_ai_analyst_eval`, `evaluate_case_result`, `ScriptedEvalLlmClient`, `EvalSuiteReport` |

### Infrastructure Layer (`infrastructure/`)
| Area | Modules | Key Responsibility |
| :--- | :--- | :--- |
| Config & Logging | `config.py`, `logging.py` | `Settings(BaseSettings)`, fail-closed auth/OIDC/AI validation, request-ID & sensitive auth-callback log redaction |
| Database Core | `db/base.py`, `db/session.py`, `db/models.py`, `db/health_probe.py` | SQLAlchemy 2.x ORM (`27` tables at `0018_auth_sessions`), `DatabaseManager`, `open_readonly_session` (`READ ONLY` + `statement_timeout`) |
| Shared Lookups & Cache | `db/catalog_lookups.py`, `db/gsc_lookup_cache.py` | Column-projected catalog candidate & URL-alias queries plus content-digest seqlock `GscLookupIndexCache` |
| Operational & Auth Persistence | `db/auth_repository.py`, `db/stewardship_repository.py`, `db/sync_repository.py`, `db/sync_fencing.py`, `db/sync_locks.py`, `db/sync_lock_resolver.py`, `sync_executor.py` | OIDC flow/session persistence (`0018_auth_sessions`), stewardship read queries, sync queue/state/runtime repos, advisory locks, execution fencing & dataset runner |
| Channel Repositories | `db/{product,localization,reconciliation,gsc,analytics,ads}_repository.py` | Transactional CLI/worker writes (with advisory locks) & standalone read queries |
| Demo Seeder | `db/demo_seeder.py` | Offline synthetic fixture seeding (`seed_offline_demo_dataset`) |
| Unified Readers | `db/intelligence/{read_session,catalog_reader,gsc_reader,ga4_reader,ads_reader}.py` | `SqlAlchemyAnalyticalReadScope` (`SliceLookupCache`) & SQL-native analytical read ports |
| External Connectors & OIDC | `woocommerce/client.py`, `gsc/{auth,client}.py`, `ga4/client.py`, `ads/client.py`, `auth/oidc_client.py` | Read-only HTTPX clients, OAuth/service-account token providers, backoff retries, and Authlib/`joserfc` OIDC discovery/JWKS client |
| AI Runtime Adapters | `llm/llama_cpp_client.py`, `llm/openai_responses_client.py` | Loopback-validated OpenAI-compatible HTTPX adapter (`LlamaCppHttpClient`) & fail-closed HTTPS OpenAI Responses adapter (`OpenAiResponsesHttpClient`) |
| MCP Server | `mcp/server.py` | Read-only `stdio` MCP server exposing strictly the 7 `AiToolRegistry` tools with non-escalating `PrincipalContext` scoping and `AiMcpDataExposurePolicy` |

### API, CLI & Entrypoints
| File | Role |
| :--- | :--- |
| `main.py` | FastAPI lifespan, request-ID middleware, standardized `ApiErrorResponse` exception handlers |
| `api/dependencies.py` | FastAPI `Depends()` wiring for DB sessions, `PrincipalContext`, OIDC auth, sync/stewardship/analytical services, `AiToolRegistry`, and `LlmClient` |
| `api/errors.py` | Canonical `ApiErrorResponse` and validation error formatting |
| `api/v1/router.py` | Aggregates `/api/v1` routers (`43` OpenAPI operations): `health`, `auth`, `products`, `ingestion`, `reconciliation`, `stewardship`, `sync`, `analytics`, `gsc`, `ads`, `intelligence`, `ai_analyst` |
| `cli.py` | Operator/batch write CLI, dedicated `sync-worker`, session revocation (`revoke-user-sessions` / `purge-auth-sessions`), offline AI evaluation (`evaluate-ai-analyst`), & read-only MCP stdio entrypoint (`serve-mcp`) |
| `openapi_export.py` | Offline OpenAPI export & drift check (`docs/api/openapi.v1.json`) |

---

## 3. Frontend Architecture (`frontend/src/`)

React 19 + TypeScript (strict) + Vite + Mantine v8 SPA proxying `/api` to FastAPI (`ADR 0011`):
- **`api/`**: `client.ts` (`ApiError` normalization & auth-context-epoch `401` handling), `generated/schema.ts` (`openapi-typescript`), typed resource modules (`auth`, `health`, `products`, `observability`, `analytics`, `gsc`, `ads`, `intelligence`, `intelligenceFormat`, `sync`).
- **`auth/`**: `AuthContext.tsx` and `authContextState.ts` implementing the 7-state OIDC/session lifecycle, cross-tab revalidation, and authorization-context-scoped `QueryClient` reset (`ADR 0013`).
- **`routing/` & `theme/`**: `appRoutes.tsx` (`/products` default, `/products/:canonicalId`, `/compare`, `/channels/:channel`, `/overview`, `/stewardship`, `/data-sources`), Zod-validated URL state (`urlState.ts`, `useAnalyticalUrlState.ts`), and WCAG 2.2 AA Mantine theme tokens (`pipTheme.ts`).
- **`query/`**: Centralized scope-sensitive TanStack Query v5 keys (`queryKeys.ts`), query-specific staleness policies (`queryPolicies.ts`), error translation (`errorTranslation.ts`), and resource hooks (`useFoundationQueries`, `useProductQueries`, `useComparisonQueries`, `useChannelQueries`, `useStewardshipQueries`, `useSyncQueries`).
- **`domain/`**: Pure analytical formatting (`analyticalFormat.ts`), dynamic store capability derivation (`capabilities.ts`), Explorer commercial workflows (`explorerWorkflows.ts`), tax-basis presentation (`priceTaxBasis.ts`), comparison/trend helpers (`comparisonPresentation.ts`, `trendSeries.ts`), Store Pulse signal derivation (`storePulseSignals.ts`), and non-executing stewardship CLI builders (`stewardshipCli.ts`).
- **`pages/` & `components/`**: Task-centered workspaces (`ProductsPage`, `ProductDetailPage`, `ComparePage`, `ChannelsPage`, `StorePulsePage`, `StewardshipPage`, `DataSourcesPage`) built from shared analytical primitives (`components/analytical/`), `PipAppShell` (`components/layout/`), `AuthBoundaryScreens` (`components/auth/`), lazy-loaded Recharts trend visualizers (`ProductTrendCharts`, `CompareVisualCharts`, `ChannelTrendChart`), and feature panels under `components/{products,compare,channels,stewardship,sync}/`.

*Implementation status note:* There is currently **no** conversational AI Analyst UI in `frontend/src/`; `POST /api/v1/intelligence/analyst/query` is implemented in the backend (`api/v1/ai_analyst.py`) only. Authoritative WooCommerce order/refund ingestion, GSC query-string ingestion, and HTTP reconciliation mutations remain out of scope/deferred.

---

## 4. Test Suites (`backend/tests/` & `frontend/src/test/`)

- **Unit & operational portability tests (`backend/tests/unit/`, `backend/tests/test_portable_deployment_ops.py`):** Pure logic, AST architectural boundaries (`test_architecture_boundaries.py`), documentation link/path integrity (`test_documentation_integrity.py`), reconciliation equivalence oracle (`test_reconciliation_equivalence.py`), analytical policies, metric registry, sync planning/worker/fencing, OIDC client/session/policy guards, AI tools/normalizer/orchestration/remote adapter/cost/eval dataset (`test_ai_*.py`, `test_openai_responses_client.py`), OpenAPI contract invariants (`test_openapi_contract.py`), and portable ops script validation.
- **Integration tests (`backend/tests/integration/`):** Real PostgreSQL (`TEST_POSTGRES_DB` required), Alembic migrations (`0018_auth_sessions`), advisory locking, principal scoping, cross-reader analytical parity, OIDC/session & sync API integration, live FastAPI HTTP responses validated against `docs/api/openapi.v1.json` (`test_openapi_responses.py`), and scripted end-to-end AI analyst routes (`test_ai_analyst_integration.py`).
- **Frontend unit & component tests (`frontend/src/test/`):** Vitest + React Testing Library covering shell/routing/auth (`AuthLifecycle.test.tsx`, `PipAppShell.test.tsx`, `urlState.test.ts`, `capabilities.test.ts`, `queryConfig.test.ts`, `client.test.ts`), analytical primitives & domain helpers (`analyticalPrimitives.test.tsx`, `ReportingWindowControl.test.tsx`, `productDomain.test.ts`, `explorerWorkflows.test.ts`, `categoryHierarchyAndTaxBasis.test.ts`), and workspaces (`ProductsWorkspace.test.tsx`, `CompareWorkspace.test.tsx`, `StorePulseAndStewardship.test.tsx`, `DataSourcesWorkspace.test.tsx`).
- **Frontend browser & accessibility E2E suite (`frontend/e2e/run-regression.mjs`):** Playwright + `@axe-core/playwright` WCAG 2.2 AA suite covering desktop, mobile, dark mode, and cross-screen journeys against the synthetic demo backend.
