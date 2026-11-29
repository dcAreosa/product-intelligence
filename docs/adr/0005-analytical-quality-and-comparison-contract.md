# ADR 0005: Analytical Quality Metadata and Milestone 5.2 Comparison Contract

- **Status:** Accepted (Milestone 5.1)
- **Date:** 2026-11-24

## Context

With real WooCommerce commercial snapshots, WPML translation/fallback URL identities, GSC organic search facts, and multiple live/legacy GA4 properties (`100000010` vs `100000020`), downstream comparisons can mislead users if catalog staleness, SKU collisions, display-fallback URLs, property differences, or missing purchase instrumentation are hidden behind raw KPIs or opaque "confidence scores".

## Decisions

### 1. Explicit, Multi-Dimensional Quality Metadata (No Universal Confidence Score)
- Analytical endpoints return structured `AnalyticalQualityMetadata` (`domain/quality.py`) rather than a single opaque scalar score:
  - **Freshness (`freshness`)**: explicit timestamps/dates for WooCommerce catalog import (`catalog_last_import_at`, `catalog_latest_source_modified_at`), WPML snapshot (`localization_snapshot_id`, `localization_last_sync_at`), GSC (`gsc_latest_data_date`), and GA4 (`ga4_latest_data_date`), plus `is_historical_commercial_context` when the commercial snapshot predates imported behavioral/search windows.
  - **Completeness (`completeness`)**: `catalog_complete_scan`, `localization_primary_validated`, `gsc_pagination_complete`, `gsc_data_state`, and GA4 truncation/sampling/thresholding flags.
  - **Identity Coverage (`identity_coverage`)**: weighted coverage ratios for GSC clicks/impressions and GA4 views/add-to-carts/purchases/item revenue, plus ambiguous/unmatched counts and fallback-only language counts.
  - **Ambiguity & Grain & Compatibility**: explicit `ambiguous_identities_present`, `ga4_purchase_tracking_observed`, `currency_compatible`, `grain_limitations`, `insufficient_evidence_reasons`, and `warnings`.

### 2. Safe Refresh & Snapshot Completeness Discipline
- WooCommerce complete scans verify `X-WP-Total` and `X-WP-TotalPages` consistency across all pages and support read-only `--dry-run` diffs (`created`, `changed`, `unchanged`, `deactivated_candidates`) prior to persistence.
- Failed or incomplete scans never deactivate existing active products.
- Localization sync preserves historical URL ownership protections (`GscConflictError` on cross-product path reassignment) and supports atomic rollback `--dry-run` verification.

### 3. Milestone 5.2 Comparison Layer Contract & Metric Registry
The formal metric registry (`domain/comparison.py`) constrains Milestone 5.2 comparisons:
- **WooCommerce (`point_in_time`)**: `woo_price`, `woo_stock_status`, `woo_stock_quantity` (when `manage_stock` is active). Never summed across dates or categories.
- **GSC (`additive` / `ratio` / `weighted_average`)**:
  - `gsc_clicks`, `gsc_impressions`: additive across days and non-overlapping URLs within one property.
  - `gsc_ctr`: ratio `SUM(clicks) / SUM(impressions)` (null when `impressions == 0`).
  - `gsc_avg_position`: impression-weighted average `SUM(position * impressions) / SUM(impressions)`.
- **GA4 (`additive`)**: `ga4_items_viewed`, `ga4_items_added_to_cart`, `ga4_items_purchased`, `ga4_item_revenue`. Single property + single currency only; never mix legacy `100000020` and preferred `100000010`.
- **Forbidden Derivations**:
  - Never compute visitor-level purchase conversion rates by dividing `ga4_items_purchased` by `ga4_items_viewed` or `gsc_clicks`.
  - Never attribute a GA4 purchase causally to a GSC organic click.
  - Never create opaque opportunity scores, hardcoded business thresholds, or arbitrary prioritization rankings.

### Minimal Milestone 5.2 API Contracts
All routes under `/api/v1/intelligence/comparisons`:
1. `POST /api/v1/intelligence/comparisons/products` (read-only query POST):
   - Request: `{ source_code, canonical_product_ids: [idA, idB, ...], gsc_property_code?, ga4_property_code?, date_from, date_to, baseline_date_from?, baseline_date_to? }`
   - Response: per-product metric snapshots, `deltas: ComparisonDelta[]` (absolute + relative change, null/non-comparable when denominator is 0 or tracking/currency differs), per-product `quality: AnalyticalQualityMetadata`, and shared scope `quality`.
2. `POST /api/v1/intelligence/comparisons/cohort`:
   - Request: `{ source_code, canonical_product_id, cohort_kind: "category" | "custom", category_name?, date_from, date_to, gsc_property_code?, ga4_property_code? }`
   - Response: product metrics alongside category/cohort valid aggregations (sums/ratios/impression-weighted position + median/range for `woo_price` rather than summing prices) and explicit `quality`.
3. `POST /api/v1/intelligence/comparisons/periods`:
   - Request: `{ source_code, canonical_product_id? | category_name?, baseline_date_from, baseline_date_to, target_date_from, target_date_to, gsc_property_code?, ga4_property_code? }`
   - Response: aligned baseline vs target period aggregates, `deltas: ComparisonDelta[]`, and side-by-side `baseline_quality` / `target_quality` (flagging e.g. missing vs observed zero or property coverage changes).

## Consequences
- Every downstream comparison and UI view inherits verified freshness, completeness, ambiguity, currency, and grain boundaries automatically.
- Adding Milestone 5.2 comparison queries requires zero schema migrations or speculative scoring tables.

## Amendment (Phase 6.2A — Implemented API Contracts & Semantics Alignment)

This amendment aligns the illustrative Milestone 5.2 draft contracts above with the concrete routes implemented in `api/v1/intelligence.py`, `domain/comparison.py`, and `domain/policies.py`:

1. **Implemented Comparison & Cohort Request Contracts:**
   - `POST /api/v1/intelligence/comparisons/products`:
     - Request: `{ source_code, targets: ComparisonProductTargetRequest[] (2..5 items with canonical_product_id, source_product_id?), date_from, date_to, gsc_property_code?, ga4_property_code?, ads_account_code?, metric_ids?, include_previous_period }`
   - `POST /api/v1/intelligence/comparisons/periods`:
     - Request: `{ source_code, targets: ComparisonProductTargetRequest[] (1..5 items), date_from, date_to, gsc_property_code?, ga4_property_code?, ads_account_code?, metric_ids? }`
     - Equal-length previous window is derived deterministically via `compute_previous_period(date_from, date_to)` and gated by `window_coverage` / `previous_window_coverage` comparability checks.
   - `POST /api/v1/intelligence/comparisons/cohort`:
     - Request: `{ source_code, target: ComparisonProductTargetRequest, cohort_type: "same_category" | "explicit_products" | "filtered_catalog", cohort_targets (<= 100), filters: CohortFilterRequest (incl. external_category_id for exact ID disambiguation, category_name, status, stock_status, product_type, min_price, max_price, is_active, search), exclude_target, date_from, date_to, gsc_property_code?, ga4_property_code?, ads_account_code?, metric_ids? }`

2. **Google Ads Shopping Integration & Bounded Windows:**
   - `METRIC_REGISTRY` includes isolated Google Ads Shopping metrics (`ads_impressions`, `ads_clicks`, `ads_ctr`, `ads_cpc`, `ads_cost`, `ads_conversions`, `ads_conversion_value`, `ads_roas`), which never combine Ads spend or DDA conversion value with GA4 revenue or Search campaign totals.
   - Comparison and cohort requests enforce `ANALYTICAL_MAX_COMPARISON_DAYS=180` / `ANALYTICAL_MAX_COHORT_DAYS=180` inclusive calendar days and execute under read-only DB `statement_timeout`.

3. **Verified Null vs Zero vs Ambiguity vs Incompatibility Semantics:**
   - GA4 purchase instrumentation (`ga4_purchase_tracking_observed`) is established at the property/source lifetime level (`_load_ga4_lifetime_instrumentation`) rather than inferring missing tracking from a single quiet reporting window. Properly instrumented properties preserve genuine `0` / `0.00` values, while uninstrumented legacy properties (`zoca-es`) withhold `items_purchased` and `item_revenue` as `null`.
   - Duplicate-SKU ambiguities (`SSD480SATA25`) surface explicitly as `observations_unmatched` with `null` values in Explorer, Detail, and Comparisons; currency mismatches withhold monetary fields and derived monetary ratios (`null`) across Explorer, Detail, and `ads_daily_trend` while preserving valid nonmonetary counts.
