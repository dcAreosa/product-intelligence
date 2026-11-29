# Module Map — Product Intelligence Platform (PIP)

This document maps PIP's actual modules, layer boundaries, data flow, and test suites as implemented on the Phase 7.1A + 7.1B.1 + Phase 6.3 codebase.

## 1. Layer Dependency Architecture

PIP is a FastAPI / SQLAlchemy / PostgreSQL **modular monolith** paired with a React / TypeScript / Vite SPA:

```mermaid
flowchart LR
  UI["React SPA<br/>(frontend/src/)"] -->|"/api/v1/* (HTTP READ ONLY)"| API["API Layer<br/>(api/ + main.py)"]
  CLI["CLI Plane<br/>(cli.py)"] --> APP["Application Layer<br/>(application/)"]
  API --> APP
  APP -->|"Protocols & Pure Math"| DOM["Domain Layer<br/>(domain/)"]
  INF["Infrastructure Layer<br/>(infrastructure/)"] -->|"Implements Protocols"| DOM
  API -.->|"DI Wiring (dependencies.py)"| INF
  INF --> PG["PostgreSQL 17"]
  INF --> EXT["External APIs & LLM<br/>(Woo / GSC / GA4 / Ads / llama.cpp)"]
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
| `auth.py` | Caller identity & read-only authorization scope | `PrincipalContext`, `AnalyticalAuthenticationError`, `AnalyticalAuthorizationError` |
| `policies.py` | Central reporting-window bounds & query timeouts | `AnalyticalWindowPolicy` (`366`/`180` days), `validate_inclusive_date_window`, `AnalyticalTimeoutError` |
| `health.py` | Database probe abstraction & liveness/readiness types | `DatabaseProbe`, `LivenessReport`, `ReadinessReport` |
| `products.py` | Catalog normalization, SKU policy, catalog ingestion/query ports | `NormalizedProductInput`, `normalize_sku_with_policy`, `ProductIngestionRepository`, `ProductQueryRepository` |
| `woocommerce.py` | Spanish `simple` WooCommerce product normalization & client port | `WooCommerceSourceConfig`, `WooCommerceRestClient`, `normalize_woocommerce_simple_product` |
| `localization.py` | WPML localization snapshot contracts & sync port | `LocalizationSnapshot`, `VerifiedTranslationEntry`, `LocalizationSyncRepository` |
| `reconciliation.py` | Identifier hygiene, blocked matching rules, group merge safety | `is_valid_gtin`, `is_valid_mpn_or_sku`, `generate_candidate_proposals`, `validate_canonical_group_merge`, `ReconciliationRepository` |
| `gsc.py` & `gsc_auth.py` | GSC host normalization, URL alias resolution, search ports | `normalize_url_for_store`, `resolve_gsc_page_url`, `GscSearchAnalyticsClient`, `GscIngestionRepository`, `GscQueryRepository` |
| `analytics.py` & `ga4_connector.py` | GA4 item grain hashing, runtime attribution, GA4 Data API port | `resolve_ga4_item_identity`, `Ga4DataApiClient`, `AnalyticsIngestionRepository`, `AnalyticsQueryRepository` |
| `ads.py` | Google Ads customer/SKU normalization, cost micros math, Ads port | `micros_to_currency_decimal`, `resolve_ads_product_sku`, `GoogleAdsApiClient`, `AdsIngestionRepository`, `AdsQueryRepository` |
| `quality.py` | Multi-dimensional analytical quality contracts | `AnalyticalQualityMetadata`, `SourceFreshnessDimension`, `ImportCompletenessDimension`, `IdentityCoverageDimension` |
| `comparison.py` | Authoritative metric registry, deltas, window coverage, quantiles | `METRIC_REGISTRY`, `METRIC_REGISTRY_BY_ID`, `compute_metric_delta`, `build_window_coverage_report`, `compute_metric_distribution` |
| `intelligence.py` | Unified explorer, detail, performance, comparison, cohort models | `IntelligenceContext`, `UnifiedProductDetail`, `ProductComparisonResult`, `CohortComparisonResult`, `IntelligenceQueryRepository` |
| `intelligence_ports.py` | Opaque read scope & source-aligned analytical read ports | `AnalyticalReadScopeProvider`, `CatalogIntelligenceReader`, `GscIntelligenceReader`, `Ga4IntelligenceReader`, `AdsIntelligenceReader` |
| `intelligence_calculations.py` | Pure cross-source calculations & quality assembly | `classify_ga4_purchase_instrumentation`, `summarize_wpml_language_coverage`, `build_analytical_quality_metadata`, `assemble_target_period_slice`, `compute_cohort_analysis` |
| `ai_analyst.py` | Provider-neutral LLM port, 7-status contracts, remote data policy, redaction & budgets | `ALLOWED_AI_TOOLS`, `AiMetricStatus`, `AiCoverageStatus`, `AiDataOrigin`, `AiRemoteExecutionPolicy`, `LlmClient`, `LlmError` hierarchy (`LlmRateLimitError`), `LlmProviderCapabilities`, `AiAnalystLimits`, `wrap_untrusted_data` |

### Application Layer (`application/`)
| Module | Responsibility | Key Symbols |
| :--- | :--- | :--- |
| `health_service.py` | Liveness and PostgreSQL readiness checks | `HealthService` |
| `product_ingestion.py` & `product_queries.py` | Fixture catalog import validation & catalog list queries | `ProductIngestionService`, `ProductQueryService` |
| `woocommerce_sync.py` | WooCommerce complete/sample sync & dry-run catalog diffing | `WooCommerceSyncService` |
| `localization_sync.py` | WPML snapshot parsing, conflict detection, rollback `--dry-run` | `LocalizationSyncService` |
| `reconciliation_service.py` & `reconciliation_eval.py` | Candidate generation, decision audit (`accept`/`reject`/`split`), eval | `ReconciliationService`, `ObservabilityQueryService`, `evaluate_against_ground_truth` |
| `gsc_sync.py`, `gsc_queries.py` | GSC sync, WPML alias import, GSC query orchestration | `GscReportSyncService`, `GscAliasImportService`, `GscQueryService` |
| `ga4_sync.py`, `analytics_ingestion.py`, `analytics_queries.py`, `analytics_eval.py` | GA4 sync, complete-snapshot ingestion, runtime attribution queries | `Ga4ReportSyncService`, `AnalyticsIngestionService`, `AnalyticsQueryService`, `evaluate_analytics_attribution` |
| `ads_sync.py`, `ads_queries.py` | Google Ads campaign + Shopping sync & channel/product queries | `AdsSyncService`, `AdsQueryService` |
| `intelligence_service.py` & `intelligence_coordinator.py` | Cross-source read orchestration, policy & principal checks | `UnifiedIntelligenceService`, `UnifiedIntelligenceCoordinator` |
| `ai_tool_registry.py` | 7 strictly typed analytical tool adapters (`extra="forbid"`) | `AiToolRegistry`, `GetIntelligenceContextArgs` .. `GetChannelOverviewArgs` |
| `ai_evidence_normalizer.py` | Deterministic JSON compaction & metric status/coverage mapping | `AiEvidenceNormalizer` |
| `ai_analyst_service.py` | Bounded multi-turn tool orchestration, remote policy & budget/timeout control | `AiAnalystService` |
| `ai_cost.py` | Configurable USD cost estimation (`actual`/`estimated`/`zero_local`/`unavailable`) | `estimate_inference_cost`, `ModelPricingRate`, `load_pricing_table_from_json` |
| `ai_eval_runner.py` | Provider-independent 19-case offline evaluation & deterministic numeric scorer | `run_ai_analyst_eval`, `evaluate_case_result`, `ScriptedEvalLlmClient`, `EvalSuiteReport` |

### Infrastructure Layer (`infrastructure/`)
| Area | Modules | Key Responsibility |
| :--- | :--- | :--- |
| Config & Logging | `config.py`, `logging.py` | `Settings(BaseSettings)`, fail-closed auth & AI provider validation, request-ID log context |
| Database Core | `db/base.py`, `db/session.py`, `db/models.py`, `db/health_probe.py` | SQLAlchemy 2.x ORM (21 tables), `DatabaseManager`, `open_readonly_session` (`READ ONLY` + `statement_timeout`) |
| Shared Lookups | `db/catalog_lookups.py` | Column-projected catalog candidate & URL-alias queries shared by channel repos and intelligence readers |
| Channel Repositories | `db/{product,localization,reconciliation,gsc,analytics,ads}_repository.py` | Transactional CLI writes (with advisory locks) & standalone read queries |
| Demo Seeder | `db/demo_seeder.py` | Offline synthetic fixture seeding (`seed_offline_demo_dataset`) |
| Unified Readers | `db/intelligence/{read_session,catalog_reader,gsc_reader,ga4_reader,ads_reader}.py` | `SqlAlchemyAnalyticalReadScope` (`SliceLookupCache`) & concrete read ports |
| External Connectors | `woocommerce/client.py`, `gsc/{auth,client}.py`, `ga4/client.py`, `ads/client.py` | Read-only HTTPX clients, OAuth/service-account token providers, backoff retries |
| AI Runtime Adapters | `llm/llama_cpp_client.py`, `llm/openai_responses_client.py` | Loopback-validated OpenAI-compatible HTTPX adapter (`LlamaCppHttpClient`) & fail-closed HTTPS OpenAI Responses adapter (`OpenAiResponsesHttpClient`) |
| MCP Server | `mcp/server.py` | Read-only `stdio` MCP server exposing strictly the 7 `AiToolRegistry` tools with `PrincipalContext` scoping and `AiMcpDataExposurePolicy` |

### API, CLI & Entrypoints
| File | Role |
| :--- | :--- |
| `main.py` | FastAPI lifespan, request-ID middleware, standardized `ApiErrorResponse` exception handlers |
| `api/dependencies.py` | FastAPI `Depends()` wiring for DB sessions, `PrincipalContext`, services, `AiToolRegistry`, and `LlmClient` |
| `api/errors.py` | Canonical `ApiErrorResponse` and validation error formatting |
| `api/v1/router.py` | Aggregates `/api/v1` routers: `health`, `products`, `ingestion`, `reconciliation`, `analytics`, `gsc`, `ads`, `intelligence`, `ai_analyst` |
| `cli.py` | Operator/batch write CLI, offline AI evaluation (`evaluate-ai-analyst`), & read-only MCP stdio entrypoint (`serve-mcp`) |
| `openapi_export.py` | Offline OpenAPI export & drift check (`docs/api/openapi.v1.json`) |

---

## 3. Frontend Architecture (`frontend/src/`)

React 19 + TypeScript (strict) + Vite + Mantine v8 SPA proxying `/api` to FastAPI (`ADR 0011`):
- **`api/`**: `client.ts` (`ApiError` normalization), `generated/schema.ts` (`openapi-typescript`), typed resource modules (`health`, `products`, `observability`, `analytics`, `gsc`, `ads`, `intelligence`, `intelligenceFormat`).
- **`routing/` & `theme/`**: `appRoutes.tsx` (`/products` default, `/products/:canonicalId`, `/compare`, `/channels/:channel`, `/overview`, `/stewardship`), Zod-validated URL state (`urlState.ts`, `useAnalyticalUrlState.ts`), and WCAG 2.2 AA Mantine theme tokens (`pipTheme.ts`).
- **`query/`**: Centralized scope-sensitive TanStack Query v5 keys (`queryKeys.ts`), query-specific staleness policies (`queryPolicies.ts`), error translation (`errorTranslation.ts`), and resource hooks (`useFoundationQueries`, `useProductQueries`, `useComparisonQueries`, `useChannelQueries`, `useStewardshipQueries`).
- **`domain/`**: Pure analytical formatting (`analyticalFormat.ts`), dynamic store capability derivation (`capabilities.ts`), comparison/trend helpers (`comparisonPresentation.ts`, `trendSeries.ts`), Store Pulse signal derivation (`storePulseSignals.ts`), and non-executing stewardship CLI builders (`stewardshipCli.ts`).
- **`pages/` & `components/`**: Task-centered workspaces (`ProductsPage`, `ProductDetailPage`, `ComparePage`, `ChannelsPage`, `StorePulsePage`, `StewardshipPage`) built from shared analytical primitives (`components/analytical/`), `PipAppShell` (`components/layout/`), lazy-loaded Recharts trend visualizers (`ProductTrendCharts`, `CompareVisualCharts`, `ChannelTrendChart`), and feature panels under `components/{products,compare,channels,stewardship}/`.

*Implementation status note:* There is currently **no** conversational AI Analyst UI in `frontend/src/`; `POST /api/v1/intelligence/analyst/query` is implemented in the backend (`api/v1/ai_analyst.py`) only. Authoritative WooCommerce order/refund ingestion, GSC query-string ingestion, and HTTP reconciliation mutations remain out of scope/deferred.

---

## 4. Test Suites (`backend/tests/` & `frontend/src/test/`)

- **Unit tests (`backend/tests/unit/`):** Pure logic, AST architectural boundaries (`test_architecture_boundaries.py`), documentation link/path integrity (`test_documentation_integrity.py`), reconciliation equivalence oracle (`test_reconciliation_equivalence.py`), analytical policies, metric registry, AI tools/normalizer/orchestration/remote adapter/cost/eval dataset (`test_ai_*.py`, `test_openai_responses_client.py`), and OpenAPI contract invariants (`test_openapi_contract.py`).
- **Integration tests (`backend/tests/integration/`):** Real PostgreSQL (`TEST_POSTGRES_DB` required), Alembic migrations, advisory locking, principal scoping, live FastAPI HTTP responses validated against `docs/api/openapi.v1.json` (`test_openapi_responses.py`), and scripted end-to-end AI analyst routes (`test_ai_analyst_integration.py`).
- **Frontend unit & component tests (`frontend/src/test/`):** Vitest + React Testing Library covering shell/routing (`PipAppShell.test.tsx`, `urlState.test.ts`, `capabilities.test.ts`, `queryConfig.test.ts`, `client.test.ts`), analytical primitives (`analyticalPrimitives.test.tsx`, `ReportingWindowControl.test.tsx`, `productDomain.test.ts`), and workspaces (`ProductsWorkspace.test.tsx`, `CompareWorkspace.test.tsx`, `StorePulseAndStewardship.test.tsx`).
- **Frontend browser & accessibility E2E suite (`frontend/e2e/run-regression.mjs`):** Playwright + `@axe-core/playwright` WCAG 2.2 AA suite covering desktop, mobile, dark mode, and cross-screen journeys against the synthetic demo backend.
