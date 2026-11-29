# ADR 0004: GA4 Analytical Fact Grain, Replacement Semantics, and Derived Attribution

- **Status:** Accepted
- **Date:** 2026-11-14

## Context

Milestone 3 adds synthetic GA4 daily item-level analytics on top of the source-aware catalog and deterministic reconciliation engine. We must guarantee idempotent restatement of historical GA4 snapshots, prevent NULL-uniqueness duplicates in PostgreSQL, and keep analytical attribution consistent when canonical products are merged or split.

## Decisions

### 1. Explicit Fact Grain with Non-Null Normalized Variant Key
- `ga4_item_daily_facts` uses the unique key `(property_id, report_definition, report_date, item_id, normalized_item_variant, currency_code)`.
- `normalized_item_variant` is stored as `NOT NULL` (`""` when `item_variant` is `NULL` or blank) so PostgreSQL `UNIQUE` constraints enforce uniqueness deterministically without `NULL != NULL` duplicate rows.
- `itemName` is excluded from the grain so catalog title edits never fragment daily facts.

### 2. Complete-Snapshot Replacement Semantics
- Each accepted report declares `(property_code, report_definition, currency_code, date_start, date_end)` and `pagination_complete: true` + matching `row_count`.
- Incomplete or mismatched reports fail validation atomically without modifying `ga4_item_daily_facts`.
- Within an accepted complete snapshot, existing facts in `(property_id, report_definition, currency_code, date_start..date_end)` are diffed against incoming keys: identical `content_hash` rows are unchanged, changed metrics replace existing values, and previously imported keys absent from the replacement snapshot are deleted with `records_removed` audited in `analytics_import_runs`.

### 3. Derived Runtime Attribution (No Stored `canonical_product_id` on Facts)
- `ga4_item_daily_facts` stores the raw GA4 identifiers (`item_id`, `item_variant`, `normalized_item_variant`) and does **not** persist `canonical_product_id` or `source_product_id`.
- An application-layer resolver (`attribute_ga4_observations`) batch-loads eligible `source_products` for the property's `eligible_source_codes` and resolves each distinct `(item_id, normalized_item_variant)` deterministically (`matched`, `unmatched`, `ambiguous`, `invalid`).
- Consequently, any `accept-candidate` or `split-product` decision in Milestone 2 immediately reflects in product-level analytics without rewriting historical fact rows.

### 4. Strict Property & Currency Isolation
- Analytical endpoints require `property_code` (except `/properties` and `/imports`), preventing accidental aggregation of `EUR` and `USD` or overlapping property traffic.

## Consequences
- Zero stale canonical links on analytical facts after merges/splits.
- O(1) batch query for eligible source products during attribution (no N+1 per fact row).
- Recomputing attribution at query time is fast for thousands of rows; if future milestones scale to millions of fact rows, a materialized view or invalidated cache can be added behind the same domain interface.

## Milestone 3.1 Addendum — Currency & Report-Definition Isolation Policy

- **Active Report Definition**: The current read API (`/api/v1/analytics/summary`, `/products`, `/items`, `/daily`, and `list_properties.total_fact_rows`) serves `ACTIVE_GA4_REPORT_DEFINITION = "daily_item_performance_v1"`. Facts imported under another `report_definition` remain persisted in `ga4_item_daily_facts` without being mixed into active v1 queries.
- **Currency Isolation & Immutability Once Facts Exist**: `SqlAlchemyAnalyticsIngestionRepository.upsert_property` rejects changing `currency_code` once any `ga4_item_daily_facts` rows exist for that property (`AnalyticsValidationError`), preventing historical facts from being orphaned or silently relabeled.
- **Query Defense-in-Depth**: `SqlAlchemyAnalyticsQueryRepository.list_facts_for_window` and `list_quality_warnings_for_window` filter explicitly by both `AnalyticsPropertyModel.currency_code` and `report_definition`, and `AnalyticsQueryService._load_and_attribute` validates that every loaded fact matches `prop.currency_code` and `ACTIVE_GA4_REPORT_DEFINITION`.
