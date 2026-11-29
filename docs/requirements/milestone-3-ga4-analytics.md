# Milestone 3 — GA4 Item Analytics, Product Attribution, and Performance Explorer

## 1. Purpose & Scope
Milestone 3 introduces the first analytical vertical slice of the Product Intelligence Platform using synthetic GA4 daily item-level reporting data and the existing source-aware product catalog and deterministic reconciliation foundation.

### In Scope
- Reproducible seeding of GA4 property configurations (`analytics_properties`).
- Transactional import of normalized synthetic GA4 daily item reports (`analytics_import_runs`, `ga4_item_daily_facts`).
- Idempotent reimports, historical metric restatements, and complete-snapshot row retirement.
- Deterministic, explainable runtime product attribution (`matched`, `unmatched`, `ambiguous`, `invalid`) derived from current `source_products` and confirmed `canonical_product_id` links.
- Read-only, typed, currency-isolated REST endpoints (`/api/v1/analytics/*`).
- React Analytics workspace tab with KPI summary, product performance table, attribution exception inspector, and accessible daily trend chart + tabular fallback.
- Independent ground-truth attribution evaluation CLI (`evaluate-analytics-attribution`).

### Explicit Exclusions
- Live Google Analytics Data API authentication/requests or Google OAuth.
- Google Ads, Search Console, WooCommerce order/sales analytics, ROAS, or forecasting.
- Local LLMs, Ollama, AI chat, background schedulers, or unauthenticated HTTP mutation endpoints.

## 2. Functional Requirements

| ID | Requirement | Acceptance Criteria |
|---|---|---|
| GA4-01 | Import synthetic GA4 daily item-performance reports | CLI imports normalized JSON reports for configured properties and records `analytics_import_runs`. |
| GA4-02 | Persist observations at an explicit, unique reporting grain | Unique key `(property_id, report_definition, report_date, item_id, normalized_item_variant, currency_code)` with non-null `normalized_item_variant`. |
| GA4-03 | Reimport reports without duplicating quantities or revenue | Reimporting an identical report yields `created=0, updated=0, removed=0` and unchanged totals. |
| GA4-04 | Replace previously reported values when historical data is restated | Updated metrics replace existing fact values; absent keys in a complete snapshot are removed/retired with audit counts. |
| GA4-05 | Resolve GA4 item identifiers to eligible source products | Uses configured `eligible_source_codes` and `item_id_strategy` (`external_id` or `sku`) with variant compatibility checks. |
| GA4-06 | Distinguish `matched`, `unmatched`, `ambiguous`, and `invalid` identifiers | Missing/`(not set)` -> `invalid`; 0 matches -> `unmatched`; >1 eligible matches or unresolved variant conflict -> `ambiguous`; 1 unique match -> `matched`. |
| GA4-07 | Associate matched observations with current canonical identities | Derived dynamically from `source_products.canonical_product_id`, never stored as a stale column on facts. |
| GA4-08 | Aggregate metrics accurately by date and product | Reported totals = attributed + unattributed within the same property, currency, and date window. |
| GA4-09 | Report attribution coverage and data-quality limitations | Exposes `matched_fact_rows / total_fact_rows`, `matched_items_viewed / total_items_viewed` (null if denominator=0), and GA4 `response_quality` flags. |
| GA4-10 | Expose typed read-only analytics API endpoints | `GET /api/v1/analytics/{properties,summary,products,items,daily,imports}` with strict Pydantic validation and `404`/`422` handling. |
| GA4-11 | Display product performance and attribution exceptions in React | Analytics tab with property selector, date range, KPI cards, performance table, exception filter, daily trend, and WCAG 2.2 AA accessibility. |
| GA4-12 | Evaluate attribution accuracy against independent ground truth | `evaluate-analytics-attribution` reports TP, FP, FN, Precision, Recall, F1, row/view coverage, and unresolved counts within an explicit fixture universe. |
| GA4-13 | Preserve analytical consistency after canonical merges and splits | Merging or splitting products in Milestone 2 updates product-level aggregations without rewriting `ga4_item_daily_facts`. |

## 3. Metric Dictionary & Dimensions

### 3.1 GA4 Metrics (Exact API Identifiers)
- `itemsViewed` (nonnegative integer): Number of item units viewed.
- `itemsAddedToCart` (nonnegative integer): Number of item units added to carts.
- `itemsPurchased` (nonnegative integer): Number of item units included in purchases.
- `itemRevenue` (`Decimal` / `NUMERIC(14, 2)`): Net item revenue after item refunds, excluding taxes and shipping. May be negative due to refunds or adjustments.

### 3.2 Dimensions & Date Conventions
- Minimum dimensions: `date`, `itemId`, `itemVariant`. `itemName` is intentionally excluded from the reporting grain to avoid metric fragmentation when product titles change.
- Official GA4 Data API `date` format is `YYYYMMDD`; the normalized internal fixture format uses ISO `YYYY-MM-DD` in the property's local `time_zone` (never UTC-shifted).

### 3.3 Derived Measures
- **Attributed observation coverage**: `matched_fact_rows / total_fact_rows` (`null` when `total_fact_rows == 0`).
- **Attributed item-view coverage**: `matched_items_viewed / total_items_viewed` (`null` when `total_items_viewed == 0`).
- **Note**: `itemsPurchased / itemsViewed` is never labeled as a session or user conversion rate.

## 4. Limitations of GA4-Derived Analytical Data
1. **Tracking implementation dependencies**: Missing or inconsistent `item_id` / `item_variant` parameters in frontend dataLayer instrumentation directly degrade attribution coverage.
2. **Incomplete ecommerce event instrumentation**: Products may record purchases with zero prior `view_item` events (or vice versa) due to ad blockers, consent mode, or direct checkout flows.
3. **Sampling, thresholding, and `(other)`-row aggregation**: High-cardinality or low-volume reports may be subject to `subjectToThresholding`, `samplingMetadatas`, `dataLossFromOtherRow`, or `dataTruncationReasons`; complete API pagination does not imply complete underlying user activity.
4. **Historical reporting restatements**: GA4 processing can restate recent days' metrics asynchronously; imports must support idempotent replacement.
5. **Property time zones & currency separation**: `ga4_demo_eu` (`Europe/Madrid`, `EUR`) and `ga4_demo_us` (`America/New_York`, `USD`) cannot be summed across currencies or properties without explicit FX conversion and deduplication.
6. **GA4 revenue vs. WooCommerce financial records**: GA4 `itemRevenue` reflects client/measurement-protocol event telemetry and refunds, which can diverge from authoritative WooCommerce order accounting.

## 5. Official Reference Documentation
- GA4 Data API Schema: https://developers.google.com/analytics/devguides/reporting/data/v1/api-schema
- `properties.runReport`: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/runReport
- `ResponseMetaData`: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/ResponseMetaData
- `properties.checkCompatibility`: https://developers.google.com/analytics/devguides/reporting/data/v1/rest/v1beta/properties/checkCompatibility
