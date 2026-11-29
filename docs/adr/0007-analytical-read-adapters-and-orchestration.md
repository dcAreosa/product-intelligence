# ADR 0007: Analytical Read Adapters and Application Orchestration

- **Status:** Accepted (Phase 6.2B)
- **Date:** 2026-11-25

## Context

Prior to Phase 6.2B, unified product explorer, detail, performance, product comparison, historical period comparison, and cohort benchmarking were concentrated inside a single `5,854`-line infrastructure class (`SqlAlchemyIntelligenceQueryRepository`). That module mixed:

1. Pure domain math (GA4 instrumentation classification, WPML language-coverage summaries, multi-dimensional quality assembly, comparison period-slice derivation, delta computation, and cohort benchmark distributions).
2. Application-layer cross-source orchestration (source/property coordination, explorer sorting/pagination, multi-period slicing, and comparison entry assembly).
3. Source-specific SQL queries over Catalog/WPML, GSC, GA4, and Google Ads tables, duplicating eligible catalog candidate and URL-alias queries already present in standalone `gsc_repository`, `analytics_repository`, and `ads_repository`.

Left unaddressed, Phase 7 local AI tool orchestration and DAM client endpoints would build against an oversized, untestable repository bottleneck where domain calculations cannot be unit tested without PostgreSQL.

## Decisions

### 1. Pure Analytical Calculation Modules in `domain/`

Pure source-independent calculations now live exclusively in `domain/` with zero SQL or infrastructure imports:

- `domain/quality.py`: Extended with pure immutable quality inputs (`SourceFreshnessInput`, `GscQualityStats`, `Ga4QualityStats`, `AdsQualityStats`).
- `domain/comparison.py`: Owns `METRIC_REGISTRY`, delta math (`compute_metric_delta`, `compute_period_metric_deltas`, `compute_reference_metric_deltas`), window coverage reports, and quantile distributions.
- `domain/intelligence_calculations.py`: Owns `classify_ga4_purchase_instrumentation`, `summarize_wpml_language_coverage`, `build_analytical_quality_metadata`, `assemble_target_period_slice`, and `compute_cohort_analysis`.

### 2. Opaque Read Scopes & Source-Specific Read Ports (`domain/intelligence_ports.py`)

Rather than introducing a generic repository base class, `domain/intelligence_ports.py` defines four cohesive, source-aligned read ports paired with an opaque request-scoped read handle:

- `AnalyticalReadScopeProvider` / `AnalyticalReadContext`: Allows an application operation (`compare_products(include_previous_period=True)`, `compare_periods`) to execute multiple period slices inside a single `SET TRANSACTION READ ONLY` session with request-local memoization (`SliceLookupCache`) and bounded `statement_timeout` without exposing SQLAlchemy `AsyncSession` or ORM models to `domain` or `application`.
- `CatalogIntelligenceReader`: Source systems, explorer catalog projections, detail/WPML URL metadata, comparison target resolution (`ResolvedComparisonTarget`), cohort peer selection, and freshness metadata.
- `GscIntelligenceReader`: GSC property resolution, run quality flags, URL-attributed source aggregations, detail breakdowns, and comparison slices.
- `Ga4IntelligenceReader`: GA4 property resolution (`is_preferred` / `lifecycle_status`), lifetime purchase instrumentation checks, item-attribution aggregations, detail trends, and comparison slices.
- `AdsIntelligenceReader`: Google Ads account resolution, Shopping SKU attribution, feed/daily detail breakdowns, campaign-vs-product cost discrepancy notes, and comparison slices.

### 3. Shared Column-Projected Catalog Lookups (`infrastructure/db/catalog_lookups.py`)

Standalone repositories (`gsc_repository.py`, `analytics_repository.py`, `ads_repository.py`) and unified intelligence read adapters (`infrastructure/db/intelligence/`) share one SQL definition per attribution lookup in `infrastructure/db/catalog_lookups.py`:

- `load_gsc_catalog_candidates` and `load_gsc_url_aliases`
- `load_ga4_catalog_candidates` (using explicit column projection to exclude `raw_payload` JSONB and HTML descriptions)
- `load_ads_catalog_candidates`

### 4. Application-Layer Cross-Source Orchestration (`application/intelligence_coordinator.py`)

Cross-source coordination now resides in `UnifiedIntelligenceCoordinator` (implementing `IntelligenceQueryRepository`), invoked behind `UnifiedIntelligenceService` (`application/intelligence_service.py`) which continues to enforce `AnalyticalWindowPolicy` and `PrincipalContext` at the application boundary without bypass paths. FastAPI dependency providers (`api/dependencies.py`) compose the coordinator with the concrete SQLAlchemy adapters under `infrastructure/db/intelligence/`, allowing the former monolithic `infrastructure/db/intelligence_repository.py` to be retired cleanly.

## Consequences

- Pure analytical calculations and application coordination are directly unit testable without PostgreSQL (`tests/unit/test_intelligence_calculations.py`, `tests/unit/test_intelligence_coordinator.py`).
- Dependency direction (`api -> application -> domain <- infrastructure`) is enforced structurally and verified by automated AST import tests.
- SQL query counts (`31` Explorer/Detail, `53` Comparisons, `38–39` Cohorts), bounded single-session caching, zero/null/ambiguity/currency invariants, and API schemas remain unchanged, verified against golden regression fixtures and live development data.
